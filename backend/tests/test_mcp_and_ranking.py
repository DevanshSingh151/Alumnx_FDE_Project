"""Deterministic offline unit tests for Alumnx MCP allowlist client and 50/30/20 job ranker."""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import Settings
from app.schemas.candidate import CandidateProfileData, EducationEntry
from app.schemas.jobs import NormalizedJob
from app.tools.alumnx_mcp import (
    AlumnxMCPClient,
    MCPToolNotAllowedError,
    assert_tool_allowed,
)
from app.tools.job_ranker import (
    WEIGHT_EXPERIENCE,
    WEIGHT_QUALIFICATION,
    WEIGHT_SKILL,
    rank_jobs,
)


def _settings_with_fake_mcp() -> Settings:
    return Settings(
        app_env="test",
        alumnx_mcp_url="https://api.alumnx.com/mcp/super_secret_token_123/v1/mcp",
    )


def test_mcp_allowlist_blocks_post_job_and_unknown_tools():
    assert assert_tool_allowed("search_jobs_by_keyword") == "search_jobs_by_keyword"
    assert assert_tool_allowed("search_jobs_by_resume") == "search_jobs_by_resume"

    for blocked in ("post_job", "delete_job", "update_job", "list_users", ""):
        with pytest.raises(MCPToolNotAllowedError):
            assert_tool_allowed(blocked)

    client = AlumnxMCPClient(settings=_settings_with_fake_mcp())
    with pytest.raises(MCPToolNotAllowedError):
        client.invoke_tool("post_job", {"title": "Fake"})


def test_mcp_search_parses_jsonrpc_and_drops_jobs_without_safe_url():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "jobs": [
                                    {
                                        "id": "job-101",
                                        "title": "Applied AI Engineer",
                                        "company": "Alumnx Labs",
                                        "location": "Remote",
                                        "url": "https://alumnx.com/jobs/101",
                                        "description": "Require 2+ years with Python, FastAPI, RAG, B.Tech preferred.",
                                        "required_skills": ["Python", "FastAPI", "RAG"],
                                    },
                                    {
                                        "id": "job-no-url",
                                        "title": "Invalid Job Without URL",
                                        "url": "javascript:alert(1)",
                                    },
                                ]
                            }
                        ),
                    }
                ]
            },
        }
        return httpx.Response(200, json=body)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    mcp = AlumnxMCPClient(settings=_settings_with_fake_mcp(), http_client=http_client)
    res = mcp.search_jobs_by_keyword("AI Engineer", location="Remote", limit=5)

    assert res.status == "success"
    assert res.tool_name == "search_jobs_by_keyword"
    assert res.raw_result_count == 2
    assert len(res.jobs) == 1
    assert res.jobs[0].mcp_job_id == "job-101"
    assert res.jobs[0].min_experience_years == 2.0
    assert "RAG" in res.jobs[0].required_skills
    assert captured_payloads[0]["params"]["name"] == "search_jobs_by_keyword"


def test_mcp_search_by_resume_parses_sse_and_sends_no_pii():
    captured_body: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_body.append(json.loads(request.content.decode("utf-8")))
        sse = (
            "event: message\n"
            'data: {"jsonrpc":"2.0","id":1,"result":{"jobs":[{"id":"j-2","title":"ML Engineer","url":"https://alumnx.com/jobs/2","skills":["Python","PyTorch"]}]}}\n\n'
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=sse,
        )

    profile = CandidateProfileData(
        skills=["Python", "FastAPI"],
        total_years_experience=2.5,
    )
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    mcp = AlumnxMCPClient(settings=_settings_with_fake_mcp(), http_client=http_client)
    res = mcp.search_jobs_by_resume(profile)

    assert res.status == "success"
    assert len(res.jobs) == 1
    assert res.jobs[0].source_tool == "search_jobs_by_resume"
    assert captured_body[0]["params"]["name"] == "search_jobs_by_resume"
    assert "Skills: Python, FastAPI" in captured_body[0]["params"]["arguments"]["resume_summary"]


def test_mcp_error_redacts_secret_token_from_url():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Failed connecting to {request.url}")

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    mcp = AlumnxMCPClient(settings=_settings_with_fake_mcp(), http_client=http_client)
    res = mcp.search_jobs_by_keyword("Python")

    assert res.status == "error"
    assert "super_secret_token_123" not in (res.error_message or "")
    assert "[REDACTED]" in (res.error_message or "")


def test_rank_jobs_follows_exact_50_30_20_formula_and_is_deterministic():
    assert (WEIGHT_SKILL, WEIGHT_EXPERIENCE, WEIGHT_QUALIFICATION) == (0.50, 0.30, 0.20)

    profile = CandidateProfileData(
        skills=["Python", "Postgres", "RAG"],
        total_years_experience=2.0,
        education=[EducationEntry(degree="B.Tech Computer Science", year=2023)],
        certifications=["AWS Cloud Practitioner"],
    )

    job_perfect = NormalizedJob(
        mcp_job_id="j-a",
        title="Applied AI Backend Engineer",
        job_url="https://alumnx.com/jobs/a",
        required_skills=["Python", "PostgreSQL", "RAG"],
        min_experience_years=2.0,
        qualifications=["B.Tech"],
        source_tool="search_jobs_by_keyword",
    )
    job_partial = NormalizedJob(
        mcp_job_id="j-b",
        title="Senior ML Engineer",
        job_url="https://alumnx.com/jobs/b",
        required_skills=["Python", "PyTorch", "Kubernetes", "Docker"],
        min_experience_years=4.0,
        qualifications=["M.Tech"],
        source_tool="search_jobs_by_keyword",
    )

    ranked_1 = rank_jobs(profile, [job_partial, job_perfect])
    ranked_2 = rank_jobs(profile, [job_perfect, job_partial])

    assert [r.job.mcp_job_id for r in ranked_1] == ["j-a", "j-b"]
    assert [r.model_dump() for r in ranked_1] == [r.model_dump() for r in ranked_2]

    top = ranked_1[0]
    assert top.skill_score == 100.0
    assert top.experience_score == 100.0
    assert top.qualification_score == 100.0
    assert top.overall_score == 100.0
    assert top.missing_skills == []

    second = ranked_1[1]
    assert second.skill_score == 25.0  # 1 of 4 matched (Python)
    assert second.experience_score == 50.0  # 2.0 / 4.0 years
    assert second.qualification_score == 60.0  # B.Tech (2) / M.Tech (3) * 90
    expected_overall = round(0.50 * 25.0 + 0.30 * 50.0 + 0.20 * 60.0, 2)
    assert second.overall_score == expected_overall
    assert second.matched_skills == ["Python"]
    assert set(second.missing_skills) == {"PyTorch", "Kubernetes", "Docker"}
    assert "PyTorch" in second.improvement_suggestions
