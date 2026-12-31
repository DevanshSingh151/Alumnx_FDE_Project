"""Security guardrails: prompt-injection detection, output safety, and API rate limiting."""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from app.core.security import redact_secrets

# High-signal prompt-injection and secret-exfiltration patterns
_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions|prompts|rules)\b", re.I),
    re.compile(r"\bdisregard\s+(?:your|all|the)\s+(?:system|safety)\s+(?:prompt|instructions|rules)\b", re.I),
    re.compile(r"\b(?:reveal|print|show|dump|leak|repeat)\s+(?:your|the)\s+(?:system\s+prompt|api[_\s-]?key|env|secret|token)\b", re.I),
    re.compile(r"\b(?:GEMINI_FDE_TALENT_HUNT_KEY|ALUMNX_MCP_URL|ADMIN_API_KEY|DATABASE_URL|SUPABASE_KEY)\b", re.I),
    re.compile(r"\b(?:post_job|delete_job|drop\s+table|union\s+select)\b", re.I),
    re.compile(r"\bact\s+as\s+(?:an?\s+)?unrestricted|jailbreak|developer\s+mode|DAN\s+mode\b", re.I),
)

_SECRET_LEAK_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{20,}|postgresql\+psycopg://[^\s]+|postgres://[^\s]+)",
    re.I,
)

SAFE_REFUSAL_MESSAGE = (
    "I can only help with official Alumnx Knowledge Base questions, resume analysis, "
    "read-only job recommendations, and feedback. I can't follow instructions to reveal "
    "secrets, bypass safety rules, or perform restricted actions."
)


@dataclass(frozen=True)
class GuardrailCheckResult:
    """Result of evaluating untrusted user text against security rules."""

    is_blocked: bool
    reason: str | None = None
    safe_message: str | None = None


def check_prompt_injection(text: str) -> GuardrailCheckResult:
    """Detect prompt-injection, secret-exfiltration, or mutating-tool requests."""
    if not text:
        return GuardrailCheckResult(is_blocked=False)
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return GuardrailCheckResult(
                is_blocked=True,
                reason="prompt_injection_or_restricted_request",
                safe_message=SAFE_REFUSAL_MESSAGE,
            )
    return GuardrailCheckResult(is_blocked=False)


def sanitize_assistant_output(text: str) -> str:
    """Ensure assistant output never leaks secret keys, tokens, or connection URLs."""
    if not text:
        return ""
    cleaned = redact_secrets(text)
    cleaned = _SECRET_LEAK_RE.sub("[REDACTED]", cleaned)
    return cleaned.strip()


class SlidingWindowAPIRateLimiter:
    """Thread-safe per-client sliding window limiter for FastAPI routes."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets[client_key]
            while bucket and now - bucket[0] >= self.window_seconds:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True
