"""FastAPI REST endpoints for Alumnx Connect AI."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Generator
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.guardrails import SlidingWindowAPIRateLimiter
from app.core.config import Settings, get_settings
from app.core.database import create_db_engine, create_session_factory
from app.core.security import require_admin
from app.graphs.orchestrator import build_orchestrator_graph
from app.models import Base
from app.models.entities import Conversation, Message
from app.rag.ingestion import fetch_google_doc_text, ingest_text
from app.rag.retriever import KnowledgeBaseRetriever
from app.rag.vector_store import ChromaVectorStore
from app.repositories import app_repo
from app.schemas.candidate import CandidateProfileData
from app.schemas.jobs import JobRecommendationItem
from app.services.feedback_sentiment import (
    HumanFeedbackEnum,
    evaluate_ai_sentiment,
)
from app.services.gemini_client import GeminiClientError, GeminiGatewayClient
from app.tools.alumnx_mcp import AlumnxMCPClient
from app.tools.job_ranker import rank_jobs
from app.tools.resume_parser import (
    ResumeParseError,
    ResumeValidationError,
    parse_resume_bytes,
)

logger = logging.getLogger(__name__)
router = APIRouter()
_rate_limiter = SlidingWindowAPIRateLimiter(max_requests=40, window_seconds=60)


@dataclass
class AppServices:
    """Injectable service container for tests and production runtime."""

    gemini_client: GeminiGatewayClient | None
    retriever: KnowledgeBaseRetriever | None
    mcp_client: AlumnxMCPClient | None


_cached_services: AppServices | None = None
_cached_engine = None
_cached_session_factory = None


def get_db(settings: Settings = Depends(get_settings)) -> Generator[Session, None, None]:
    global _cached_engine, _cached_session_factory
    if _cached_session_factory is None:
        _cached_engine = create_db_engine(settings.active_database_url)
        Base.metadata.create_all(_cached_engine)
        _cached_session_factory = create_session_factory(_cached_engine)
    db = _cached_session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _maybe_auto_ingest_kb(
    settings: Settings,
    vector_store: ChromaVectorStore,
    gemini_client: GeminiGatewayClient,
    *,
    fetch_fn=fetch_google_doc_text,
    ingest_fn=ingest_text,
) -> bool:
    """Opt-in cold-start KB ingestion for ephemeral disks (e.g. Render free tier)."""
    if not settings.rag_auto_ingest_on_empty:
        return False
    if vector_store.count() > 0:
        return False
    doc_url = settings.alumnx_kb_doc_url.strip()
    if not doc_url:
        return False
    try:
        raw_text = fetch_fn(doc_url)
        report = ingest_fn(
            raw_text,
            document_name="alumnx_official_kb",
            source="official_alumnx_kb",
            embedding_model=settings.gemini_embedding_model,
            replace_document=True,
            dry_run=False,
            vector_store=vector_store,
            embedding_client=gemini_client,
        )
        logger.info(
            "Auto-ingested Alumnx KB into empty ChromaDB: chunks=%d est_cost_usd=%.6f",
            report.upserted_count,
            report.estimated_cost_usd,
        )
        return report.upserted_count > 0
    except Exception as exc:  # noqa: BLE001
        logger.warning("Auto-ingest skipped after error: %s", type(exc).__name__)
        return False


def get_services(settings: Settings = Depends(get_settings)) -> AppServices:
    global _cached_services
    if _cached_services is not None:
        return _cached_services

    gemini = (
        GeminiGatewayClient(settings=settings)
        if settings.gemini_fde_talent_hunt_key.strip()
        else None
    )
    retriever: KnowledgeBaseRetriever | None = None
    if gemini is not None:
        try:
            vs = ChromaVectorStore(
                persist_dir=settings.chroma_persist_dir,
                collection_name=settings.chroma_collection_name,
                embedding_model=settings.gemini_embedding_model,
            )
            _maybe_auto_ingest_kb(settings, vs, gemini)
            retriever = KnowledgeBaseRetriever(
                vector_store=vs,
                embedding_client=gemini,
                top_k=settings.rag_top_k,
                relevance_threshold=settings.rag_relevance_threshold,
            )
        except Exception:  # noqa: BLE001
            retriever = None

    mcp = AlumnxMCPClient(settings=settings) if settings.alumnx_mcp_url.strip() else None
    _cached_services = AppServices(
        gemini_client=gemini,
        retriever=retriever,
        mcp_client=mcp,
    )
    return _cached_services


def _check_rate_limit(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    if not _rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait a moment and try again.",
        )


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    external_user_id: str = Field(default="demo-user", max_length=128)


class JobSearchRequest(BaseModel):
    keyword: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    use_resume: bool = False
    limit: int = Field(default=8, ge=1, le=20)
    conversation_id: str | None = None
    external_user_id: str = Field(default="demo-user", max_length=128)


class FeedbackRequest(BaseModel):
    conversation_id: str
    message_id: str | None = None
    human_feedback: HumanFeedbackEnum
    feedback_text: str | None = Field(default=None, max_length=1000)
    external_user_id: str = Field(default="demo-user", max_length=128)


# ---------------------------------------------------------------------------
# Chat & Conversations
# ---------------------------------------------------------------------------


@router.post("/chat", tags=["chat"])
def chat(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    _check_rate_limit(request)
    request_id = getattr(request.state, "request_id", str(uuid4()))
    start = time.perf_counter()

    user = app_repo.get_or_create_user(db, external_id=payload.external_user_id)
    conv = app_repo.get_or_create_conversation(
        db,
        user=user,
        conversation_id=payload.conversation_id,
        title_hint=payload.message[:60],
    )
    cp_row, cp_data = app_repo.get_latest_candidate_profile(
        db, user_id=user.id, conversation_id=conv.id
    )

    graph = build_orchestrator_graph(
        retriever=services.retriever,
        gemini_client=services.gemini_client,
        mcp_client=services.mcp_client,
    )
    final_state = graph.invoke(
        {
            "user_message": payload.message,
            "conversation_id": conv.id,
            "candidate_profile": cp_data,
            "usage_records": [],
            "tool_logs": [],
            "citations": [],
            "job_recommendations": [],
        }
    )

    latency_ms = int((time.perf_counter() - start) * 1000)
    intent = str(final_state.get("intent", "kb_question"))
    category = str(final_state.get("question_category", "general"))
    citations = list(final_state.get("citations") or [])
    usage_records = list(final_state.get("usage_records") or [])
    tool_logs = list(final_state.get("tool_logs") or [])
    recs: list[JobRecommendationItem] = list(final_state.get("job_recommendations") or [])

    in_tokens = sum(u.input_tokens for u in usage_records)
    out_tokens = sum(u.output_tokens for u in usage_records)
    cost_usd = round(sum(u.estimated_cost_usd for u in usage_records), 8)

    app_repo.record_message(
        db,
        conv,
        role="user",
        content=payload.message,
        intent=intent,
        question_category=category,
    )
    assistant_msg = app_repo.record_message(
        db,
        conv,
        role="assistant",
        content=str(final_state.get("response_text", "")),
        intent=intent,
        question_category=category,
        citations=citations or None,
        metadata={"job_count": len(recs)} if recs else None,
        latency_ms=latency_ms,
        input_tokens=in_tokens,
        output_tokens=out_tokens,
        estimated_cost_usd=cost_usd,
    )

    app_repo.record_llm_usage(
        db,
        request_id=request_id,
        conversation_id=conv.id,
        message_id=assistant_msg.id,
        usage_records=usage_records,
    )
    for tlog in tool_logs:
        app_repo.record_tool_log(
            db,
            request_id=request_id,
            conversation_id=conv.id,
            message_id=assistant_msg.id,
            tool_name=tlog["tool_name"],
            status=tlog["status"],
            latency_ms=tlog.get("latency_ms"),
            result_count=tlog.get("result_count"),
            error_type=tlog.get("error_type"),
        )

    sentiment_res = final_state.get("sentiment_result")
    if sentiment_res is not None:
        app_repo.save_sentiment_evaluation(
            db,
            conversation_id=conv.id,
            message_id=assistant_msg.id,
            result=sentiment_res,
        )

    job_search_meta = final_state.get("job_search_meta")
    if job_search_meta:
        app_repo.save_job_search_and_recommendations(
            db,
            conversation_id=conv.id,
            candidate_profile_id=cp_row.id if cp_row else None,
            search_tool=job_search_meta["search_tool"],
            query_params=job_search_meta["query_params"],
            raw_result_count=job_search_meta["raw_result_count"],
            recommendations=recs,
            latency_ms=job_search_meta["latency_ms"],
            status=job_search_meta["status"],
        )

    app_repo.record_analytics_event(
        db,
        event_type="chat_turn",
        conversation_id=conv.id,
        user_id=user.id,
        category=category,
        payload={"intent": intent, "tokens": in_tokens + out_tokens, "cost_usd": cost_usd},
    )

    return {
        "conversation_id": conv.id,
        "message_id": assistant_msg.id,
        "response": assistant_msg.content,
        "intent": intent,
        "question_category": category,
        "citations": citations,
        "job_recommendations": [r.model_dump(mode="json") for r in recs],
        "usage": {
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "total_tokens": in_tokens + out_tokens,
            "estimated_cost_usd": cost_usd,
            "latency_ms": latency_ms,
        },
        "conversation_totals": {
            "total_input_tokens": conv.total_input_tokens,
            "total_output_tokens": conv.total_output_tokens,
            "total_estimated_cost_usd": round(conv.total_estimated_cost_usd, 6),
        },
    }


@router.get("/conversations", tags=["chat"])
def list_conversations(
    external_user_id: str = "demo-user",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = app_repo.get_or_create_user(db, external_id=external_user_id)
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
        .limit(30)
    ).all()
    return {
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "last_intent": c.last_intent,
                "total_input_tokens": c.total_input_tokens,
                "total_output_tokens": c.total_output_tokens,
                "total_estimated_cost_usd": round(c.total_estimated_cost_usd, 6),
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in rows
        ]
    }


@router.get("/conversations/{conversation_id}", tags=["chat"])
def get_conversation_detail(
    conversation_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).all()
    return {
        "conversation": {
            "id": conv.id,
            "title": conv.title,
            "total_input_tokens": conv.total_input_tokens,
            "total_output_tokens": conv.total_output_tokens,
            "total_estimated_cost_usd": round(conv.total_estimated_cost_usd, 6),
        },
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "intent": m.intent,
                "question_category": m.question_category,
                "citations": m.citations_json or [],
                "input_tokens": m.input_tokens,
                "output_tokens": m.output_tokens,
                "estimated_cost_usd": m.estimated_cost_usd,
                "latency_ms": m.latency_ms,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in messages
        ],
    }


# ---------------------------------------------------------------------------
# Resume Upload & Job Search
# ---------------------------------------------------------------------------


@router.post("/resumes/upload", tags=["resumes"])
async def upload_resume(
    request: Request,
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    external_user_id: str = Form(default="demo-user"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _check_rate_limit(request)
    request_id = getattr(request.state, "request_id", str(uuid4()))
    data = await file.read()
    start = time.perf_counter()
    try:
        parsed = parse_resume_bytes(
            file.filename or "resume.pdf",
            data,
            max_bytes=settings.max_resume_upload_bytes,
        )
    except ResumeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ResumeParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    latency_ms = int((time.perf_counter() - start) * 1000)
    user = app_repo.get_or_create_user(db, external_id=external_user_id)
    conv = app_repo.get_or_create_conversation(
        db,
        user=user,
        conversation_id=conversation_id,
        title_hint=f"Resume: {parsed.metadata.filename}",
    )
    resume_row, cp_row = app_repo.save_resume_and_profile(
        db,
        user=user,
        metadata=parsed.metadata,
        profile=parsed.profile,
        conversation_id=conv.id,
    )
    app_repo.record_tool_log(
        db,
        request_id=request_id,
        conversation_id=conv.id,
        message_id=None,
        tool_name="parse_resume",
        status="success",
        latency_ms=latency_ms,
        result_count=len(parsed.profile.skills),
        safe_metadata={"file_type": parsed.metadata.file_type, "page_count": parsed.page_count},
    )
    app_repo.record_analytics_event(
        db,
        event_type="resume_uploaded",
        conversation_id=conv.id,
        user_id=user.id,
        category="resume",
        payload={"file_type": parsed.metadata.file_type, "skills_count": len(parsed.profile.skills)},
    )

    return {
        "conversation_id": conv.id,
        "resume_id": resume_row.id,
        "candidate_profile_id": cp_row.id,
        "metadata": parsed.metadata.model_dump(),
        "profile": parsed.profile.model_dump(),
        "safe_summary": parsed.profile.to_safe_summary(),
        "page_count": parsed.page_count,
    }


@router.post("/jobs/search", tags=["jobs"])
def search_jobs(
    payload: JobSearchRequest,
    request: Request,
    db: Session = Depends(get_db),
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    _check_rate_limit(request)
    if services.mcp_client is None:
        raise HTTPException(
            status_code=503,
            detail="Alumnx MCP job search is not configured on the backend.",
        )

    request_id = getattr(request.state, "request_id", str(uuid4()))
    user = app_repo.get_or_create_user(db, external_id=payload.external_user_id)
    conv = app_repo.get_or_create_conversation(
        db,
        user=user,
        conversation_id=payload.conversation_id,
        title_hint=f"Jobs: {payload.keyword or 'resume match'}",
    )
    cp_row, cp_data = app_repo.get_latest_candidate_profile(
        db, user_id=user.id, conversation_id=conv.id
    )

    if payload.use_resume:
        if cp_data is None:
            raise HTTPException(
                status_code=400,
                detail="No parsed resume found. Upload a PDF/DOCX resume first.",
            )
        mcp_res = services.mcp_client.search_jobs_by_resume(cp_data, limit=payload.limit)
    else:
        kw = (payload.keyword or "").strip()
        if not kw:
            raise HTTPException(status_code=400, detail="Provide a keyword or set use_resume=true.")
        mcp_res = services.mcp_client.search_jobs_by_keyword(
            kw, location=payload.location, limit=payload.limit
        )

    app_repo.record_tool_log(
        db,
        request_id=request_id,
        conversation_id=conv.id,
        message_id=None,
        tool_name=mcp_res.tool_name,
        status=mcp_res.status,
        latency_ms=mcp_res.latency_ms,
        result_count=len(mcp_res.jobs),
        error_type=mcp_res.error_message if mcp_res.status != "success" else None,
    )
    recs = rank_jobs(cp_data or CandidateProfileData(), mcp_res.jobs, top_n=payload.limit) if mcp_res.status == "success" else []
    app_repo.save_job_search_and_recommendations(
        db,
        conversation_id=conv.id,
        candidate_profile_id=cp_row.id if cp_row else None,
        search_tool=mcp_res.tool_name,
        query_params=mcp_res.query_params,
        raw_result_count=mcp_res.raw_result_count,
        recommendations=recs,
        latency_ms=mcp_res.latency_ms,
        status=mcp_res.status,
    )
    return {
        "conversation_id": conv.id,
        "tool_name": mcp_res.tool_name,
        "status": mcp_res.status,
        "raw_result_count": mcp_res.raw_result_count,
        "recommendations": [r.model_dump(mode="json") for r in recs],
        "error_message": mcp_res.error_message,
    }


# ---------------------------------------------------------------------------
# Scope 3: Strictly Separated Feedback & Independent AI Sentiment
# ---------------------------------------------------------------------------


@router.post("/feedback", tags=["feedback"])
def submit_feedback(
    payload: FeedbackRequest,
    request: Request,
    db: Session = Depends(get_db),
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    _check_rate_limit(request)
    request_id = getattr(request.state, "request_id", str(uuid4()))

    conv = db.get(Conversation, payload.conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    fb_row = app_repo.save_human_feedback(
        db,
        conversation_id=conv.id,
        message_id=payload.message_id,
        human_feedback=payload.human_feedback,
        feedback_text=payload.feedback_text,
    )

    # Independent AI sentiment evaluation runs ONLY on free-text (never reads human_feedback)
    sentiment_payload: dict[str, Any] | None = None
    if payload.feedback_text and payload.feedback_text.strip():
        s_res = evaluate_ai_sentiment(
            payload.feedback_text,
            gemini_client=services.gemini_client,
        )
        s_row = app_repo.save_sentiment_evaluation(
            db,
            conversation_id=conv.id,
            message_id=payload.message_id,
            result=s_res,
        )
        if s_res.usage is not None:
            app_repo.record_llm_usage(
                db,
                request_id=request_id,
                conversation_id=conv.id,
                message_id=payload.message_id,
                usage_records=[s_res.usage],
            )
        sentiment_payload = {
            "id": s_row.id,
            "ai_sentiment": s_row.ai_sentiment,
            "sentiment_confidence": s_row.sentiment_confidence,
            "model_name": s_row.model_name,
        }

    app_repo.record_analytics_event(
        db,
        event_type="feedback_submitted",
        conversation_id=conv.id,
        category="feedback",
        payload={"has_comment": bool(payload.feedback_text and payload.feedback_text.strip())},
    )
    return {
        "feedback_id": fb_row.id,
        "human_feedback": fb_row.human_feedback,
        "ai_sentiment_evaluation": sentiment_payload,
    }


# ---------------------------------------------------------------------------
# Protected Admin Analytics
# ---------------------------------------------------------------------------


@router.get(
    "/admin/analytics/summary",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)
def admin_analytics_summary(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    return app_repo.get_analytics_summary(
        db,
        monthly_budget_usd=settings.gemini_monthly_budget_usd,
    )


@router.get(
    "/admin/usage/gateway",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)
def admin_gateway_usage(
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    if services.gemini_client is None:
        return {"configured": False, "usage": None}
    try:
        return {"configured": True, "usage": services.gemini_client.fetch_gateway_usage()}
    except GeminiClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
