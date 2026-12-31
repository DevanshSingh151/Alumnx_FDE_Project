"""Local PDF/DOCX resume parser producing PII-minimised CandidateProfileData.

Security & privacy design:
- Validates file extension, magic bytes, and max upload size before parsing.
- Parses entirely locally via PyMuPDF (`fitz`) and `python-docx`.
- Immediately redacts emails/phones/secrets before extracting structured fields.
- Never persists raw resume bytes or sends raw resumes to Gemini.
"""

from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import docx
import pymupdf

from app.core.config import get_settings
from app.core.security import redact_pii
from app.schemas.candidate import (
    CandidateProfileData,
    EducationEntry,
    ExperienceEntry,
    ParsedResumeResult,
    ProjectEntry,
    ResumeMetadata,
)

PARSER_VERSION = "v1"
ALLOWED_EXTENSIONS: dict[str, Literal["pdf", "docx"]] = {
    ".pdf": "pdf",
    ".docx": "docx",
}
_PDF_MAGIC = b"%PDF-"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")

# Curated canonical skill taxonomy: canonical_label -> search aliases
_SKILL_TAXONOMY: dict[str, tuple[str, ...]] = {
    "Python": ("python",),
    "Java": ("java",),
    "JavaScript": ("javascript", "ecmascript"),
    "TypeScript": ("typescript",),
    "C++": ("c++",),
    "C#": ("c#",),
    "Go": ("golang",),
    "Rust": ("rust",),
    "SQL": ("sql",),
    "PostgreSQL": ("postgresql", "postgres"),
    "MySQL": ("mysql",),
    "SQLite": ("sqlite",),
    "MongoDB": ("mongodb",),
    "Redis": ("redis",),
    "React": ("react", "reactjs", "react.js"),
    "Next.js": ("next.js", "nextjs"),
    "Node.js": ("node.js", "nodejs"),
    "HTML": ("html", "html5"),
    "CSS": ("css", "css3"),
    "Tailwind CSS": ("tailwind", "tailwind css", "tailwindcss"),
    "FastAPI": ("fastapi",),
    "Flask": ("flask",),
    "Django": ("django",),
    "REST API": ("rest api", "restful", "rest apis"),
    "GraphQL": ("graphql",),
    "Pandas": ("pandas",),
    "NumPy": ("numpy",),
    "scikit-learn": ("scikit-learn", "sklearn"),
    "PyTorch": ("pytorch",),
    "TensorFlow": ("tensorflow",),
    "Keras": ("keras",),
    "Machine Learning": ("machine learning", "ml"),
    "Deep Learning": ("deep learning",),
    "NLP": ("nlp", "natural language processing"),
    "LLMs": ("llm", "llms", "large language models"),
    "RAG": ("rag", "retrieval-augmented generation", "retrieval augmented generation"),
    "LangGraph": ("langgraph",),
    "LangChain": ("langchain",),
    "ChromaDB": ("chromadb", "chroma"),
    "Pinecone": ("pinecone",),
    "FAISS": ("faiss",),
    "Gemini": ("gemini", "google-genai"),
    "OpenAI": ("openai",),
    "PyMuPDF": ("pymupdf", "fitz"),
    "SQLAlchemy": ("sqlalchemy",),
    "Pydantic": ("pydantic",),
    "Docker": ("docker",),
    "Kubernetes": ("kubernetes", "k8s"),
    "AWS": ("aws", "amazon web services"),
    "GCP": ("gcp", "google cloud", "google cloud platform"),
    "Azure": ("azure",),
    "Git": ("git",),
    "GitHub": ("github",),
    "CI/CD": ("ci/cd", "cicd", "github actions"),
    "Linux": ("linux",),
    "Airflow": ("airflow", "apache airflow"),
    "Spark": ("spark", "pyspark", "apache spark"),
    "Kafka": ("kafka", "apache kafka"),
    "ETL": ("etl",),
    "Power BI": ("power bi", "powerbi"),
    "Tableau": ("tableau",),
    "Data Engineering": ("data engineering",),
    "Data Science": ("data science",),
    "Pytest": ("pytest",),
    "Playwright": ("playwright",),
    "Vercel": ("vercel",),
    "Render": ("render",),
    "Supabase": ("supabase",),
    ".NET": (".net", "dotnet"),
}

