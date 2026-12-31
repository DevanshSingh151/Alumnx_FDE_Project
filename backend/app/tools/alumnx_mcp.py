"""Allowlisted read-only client for the Alumnx Jobs MCP server.

SECURITY RULES (STRICT):
- ONLY invokes `search_jobs_by_keyword` and `search_jobs_by_resume`.
- Explicitly blocks `post_job` and ANY other mutating or unknown tool.
- Never logs or leaks `ALUMNX_MCP_URL` (contains personal MCP token).
- Never fabricates job listings or URLs.
- Treats all MCP payloads as untrusted data.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.security import redact_secrets
from app.schemas.candidate import CandidateProfileData
from app.schemas.jobs import AllowedMCPTool, MCPJobSearchResult, NormalizedJob
from app.tools.resume_parser import _extract_skills

ALLOWED_MCP_TOOLS: frozenset[str] = frozenset(
    {"search_jobs_by_keyword", "search_jobs_by_resume"}
)
BLOCKED_MUTATING_TOOLS: frozenset[str] = frozenset({"post_job"})

_EXP_YEARS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*\+?\s*(?:to\s*\d+\s*)?years?\b", re.IGNORECASE)
_QUAL_HINT_RE = re.compile(
    r"\b(b\.?tech|m\.?tech|b\.?e\.?|m\.?e\.?|b\.?sc|m\.?sc|bachelor'?s?|master'?s?|ph\.?d|mba|bca|mca|diploma|degree)\b",
    re.IGNORECASE,
)


class MCPToolNotAllowedError(PermissionError):
    """Raised when code attempts to invoke any non-allowlisted or mutating MCP tool."""


class MCPClientError(RuntimeError):
    """Raised when the Alumnx MCP endpoint returns an error or invalid payload."""


def assert_tool_allowed(tool_name: str) -> AllowedMCPTool:
    """Hard allowlist guard blocking `post_job` and any unknown tool."""
    cleaned = (tool_name or "").strip()
    if cleaned in BLOCKED_MUTATING_TOOLS or cleaned not in ALLOWED_MCP_TOOLS:
        raise MCPToolNotAllowedError(
            f"MCP tool '{cleaned}' is blocked. Only read-only tools {sorted(ALLOWED_MCP_TOOLS)} are allowed."
        )
    return cleaned  # type: ignore[return-value]


def _extract_json_from_sse(raw_text: str) -> dict[str, Any] | None:
    """Extract the last JSON data payload from an MCP Streamable HTTP SSE body."""
    last_payload: dict[str, Any] | None = None
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        body = stripped[5:].strip()
        if not body or body == "[DONE]":
            continue
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                last_payload = parsed
        except json.JSONDecodeError:
            continue
    return last_payload


def _decode_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    content_type = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in content_type or resp.text.lstrip().startswith("event:") or resp.text.lstrip().startswith("data:"):
        parsed = _extract_json_from_sse(resp.text)
        if parsed is not None:
            return parsed
    try:
        data = resp.json()
        if isinstance(data, dict):
            return data
        raise MCPClientError("Unexpected non-object JSON payload from MCP server.")
    except json.JSONDecodeError as exc:
        raise MCPClientError("MCP server returned malformed JSON response.") from exc


def _extract_job_dicts(payload: Any) -> list[dict[str, Any]]:
    """Unwrap nested MCP JSON-RPC `result.content` or list/dict job payloads."""
    if payload is None:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []

    if "error" in payload and payload["error"]:
        err = payload["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise MCPClientError(f"MCP error: {redact_secrets(msg)}")

    # Standard MCP JSON-RPC envelope: {"result": {"content": [{"type": "text", "text": "..."}]}}
    result = payload.get("result")
    if isinstance(result, dict):
        structured = result.get("structuredContent") or result.get("structured_content")
        if structured is not None:
            extracted = _extract_job_dicts(structured)
            if extracted:
                return extracted
        content = result.get("content")
        if isinstance(content, list):
            jobs: list[dict[str, Any]] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    try:
                        decoded = json.loads(block["text"])
                        jobs.extend(_extract_job_dicts(decoded))
                    except json.JSONDecodeError:
                        continue
            if jobs:
                return jobs
        for key in ("jobs", "results", "items", "data"):
            if key in result:
                return _extract_job_dicts(result[key])

    for key in ("jobs", "results", "items", "data"):
        if key in payload:
            return _extract_job_dicts(payload[key])

    # Single job object fallback
    if any(k in payload for k in ("title", "job_title", "role")):
        return [payload]
    return []


def _parse_skills_list(raw: Any, fallback_text: str) -> list[str]:
    found: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            val = str(item).strip()
            if val and val not in found:
                found.append(val)
    elif isinstance(raw, str) and raw.strip():
        for part in re.split(r"[,;|/]", raw):
            val = part.strip()
            if val and val not in found:
                found.append(val)
    # Enrich deterministically from description/title via curated taxonomy
    for canonical in _extract_skills(fallback_text):
        if canonical.lower() not in {s.lower() for s in found}:
            found.append(canonical)
    return found


def _parse_qualifications(raw: Any, fallback_text: str) -> list[str]:
    quals: list[str] = []
    if isinstance(raw, list):
        quals = [str(q).strip() for q in raw if str(q).strip()]
    elif isinstance(raw, str) and raw.strip():
        quals = [raw.strip()]
    if not quals and fallback_text:
        for match in _QUAL_HINT_RE.findall(fallback_text):
            token = match.strip()
            if token and token.lower() not in {q.lower() for q in quals}:
                quals.append(token)
    return quals[:8]


def _parse_min_experience(raw: Any, fallback_text: str) -> float | None:
    if isinstance(raw, (int, float)) and raw >= 0:
        return round(min(50.0, float(raw)), 1)
    if isinstance(raw, str):
        m = _EXP_YEARS_RE.search(raw)
        if m:
            return round(min(50.0, float(m.group(1))), 1)
        try:
            val = float(raw.strip())
            if val >= 0:
                return round(min(50.0, val), 1)
        except ValueError:
            pass
    if fallback_text:
        m = _EXP_YEARS_RE.search(fallback_text)
        if m:
            return round(min(50.0, float(m.group(1))), 1)
    return None


def _is_safe_http_url(url: str) -> bool:
    return url.startswith("https://") or url.startswith("http://")


def _normalize_job(raw: dict[str, Any], source_tool: AllowedMCPTool) -> NormalizedJob | None:
    """Convert raw untrusted MCP dict to NormalizedJob. Drops rows lacking title or safe URL."""
    title = str(raw.get("title") or raw.get("job_title") or raw.get("role") or "").strip()
    job_url = str(
        raw.get("job_url") or raw.get("url") or raw.get("apply_url") or raw.get("link") or ""
    ).strip()

    # Never fabricate missing titles or URLs
    if not title or not job_url or not _is_safe_http_url(job_url):
        return None

    company_val = raw.get("company") or raw.get("company_name") or raw.get("organization")
    location_val = raw.get("location") or raw.get("city") or raw.get("work_mode")
    desc_val = str(
        raw.get("description_summary") or raw.get("description") or raw.get("summary") or ""
    ).strip()
    raw_id = str(raw.get("mcp_job_id") or raw.get("id") or raw.get("job_id") or "").strip()
    if not raw_id:
        raw_id = hashlib.sha256(f"{title}|{company_val or ''}|{job_url}".encode("utf-8")).hexdigest()[:24]

    combined_text = f"{title}\n{desc_val}"
    skills = _parse_skills_list(
        raw.get("required_skills") or raw.get("skills"),
        combined_text,
    )
    min_exp = _parse_min_experience(
        raw.get("min_experience_years") or raw.get("experience_years") or raw.get("experience"),
        desc_val,
    )
    qualifications = _parse_qualifications(
        raw.get("qualifications") or raw.get("education"),
        desc_val,
    )

    return NormalizedJob(
        mcp_job_id=raw_id[:200],
        title=title[:255],
        company=str(company_val).strip()[:200] if company_val else None,
        location=str(location_val).strip()[:200] if location_val else None,
        job_url=job_url[:1024],
        description_summary=desc_val[:2000] if desc_val else None,
        required_skills=skills,
        min_experience_years=min_exp,
        qualifications=qualifications,
        source_tool=source_tool,
    )


class AlumnxMCPClient:
    """Strict allowlisted Streamable-HTTP client for Alumnx MCP job discovery."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._http_client = http_client

    def _call_tool_raw(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[dict[str, Any], int]:
        safe_tool = assert_tool_allowed(tool_name)
        mcp_url = self.settings.alumnx_mcp_url.strip()
        if not mcp_url:
            raise MCPClientError("ALUMNX_MCP_URL is not configured on the backend.")

        rpc_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": safe_tool,
                "arguments": arguments,
            },
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        start = time.perf_counter()
        if self._http_client is not None:
            resp = self._http_client.post(
                mcp_url,
                json=rpc_body,
                headers=headers,
                timeout=self.settings.alumnx_mcp_timeout_seconds,
            )
            resp.raise_for_status()
            decoded = _decode_mcp_response(resp)
            return decoded, int((time.perf_counter() - start) * 1000)

        with httpx.Client(timeout=self.settings.alumnx_mcp_timeout_seconds) as client:
            resp = client.post(mcp_url, json=rpc_body, headers=headers)
            resp.raise_for_status()
            decoded = _decode_mcp_response(resp)
            return decoded, int((time.perf_counter() - start) * 1000)

    def invoke_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> MCPJobSearchResult:
        """Invoke an allowlisted read-only MCP tool; raises on blocked tools."""
        safe_tool = assert_tool_allowed(tool_name)
        try:
            payload, latency_ms = self._call_tool_raw(safe_tool, arguments)
            raw_items = _extract_job_dicts(payload)
            jobs: list[NormalizedJob] = []
            seen_ids: set[str] = set()
            for item in raw_items:
                normalized = _normalize_job(item, safe_tool)
                if normalized is not None and normalized.mcp_job_id not in seen_ids:
                    seen_ids.add(normalized.mcp_job_id)
                    jobs.append(normalized)
            return MCPJobSearchResult(
                tool_name=safe_tool,
                query_params=dict(arguments),
                jobs=jobs,
                raw_result_count=len(raw_items),
                latency_ms=latency_ms,
                status="success",
            )
        except httpx.TimeoutException as exc:
            return MCPJobSearchResult(
                tool_name=safe_tool,
                query_params=dict(arguments),
                jobs=[],
                status="timeout",
                error_message=f"MCP request timed out: {redact_secrets(str(exc))}",
            )
        except Exception as exc:  # noqa: BLE001
            return MCPJobSearchResult(
                tool_name=safe_tool,
                query_params=dict(arguments),
                jobs=[],
                status="error",
                error_message=redact_secrets(str(exc)),
            )

    def search_jobs_by_keyword(
        self,
        keyword: str,
        *,
        location: str | None = None,
        limit: int = 10,
    ) -> MCPJobSearchResult:
        """Search Alumnx jobs by keyword (read-only allowlisted tool)."""
        args: dict[str, Any] = {"keyword": keyword.strip()}
        if location and location.strip():
            args["location"] = location.strip()
        args["limit"] = min(max(1, limit), 25)
        return self.invoke_tool("search_jobs_by_keyword", args)

    def search_jobs_by_resume(
        self,
        profile: CandidateProfileData,
        *,
        limit: int = 10,
    ) -> MCPJobSearchResult:
        """Search Alumnx jobs using a PII-free parsed candidate profile summary."""
        args: dict[str, Any] = {
            "resume_summary": profile.to_safe_summary(),
            "skills": profile.skills[:25],
            "limit": min(max(1, limit), 25),
        }
        return self.invoke_tool("search_jobs_by_resume", args)
