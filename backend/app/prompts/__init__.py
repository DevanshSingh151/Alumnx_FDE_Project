"""Versioned prompt templates for Alumnx Connect AI.

All LLM system instructions live here rather than inside business logic.
"""

from app.prompts.rag_v1 import (
    NOT_FOUND_RESPONSE,
    RAG_PROMPT_VERSION,
    RAG_SYSTEM_INSTRUCTION,
    build_rag_user_prompt,
)

__all__ = [
    "NOT_FOUND_RESPONSE",
    "RAG_PROMPT_VERSION",
    "RAG_SYSTEM_INSTRUCTION",
    "build_rag_user_prompt",
]
