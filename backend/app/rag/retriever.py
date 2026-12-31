"""Grounded RAG retriever (`search_knowledge_base`) with threshold filtering and citations."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.security import redact_pii
from app.prompts.rag_v1 import NOT_FOUND_RESPONSE
from app.rag.vector_store import ChromaVectorStore
from app.services.gemini_client import EmbeddingResult, UsageRecord


class EmbeddingClientProtocol(Protocol):
    """Protocol satisfied by GeminiGatewayClient and deterministic test doubles."""

    def embed_texts(
        self,
        texts: list[str],
        *,
        stage: str = "embedding",
        batch_size: int = 100,
    ) -> EmbeddingResult: ...


@dataclass(frozen=True)
class RetrievedChunk:
    """Grounded KB chunk passing the relevance threshold."""

    chunk_id: str
    document_name: str
    section_title: str
    source: str
    text: str
    score: float
    distance: float

    def to_citation(self) -> dict[str, Any]:
        """Serialize compact citation metadata compatible with Message.citations_json."""
        return {
            "chunk_id": self.chunk_id,
            "document_name": self.document_name,
            "section_title": self.section_title,
            "source": self.source,
            "score": self.score,
        }


@dataclass(frozen=True)
class RetrievalResult:
    """Complete retrieval outcome for a user query."""

    query: str
    chunks: list[RetrievedChunk]
    formatted_context: str
    citations: list[dict[str, Any]]
    has_relevant_context: bool
    not_found_message: str = NOT_FOUND_RESPONSE
    usage_records: list[UsageRecord] = field(default_factory=list)
    latency_ms: int = 0


def format_chunks_for_prompt(chunks: list[RetrievedChunk]) -> str:
    """Format retrieved chunks as labeled blocks for placement inside untrusted delimiters."""
    if not chunks:
        return ""
    blocks: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        blocks.append(
            f"[Chunk {idx} | Document: {chunk.document_name} | "
            f"Section: {chunk.section_title} | Score: {chunk.score:.2f}]\n"
            f"{chunk.text.strip()}"
        )
    return "\n\n---\n\n".join(blocks)


class KnowledgeBaseRetriever:
    """Retrieves relevant Alumnx Knowledge Base chunks from ChromaDB."""

    def __init__(
        self,
        *,
        vector_store: ChromaVectorStore,
        embedding_client: EmbeddingClientProtocol,
        top_k: int = 5,
        relevance_threshold: float = 0.35,
    ) -> None:
        self.vector_store = vector_store
        self.embedding_client = embedding_client
        self.top_k = max(1, top_k)
        self.relevance_threshold = relevance_threshold

    def search_knowledge_base(
        self,
        query: str,
        *,
        top_k: int | None = None,
        relevance_threshold: float | None = None,
        where: dict[str, Any] | None = None,
    ) -> RetrievalResult:
        """Embed query (PII-minimised), search ChromaDB, filter by relevance threshold."""
        cleaned_query = redact_pii((query or "").strip(), max_chars=2000)
        if not cleaned_query:
            return RetrievalResult(
                query="",
                chunks=[],
                formatted_context="",
                citations=[],
                has_relevant_context=False,
            )

        start = time.perf_counter()
        embed_result = self.embedding_client.embed_texts(
            [cleaned_query],
            stage="rag_query_embedding",
            batch_size=1,
        )
        if not embed_result.vectors:
            return RetrievalResult(
                query=cleaned_query,
                chunks=[],
                formatted_context="",
                citations=[],
                has_relevant_context=False,
                usage_records=embed_result.usage_records,
                latency_ms=int((time.perf_counter() - start) * 1000),
            )

        hits = self.vector_store.query(
            embed_result.vectors[0],
            top_k=top_k if top_k is not None else self.top_k,
            where=where,
        )
        threshold = (
            relevance_threshold
            if relevance_threshold is not None
            else self.relevance_threshold
        )

        chunks: list[RetrievedChunk] = []
        for hit in hits:
            if hit.score < threshold:
                continue
            meta = hit.metadata
            chunks.append(
                RetrievedChunk(
                    chunk_id=hit.chunk_id,
                    document_name=str(meta.get("document_name", "alumnx_kb")),
                    section_title=str(meta.get("section_title", "General")),
                    source=str(meta.get("source", "official_alumnx_kb")),
                    text=hit.text,
                    score=hit.score,
                    distance=hit.distance,
                )
            )

        latency_ms = int((time.perf_counter() - start) * 1000)
        return RetrievalResult(
            query=cleaned_query,
            chunks=chunks,
            formatted_context=format_chunks_for_prompt(chunks),
            citations=[c.to_citation() for c in chunks],
            has_relevant_context=bool(chunks),
            usage_records=embed_result.usage_records,
            latency_ms=latency_ms,
        )
