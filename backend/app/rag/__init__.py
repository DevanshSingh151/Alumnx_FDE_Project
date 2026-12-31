"""RAG pipeline package for Alumnx Connect AI."""

from app.rag.chunker import (
    DEFAULT_OVERLAP_CHARS,
    DEFAULT_TARGET_CHARS,
    KBChunk,
    chunk_document,
)
from app.rag.ingestion import (
    IngestionReport,
    build_google_doc_export_url,
    estimate_ingestion_cost,
    fetch_google_doc_text,
    ingest_text,
    load_text_file,
    normalize_kb_text,
)
from app.rag.retriever import (
    KnowledgeBaseRetriever,
    RetrievalResult,
    RetrievedChunk,
    format_chunks_for_prompt,
)
from app.rag.vector_store import (
    ChromaVectorStore,
    EmbeddingModelMismatchError,
    VectorQueryHit,
    cosine_distance_to_similarity,
)

__all__ = [
    "ChromaVectorStore",
    "DEFAULT_OVERLAP_CHARS",
    "DEFAULT_TARGET_CHARS",
    "EmbeddingModelMismatchError",
    "IngestionReport",
    "KBChunk",
    "KnowledgeBaseRetriever",
    "RetrievalResult",
    "RetrievedChunk",
    "VectorQueryHit",
    "build_google_doc_export_url",
    "chunk_document",
    "cosine_distance_to_similarity",
    "estimate_ingestion_cost",
    "fetch_google_doc_text",
    "format_chunks_for_prompt",
    "ingest_text",
    "load_text_file",
    "normalize_kb_text",
]
