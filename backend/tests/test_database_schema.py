"""Deterministic SQLite unit tests for the 14-table database schema."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.models import (
    AnalyticsEvent,
    Base,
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
    SessionRecord,
    ToolExecutionLog,
    User,
)

EXPECTED_TABLES = {
    "users",
    "sessions",
    "conversations",
    "messages",
    "resumes",
    "candidate_profiles",
    "jobs",
    "job_searches",
    "job_recommendations",
    "feedback",
    "sentiment_evaluations",
    "llm_usage",
    "tool_execution_logs",
    "analytics_events",
}


@pytest.fixture()
def db_session():
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_user_conv(db_session):
    user = User(external_id="ext-user-1", role="user", display_label="Demo User")
    db_session.add(user)
    db_session.flush()
    sess = SessionRecord(
        user_id=user.id,
        token_hash="hash-abc-123",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db_session.add(sess)
    db_session.flush()
    conv = Conversation(user_id=user.id, session_id=sess.id, title="Program inquiry")
    db_session.add(conv)
    db_session.flush()
    msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content="Alumnx AI Labs offers the AI FDE Accelerator.",
        intent="knowledge_query",
        question_category="programs",
        input_tokens=450,
        output_tokens=120,
        estimated_cost_usd=0.00029,
        latency_ms=820,
    )
    db_session.add(msg)
    db_session.commit()
    return user, sess, conv, msg


def test_all_14_tables_created(db_session):
    inspector = inspect(db_session.bind)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES


def test_postgres_url_normalization():
    s = Settings(
        _env_file=None,
        database_url="postgresql://postgres:secret@localhost:5432/postgres",
    )
    assert s.database_url.startswith("postgresql+psycopg://")
    # Secret fields should not leak in repr(settings)
    assert "secret" not in repr(s)


def test_feedback_and_sentiment_stored_independently(db_session):
    _, _, conv, msg = _seed_user_conv(db_session)

    # User clicked "happy", but AI independently evaluated text as "negative"
    fb = Feedback(
        conversation_id=conv.id,
        message_id=msg.id,
        human_feedback="happy",
        feedback_text="Thanks, though it did not answer my fee question.",
    )
    sent = SentimentEvaluation(
        conversation_id=conv.id,
        message_id=msg.id,
        ai_sentiment="negative",
        sentiment_confidence=0.84,
        source_text_snippet="did not answer my fee question",
        model_name="gemini-3.5-flash-lite",
        prompt_version="v1",
    )
    db_session.add_all([fb, sent])
    db_session.commit()

    stored_fb = db_session.query(Feedback).one()
    stored_sent = db_session.query(SentimentEvaluation).one()
    assert stored_fb.human_feedback == "happy"
    assert stored_sent.ai_sentiment == "negative"
    assert stored_sent.sentiment_confidence == pytest.approx(0.84)


def test_invalid_human_feedback_enum_rejected(db_session):
    _, _, conv, msg = _seed_user_conv(db_session)
    db_session.add(
        Feedback(conversation_id=conv.id, message_id=msg.id, human_feedback="positive")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_invalid_ai_sentiment_and_confidence_rejected(db_session):
    _, _, conv, msg = _seed_user_conv(db_session)
    db_session.add(
        SentimentEvaluation(
            conversation_id=conv.id,
            message_id=msg.id,
            ai_sentiment="happy",
            sentiment_confidence=0.5,
            model_name="gemini-3.5-flash-lite",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.add(
        SentimentEvaluation(
            conversation_id=conv.id,
            message_id=msg.id,
            ai_sentiment="neutral",
            sentiment_confidence=1.25,
            model_name="gemini-3.5-flash-lite",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_resume_profile_job_ranking_and_mcp_allowlist(db_session):
    user, _, conv, _ = _seed_user_conv(db_session)

    resume = Resume(
        user_id=user.id,
        conversation_id=conv.id,
        filename="sample.pdf",
        file_type="pdf",
        file_size_bytes=120_000,
        sha256_hash="a" * 64,
        parse_status="parsed",
    )
    db_session.add(resume)
    db_session.flush()

    profile = CandidateProfile(
        resume_id=resume.id,
        user_id=user.id,
        skills_json=["Python", "FastAPI", "RAG"],
        total_years_experience=2.5,
        extraction_confidence=0.91,
    )
    db_session.add(profile)
    db_session.flush()

    job = Job(
        mcp_job_id="mcp-101",
        title="AI Engineer",
        company="Alumnx Partner",
        location="Remote",
        job_url="https://alumnx.com/jobs/101",
        source_tool="search_jobs_by_resume",
        fetched_at=datetime.now(timezone.utc),
    )
    db_session.add(job)
    db_session.flush()

    search = JobSearch(
        conversation_id=conv.id,
        candidate_profile_id=profile.id,
        search_tool="search_jobs_by_resume",
        query_params_json={"skills": ["Python", "FastAPI"]},
        raw_result_count=10,
        returned_result_count=3,
    )
    db_session.add(search)
    db_session.flush()

    rec = JobRecommendation(
        job_search_id=search.id,
        job_id=job.id,
        conversation_id=conv.id,
        rank_position=1,
        overall_score=84.5,
        skill_score=90.0,
        experience_score=80.0,
        qualification_score=77.5,
        matched_skills_json=["Python", "RAG"],
        missing_skills_json=["Kubernetes"],
    )
    db_session.add(rec)
    db_session.commit()

    # Disallow post_job at the DB constraint layer too!
    db_session.add(
        JobSearch(
            conversation_id=conv.id,
            search_tool="post_job",
            query_params_json={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Reject out-of-range ranking score (>100)
    db_session.add(
        JobRecommendation(
            job_search_id=search.id,
            job_id=job.id,
            conversation_id=conv.id,
            rank_position=2,
            overall_score=105.0,
            skill_score=90.0,
            experience_score=80.0,
            qualification_score=70.0,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_observability_tables_and_cascade_delete(db_session):
    user, _, conv, msg = _seed_user_conv(db_session)
    db_session.add_all(
        [
            LLMUsage(
                request_id="req-1",
                conversation_id=conv.id,
                message_id=msg.id,
                stage="rag",
                model_name="gemini-3.5-flash-lite",
                input_tokens=500,
                output_tokens=150,
                total_tokens=650,
                estimated_cost_usd=0.00035,
                is_estimated=False,
                latency_ms=700,
            ),
            ToolExecutionLog(
                request_id="req-1",
                conversation_id=conv.id,
                message_id=msg.id,
                tool_name="search_knowledge_base",
                status="success",
                latency_ms=95,
                result_count=5,
            ),
            AnalyticsEvent(
                conversation_id=conv.id,
                user_id=user.id,
                event_type="message_completed",
                category="programs",
                payload_json={"top_k": 5},
            ),
        ]
    )
    db_session.commit()

    # Deleting user cascades to conversations, messages, sessions
    db_session.delete(user)
    db_session.commit()

    assert db_session.query(Conversation).count() == 0
    assert db_session.query(Message).count() == 0
    assert db_session.query(SessionRecord).count() == 0
    # Audit logs survive with SET NULL conversation_id
    assert db_session.query(LLMUsage).count() == 1
    assert db_session.query(LLMUsage).one().conversation_id is None
    assert db_session.query(ToolExecutionLog).count() == 1
    assert db_session.query(AnalyticsEvent).count() == 1
