"""SQLAlchemy ORM models for all 14 Alumnx Connect AI tables.

Designed for dual portability: Supabase PostgreSQL (production) and SQLite (tests).
Vectors stay in ChromaDB; raw resume files are never persisted in SQL.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAtMixin, TimestampMixin, new_uuid


# ---------------------------------------------------------------------------
# Identity & Sessions
# ---------------------------------------------------------------------------


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    external_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    display_label: Mapped[str | None] = mapped_column(String(120), nullable=True)

    sessions: Mapped[list["SessionRecord"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    resumes: Mapped[list["Resume"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class SessionRecord(Base, CreatedAtMixin):
    __tablename__ = "sessions"
    __table_args__ = (
        Index("ix_sessions_user_id", "user_id"),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="sessions")
    conversations: Mapped[list["Conversation"]] = relationship(back_populates="session")


# ---------------------------------------------------------------------------
# Conversations & Messages
# ---------------------------------------------------------------------------


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("total_input_tokens >= 0", name="ck_conv_input_tokens_nonneg"),
        CheckConstraint("total_output_tokens >= 0", name="ck_conv_output_tokens_nonneg"),
        CheckConstraint("total_estimated_cost_usd >= 0", name="ck_conv_cost_nonneg"),
        Index("ix_conversations_user_id", "user_id"),
        Index("ix_conversations_session_id", "session_id"),
        Index("ix_conversations_updated_at", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    session_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    user: Mapped["User"] = relationship(back_populates="conversations")
    session: Mapped["SessionRecord | None"] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    feedback_items: Mapped[list["Feedback"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    sentiment_evaluations: Mapped[list["SentimentEvaluation"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    llm_usage_rows: Mapped[list["LLMUsage"]] = relationship(back_populates="conversation")
    tool_logs: Mapped[list["ToolExecutionLog"]] = relationship(back_populates="conversation")


class Message(Base, CreatedAtMixin):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant', 'system')", name="ck_messages_role"),
        CheckConstraint("input_tokens >= 0", name="ck_msg_input_tokens_nonneg"),
        CheckConstraint("output_tokens >= 0", name="ck_msg_output_tokens_nonneg"),
        CheckConstraint("estimated_cost_usd >= 0", name="ck_msg_cost_nonneg"),
        Index("ix_messages_conv_created", "conversation_id", "created_at"),
        Index("ix_messages_question_category", "question_category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    question_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    citations_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    conversation: Mapped["Conversation"] = relationship(back_populates="messages")


# ---------------------------------------------------------------------------
# Resumes & Candidate Profiles (no raw resume bytes persisted)
# ---------------------------------------------------------------------------


class Resume(Base, CreatedAtMixin):
    __tablename__ = "resumes"
    __table_args__ = (
        CheckConstraint("file_type IN ('pdf', 'docx')", name="ck_resumes_file_type"),
        CheckConstraint(
            "parse_status IN ('parsed', 'failed', 'duplicate')",
            name="ck_resumes_parse_status",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_resumes_size_nonneg"),
        Index("ix_resumes_sha256_hash", "sha256_hash"),
        Index("ix_resumes_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    parse_status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    user: Mapped["User"] = relationship(back_populates="resumes")
    profile: Mapped["CandidateProfile | None"] = relationship(
        back_populates="resume", uselist=False, cascade="all, delete-orphan"
    )


class CandidateProfile(Base, CreatedAtMixin):
    __tablename__ = "candidate_profiles"
    __table_args__ = (
        CheckConstraint(
            "extraction_confidence >= 0 AND extraction_confidence <= 1",
            name="ck_profile_confidence_bounds",
        ),
        Index("ix_candidate_profiles_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    resume_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("resumes.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    skills_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    experience_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    education_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    projects_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    certifications_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    total_years_experience: Mapped[float | None] = mapped_column(Float, nullable=True)
    extraction_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)

    resume: Mapped["Resume"] = relationship(back_populates="profile")
    job_searches: Mapped[list["JobSearch"]] = relationship(back_populates="candidate_profile")


# ---------------------------------------------------------------------------
# Jobs, Searches & Deterministic 50/30/20 Recommendations
# ---------------------------------------------------------------------------


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "source_tool IN ('search_jobs_by_keyword', 'search_jobs_by_resume')",
            name="ck_jobs_source_tool",
        ),
        Index("ix_jobs_company", "company"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    mcp_job_id: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    job_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    description_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_skills_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    min_experience_years: Mapped[float | None] = mapped_column(Float, nullable=True)
    qualifications_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    source_tool: Mapped[str] = mapped_column(String(64), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    recommendations: Mapped[list["JobRecommendation"]] = relationship(back_populates="job")


class JobSearch(Base, CreatedAtMixin):
    __tablename__ = "job_searches"
    __table_args__ = (
        CheckConstraint(
            "search_tool IN ('search_jobs_by_keyword', 'search_jobs_by_resume')",
            name="ck_job_searches_tool_allowlist",
        ),
        Index("ix_job_searches_conversation_id", "conversation_id"),
        Index("ix_job_searches_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    candidate_profile_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("candidate_profiles.id", ondelete="SET NULL"), nullable=True
    )
    search_tool: Mapped[str] = mapped_column(String(64), nullable=False)
    query_params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    raw_result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    returned_result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="success", nullable=False)

    candidate_profile: Mapped["CandidateProfile | None"] = relationship(
        back_populates="job_searches"
    )
    recommendations: Mapped[list["JobRecommendation"]] = relationship(
        back_populates="job_search", cascade="all, delete-orphan"
    )


class JobRecommendation(Base, CreatedAtMixin):
    __tablename__ = "job_recommendations"
    __table_args__ = (
        CheckConstraint("rank_position >= 1", name="ck_job_rec_rank_pos"),
        CheckConstraint("overall_score >= 0 AND overall_score <= 100", name="ck_job_rec_overall"),
        CheckConstraint("skill_score >= 0 AND skill_score <= 100", name="ck_job_rec_skill"),
        CheckConstraint("experience_score >= 0 AND experience_score <= 100", name="ck_job_rec_exp"),
        CheckConstraint(
            "qualification_score >= 0 AND qualification_score <= 100", name="ck_job_rec_qual"
        ),
        Index("ix_job_rec_search_rank", "job_search_id", "rank_position"),
        Index("ix_job_rec_conversation_id", "conversation_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_search_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("job_searches.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    rank_position: Mapped[int] = mapped_column(Integer, nullable=False)
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    skill_score: Mapped[float] = mapped_column(Float, nullable=False)
    experience_score: Mapped[float] = mapped_column(Float, nullable=False)
    qualification_score: Mapped[float] = mapped_column(Float, nullable=False)
    missing_skills_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    matched_skills_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    match_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    improvement_suggestions: Mapped[str | None] = mapped_column(Text, nullable=True)

    job_search: Mapped["JobSearch"] = relationship(back_populates="recommendations")
    job: Mapped["Job"] = relationship(back_populates="recommendations")


# ---------------------------------------------------------------------------
# Scope 3: Strictly Separated Human Feedback vs. AI Sentiment
# ---------------------------------------------------------------------------


class Feedback(Base, CreatedAtMixin):
    """Explicit user-selected feedback (NEVER overwritten by AI sentiment)."""

    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint(
            "human_feedback IN ('happy', 'neutral', 'not_happy')",
            name="ck_feedback_human_enum",
        ),
        Index("ix_feedback_conversation_id", "conversation_id"),
        Index("ix_feedback_human_feedback", "human_feedback"),
        Index("ix_feedback_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    human_feedback: Mapped[str] = mapped_column(String(16), nullable=False)
    feedback_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    conversation: Mapped["Conversation"] = relationship(back_populates="feedback_items")


class SentimentEvaluation(Base, CreatedAtMixin):
    """Independent AI-evaluated sentiment (NEVER sourced from human_feedback)."""

    __tablename__ = "sentiment_evaluations"
    __table_args__ = (
        CheckConstraint(
            "ai_sentiment IN ('positive', 'neutral', 'negative')",
            name="ck_sentiment_ai_enum",
        ),
        CheckConstraint(
            "sentiment_confidence >= 0 AND sentiment_confidence <= 1",
            name="ck_sentiment_confidence_bounds",
        ),
        Index("ix_sentiment_conversation_id", "conversation_id"),
        Index("ix_sentiment_ai_sentiment", "ai_sentiment"),
        Index("ix_sentiment_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    ai_sentiment: Mapped[str] = mapped_column(String(16), nullable=False)
    sentiment_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    source_text_snippet: Mapped[str | None] = mapped_column(String(280), nullable=True)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)

    conversation: Mapped["Conversation"] = relationship(back_populates="sentiment_evaluations")


# ---------------------------------------------------------------------------
# Observability, Cost Ledger & Analytics Events
# ---------------------------------------------------------------------------


class LLMUsage(Base, CreatedAtMixin):
    __tablename__ = "llm_usage"
    __table_args__ = (
        CheckConstraint("input_tokens >= 0", name="ck_llm_usage_input_nonneg"),
        CheckConstraint("output_tokens >= 0", name="ck_llm_usage_output_nonneg"),
        CheckConstraint("total_tokens >= 0", name="ck_llm_usage_total_nonneg"),
        CheckConstraint("estimated_cost_usd >= 0", name="ck_llm_usage_cost_nonneg"),
        Index("ix_llm_usage_conversation_id", "conversation_id"),
        Index("ix_llm_usage_stage", "stage"),
        Index("ix_llm_usage_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    request_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    message_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="success", nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    conversation: Mapped["Conversation | None"] = relationship(back_populates="llm_usage_rows")


class ToolExecutionLog(Base, CreatedAtMixin):
    __tablename__ = "tool_execution_logs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success', 'error', 'blocked', 'timeout')",
            name="ck_tool_log_status",
        ),
        Index("ix_tool_logs_tool_name", "tool_name"),
        Index("ix_tool_logs_status", "status"),
        Index("ix_tool_logs_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    request_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    message_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    safe_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    conversation: Mapped["Conversation | None"] = relationship(back_populates="tool_logs")


class AnalyticsEvent(Base, CreatedAtMixin):
    __tablename__ = "analytics_events"
    __table_args__ = (
        Index("ix_analytics_events_event_type", "event_type"),
        Index("ix_analytics_events_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
