"""Rules-first intent and question-category classifier (optional Gemini fallback)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from app.core.security import redact_pii
from app.prompts.intent_v1 import INTENT_SYSTEM_INSTRUCTION, build_intent_user_prompt
from app.services.gemini_client import UsageRecord

IntentType = Literal[
    "kb_question",
    "job_search",
    "resume_job_match",
    "feedback",
    "greeting",
    "ambiguous",
]

VALID_INTENTS: frozenset[str] = frozenset(
    {"kb_question", "job_search", "resume_job_match", "feedback", "greeting"}
)

_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|thanks?|thank\s+you|bye|ok(?:ay)?)[!.?\s]*$",
    re.I,
)
_RESUME_MATCH_RE = re.compile(
    r"\b(?:my\s+resume|this\s+resume|upload(?:ed)?\s+resume|match\s+(?:my\s+)?resume|"
    r"analyze\s+(?:my\s+)?resume|based\s+on\s+my\s+(?:resume|profile|cv)|my\s+cv)\b",
    re.I,
)
_JOB_SEARCH_RE = re.compile(
    r"\b(?:job|jobs|opening|openings|role|roles|vacancy|vacancies|internship|internships|"
    r"hiring|career\s+opportunit(?:y|ies)|recommend\s+jobs|find\s+jobs|apply\s+for)\b",
    re.I,
)
_KB_RE = re.compile(
    r"\b(?:alumnx|vijender|fde|talent\s+hunt|program|programs|course|courses|curriculum|"
    r"cohort|bootcamp|fee|fees|pricing|mentor|mentorship|placement|workshop|certification|"
    r"success\s+stor(?:y|ies)|project|deadline|register|whatsapp|interview\s+call)\b",
    re.I,
)
_FEEDBACK_RE = re.compile(
    r"\b(?:not\s+helpful|very\s+helpful|great\s+answer|bad\s+answer|terrible|awesome\s+help|"
    r"useless|loved\s+it|frustrat(?:ed|ing)|feedback|disappointed|satisfied)\b",
    re.I,
)

# Analytics question categories
_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("talent_hunt", re.compile(r"\b(?:fde|talent\s+hunt|register|submission|deadline|result|interview\s+call)\b", re.I)),
    ("programs", re.compile(r"\b(?:program|course|curriculum|bootcamp|cohort|learn|module|syllabus)\b", re.I)),
    ("placements", re.compile(r"\b(?:placement|mentor|vijender|career\s+advice|salary|referral)\b", re.I)),
    ("jobs", _JOB_SEARCH_RE),
    ("resume", _RESUME_MATCH_RE),
    ("about_alumnx", re.compile(r"\b(?:alumnx|about|company|founder|who\s+are)\b", re.I)),
)


@dataclass(frozen=True)
class IntentClassification:
    """Output of rules-first (+ optional Gemini fallback) classification."""

    intent: IntentType
    question_category: str
    keyword_hint: str | None = None
    used_llm_fallback: bool = False
    usage: UsageRecord | None = None


def extract_job_keyword(message: str) -> str:
    """Extract a clean read-only search keyword from a job query."""
    cleaned = re.sub(
        r"\b(?:find|show|get|list|recommend|search|me|for|please|any|some|open|latest|available|"
        r"jobs?|roles?|openings?|vacancies|positions?|internships?|in|with|using|about|can|you|are|there)\b",
        " ",
        message,
        flags=re.I,
    )
    cleaned = re.sub(r"[^A-Za-z0-9+#.\- ]+", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:80] if cleaned else "software engineer"


def classify_question_category(message: str) -> str:
    for category, pattern in _CATEGORY_RULES:
        if pattern.search(message or ""):
            return category
    return "general"


def classify_intent_rules(
    message: str,
    *,
    has_active_profile: bool = False,
) -> IntentClassification:
    """Deterministic zero-cost intent classifier."""
    text = (message or "").strip()
    category = classify_question_category(text)

    if not text or _GREETING_RE.match(text):
        return IntentClassification(intent="greeting", question_category="greeting")

    if _RESUME_MATCH_RE.search(text):
        return IntentClassification(
            intent="resume_job_match",
            question_category="resume",
            keyword_hint=extract_job_keyword(text),
        )

    if _JOB_SEARCH_RE.search(text) and not re.search(r"\b(?:placement\s+support|alumnx\s+ai\s+labs)\b", text, re.I):
        if has_active_profile and re.search(r"\b(?:for\s+me|match|fit|suitable|best\s+jobs)\b", text, re.I):
            return IntentClassification(
                intent="resume_job_match",
                question_category="jobs",
                keyword_hint=extract_job_keyword(text),
            )
        return IntentClassification(
            intent="job_search",
            question_category="jobs",
            keyword_hint=extract_job_keyword(text),
        )

    if _KB_RE.search(text):
        return IntentClassification(intent="kb_question", question_category=category)

    if _FEEDBACK_RE.search(text):
        return IntentClassification(intent="feedback", question_category="feedback")

    return IntentClassification(intent="ambiguous", question_category=category)


def classify_intent(
    message: str,
    *,
    has_active_profile: bool = False,
    gemini_client: Any | None = None,
) -> IntentClassification:
    """Classify rules-first; invoke Gemini fallback only when ambiguous and configured."""
    result = classify_intent_rules(message, has_active_profile=has_active_profile)
    if result.intent != "ambiguous" or gemini_client is None:
        return result

    try:
        gen = gemini_client.generate_text(
            build_intent_user_prompt(redact_pii(message, max_chars=600)),
            system_instruction=INTENT_SYSTEM_INSTRUCTION,
            stage="intent_classification",
            max_output_tokens=64,
            temperature=0.0,
        )
        raw_intent = (gen.text or "").strip().lower().strip('"\'. ')
        if raw_intent in VALID_INTENTS:
            return IntentClassification(
                intent=raw_intent,  # type: ignore[arg-type]
                question_category=result.question_category,
                keyword_hint=extract_job_keyword(message) if raw_intent in {"job_search", "resume_job_match"} else None,
                used_llm_fallback=True,
                usage=gen.usage,
            )
    except Exception:  # noqa: BLE001
        pass

    # Safe default: route ambiguous queries through grounded RAG (will respond NOT_FOUND if unsupported)
    return IntentClassification(
        intent="kb_question",
        question_category=result.question_category,
    )
