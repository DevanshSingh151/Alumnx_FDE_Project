"""Alumnx Knowledge Base loading, normalization, cost estimation, and ingestion pipeline."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.rag.chunker import (
    DEFAULT_OVERLAP_CHARS,
    DEFAULT_TARGET_CHARS,
    KBChunk,
    chunk_document,
)
from app.rag.retriever import EmbeddingClientProtocol
from app.rag.vector_store import ChromaVectorStore
from app.services.gemini_client import MAX_EMBEDDING_BATCH_SIZE, UsageRecord, calculate_cost_usd

_GDOC_ID_RE = re.compile(r"/document/d/([A-Za-z0-9_-]+)")


@dataclass(frozen=True)
class IngestionReport:
    """Summary returned from dry-run or live KB ingestion."""

    document_name: str
    source: str
    embedding_model: str
    dry_run: bool
    chunk_count: int
    total_chars: int
    estimated_input_tokens: int
    estimated_cost_usd: float
    upserted_count: int
    section_titles: list[str]
    usage_records: list[UsageRecord] = field(default_factory=list)


def normalize_kb_text(raw: str) -> str:
    """Normalize BOM, line endings, and excess blank lines while preserving structure."""
    if not raw:
        return ""
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def build_google_doc_export_url(doc_url: str) -> str:
    """Convert a Google Doc share/edit URL to its plain-text export endpoint."""
    match = _GDOC_ID_RE.search(doc_url or "")
    if not match:
        raise ValueError("Could not extract Google Doc ID from ALUMNX_KB_DOC_URL.")
    doc_id = match.group(1)
    return f"https://docs.google.com/document/d/{doc_id}/export?format=txt"


def fetch_google_doc_text(
    doc_url: str,
    *,
    timeout_seconds: int = 30,
    http_client: Any | None = None,
) -> str:
    """Download plain-text content from a publicly readable Google Doc."""
    export_url = build_google_doc_export_url(doc_url)
    if http_client is not None:
        resp = http_client.get(export_url, follow_redirects=True, timeout=timeout_seconds)
        resp.raise_for_status()
        return resp.text

    with httpx.Client(follow_redirects=True, timeout=timeout_seconds) as client:
        resp = client.get(export_url)
        resp.raise_for_status()
        return resp.text


def load_text_file(path: str | Path) -> str:
    """Read a local UTF-8 .txt or .md knowledge base file."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"KB file not found: {file_path}")
    if file_path.suffix.lower() not in {".txt", ".md"}:
        raise ValueError(f"Unsupported KB file extension '{file_path.suffix}'. Use .txt or .md.")
    return file_path.read_text(encoding="utf-8")


def estimate_ingestion_cost(
    chunks: list[KBChunk],
    embedding_model: str = "gemini-embedding-001",
) -> dict[str, int | float]:
    """Compute token and USD cost estimate before calling the Gemini gateway."""
    total_chars = sum(c.char_count for c in chunks)
    estimated_tokens = sum(c.approx_tokens for c in chunks)
    estimated_cost = calculate_cost_usd(embedding_model, estimated_tokens, 0)
    return {
        "chunk_count": len(chunks),
        "total_chars": total_chars,
        "estimated_input_tokens": estimated_tokens,
        "estimated_cost_usd": estimated_cost,
    }


def ingest_text(
    raw_text: str,
    *,
    document_name: str = "alumnx_official_kb",
    source: str = "official_alumnx_kb",
    embedding_model: str = "gemini-embedding-001",
    target_chars: int = DEFAULT_TARGET_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
    batch_size: int = MAX_EMBEDDING_BATCH_SIZE,
    replace_document: bool = True,
    dry_run: bool = False,
    vector_store: ChromaVectorStore | None = None,
    embedding_client: EmbeddingClientProtocol | None = None,
) -> IngestionReport:
    """Normalize, chunk, estimate cost, and optionally embed + upsert into ChromaDB."""
    normalized = normalize_kb_text(raw_text)
    chunks = chunk_document(
        normalized,
        document_name=document_name,
        source=source,
        target_chars=target_chars,
        overlap_chars=overlap_chars,
    )
    estimate = estimate_ingestion_cost(chunks, embedding_model=embedding_model)
    unique_sections = list(dict.fromkeys(c.section_title for c in chunks))

    if dry_run or not chunks:
        return IngestionReport(
            document_name=document_name,
            source=source,
            embedding_model=embedding_model,
            dry_run=dry_run,
            chunk_count=int(estimate["chunk_count"]),
            total_chars=int(estimate["total_chars"]),
            estimated_input_tokens=int(estimate["estimated_input_tokens"]),
            estimated_cost_usd=float(estimate["estimated_cost_usd"]),
            upserted_count=0,
            section_titles=unique_sections,
        )

    if vector_store is None or embedding_client is None:
        raise ValueError("vector_store and embedding_client are required when dry_run=False.")

    embed_result = embedding_client.embed_texts(
        [c.text for c in chunks],
        stage="kb_ingestion_embedding",
        batch_size=min(max(1, batch_size), MAX_EMBEDDING_BATCH_SIZE),
    )

    if replace_document:
        vector_store.delete_by_document(document_name)

    upserted = vector_store.upsert_chunks(chunks, embed_result.vectors)
    actual_tokens = sum(r.input_tokens for r in embed_result.usage_records)
    actual_cost = round(sum(r.estimated_cost_usd for r in embed_result.usage_records), 8)

    return IngestionReport(
        document_name=document_name,
        source=source,
        embedding_model=embedding_model,
        dry_run=False,
        chunk_count=len(chunks),
        total_chars=int(estimate["total_chars"]),
        estimated_input_tokens=actual_tokens,
        estimated_cost_usd=actual_cost,
        upserted_count=upserted,
        section_titles=unique_sections,
        usage_records=embed_result.usage_records,
    )
