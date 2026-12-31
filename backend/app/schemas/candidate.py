"""Pydantic schemas for parsed resumes and PII-minimised candidate profiles.

Aligns with the `resumes` and `candidate_profiles` SQLAlchemy models:
raw resume bytes are never persisted or exposed through these schemas.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ResumeMetadata(BaseModel):
    """Non-sensitive metadata describing an uploaded resume file."""

    filename: str = Field(..., min_length=1, max_length=255)
    file_type: Literal["pdf", "docx"]
    file_size_bytes: int = Field(..., ge=0)
    sha256_hash: str = Field(..., min_length=64, max_length=64)
    parse_status: Literal["parsed", "failed", "duplicate"] = "parsed"
    error_message: str | None = None


class ExperienceEntry(BaseModel):
    """Structured work-experience record extracted locally."""

    title: str = Field(default="", max_length=160)
    company: str = Field(default="", max_length=160)
    date_range: str | None = Field(default=None, max_length=80)
    years: float | None = Field(default=None, ge=0.0, le=60.0)
    highlights: list[str] = Field(default_factory=list)


class EducationEntry(BaseModel):
    """Structured education record extracted locally."""

    degree: str = Field(..., min_length=1, max_length=200)
    institution: str = Field(default="", max_length=200)
    year: int | None = Field(default=None, ge=1950, le=2100)


class ProjectEntry(BaseModel):
    """Structured project record extracted locally."""

    name: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    technologies: list[str] = Field(default_factory=list)


class CandidateProfileData(BaseModel):
    """Validated, PII-minimised candidate profile ready for MCP search and ranking."""

    skills: list[str] = Field(default_factory=list)
    experience: list[ExperienceEntry] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    total_years_experience: float | None = Field(default=None, ge=0.0, le=60.0)
    extraction_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    parser_version: str = Field(default="v1", max_length=32)

    def to_safe_summary(self) -> str:
        """Render a compact, PII-free summary suitable for MCP search and LLM prompts."""
        parts: list[str] = []
        if self.skills:
            parts.append("Skills: " + ", ".join(self.skills[:25]))
        if self.total_years_experience is not None:
            parts.append(f"Experience: {self.total_years_experience:.1f} years")
        if self.experience:
            roles = [e.title for e in self.experience if e.title][:5]
            if roles:
                parts.append("Roles: " + ", ".join(roles))
        if self.education:
            degrees = [e.degree for e in self.education if e.degree][:3]
            if degrees:
                parts.append("Education: " + "; ".join(degrees))
        if self.certifications:
            parts.append("Certifications: " + ", ".join(self.certifications[:5]))
        return " | ".join(parts) if parts else "No structured candidate details extracted."


class ParsedResumeResult(BaseModel):
    """Result returned by the local resume parser (no raw file bytes retained)."""

    metadata: ResumeMetadata
    profile: CandidateProfileData
    page_count: int = Field(default=1, ge=0)
    char_count: int = Field(default=0, ge=0)
