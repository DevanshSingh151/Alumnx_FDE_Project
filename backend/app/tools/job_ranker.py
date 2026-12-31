"""Deterministic 50/30/20 job ranking engine with skill-gap analysis.

Formula (locked by AGENTS.md):
    overall_score = 0.50 * skill_score + 0.30 * experience_score + 0.20 * qualification_score

All component scores and overall_score lie in [0.0, 100.0].
Zero LLM calls — 100% reproducible, explainable, and unit-tested.
"""

from __future__ import annotations

from app.schemas.candidate import CandidateProfileData
from app.schemas.jobs import JobRecommendationItem, NormalizedJob

WEIGHT_SKILL = 0.50
WEIGHT_EXPERIENCE = 0.30
WEIGHT_QUALIFICATION = 0.20

# Canonical equivalence mapping for deterministic skill matching
_SKILL_SYNONYMS: dict[str, str] = {
    "postgres": "postgresql",
    "reactjs": "react",
    "react.js": "react",
    "nextjs": "next.js",
    "nodejs": "node.js",
    "sklearn": "scikit-learn",
    "ml": "machine learning",
    "llm": "llms",
    "large language models": "llms",
    "retrieval-augmented generation": "rag",
    "retrieval augmented generation": "rag",
    "k8s": "kubernetes",
    "amazon web services": "aws",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "chroma": "chromadb",
    "golang": "go",
    "tailwindcss": "tailwind css",
    "tailwind": "tailwind css",
    "natural language processing": "nlp",
    "pyspark": "spark",
    "apache spark": "spark",
    "apache kafka": "kafka",
    "apache airflow": "airflow",
    "github actions": "ci/cd",
    "cicd": "ci/cd",
    "fitz": "pymupdf",
}

_DEGREE_RANK: tuple[tuple[tuple[str, ...], int], ...] = (
    (("ph.d", "phd", "doctorate"), 4),
    (("m.tech", "mtech", "m.e", "m.sc", "msc", "master", "mca", "mba"), 3),
    (("b.tech", "btech", "b.e", "b.sc", "bsc", "bachelor", "bca"), 2),
    (("diploma", "associate"), 1),
)


def _canon_skill(skill: str) -> str:
    low = " ".join((skill or "").strip().lower().split())
    return _SKILL_SYNONYMS.get(low, low)


def _degree_level(text: str) -> int:
    low = (text or "").lower()
    for tokens, level in _DEGREE_RANK:
        if any(tok in low for tok in tokens):
            return level
    return 0


def compute_skill_score(
    candidate_skills: list[str],
    required_skills: list[str],
) -> tuple[float, list[str], list[str]]:
    """Compute [0, 100] skill match score + matched/missing required skills."""
    if not required_skills:
        # Neutral baseline when job omits explicit required skills
        return (60.0, [], [])

    cand_map = {_canon_skill(s): s for s in candidate_skills if s and s.strip()}
    matched: list[str] = []
    missing: list[str] = []
    seen_req: set[str] = set()

    for req in required_skills:
        canon = _canon_skill(req)
        if not canon or canon in seen_req:
            continue
        seen_req.add(canon)
        if canon in cand_map:
            matched.append(req)
        else:
            missing.append(req)

    total = len(matched) + len(missing)
    if total == 0:
        return (60.0, [], [])
    score = round((len(matched) / total) * 100.0, 2)
    return (score, matched, missing)


def compute_experience_score(
    candidate_years: float | None,
    min_required_years: float | None,
) -> float:
    """Compute [0, 100] experience alignment score."""
    if min_required_years is None or min_required_years <= 0:
        return 85.0 if candidate_years is not None else 70.0
    if candidate_years is None:
        return 40.0
    if candidate_years >= min_required_years:
        return 100.0
    ratio = max(0.0, candidate_years / min_required_years)
    return round(min(100.0, ratio * 100.0), 2)


def compute_qualification_score(
    profile: CandidateProfileData,
    job: NormalizedJob,
) -> float:
    """Compute [0, 100] qualification match from degree level & certifications."""
    cand_degree_max = max((_degree_level(e.degree) for e in profile.education), default=0)
    req_degree_max = max((_degree_level(q) for q in job.qualifications), default=0)

    if req_degree_max == 0:
        base = 80.0 if cand_degree_max >= 2 else (65.0 if cand_degree_max == 1 else 60.0)
    elif cand_degree_max >= req_degree_max:
        base = 100.0
    elif cand_degree_max == 0:
        base = 50.0
    else:
        base = round((cand_degree_max / req_degree_max) * 90.0, 2)

    # Small deterministic bonus for relevant certifications overlapping required skills/quals
    if profile.certifications and job.required_skills:
        cert_blob = " ".join(profile.certifications).lower()
        if any(_canon_skill(s) in cert_blob for s in job.required_skills):
            base = min(100.0, base + 5.0)
    return round(base, 2)


