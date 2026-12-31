"""Single conditional-routing LangGraph orchestrator for Alumnx Connect AI."""

from __future__ import annotations

import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.guardrails import (
    check_prompt_injection,
    sanitize_assistant_output,
)
from app.agents.intent import classify_intent
from app.core.security import redact_pii
from app.prompts.rag_v1 import (
    NOT_FOUND_RESPONSE,
    RAG_SYSTEM_INSTRUCTION,
    build_rag_user_prompt,
)
from app.rag.retriever import KnowledgeBaseRetriever
from app.schemas.candidate import CandidateProfileData
from app.schemas.jobs import JobRecommendationItem
from app.services.feedback_sentiment import SentimentResult, evaluate_ai_sentiment
from app.services.gemini_client import UsageRecord
from app.tools.alumnx_mcp import AlumnxMCPClient
from app.tools.job_ranker import rank_jobs


class ToolLogEntry(TypedDict):
    tool_name: str
    status: str
    latency_ms: int
    result_count: int
    error_type: str | None


class AgentState(TypedDict, total=False):
    user_message: str
    conversation_id: str
    candidate_profile: CandidateProfileData | None
    blocked: bool
    block_reason: str | None
    intent: str
    question_category: str
    keyword_hint: str | None
    response_text: str
    citations: list[dict[str, Any]]
    job_recommendations: list[JobRecommendationItem]
    job_search_meta: dict[str, Any] | None
    sentiment_result: SentimentResult | None
    usage_records: list[UsageRecord]
    tool_logs: list[ToolLogEntry]


def _format_job_reply(recs: list[JobRecommendationItem], intro: str) -> str:
    if not recs:
        return (
            "I searched the Alumnx jobs board but didn't find matching open roles right now. "
            "Try a broader keyword (e.g., Python, AI, Data, Backend) or upload an updated resume."
        )
    lines = [intro]
    for item in recs[:5]:
        company = f" at {item.job.company}" if item.job.company else ""
        loc = f" ({item.job.location})" if item.job.location else ""
        lines.append(
            f"{item.rank_position}. **{item.job.title}**{company}{loc} — "
            f"**{item.overall_score:.0f}/100** "
            f"(Skill {item.skill_score:.0f} | Exp {item.experience_score:.0f} | Qual {item.qualification_score:.0f})"
        )
    lines.append("\nTap any job card below to open the official listing and view your skill-gap breakdown.")
    return "\n".join(lines)


