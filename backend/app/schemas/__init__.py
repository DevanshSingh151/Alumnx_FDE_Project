"""Pydantic schemas for Alumnx Connect AI."""

from app.schemas.candidate import (
    CandidateProfileData,
    EducationEntry,
    ExperienceEntry,
    ParsedResumeResult,
    ProjectEntry,
    ResumeMetadata,
)
from app.schemas.jobs import (
    AllowedMCPTool,
    JobRecommendationItem,
    MCPJobSearchResult,
    NormalizedJob,
)

__all__ = [
    "AllowedMCPTool",
    "CandidateProfileData",
    "EducationEntry",
    "ExperienceEntry",
    "JobRecommendationItem",
    "MCPJobSearchResult",
    "NormalizedJob",
    "ParsedResumeResult",
    "ProjectEntry",
    "ResumeMetadata",
]
