"""Deterministic unit tests for FastAPI foundation, security, and Gemini client."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.security import redact_pii, redact_secrets
from app.services.gemini_client import (
    BudgetExceededError,
    GeminiGatewayClient,
    RequestTooLargeError,
    SlidingWindowRateLimiter,
    calculate_cost_usd,
)
from main import create_app


def _make_settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "gemini_fde_talent_hunt_key": "test-dummy-key-123",
        "gemini_base_url": "https://fde-talent-hunt-geminikeys.onrender.com",
        "gemini_model": "gemini-3.5-flash-lite",
        "gemini_embedding_model": "gemini-embedding-001",
        "gemini_monthly_budget_usd": 0.55,
        "gemini_budget_alert_ratio": 0.5,
        "gemini_rpm_limit": 25,
        "admin_api_key": "super-secret-admin-key",
    }
    base.update(overrides)
    return Settings(**base)


class _FakeModels:
    def __init__(self, responses=None, fail_times=0, error_msg="502 Bad Gateway"):
        self._responses = list(responses or [])
        self._fail_times = fail_times
        self._error_msg = error_msg
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(("generate", model, contents, config))
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError(self._error_msg)
        return self._responses.pop(0)

    def embed_content(self, model, contents):
        self.calls.append(("embed", model, contents))
        embeddings = [SimpleNamespace(values=[0.1, 0.2, float(i)]) for i, _ in enumerate(contents)]
        return SimpleNamespace(embeddings=embeddings)


class _FakeGenAIClient:
    def __init__(self, models):
        self.models = models


def test_health_endpoint_never_leaks_secrets():
    app = create_app()
    client = TestClient(app)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "gemini_fde_talent_hunt_key" not in body
    assert "alumnx_mcp_url" not in body
    assert resp.headers.get("X-Request-ID")


def test_admin_endpoint_enforces_backend_auth():
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _make_settings()
    client = TestClient(app)

    assert client.get("/api/v1/admin/ping").status_code == 401
    assert client.get("/api/v1/admin/ping", headers={"X-Admin-Key": "wrong"}).status_code == 401
    ok = client.get(
        "/api/v1/admin/ping", headers={"X-Admin-Key": "super-secret-admin-key"}
    )
    assert ok.status_code == 200
    assert ok.json()["scope"] == "admin"


def test_pii_and_secret_redaction():
    raw = (
        "Contact me at jane.doe@example.com or +91 98765 43210. "
        "URL https://api.alumnx.com/mcp/alx-secret123456/v1/mcp "
        "Bearer abcdefghijklmnop"
    )
    cleaned = redact_pii(raw)
    assert "jane.doe@example.com" not in cleaned
    assert "98765 43210" not in cleaned
    assert "alx-secret123456" not in cleaned
    assert "abcdefghijklmnop" not in cleaned
    assert "[EMAIL]" in cleaned
    assert "[PHONE]" in cleaned
    assert "[REDACTED]" in redact_secrets(raw)


def test_generate_text_tracks_actual_usage_metadata():
    fake_resp = SimpleNamespace(
        text="Hello from Alumnx",
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=40),
    )
    fake_models = _FakeModels([fake_resp])
    client = GeminiGatewayClient(
        settings=_make_settings(), genai_client=_FakeGenAIClient(fake_models)
    )
    res = client.generate_text("Hi", stage="rag")
    assert res.text == "Hello from Alumnx"
    assert res.usage.input_tokens == 100
    assert res.usage.output_tokens == 40
    assert res.usage.total_tokens == 140
    assert res.usage.is_estimated is False
    expected_cost = calculate_cost_usd("gemini-3.5-flash-lite", 100, 40)
    assert res.usage.estimated_cost_usd == pytest.approx(expected_cost)


def test_generate_text_marks_estimated_when_metadata_missing():
    fake_resp = SimpleNamespace(text="Fallback reply", usage_metadata=None)
    client = GeminiGatewayClient(
        settings=_make_settings(), genai_client=_FakeGenAIClient(_FakeModels([fake_resp]))
    )
    res = client.generate_text("Tell me about Alumnx", stage="intent")
    assert res.usage.is_estimated is True
    assert res.usage.input_tokens > 0
    assert res.usage.output_tokens > 0


def test_generate_text_retries_transient_error():
    fake_resp = SimpleNamespace(text="Recovered", usage_metadata=None)
    fake_models = _FakeModels([fake_resp], fail_times=1, error_msg="502 Bad Gateway")
    sleeps = []
    client = GeminiGatewayClient(
        settings=_make_settings(),
        genai_client=_FakeGenAIClient(fake_models),
        sleep_fn=sleeps.append,
    )
    res = client.generate_text("Retry test", stage="rag")
    assert res.text == "Recovered"
    assert sleeps == [1]


def test_request_size_guard_blocks_oversized_prompt():
    client = GeminiGatewayClient(
        settings=_make_settings(gemini_max_request_bytes=1000),
        genai_client=_FakeGenAIClient(_FakeModels()),
    )
    with pytest.raises(RequestTooLargeError):
        client.generate_text("x" * 1500)


def test_budget_guard_stops_when_limit_reached():
    client = GeminiGatewayClient(
        settings=_make_settings(gemini_monthly_budget_usd=0.0001),
        genai_client=_FakeGenAIClient(
            _FakeModels(
                [
                    SimpleNamespace(
                        text="ok",
                        usage_metadata=SimpleNamespace(
                            prompt_token_count=1000, candidates_token_count=1000
                        ),
                    )
                ]
            )
        ),
    )
    client.generate_text("first")
    with pytest.raises(BudgetExceededError):
        client.generate_text("second")


def test_embed_texts_batches_at_max_100():
    fake_models = _FakeModels()
    client = GeminiGatewayClient(
        settings=_make_settings(), genai_client=_FakeGenAIClient(fake_models)
    )
    texts = [f"chunk {i}" for i in range(125)]
    res = client.embed_texts(texts)
    assert len(res.vectors) == 125
    assert len(res.usage_records) == 2
    assert len(fake_models.calls[0][2]) == 100
    assert len(fake_models.calls[1][2]) == 25


def test_rate_limiter_waits_when_rpm_exceeded():
    slept = []
    clock = [0.0]

    def fake_sleep(dt):
        slept.append(dt)
        clock[0] += dt

    limiter = SlidingWindowRateLimiter(max_requests_per_minute=2, sleep_fn=fake_sleep)
    assert limiter.acquire(now_fn=lambda: clock[0]) == 0.0
    assert limiter.acquire(now_fn=lambda: clock[0]) == 0.0
    waited = limiter.acquire(now_fn=lambda: clock[0])
    assert waited == pytest.approx(60.0)
    assert len(slept) == 1
