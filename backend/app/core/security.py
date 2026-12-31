"""Security helpers: admin auth, secret-safe logging, and PII minimisation."""

import logging
import re
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.core.config import Settings, get_settings

# Regexes for lightweight PII redaction before sending user/resume text to Gemini
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,5}\)?[\s.-]?\d{3,5}[\s.-]?\d{4}|\d{5}[\s.-]?\d{5}|\d{10})(?!\w)"
)
_MCP_TOKEN_RE = re.compile(r"(/mcp/)([^/\s?#]+)(/v\d+/mcp)", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)([A-Za-z0-9._\-]{10,})", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    """Scrub API keys, bearer tokens, and personal MCP path tokens from log strings."""
    if not text:
        return text
    cleaned = _MCP_TOKEN_RE.sub(r"\1[REDACTED]\3", text)
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def redact_pii(text: str, max_chars: int | None = None) -> str:
    """Minimise personal info (emails, phones) before sending prompts to the gateway."""
    if not text:
        return ""
    cleaned = _EMAIL_RE.sub("[EMAIL]", text)
    cleaned = _PHONE_RE.sub("[PHONE]", cleaned)
    cleaned = redact_secrets(cleaned)
    if max_chars is not None and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Logging filter preventing accidental secret leakage in log output."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            record.args = tuple(
                redact_secrets(str(a)) if isinstance(a, str) else a for a in record.args
            )
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure structured, secret-safe application logging."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )
    else:
        root.setLevel(level)
    for handler in root.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(SecretRedactingFilter())


def require_admin(
    x_admin_key: Annotated[str | None, Header(alias="X-Admin-Key")] = None,
    settings: Settings = Depends(get_settings),
) -> str:
    """Backend authorization guard for admin analytics endpoints."""
    expected = settings.admin_api_key.strip()
    if not expected or expected.startswith("change_me"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin API key is not configured on the server.",
        )
    if not x_admin_key or not secrets.compare_digest(x_admin_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized admin request.",
        )
    return "admin"