def _build_explanation(
    job: NormalizedJob,
    skill_score: float,
    experience_score: float,
    qualification_score: float,
    matched: list[str],
    missing: list[str],
    candidate_years: float | None,
) -> tuple[str, str]:
    parts: list[str] = []
    if matched:
        parts.append(f"Matched {len(matched)} skill(s): {', '.join(matched[:6])}.")
    elif job.required_skills:
        parts.append("No direct overlap with listed required skills yet.")
    else:
        parts.append("Job listing did not specify explicit skill tags; baseline applied.")

    if job.min_experience_years is not None:
        exp_text = f"{candidate_years:.1f} yrs" if candidate_years is not None else "unspecified"
        parts.append(
            f"Experience {exp_text} vs {job.min_experience_years:.1f} yrs required ({experience_score:.0f}/100)."
        )
    parts.append(
        f"Scores — Skill: {skill_score:.0f}, Experience: {experience_score:.0f}, Qualification: {qualification_score:.0f}."
    )
    explanation = " ".join(parts)

    if missing:
        top_missing = ", ".join(missing[:5])
        suggestions = (
            f"Prioritize building hands-on evidence in: {top_missing}. "
            "Highlight a project using these tools to strengthen match readiness."
        )
    elif experience_score < 100.0 and job.min_experience_years is not None:
        suggestions = (
            "Skill match is strong; emphasize production impact, ownership, and project scope "
            "to bridge the experience gap."
        )
    else:
        suggestions = (
            "Strong overall fit — tailor your resume highlights to the role's primary outcomes before applying."
        )
    return explanation, suggestions


def rank_jobs(
    profile: CandidateProfileData,
    jobs: list[NormalizedJob],
    *,
    top_n: int | None = None,
) -> list[JobRecommendationItem]:
    """Deterministically rank jobs using 50% skill / 30% experience / 20% qualification."""
    if not jobs:
        return []

    scored: list[dict[str, object]] = []
    for job in jobs:
        skill_score, matched, missing = compute_skill_score(
            profile.skills,
            job.required_skills,
        )
        exp_score = compute_experience_score(
            profile.total_years_experience,
            job.min_experience_years,
        )
        qual_score = compute_qualification_score(profile, job)
        overall = round(
            WEIGHT_SKILL * skill_score
            + WEIGHT_EXPERIENCE * exp_score
            + WEIGHT_QUALIFICATION * qual_score,
            2,
        )
        explanation, suggestions = _build_explanation(
            job,
            skill_score,
            exp_score,
            qual_score,
            matched,
            missing,
            profile.total_years_experience,
        )
        scored.append(
            {
                "job": job,
                "overall": overall,
                "skill": skill_score,
                "exp": exp_score,
                "qual": qual_score,
                "matched": matched,
                "missing": missing,
                "explanation": explanation,
                "suggestions": suggestions,
            }
        )

    # Deterministic tie-breaking: overall DESC, skill DESC, title ASC, mcp_job_id ASC
    scored.sort(
        key=lambda row: (
            -float(row["overall"]),
            -float(row["skill"]),
            str(row["job"].title).lower(),  # type: ignore[attr-defined]
            str(row["job"].mcp_job_id),  # type: ignore[attr-defined]
        )
    )

    if top_n is not None:
        scored = scored[: max(0, top_n)]

    return [
        JobRecommendationItem(
            rank_position=idx,
            job=row["job"],  # type: ignore[arg-type]
            overall_score=float(row["overall"]),
            skill_score=float(row["skill"]),
            experience_score=float(row["exp"]),
            qualification_score=float(row["qual"]),
            matched_skills=list(row["matched"]),  # type: ignore[arg-type]
            missing_skills=list(row["missing"]),  # type: ignore[arg-type]
            match_explanation=str(row["explanation"]),
            improvement_suggestions=str(row["suggestions"]),
        )
        for idx, row in enumerate(scored, start=1)
    ]
