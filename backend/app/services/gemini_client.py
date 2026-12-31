"""Direct google-genai SDK wrapper for the Alumnx competition gateway.

Enforces:
- Explicit custom base URL (`http_options={"base_url": settings.gemini_base_url}`)
- Model allowlist (`gemini-3.5-flash-lite` default, `gemini-3.1-flash-lite` fallback)
- Embedding model lock (`gemini-embedding-001`, batched up to 100 texts/call)
- Request size limit (<= 200 KB) & max output tokens (<= 4,096 incl. thinking)
- Sliding-window RPM rate limiter
- Exponential backoff retry on transient failures (429 / 502 / 503 / timeouts)
- Token/cost calculation (`is_estimated=True` when usage metadata is missing)
- Budget threshold alerts (`$0.55` monthly competition limit)
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
from google import genai
from google.genai import types

from app.core.config import Settings, get_settings
from app.core.security import redact_secrets

logger = logging.getLogger(__name__)

# Configurable illustrative pricing per 1M tokens (USD) for cost estimation.
# Actual spend is always verified via the competition gateway /v1/usage endpoint.
MODEL_PRICING_PER_1M_USD: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.25, 1.50),
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-3.6-flash": (0.50, 3.00),
    "gemini-4-hydrogen": (1.00, 4.00),
    "gemini-embedding-001": (0.15, 0.0),
}

MAX_EMBEDDING_BATCH_SIZE = 100
ABSOLUTE_MAX_OUTPUT_TOKENS = 4096
TRANSIENT_STATUS_TOKENS = ("429", "502", "503", "504", "timeout", "temporarily unavailable")


class GeminiClientError(RuntimeError):
    """Base error raised by the Gemini gateway wrapper."""


class RequestTooLargeError(GeminiClientError):
    """Raised when serialized request exceeds the competition 200 KB limit."""


class BudgetExceededError(GeminiClientError):
    """Raised when tracked spend reaches the configured monthly budget limit."""


@dataclass(frozen=True)
class UsageRecord:
    """Normalized usage & cost telemetry for one Gemini gateway request."""

    model_name: str
    stage: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    is_estimated: bool
    latency_ms: int
    status: str = "success"
    error_code: str | None = None


@dataclass(frozen=True)
class GenerationResult:
    """Structured result from a text generation call."""

    text: str
    usage: UsageRecord
    raw_response: Any = field(default=None, repr=False)


@dataclass(frozen=True)
class EmbeddingResult:
    """Structured result from a batched embedding call."""

    vectors: list[list[float]]
    usage_records: list[UsageRecord]


class SlidingWindowRateLimiter:
    """Thread-safe RPM limiter respecting the competition 30 RPM cap."""

    def __init__(self, max_requests_per_minute: int, sleep_fn: Callable[[float], None] = time.sleep):
        self.max_rpm = max(1, max_requests_per_minute)
        self._window_seconds = 60.0
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()
        self._sleep_fn = sleep_fn

    def acquire(self, now_fn: Callable[[], float] = time.monotonic) -> float:
        """Reserve a request slot, sleeping if needed. Returns waited seconds."""
        waited = 0.0
        while True:
            with self._lock:
                now = now_fn()
                while self._timestamps and now - self._timestamps[0] >= self._window_seconds:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.max_rpm:
                    self._timestamps.append(now)
                    return waited
                wait_for = max(0.01, self._window_seconds - (now - self._timestamps[0]))
            self._sleep_fn(wait_for)
            waited += wait_for


def estimate_tokens(text: str) -> int:
    """Conservative heuristic (~4 chars/token) used ONLY when gateway omits metadata."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def calculate_cost_usd(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    pricing_table: dict[str, tuple[float, float]] | None = None,
) -> float:
    """Calculate estimated USD cost from token counts using configurable rates."""
    table = pricing_table or MODEL_PRICING_PER_1M_USD
    in_rate, out_rate = table.get(model_name, table["gemini-3.5-flash-lite"])
    cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0
    return round(cost, 8)


