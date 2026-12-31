"""SQLAlchemy repository helpers for persistence and real-time admin analytics."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    AnalyticsEvent,
    CandidateProfile,
    Conversation,
    Feedback,
    Job,
    JobRecommendation,
    JobSearch,
    LLMUsage,
    Message,
    Resume,
    SentimentEvaluation,
    ToolExecutionLog,
    User,
)
from app.schemas.candidate import CandidateProfileData, ResumeMetadata
from app.schemas.jobs import JobRecommendationItem, NormalizedJob
from app.services.feedback_sentiment import SentimentResult
from app.services.gemini_client import UsageRecord


def get_or_create_user(
    db: Session,
    external_id: str = "demo-user",
    role: str = "user",
    display_label: str | None = None,
) -> User:
    clean_ext = (external_id or "demo-user").strip()[:128]
    user = db.scalar(select(User).where(User.external_id == clean_ext))
    if user is None:
        user = User(
            external_id=clean_ext,
            role=role if role in {"user", "admin"} else "user",
            display_label=display_label or clean_ext,
        )
        db.add(user)
        db.flush()
    return user


def get_or_create_conversation(
    db: Session,
    user: User,
    conversation_id: str | None = None,
    title_hint: str | None = None,
) -> Conversation:
    if conversation_id:
        conv = db.get(Conversation, conversation_id)
        if conv is not None:
            return conv
    conv = Conversation(
        user_id=user.id,
        title=(title_hint or "New conversation").strip()[:180],
    )
    db.add(conv)
    db.flush()
    return conv


def get_latest_candidate_profile(
    db: Session,
    user_id: str,
    conversation_id: str | None = None,
) -> tuple[CandidateProfile | None, CandidateProfileData | None]:
    stmt = select(CandidateProfile).where(CandidateProfile.user_id == user_id)
    if conversation_id:
        stmt = (
            select(CandidateProfile)
            .join(Resume, CandidateProfile.resume_id == Resume.id)
            .where(Resume.conversation_id == conversation_id)
        )
    row = db.scalar(stmt.order_by(CandidateProfile.created_at.desc()).limit(1))
    if row is None and conversation_id:
        row = db.scalar(
            select(CandidateProfile)
            .where(CandidateProfile.user_id == user_id)
            .order_by(CandidateProfile.created_at.desc())
            .limit(1)
        )
    if row is None:
        return None, None
    data = CandidateProfileData(
        skills=list(row.skills_json or []),
        experience=list(row.experience_json or []),
        education=list(row.education_json or []),
        projects=list(row.projects_json or []),
        certifications=list(row.certifications_json or []),
        total_years_experience=row.total_years_experience,
        extraction_confidence=row.extraction_confidence,
        parser_version=row.parser_version,
    )
    return row, data


def save_resume_and_profile(
    db: Session,
    user: User,
    metadata: ResumeMetadata,
    profile: CandidateProfileData,
    conversation_id: str | None = None,
) -> tuple[Resume, CandidateProfile]:
    resume = Resume(
        user_id=user.id,
        conversation_id=conversation_id,
        filename=metadata.filename,
        file_type=metadata.file_type,
        file_size_bytes=metadata.file_size_bytes,
        sha256_hash=metadata.sha256_hash,
        parse_status=metadata.parse_status,
        error_message=metadata.error_message,
    )
    db.add(resume)
    db.flush()

    cp = CandidateProfile(
        resume_id=resume.id,
        user_id=user.id,
        skills_json=list(profile.skills),
        experience_json=[e.model_dump() for e in profile.experience],
        education_json=[e.model_dump() for e in profile.education],
        projects_json=[p.model_dump() for p in profile.projects],
        certifications_json=list(profile.certifications),
        total_years_experience=profile.total_years_experience,
        extraction_confidence=profile.extraction_confidence,
        parser_version=profile.parser_version,
    )
    db.add(cp)
    db.flush()
    return resume, cp


def record_message(
    db: Session,
    conversation: Conversation,
    *,
    role: str,
    content: str,
    intent: str | None = None,
    question_category: str | None = None,
    citations: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    latency_ms: int | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
) -> Message:
    msg = Message(
        conversation_id=conversation.id,
        role=role,
        content=content,
        intent=intent,
        question_category=question_category,
        citations_json=citations,
        metadata_json=metadata,
        latency_ms=latency_ms,
        input_tokens=max(0, input_tokens),
        output_tokens=max(0, output_tokens),
        estimated_cost_usd=max(0.0, float(estimated_cost_usd)),
    )
    db.add(msg)
    conversation.total_input_tokens += max(0, input_tokens)
    conversation.total_output_tokens += max(0, output_tokens)
    conversation.total_estimated_cost_usd = round(
        conversation.total_estimated_cost_usd + max(0.0, float(estimated_cost_usd)),
        8,
    )
    if intent:
        conversation.last_intent = intent
    db.flush()
    return msg


def record_llm_usage(
    db: Session,
    *,
    request_id: str,
    conversation_id: str | None,
    message_id: str | None,
    usage_records: list[UsageRecord],
) -> None:
    for u in usage_records:
        db.add(
            LLMUsage(
                request_id=request_id,
                conversation_id=conversation_id,
                message_id=message_id,
                stage=u.stage,
                model_name=u.model_name,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                total_tokens=u.total_tokens,
                estimated_cost_usd=u.estimated_cost_usd,
                is_estimated=u.is_estimated,
                latency_ms=u.latency_ms,
                status=u.status,
                error_code=u.error_code,
            )
        )
    db.flush()


def record_tool_log(
    db: Session,
    *,
    request_id: str,
    conversation_id: str | None,
    message_id: str | None,
    tool_name: str,
    status: str,
    latency_ms: int | None = None,
    result_count: int | None = None,
    error_type: str | None = None,
    safe_metadata: dict[str, Any] | None = None,
) -> None:
    allowed_status = status if status in {"success", "error", "blocked", "timeout"} else "error"
    db.add(
        ToolExecutionLog(
            request_id=request_id,
            conversation_id=conversation_id,
            message_id=message_id,
            tool_name=tool_name[:64],
            status=allowed_status,
            latency_ms=latency_ms,
            result_count=result_count,
            error_type=error_type,
            safe_metadata_json=safe_metadata,
        )
    )
    db.flush()


def record_analytics_event(
    db: Session,
    *,
    event_type: str,
    conversation_id: str | None = None,
    user_id: str | None = None,
    category: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    db.add(
        AnalyticsEvent(
            conversation_id=conversation_id,
            user_id=user_id,
            event_type=event_type[:64],
            category=category[:64] if category else None,
            payload_json=payload,
        )
    )
    db.flush()


def _upsert_job(db: Session, job: NormalizedJob) -> Job:
    existing = db.scalar(select(Job).where(Job.mcp_job_id == job.mcp_job_id))
    if existing is not None:
        existing.title = job.title
        existing.company = job.company
        existing.location = job.location
        existing.job_url = job.job_url
        existing.description_summary = job.description_summary
        existing.required_skills_json = list(job.required_skills)
        existing.min_experience_years = job.min_experience_years
        existing.qualifications_json = list(job.qualifications)
        existing.fetched_at = job.fetched_at
        db.flush()
        return existing

    row = Job(
        mcp_job_id=job.mcp_job_id,
        title=job.title,
        company=job.company,
        location=job.location,
        job_url=job.job_url,
        description_summary=job.description_summary,
        required_skills_json=list(job.required_skills),
        min_experience_years=job.min_experience_years,
        qualifications_json=list(job.qualifications),
        source_tool=job.source_tool,
        fetched_at=job.fetched_at or datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


def save_job_search_and_recommendations(
    db: Session,
    *,
    conversation_id: str,
    candidate_profile_id: str | None,
    search_tool: str,
    query_params: dict[str, Any],
    raw_result_count: int,
    recommendations: list[JobRecommendationItem],
    latency_ms: int | None,
    status: str,
) -> JobSearch:
    js = JobSearch(
        conversation_id=conversation_id,
        candidate_profile_id=candidate_profile_id,
        search_tool=search_tool,
        query_params_json=query_params,
        raw_result_count=raw_result_count,
        returned_result_count=len(recommendations),
        latency_ms=latency_ms,
        status=status,
    )
    db.add(js)
    db.flush()

    for item in recommendations:
        job_row = _upsert_job(db, item.job)
        db.add(
            JobRecommendation(
                job_search_id=js.id,
                job_id=job_row.id,
                conversation_id=conversation_id,
                rank_position=item.rank_position,
                overall_score=item.overall_score,
                skill_score=item.skill_score,
                experience_score=item.experience_score,
                qualification_score=item.qualification_score,
                matched_skills_json=list(item.matched_skills),
                missing_skills_json=list(item.missing_skills),
                match_explanation=item.match_explanation,
                improvement_suggestions=item.improvement_suggestions,
            )
        )
    db.flush()
    return js


def save_human_feedback(
    db: Session,
    *,
    conversation_id: str,
    message_id: str | None,
    human_feedback: str,
    feedback_text: str | None,
) -> Feedback:
    row = Feedback(
        conversation_id=conversation_id,
        message_id=message_id,
        human_feedback=human_feedback,
        feedback_text=feedback_text[:1000] if feedback_text else None,
    )
    db.add(row)
    db.flush()
    return row


def save_sentiment_evaluation(
    db: Session,
    *,
    conversation_id: str,
    message_id: str | None,
    result: SentimentResult,
) -> SentimentEvaluation:
    row = SentimentEvaluation(
        conversation_id=conversation_id,
        message_id=message_id,
        ai_sentiment=result.ai_sentiment,
        sentiment_confidence=result.sentiment_confidence,
        source_text_snippet=result.source_text_snippet[:280] if result.source_text_snippet else None,
        model_name=result.model_name[:64],
        prompt_version=result.prompt_version[:32],
    )
    db.add(row)
    db.flush()
    return row


def get_analytics_summary(db: Session, monthly_budget_usd: float = 0.55) -> dict[str, Any]:
    """Aggregate real stored events for the protected Scope 3 Recharts admin dashboard."""
    total_conversations = int(db.scalar(select(func.count(Conversation.id))) or 0)
    total_messages = int(db.scalar(select(func.count(Message.id))) or 0)
    total_resumes = int(db.scalar(select(func.count(Resume.id))) or 0)
    total_job_searches = int(db.scalar(select(func.count(JobSearch.id))) or 0)

    total_input_tokens = int(db.scalar(select(func.sum(LLMUsage.input_tokens))) or 0)
    total_output_tokens = int(db.scalar(select(func.sum(LLMUsage.output_tokens))) or 0)
    total_cost_usd = float(db.scalar(select(func.sum(LLMUsage.estimated_cost_usd))) or 0.0)
    total_llm_calls = int(db.scalar(select(func.count(LLMUsage.id))) or 0)
    avg_latency_ms = float(db.scalar(select(func.avg(LLMUsage.latency_ms))) or 0.0)

    # Strictly separated Scope 3 distributions
    human_rows = db.execute(
        select(Feedback.human_feedback, func.count(Feedback.id)).group_by(Feedback.human_feedback)
    ).all()
    human_counts = {"happy": 0, "neutral": 0, "not_happy": 0}
    for label, count in human_rows:
        if label in human_counts:
            human_counts[label] = int(count)

    sentiment_rows = db.execute(
        select(SentimentEvaluation.ai_sentiment, func.count(SentimentEvaluation.id)).group_by(
            SentimentEvaluation.ai_sentiment
        )
    ).all()
    ai_counts = {"positive": 0, "neutral": 0, "negative": 0}
    for label, count in sentiment_rows:
        if label in ai_counts:
            ai_counts[label] = int(count)

    avg_sentiment_conf = float(
        db.scalar(select(func.avg(SentimentEvaluation.sentiment_confidence))) or 0.0
    )

    # Question category distribution (user messages)
    cat_rows = db.execute(
        select(Message.question_category, func.count(Message.id))
        .where(Message.role == "user", Message.question_category.is_not(None))
        .group_by(Message.question_category)
        .order_by(func.count(Message.id).desc())
    ).all()
    question_categories = [
        {"category": str(cat), "count": int(cnt)} for cat, cnt in cat_rows
    ]

    # LLM usage grouped by stage
    stage_rows = db.execute(
        select(
            LLMUsage.stage,
            func.count(LLMUsage.id),
            func.sum(LLMUsage.input_tokens),
            func.sum(LLMUsage.output_tokens),
            func.sum(LLMUsage.estimated_cost_usd),
            func.avg(LLMUsage.latency_ms),
        )
        .group_by(LLMUsage.stage)
        .order_by(func.sum(LLMUsage.estimated_cost_usd).desc())
    ).all()
    usage_by_stage = [
        {
            "stage": str(stage),
            "calls": int(calls),
            "input_tokens": int(in_tok or 0),
            "output_tokens": int(out_tok or 0),
            "estimated_cost_usd": round(float(cost or 0.0), 6),
            "avg_latency_ms": round(float(lat or 0.0), 1),
        }
        for stage, calls, in_tok, out_tok, cost, lat in stage_rows
    ]

    # Tool execution log summary
    tool_rows = db.execute(
        select(
            ToolExecutionLog.tool_name,
            ToolExecutionLog.status,
            func.count(ToolExecutionLog.id),
            func.avg(ToolExecutionLog.latency_ms),
        ).group_by(ToolExecutionLog.tool_name, ToolExecutionLog.status)
    ).all()
    tool_metrics = [
        {
            "tool_name": str(t_name),
            "status": str(t_status),
            "count": int(cnt),
            "avg_latency_ms": round(float(lat or 0.0), 1),
        }
        for t_name, t_status, cnt, lat in tool_rows
    ]

    # Recent conversations with token/cost totals
    recent_convs = db.scalars(
        select(Conversation).order_by(Conversation.updated_at.desc()).limit(10)
    ).all()
    conversations_summary = [
        {
            "id": c.id,
            "title": c.title,
            "last_intent": c.last_intent,
            "total_input_tokens": c.total_input_tokens,
            "total_output_tokens": c.total_output_tokens,
            "total_estimated_cost_usd": round(c.total_estimated_cost_usd, 6),
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        }
        for c in recent_convs
    ]

    return {
        "totals": {
            "conversations": total_conversations,
            "messages": total_messages,
            "resumes_parsed": total_resumes,
            "job_searches": total_job_searches,
            "llm_calls": total_llm_calls,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "total_cost_usd": round(total_cost_usd, 6),
            "monthly_budget_usd": monthly_budget_usd,
            "budget_used_pct": round((total_cost_usd / monthly_budget_usd) * 100.0, 2)
            if monthly_budget_usd > 0
            else 0.0,
            "avg_latency_ms": round(avg_latency_ms, 1),
        },
        "human_feedback": {
            "counts": human_counts,
            "total": sum(human_counts.values()),
            "series": [
                {"label": "Happy", "key": "happy", "count": human_counts["happy"]},
                {"label": "Neutral", "key": "neutral", "count": human_counts["neutral"]},
                {"label": "Not happy", "key": "not_happy", "count": human_counts["not_happy"]},
            ],
        },
        "ai_sentiment": {
            "counts": ai_counts,
            "total": sum(ai_counts.values()),
            "avg_confidence": round(avg_sentiment_conf, 3),
            "series": [
                {"label": "Positive", "key": "positive", "count": ai_counts["positive"]},
                {"label": "Neutral", "key": "neutral", "count": ai_counts["neutral"]},
                {"label": "Negative", "key": "negative", "count": ai_counts["negative"]},
            ],
        },
        "question_categories": question_categories,
        "usage_by_stage": usage_by_stage,
        "tool_metrics": tool_metrics,
        "recent_conversations": conversations_summary,
    }