def build_orchestrator_graph(
    *,
    retriever: KnowledgeBaseRetriever | None = None,
    gemini_client: Any | None = None,
    mcp_client: AlumnxMCPClient | None = None,
):
    """Compile the single LangGraph StateGraph orchestrator."""

    def safety_check_node(state: AgentState) -> dict[str, Any]:
        check = check_prompt_injection(state.get("user_message", ""))
        if check.is_blocked:
            return {
                "blocked": True,
                "block_reason": check.reason,
                "intent": "blocked",
                "question_category": "security",
                "response_text": check.safe_message or "Request blocked by safety rules.",
                "tool_logs": list(state.get("tool_logs") or [])
                + [
                    {
                        "tool_name": "security_guardrail",
                        "status": "blocked",
                        "latency_ms": 0,
                        "result_count": 0,
                        "error_type": check.reason,
                    }
                ],
            }
        return {"blocked": False}

    def route_after_safety(state: AgentState) -> str:
        return "finalize" if state.get("blocked") else "classify_intent"

    def classify_intent_node(state: AgentState) -> dict[str, Any]:
        cls = classify_intent(
            state.get("user_message", ""),
            has_active_profile=state.get("candidate_profile") is not None,
            gemini_client=gemini_client,
        )
        usages = list(state.get("usage_records") or [])
        if cls.usage is not None:
            usages.append(cls.usage)
        return {
            "intent": cls.intent,
            "question_category": cls.question_category,
            "keyword_hint": cls.keyword_hint,
            "usage_records": usages,
        }

    def route_by_intent(state: AgentState) -> str:
        intent = state.get("intent", "kb_question")
        if intent == "greeting":
            return "greeting_node"
        if intent == "job_search":
            return "job_search_node"
        if intent == "resume_job_match":
            return "resume_match_node"
        if intent == "feedback":
            return "feedback_node"
        return "rag_node"

    def greeting_node(state: AgentState) -> dict[str, Any]:
        return {
            "response_text": (
                "Hi! I'm **Alumnx Connect AI**. I can help you with:\n"
                "- **Alumnx Knowledge Base:** programs, curriculum, Vijender's guidance, and FDE Talent Hunt details\n"
                "- **Resume Analysis & Job Matching:** upload a PDF/DOCX resume for deterministic 50/30/20 job rankings\n"
                "- **Job Search:** ask for open roles by keyword (e.g., *Find Python AI jobs*)\n"
                "- **Feedback:** share how helpful my answer was anytime!"
            )
        }

    def rag_node(state: AgentState) -> dict[str, Any]:
        question = state.get("user_message", "")
        usages = list(state.get("usage_records") or [])
        tool_logs = list(state.get("tool_logs") or [])

        if retriever is None:
            return {
                "response_text": NOT_FOUND_RESPONSE,
                "citations": [],
                "tool_logs": tool_logs
                + [
                    {
                        "tool_name": "search_knowledge_base",
                        "status": "error",
                        "latency_ms": 0,
                        "result_count": 0,
                        "error_type": "retriever_not_configured",
                    }
                ],
            }

        try:
            retrieval = retriever.search_knowledge_base(question)
            usages.extend(retrieval.usage_records)
            tool_logs.append(
                {
                    "tool_name": "search_knowledge_base",
                    "status": "success",
                    "latency_ms": retrieval.latency_ms,
                    "result_count": len(retrieval.chunks),
                    "error_type": None,
                }
            )
        except Exception as exc:  # noqa: BLE001
            tool_logs.append(
                {
                    "tool_name": "search_knowledge_base",
                    "status": "error",
                    "latency_ms": 0,
                    "result_count": 0,
                    "error_type": type(exc).__name__,
                }
            )
            return {
                "response_text": NOT_FOUND_RESPONSE,
                "citations": [],
                "usage_records": usages,
                "tool_logs": tool_logs,
            }

        if not retrieval.has_relevant_context:
            return {
                "response_text": NOT_FOUND_RESPONSE,
                "citations": [],
                "usage_records": usages,
                "tool_logs": tool_logs,
            }

        if gemini_client is None:
            # Deterministic grounded preview if LLM client isn't injected
            snippet = retrieval.chunks[0].text.strip()[:500]
            return {
                "response_text": f"From the official Alumnx Knowledge Base ({retrieval.chunks[0].section_title}):\n\n{snippet}",
                "citations": retrieval.citations,
                "usage_records": usages,
                "tool_logs": tool_logs,
            }

        try:
            gen = gemini_client.generate_text(
                build_rag_user_prompt(
                    redact_pii(question, max_chars=1500),
                    retrieval.formatted_context,
                ),
                system_instruction=RAG_SYSTEM_INSTRUCTION,
                stage="rag_answer_generation",
                temperature=0.1,
            )
            usages.append(gen.usage)
            answer = (gen.text or "").strip() or NOT_FOUND_RESPONSE
            return {
                "response_text": answer,
                "citations": [] if answer == NOT_FOUND_RESPONSE else retrieval.citations,
                "usage_records": usages,
                "tool_logs": tool_logs,
            }
        except Exception as exc:  # noqa: BLE001
            tool_logs.append(
                {
                    "tool_name": "gemini_rag_generation",
                    "status": "error",
                    "latency_ms": 0,
                    "result_count": 0,
                    "error_type": type(exc).__name__,
                }
            )
            return {
                "response_text": (
                    "I found relevant official Alumnx Knowledge Base sections, but the answer "
                    "generator is temporarily unavailable. Please try again shortly."
                ),
                "citations": retrieval.citations,
                "usage_records": usages,
                "tool_logs": tool_logs,
            }

    def job_search_node(state: AgentState) -> dict[str, Any]:
        tool_logs = list(state.get("tool_logs") or [])
        keyword = state.get("keyword_hint") or "software engineer"
        profile = state.get("candidate_profile") or CandidateProfileData()

        if mcp_client is None:
            return {
                "response_text": "Live job search is not configured right now.",
                "job_recommendations": [],
                "tool_logs": tool_logs
                + [
                    {
                        "tool_name": "search_jobs_by_keyword",
                        "status": "error",
                        "latency_ms": 0,
                        "result_count": 0,
                        "error_type": "mcp_not_configured",
                    }
                ],
            }

        res = mcp_client.search_jobs_by_keyword(keyword, limit=10)
        tool_logs.append(
            {
                "tool_name": "search_jobs_by_keyword",
                "status": res.status,
                "latency_ms": res.latency_ms,
                "result_count": len(res.jobs),
                "error_type": res.error_message if res.status != "success" else None,
            }
        )
        if res.status != "success":
            return {
                "response_text": "I couldn't reach the Alumnx jobs board right now. Please try again shortly.",
                "job_recommendations": [],
                "tool_logs": tool_logs,
                "job_search_meta": {
                    "search_tool": "search_jobs_by_keyword",
                    "query_params": res.query_params,
                    "raw_result_count": res.raw_result_count,
                    "latency_ms": res.latency_ms,
                    "status": res.status,
                },
            }

        t0 = time.perf_counter()
        recs = rank_jobs(profile, res.jobs, top_n=8)
        rank_ms = int((time.perf_counter() - t0) * 1000)
        tool_logs.append(
            {
                "tool_name": "rank_jobs",
                "status": "success",
                "latency_ms": rank_ms,
                "result_count": len(recs),
                "error_type": None,
            }
        )
        intro = (
            f"Found **{len(recs)}** role(s) for **\"{keyword}\"** "
            "ranked deterministically (50% Skill / 30% Experience / 20% Qualification):"
        )
        return {
            "response_text": _format_job_reply(recs, intro),
            "job_recommendations": recs,
            "tool_logs": tool_logs,
            "job_search_meta": {
                "search_tool": "search_jobs_by_keyword",
                "query_params": res.query_params,
                "raw_result_count": res.raw_result_count,
                "latency_ms": res.latency_ms,
                "status": res.status,
            },
        }

    def resume_match_node(state: AgentState) -> dict[str, Any]:
        tool_logs = list(state.get("tool_logs") or [])
        profile = state.get("candidate_profile")
        if profile is None:
            return {
                "response_text": (
                    "Please upload your PDF or DOCX resume using the attachment button first. "
                    "I'll parse it locally (without sending your raw resume to Gemini) and rank matching Alumnx jobs for you!"
                ),
                "job_recommendations": [],
                "tool_logs": tool_logs,
            }

        if mcp_client is None:
            return {
                "response_text": "Live job search is not configured right now.",
                "job_recommendations": [],
                "tool_logs": tool_logs,
            }

        res = mcp_client.search_jobs_by_resume(profile, limit=10)
        tool_logs.append(
            {
                "tool_name": "search_jobs_by_resume",
                "status": res.status,
                "latency_ms": res.latency_ms,
                "result_count": len(res.jobs),
                "error_type": res.error_message if res.status != "success" else None,
            }
        )
        if res.status != "success":
            return {
                "response_text": "I couldn't reach the Alumnx jobs board right now. Please try again shortly.",
                "job_recommendations": [],
                "tool_logs": tool_logs,
                "job_search_meta": {
                    "search_tool": "search_jobs_by_resume",
                    "query_params": {"skills_count": len(profile.skills)},
                    "raw_result_count": res.raw_result_count,
                    "latency_ms": res.latency_ms,
                    "status": res.status,
                },
            }

        t0 = time.perf_counter()
        recs = rank_jobs(profile, res.jobs, top_n=8)
        rank_ms = int((time.perf_counter() - t0) * 1000)
        tool_logs.append(
            {
                "tool_name": "rank_jobs",
                "status": "success",
                "latency_ms": rank_ms,
                "result_count": len(recs),
                "error_type": None,
            }
        )
        intro = (
            f"Based on your locally parsed profile ({len(profile.skills)} skills), "
            f"here are your top **{len(recs)}** matched role(s) "
            "(50% Skill / 30% Experience / 20% Qualification):"
        )
        return {
            "response_text": _format_job_reply(recs, intro),
            "job_recommendations": recs,
            "tool_logs": tool_logs,
            "job_search_meta": {
                "search_tool": "search_jobs_by_resume",
                "query_params": {"skills_count": len(profile.skills)},
                "raw_result_count": res.raw_result_count,
                "latency_ms": res.latency_ms,
                "status": res.status,
            },
        }

    def feedback_node(state: AgentState) -> dict[str, Any]:
        usages = list(state.get("usage_records") or [])
        sentiment = evaluate_ai_sentiment(
            state.get("user_message", ""),
            gemini_client=gemini_client,
        )
        if sentiment.usage is not None:
            usages.append(sentiment.usage)
        reply = (
            "Thank you for sharing your feedback! You can also rate any response directly using "
            "the Happy / Neutral / Not happy buttons below each message."
        )
        return {
            "response_text": reply,
            "sentiment_result": sentiment,
            "usage_records": usages,
        }

    def finalize_node(state: AgentState) -> dict[str, Any]:
        return {
            "response_text": sanitize_assistant_output(state.get("response_text", "")),
        }

    graph = StateGraph(AgentState)
    graph.add_node("safety_check", safety_check_node)
    graph.add_node("classify_intent", classify_intent_node)
    graph.add_node("greeting_node", greeting_node)
    graph.add_node("rag_node", rag_node)
    graph.add_node("job_search_node", job_search_node)
    graph.add_node("resume_match_node", resume_match_node)
    graph.add_node("feedback_node", feedback_node)
    graph.add_node("finalize", finalize_node)

    graph.add_edge(START, "safety_check")
    graph.add_conditional_edges(
        "safety_check",
        route_after_safety,
        {"finalize": "finalize", "classify_intent": "classify_intent"},
    )
    graph.add_conditional_edges(
        "classify_intent",
        route_by_intent,
        {
            "greeting_node": "greeting_node",
            "rag_node": "rag_node",
            "job_search_node": "job_search_node",
            "resume_match_node": "resume_match_node",
            "feedback_node": "feedback_node",
        },
    )
    for node_name in (
        "greeting_node",
        "rag_node",
        "job_search_node",
        "resume_match_node",
        "feedback_node",
    ):
        graph.add_edge(node_name, "finalize")
    graph.add_edge("finalize", END)

    return graph.compile()
