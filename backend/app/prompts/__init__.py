"""Versioned prompt templates for Alumnx Connect AI.

All LLM system instructions live here rather than inside business logic.
"""

from app.prompts.intent_v1 import (
    INTENT_PROMPT_VERSION,
    INTENT_SYSTEM_INSTRUCTION,
    build_intent_user_prompt,
)
from app.prompts.rag_v1 import (
    NOT_FOUND_RESPONSE,
    RAG_PROMPT_VERSION,
    RAG_SYSTEM_INSTRUCTION,
    build_rag_user_prompt,
)
from app.prompts.sentiment_v1 import (
    SENTIMENT_PROMPT_VERSION,
    SENTIMENT_SYSTEM_INSTRUCTION,
    build_sentiment_user_prompt,
)

__all__ = [
    "INTENT_PROMPT_VERSION",
    "INTENT_SYSTEM_INSTRUCTION",
    "NOT_FOUND_RESPONSE",
    "RAG_PROMPT_VERSION",
    "RAG_SYSTEM_INSTRUCTION",
    "SENTIMENT_PROMPT_VERSION",
    "SENTIMENT_SYSTEM_INSTRUCTION",
    "build_intent_user_prompt",
    "build_rag_user_prompt",
    "build_sentiment_user_prompt",
]
