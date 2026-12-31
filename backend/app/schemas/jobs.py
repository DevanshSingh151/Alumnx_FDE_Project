"""Pydantic schemas for Alumnx MCP jobs and deterministic 50/30/20 recommendations.

Aligns with `jobs`, `job_searches`, and `job_recommendations` SQLAlchemy models.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

AllowedMCPTool = Literal["search_jobs_by_keyword", "search_jobs_by_resume"]


class NormalizedJob(BaseModel):
    """Normalized read-only job listing returned by the Alumnx MCP server."""

    mcp_job_id: str = Field(..., min_length=1, max_length=200)
    title: str = Field(..., min_length=1, max_length=255)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    job_url: str = Field(..., min_length=1, max_length=1024)
    description_summary: str | None = None
    required_skills: list[str] = Field(default_factory=list)
    min_experience_years: float | None = Field(default=None, ge=0.0, le=50.0)
    qualifications: list[str] = Field(default_factory=list)
    source_tool: AllowedMCPTool
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MCPJobSearchResult(BaseModel):
    """Structured result from an allowlisted Alumnx MCP search call."""

    tool_name: AllowedMCPTool
    query_params: dict[str, object] = Field(default_factory=dict)
    jobs: list[NormalizedJob] = Field(default_factory=list)
    raw_result_count: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    status: Literal["success", "error", "timeout", "blocked"] = "success"
    error_message: str | None = None


class JobRecommendationItem(BaseModel):
    """Single deterministically ranked job recommendation with 50/30/20 breakdown."""

    rank_position: int = Field(..., ge=1)
    job: NormalizedJob
    overall_score: float = Field(..., ge=0.0, le=100.0)
    skill_score: float = Field(..., ge=0.0, le=100.0)
    experience_score: float = Field(..., ge=0.0, le=100.0)
    qualification_score: float = Field(..., ge=0.0, le=100.0)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    match_explanation: str
    improvement_suggestions: str