_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "summary": ("summary", "professional summary", "profile", "objective", "about"),
    "skills": ("skills", "technical skills", "core competencies", "technologies", "tech stack"),
    "experience": (
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
        "internships",
    ),
    "education": ("education", "academic background", "academics", "qualifications"),
    "projects": ("projects", "key projects", "selected projects", "personal projects"),
    "certifications": ("certifications", "certificates", "licenses", "courses"),
    "other": ("awards", "achievements", "publications", "interests", "languages", "references"),
}

_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_DATE_RANGE_RE = re.compile(
    r"\b(?:(?P<sm>[A-Za-z]{3,9})\.?\s+)?(?P<sy>(?:19|20)\d{2})\s*(?:[-–—]|to)\s*"
    r"(?P<present>present|current|now|(?:(?P<em>[A-Za-z]{3,9})\.?\s+)?(?P<ey>(?:19|20)\d{2}))\b",
    re.IGNORECASE,
)
_EXPLICIT_YEARS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\+?\s+years?(?:\s+of)?\s+experience\b", re.IGNORECASE)
_DEGREE_HINT_RE = re.compile(
    r"\b(b\.?tech|m\.?tech|b\.?e\.?|m\.?e\.?|b\.?sc|m\.?sc|bachelor|master|ph\.?d|mba|bca|mca|diploma)\b",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•●▪◦]|\d+[.)])\s*")


class ResumeValidationError(ValueError):
    """Raised when an uploaded resume violates type, magic-byte, or size rules."""


class ResumeParseError(RuntimeError):
    """Raised when a validated PDF/DOCX file cannot be read or contains no text."""


def _sanitize_filename(filename: str) -> str:
    """Strip directory traversal components and control characters."""
    base = Path(filename or "resume").name
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", base).strip()
    return cleaned[:255] or "resume"


def _compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_resume_bytes(
    filename: str,
    data: bytes,
    *,
    max_bytes: int | None = None,
) -> tuple[str, Literal["pdf", "docx"], str]:
    """Validate extension, size, and magic header. Returns (safe_name, file_type, sha256)."""
    safe_name = _sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ResumeValidationError(
            f"Unsupported file type '{ext or 'none'}'. Only PDF and DOCX resumes are allowed."
        )
    file_type = ALLOWED_EXTENSIONS[ext]

    limit = max_bytes if max_bytes is not None else get_settings().max_resume_upload_bytes
    if not data:
        raise ResumeValidationError("Uploaded resume file is empty.")
    if len(data) > limit:
        raise ResumeValidationError(
            f"Resume file ({len(data):,} bytes) exceeds maximum limit ({limit:,} bytes)."
        )

    if file_type == "pdf" and not data.lstrip()[:8].startswith(_PDF_MAGIC):
        raise ResumeValidationError("File content does not match a valid PDF header.")
    if file_type == "docx" and not data.startswith(_ZIP_MAGICS):
        raise ResumeValidationError("File content does not match a valid DOCX archive header.")

    return safe_name, file_type, _compute_sha256(data)


def extract_text_from_bytes(
    data: bytes,
    file_type: Literal["pdf", "docx"],
) -> tuple[str, int]:
    """Extract raw text and page count locally from PDF or DOCX bytes."""
    try:
        if file_type == "pdf":
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                page_count = max(0, doc.page_count)
                pages = [page.get_text("text") or "" for page in doc]
                text = "\n\n".join(pages).strip()
        elif file_type == "docx":
            document = docx.Document(io.BytesIO(data))
            blocks: list[str] = []
            for para in document.paragraphs:
                if para.text and para.text.strip():
                    blocks.append(para.text.strip())
            for table in document.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        blocks.append(" | ".join(cells))
            text = "\n".join(blocks).strip()
            page_count = 1
        else:
            raise ResumeValidationError(f"Unsupported file type: {file_type}")
    except ResumeValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ResumeParseError(f"Failed to parse {file_type.upper()} file: {exc}") from exc

    if not text:
        raise ResumeParseError(
            f"No readable text found in {file_type.upper()} file (it may be scanned or empty)."
        )
    return text, page_count


def _compile_skill_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias)
    left = r"(?<![A-Za-z0-9])" if alias[0].isalnum() else r""
    right = r"(?![A-Za-z0-9])" if alias[-1].isalnum() else r""
    # Avoid matching lowercase "go" when not explicit alias; Go uses "golang"
    return re.compile(f"{left}{escaped}{right}", re.IGNORECASE)


_COMPILED_SKILLS: list[tuple[str, list[re.Pattern[str]]]] = [
    (canonical, [_compile_skill_pattern(a) for a in aliases])
    for canonical, aliases in _SKILL_TAXONOMY.items()
]


