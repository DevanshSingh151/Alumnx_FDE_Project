"""Scope 3 service: strictly separated human feedback vs. independent AI sentiment."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.core.security import redact_pii
from app.prompts.sentiment_v1 import (
    SENTIMENT_PROMPT_VERSION,
    SENTIMENT_SYSTEM_INSTRUCTION,
    build_sentiment_user_prompt,
)
from app.services.gemini_client import UsageRecord

HumanFeedbackEnum = Literal["happy", "neutral", "not_happy"]
AISentimentEnum = Literal["positive", "neutral", "negative"]

ALLOWED_HUMAN_FEEDBACK: frozenset[str] = frozenset({"happy", "neutral", "not_happy"})
ALLOWED_AI_SENTIMENT: frozenset[str] = frozenset({"positive", "neutral", "negative"})

_POS_WORDS = re.compile(
    r"\b(?:thanks|thank you|great|awesome|helpful|clear|accurate|perfect|love|loved|excellent|good|amazing|useful|nice|solved)\b",
    re.I,
)
_NEG_WORDS = re.compile(
    r"\b(?:bad|wrong|useless|terrible|worst|hate|frustrated|frustrating|confusing|broken|awful|unhelpful|poor|disappointed|fail|failed|doesn'?t work|not working)\b",
    re.I,
)
_NEGATED_POS_RE = re.compile(
    r"\b(?:not|never|hardly|barely)\s+(?:helpful|good|great|clear|accurate|useful|working)\b",
    re.I,
)


@dataclass(frozen=True)
class SentimentResult:
    """Independent AI sentiment result (NEVER sourced from `human_feedback`)."""

    ai_sentiment: AISentimentEnum
    sentiment_confidence: float
    source_text_snippet: str
    model_name: str
    prompt_version: str = SENTIMENT_PROMPT_VERSION
    usage: UsageRecord | None = None


def validate_human_feedback(value: str) -> HumanFeedbackEnum:
    cleaned = (value or "").strip().lower()
    if cleaned not in ALLOWED_HUMAN_FEEDBACK:
        raise ValueError(
            f"Invalid human_feedback '{value}'. Expected one of {sorted(ALLOWED_HUMAN_FEEDBACK)}."
        )
    return cleaned  # type: ignore[return-value]


def evaluate_sentiment_rules(text: str) -> SentimentResult:
    """Deterministic local sentiment fallback (zero Gemini cost)."""
    redacted = redact_pii((text or "").strip(), max_chars=280)
    neg_count = len(_NEG_WORDS.findall(redacted)) + len(_NEGATED_POS_RE.findall(redacted))
    pos_text = _NEGATED_POS_RE.sub("", redacted)
    pos_count = len(_POS_WORDS.findall(pos_text))

    if neg_count > pos_count:
        sentiment: AISentimentEnum = "negative"
        conf = min(0.95, round(0.60 + 0.12 * (neg_count - pos_count), 2))
    elif pos_count > neg_count:
        sentiment = "positive"
        conf = min(0.95, round(0.60 + 0.12 * (pos_count - neg_count), 2))
    else:
        sentiment = "neutral"
        conf = 0.65

    return SentimentResult(
        ai_sentiment=sentiment,
        sentiment_confidence=conf,
        source_text_snippet=redacted[:280],
        model_name="rules-fallback",
        prompt_version=SENTIMENT_PROMPT_VERSION,
    )


def evaluate_ai_sentiment(
    text: str,
    *,
    gemini_client: Any | None = None,
    model_name: str | None = None,
) -> SentimentResult:
    """Independently evaluate text sentiment via Gemini (with safe rules fallback).

    IMPORTANT: Accepts raw message/comment text ONLY — never `human_feedback`.
    """
    redacted = redact_pii((text or "").strip(), max_chars=1000)
    if not redacted:
        return SentimentResult(
            ai_sentiment="neutral",
            sentiment_confidence=0.5,
            source_text_snippet="",
            model_name="rules-empty",
            prompt_version=SENTIMENT_PROMPT_VERSION,
        )

    if gemini_client is not None:
        try:
            gen = gemini_client.generate_text(
                build_sentiment_user_prompt(redacted),
                system_instruction=SENTIMENT_SYSTEM_INSTRUCTION,
                stage="ai_sentiment_evaluation",
                model=model_name,
                max_output_tokens=128,
                temperature=0.0,
            )
            cleaned = (gen.text or "").strip()
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned).strip()
            data = json.loads(cleaned)
            raw_label = str(data.get("ai_sentiment", "")).strip().lower()
            raw_conf = float(data.get("sentiment_confidence", 0.0))
            if raw_label in ALLOWED_AI_SENTIMENT and 0.0 <= raw_conf <= 1.0:
                return SentimentResult(
                    ai_sentiment=raw_label,  # type: ignore[arg-type]
                    sentiment_confidence=round(raw_conf, 3),
                    source_text_snippet=redacted[:280],
                    model_name=gen.usage.model_name,
                    prompt_version=SENTIMENT_PROMPT_VERSION,
                    usage=gen.usage,
                )
        except Exception:  # noqa: BLE001
            pass

    return evaluate_sentiment_rules(redacted)