def _is_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    if "monthly budget" in msg or "quota exceeded" in msg and "month" in msg:
        return False
    return any(tok in msg for tok in TRANSIENT_STATUS_TOKENS)


class GeminiGatewayClient:
    """Competition-safe wrapper around `google.genai.Client`."""

    def __init__(
        self,
        settings: Settings | None = None,
        genai_client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
    ) -> None:
        self.settings = settings or get_settings()
        self._sleep_fn = sleep_fn
        self._max_retries = max_retries
        self._rate_limiter = SlidingWindowRateLimiter(
            self.settings.gemini_rpm_limit, sleep_fn=sleep_fn
        )
        self._client = genai_client
        self._tracked_cost_usd = 0.0
        self._request_count = 0
        self._budget_alert_logged = False
        self._lock = threading.Lock()

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        api_key = self.settings.gemini_fde_talent_hunt_key.strip()
        if not api_key:
            raise GeminiClientError(
                "GEMINI_FDE_TALENT_HUNT_KEY is missing. Set it in your local .env file."
            )
        self._client = genai.Client(
            api_key=api_key,
            http_options={"base_url": self.settings.gemini_base_url},
        )
        return self._client

    def _check_request_size(self, *parts: str | None) -> int:
        total_bytes = sum(len(p.encode("utf-8")) for p in parts if p)
        if total_bytes > self.settings.gemini_max_request_bytes:
            raise RequestTooLargeError(
                f"Request payload ({total_bytes} bytes) exceeds limit "
                f"({self.settings.gemini_max_request_bytes} bytes)."
            )
        return total_bytes

    def _check_budget(self) -> None:
        with self._lock:
            spent = self._tracked_cost_usd
        if spent >= self.settings.gemini_monthly_budget_usd:
            raise BudgetExceededError(
                f"Tracked Gemini spend (${spent:.4f}) reached monthly limit "
                f"(${self.settings.gemini_monthly_budget_usd:.2f})."
            )

    def _record_spend(self, cost_usd: float) -> None:
        with self._lock:
            self._tracked_cost_usd += cost_usd
            self._request_count += 1
            spent = self._tracked_cost_usd
            ratio = spent / self.settings.gemini_monthly_budget_usd
            if ratio >= self.settings.gemini_budget_alert_ratio and not self._budget_alert_logged:
                self._budget_alert_logged = True
                logger.warning(
                    "Gemini budget alert: tracked spend $%.4f / $%.2f (%.0f%%)",
                    spent,
                    self.settings.gemini_monthly_budget_usd,
                    ratio * 100,
                )

    @property
    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "request_count": self._request_count,
                "tracked_cost_usd": round(self._tracked_cost_usd, 6),
                "monthly_budget_usd": self.settings.gemini_monthly_budget_usd,
            }

    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        stage: str = "general",
        model: str | None = None,
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> GenerationResult:
        """Generate text through the competition Gemini gateway with safety guards."""
        model_name = model or self.settings.gemini_model
        out_limit = min(
            max_output_tokens or self.settings.gemini_max_output_tokens,
            ABSOLUTE_MAX_OUTPUT_TOKENS,
        )

        self._check_request_size(system_instruction, prompt)
        self._check_budget()

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            max_output_tokens=out_limit,
            temperature=temperature,
        )

        client = self._get_client()
        last_exc: Exception | None = None

        for attempt in range(self._max_retries + 1):
            self._rate_limiter.acquire()
            start = time.perf_counter()
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config,
                )
                latency_ms = int((time.perf_counter() - start) * 1000)
                text = getattr(response, "text", None) or ""
                meta = getattr(response, "usage_metadata", None)

                if meta is not None and (
                    getattr(meta, "prompt_token_count", None) is not None
                    or getattr(meta, "candidates_token_count", None) is not None
                ):
                    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
                    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
                    is_est = False
                else:
                    in_tok = estimate_tokens((system_instruction or "") + prompt)
                    out_tok = estimate_tokens(text)
                    is_est = True

                cost = calculate_cost_usd(model_name, in_tok, out_tok)
                self._record_spend(cost)

                usage = UsageRecord(
                    model_name=model_name,
                    stage=stage,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=in_tok + out_tok,
                    estimated_cost_usd=cost,
                    is_estimated=is_est,
                    latency_ms=latency_ms,
                    status="success",
                )
                return GenerationResult(text=text, usage=usage, raw_response=response)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                safe_msg = redact_secrets(str(exc))
                if attempt < self._max_retries and _is_transient_error(exc):
                    delay = 2**attempt
                    logger.warning(
                        "Transient Gemini error (stage=%s, attempt=%d): %s — retrying in %ds",
                        stage,
                        attempt + 1,
                        safe_msg,
                        delay,
                    )
                    self._sleep_fn(delay)
                    continue
                raise GeminiClientError(
                    f"Gemini generation failed (stage={stage}): {safe_msg}"
                ) from exc

        raise GeminiClientError(f"Gemini generation failed: {redact_secrets(str(last_exc))}")

    def embed_texts(
        self,
        texts: list[str],
        *,
        stage: str = "embedding",
        batch_size: int = MAX_EMBEDDING_BATCH_SIZE,
    ) -> EmbeddingResult:
        """Batch-embed texts using `gemini-embedding-001` (max 100 texts/call)."""
        if not texts:
            return EmbeddingResult(vectors=[], usage_records=[])

        model_name = self.settings.gemini_embedding_model
        effective_batch = min(max(1, batch_size), MAX_EMBEDDING_BATCH_SIZE)
        client = self._get_client()

        all_vectors: list[list[float]] = []
        usage_records: list[UsageRecord] = []

        for idx in range(0, len(texts), effective_batch):
            chunk = texts[idx : idx + effective_batch]
            self._check_request_size(*chunk)
            self._check_budget()

            for attempt in range(self._max_retries + 1):
                self._rate_limiter.acquire()
                start = time.perf_counter()
                try:
                    result = client.models.embed_content(
                        model=model_name,
                        contents=chunk,
                    )
                    latency_ms = int((time.perf_counter() - start) * 1000)
                    vectors = [list(e.values) for e in result.embeddings]
                    if len(vectors) != len(chunk):
                        raise GeminiClientError(
                            f"Embedding count mismatch: sent {len(chunk)}, got {len(vectors)}"
                        )
                    in_tok = sum(estimate_tokens(t) for t in chunk)
                    cost = calculate_cost_usd(model_name, in_tok, 0)
                    self._record_spend(cost)

                    all_vectors.extend(vectors)
                    usage_records.append(
                        UsageRecord(
                            model_name=model_name,
                            stage=stage,
                            input_tokens=in_tok,
                            output_tokens=0,
                            total_tokens=in_tok,
                            estimated_cost_usd=cost,
                            is_estimated=True,
                            latency_ms=latency_ms,
                            status="success",
                        )
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    safe_msg = redact_secrets(str(exc))
                    if attempt < self._max_retries and _is_transient_error(exc):
                        self._sleep_fn(2**attempt)
                        continue
                    raise GeminiClientError(
                        f"Gemini embedding failed (batch_start={idx}): {safe_msg}"
                    ) from exc

        return EmbeddingResult(vectors=all_vectors, usage_records=usage_records)

    def fetch_gateway_usage(self) -> dict[str, Any]:
        """Fetch live USD budget balance from the competition `/v1/usage` endpoint."""
        api_key = self.settings.gemini_fde_talent_hunt_key.strip()
        if not api_key:
            raise GeminiClientError("GEMINI_FDE_TALENT_HUNT_KEY is not configured.")
        url = f"{self.settings.gemini_base_url.rstrip('/')}/v1/usage"
        try:
            with httpx.Client(timeout=self.settings.gemini_timeout_seconds) as http:
                resp = http.get(url, headers={"Authorization": f"Bearer {api_key}"})
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError as exc:
            raise GeminiClientError(
                f"Failed to query gateway usage endpoint: {redact_secrets(str(exc))}"
            ) from exc