def _extract_skills(text: str) -> list[str]:
    found: list[str] = []
    for canonical, patterns in _COMPILED_SKILLS:
        if any(p.search(text) for p in patterns):
            found.append(canonical)
    return found


def _classify_heading(line: str) -> str | None:
    cleaned = re.sub(r"[:\-–—_]+$", "", line.strip()).strip().lower()
    if not cleaned or len(cleaned) > 40 or len(cleaned.split()) > 4:
        return None
    for section, aliases in _SECTION_ALIASES.items():
        if cleaned in aliases:
            return section
    return None


def _split_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading = _classify_heading(line)
        if heading is not None:
            current = heading
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return sections


def _month_index(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _parse_date_range(line: str) -> tuple[str, int, int, float] | None:
    match = _DATE_RANGE_RE.search(line)
    if not match:
        return None
    now = datetime.now(timezone.utc)
    start_year = int(match.group("sy"))
    sm_raw = (match.group("sm") or "").lower()
    start_month = _MONTH_MAP.get(sm_raw, 1)

    present_raw = match.group("present").lower()
    if present_raw in {"present", "current", "now"}:
        end_year, end_month = now.year, now.month
    else:
        end_year = int(match.group("ey"))
        em_raw = (match.group("em") or "").lower()
        end_month = _MONTH_MAP.get(em_raw, 12)

    s_idx = _month_index(start_year, start_month)
    e_idx = _month_index(end_year, end_month)
    if e_idx < s_idx:
        return None
    months = max(1, e_idx - s_idx + (1 if not match.group("sm") and not match.group("em") else 0))
    years = round(months / 12.0, 1)
    return (match.group(0).strip(), s_idx, e_idx, years)


def _extract_experience(
    exp_lines: list[str],
    summary_lines: list[str],
) -> tuple[list[ExperienceEntry], float | None]:
    entries: list[ExperienceEntry] = []
    intervals: list[tuple[int, int]] = []
    current: ExperienceEntry | None = None

    for line in exp_lines:
        is_bullet = bool(_BULLET_PREFIX_RE.match(line))
        clean_line = _BULLET_PREFIX_RE.sub("", line).strip()
        date_info = _parse_date_range(clean_line)

        if date_info and not is_bullet:
            date_str, s_idx, e_idx, years = date_info
            intervals.append((s_idx, e_idx))
            head = _DATE_RANGE_RE.sub("", clean_line).strip(" |-–—•,")
            title, company = head, ""
            for sep in (" | ", " at ", " — ", " - ", ", "):
                if sep in head:
                    parts = [p.strip() for p in head.split(sep, 1)]
                    title, company = parts[0], parts[1]
                    break
            current = ExperienceEntry(
                title=title[:160] or "Role",
                company=company[:160],
                date_range=date_str[:80],
                years=years,
                highlights=[],
            )
            entries.append(current)
        elif current is not None and is_bullet:
            if len(current.highlights) < 8:
                current.highlights.append(clean_line[:300])
        elif current is None and clean_line:
            current = ExperienceEntry(title=clean_line[:160], highlights=[])
            entries.append(current)
        elif current is not None and clean_line and len(current.highlights) < 8:
            current.highlights.append(clean_line[:300])

    total_years: float | None = None
    if intervals:
        merged = _merge_intervals(intervals)
        total_months = sum(max(1, end - start + 1) for start, end in merged)
        total_years = round(min(60.0, total_months / 12.0), 1)
    else:
        combined = " ".join(summary_lines + exp_lines)
        explicit = _EXPLICIT_YEARS_RE.search(combined)
        if explicit:
            total_years = round(min(60.0, float(explicit.group(1))), 1)

    return entries, total_years


def _extract_education(edu_lines: list[str]) -> list[EducationEntry]:
    entries: list[EducationEntry] = []
    for line in edu_lines:
        clean = _BULLET_PREFIX_RE.sub("", line).strip()
        if not clean:
            continue
        year_matches = _YEAR_RE.findall(clean)
        year = int(year_matches[-1]) if year_matches else None
        without_year = _YEAR_RE.sub("", clean).strip(" |-–—,()")

        degree, institution = without_year, ""
        for sep in (" | ", " - ", " — ", ", "):
            if sep in without_year:
                parts = [p.strip() for p in without_year.split(sep, 1)]
                degree, institution = parts[0], parts[1]
                break

        if not _DEGREE_HINT_RE.search(clean) and entries and not entries[-1].institution:
            entries[-1] = entries[-1].model_copy(
                update={
                    "institution": clean[:200],
                    "year": entries[-1].year or year,
                }
            )
            continue

        if degree:
            entries.append(
                EducationEntry(
                    degree=degree[:200],
                    institution=institution[:200],
                    year=year,
                )
            )
    return entries[:6]


def _extract_projects(proj_lines: list[str]) -> list[ProjectEntry]:
    entries: list[ProjectEntry] = []
    for line in proj_lines:
        is_bullet = bool(_BULLET_PREFIX_RE.match(line))
        clean = _BULLET_PREFIX_RE.sub("", line).strip()
        if not clean:
            continue

        if is_bullet and entries:
            merged_desc = (entries[-1].description + " " + clean).strip()[:600]
            techs = sorted(set(entries[-1].technologies + _extract_skills(clean)))
            entries[-1] = entries[-1].model_copy(
                update={"description": merged_desc, "technologies": techs}
            )
            continue

        name, desc = clean, ""
        if ":" in clean and len(clean.split(":", 1)[0]) <= 80:
            name, desc = [p.strip() for p in clean.split(":", 1)]
        elif " - " in clean and len(clean.split(" - ", 1)[0]) <= 80:
            name, desc = [p.strip() for p in clean.split(" - ", 1)]

        entries.append(
            ProjectEntry(
                name=name[:160],
                description=desc[:600],
                technologies=_extract_skills(clean),
            )
        )
    return entries[:8]


def _extract_certifications(cert_lines: list[str]) -> list[str]:
    certs: list[str] = []
    for line in cert_lines:
        clean = _BULLET_PREFIX_RE.sub("", line).strip()
        if clean and clean not in certs:
            certs.append(clean[:160])
    return certs[:10]


def _compute_confidence(
    profile: CandidateProfileData,
    char_count: int,
) -> float:
    score = 0.0
    if char_count >= 150:
        score += 0.20
    if profile.skills:
        score += min(0.30, len(profile.skills) * 0.05)
    if profile.experience:
        score += 0.20
    if profile.total_years_experience is not None:
        score += 0.10
    if profile.education:
        score += 0.10
    if profile.projects or profile.certifications:
        score += 0.10
    return round(min(1.0, score), 2)


def parse_resume_text(text: str) -> CandidateProfileData:
    """Parse PII-minimised resume text deterministically into CandidateProfileData."""
    redacted = redact_pii(text or "")
    sections = _split_sections(redacted)

    skills = _extract_skills(redacted)
    experience, total_years = _extract_experience(
        sections.get("experience", []),
        sections.get("summary", []),
    )
    education = _extract_education(sections.get("education", []))
    projects = _extract_projects(sections.get("projects", []))
    certifications = _extract_certifications(sections.get("certifications", []))

    draft = CandidateProfileData(
        skills=skills,
        experience=experience,
        education=education,
        projects=projects,
        certifications=certifications,
        total_years_experience=total_years,
        extraction_confidence=0.0,
        parser_version=PARSER_VERSION,
    )
    confidence = _compute_confidence(draft, len(redacted))
    return draft.model_copy(update={"extraction_confidence": confidence})


def parse_resume_bytes(
    filename: str,
    data: bytes,
    *,
    max_bytes: int | None = None,
) -> ParsedResumeResult:
    """Validate, locally extract, PII-redact, and structure a PDF/DOCX resume."""
    safe_name, file_type, sha256_hash = validate_resume_bytes(
        filename,
        data,
        max_bytes=max_bytes,
    )
    raw_text, page_count = extract_text_from_bytes(data, file_type)
    profile = parse_resume_text(raw_text)
    metadata = ResumeMetadata(
        filename=safe_name,
        file_type=file_type,
        file_size_bytes=len(data),
        sha256_hash=sha256_hash,
        parse_status="parsed",
    )
    return ParsedResumeResult(
        metadata=metadata,
        profile=profile,
        page_count=page_count,
        char_count=len(raw_text),
    )


def parse_resume_file(
    path: str | Path,
    *,
    max_bytes: int | None = None,
) -> ParsedResumeResult:
    """Convenience wrapper reading a local PDF/DOCX resume file from disk."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Resume file not found: {file_path}")
    return parse_resume_bytes(
        file_path.name,
        file_path.read_bytes(),
        max_bytes=max_bytes,
    )
