"""ChromaDB vector store wrapper locked to a single embedding model."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb

from app.rag.chunker import KBChunk


class EmbeddingModelMismatchError(RuntimeError):
    """Raised when attempting to mix embedding models in the same Chroma collection."""


@dataclass(frozen=True)
class VectorQueryHit:
    """Single similarity hit returned from ChromaDB."""

    chunk_id: str
    text: str
    metadata: dict[str, Any]
    distance: float
    score: float


def cosine_distance_to_similarity(distance: float) -> float:
    """Convert ChromaDB cosine distance [0, 2] to clamped similarity [0, 1]."""
    return round(max(0.0, min(1.0, 1.0 - float(distance))), 6)


class ChromaVectorStore:
    """Persistent or ephemeral ChromaDB wrapper enforcing embedding-model consistency."""

    def __init__(
        self,
        *,
        persist_dir: str | Path | None = None,
        collection_name: str = "alumnx_kb_v1",
        embedding_model: str = "gemini-embedding-001",
        client: Any | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.embedding_model = embedding_model

        if client is not None:
            self._client = client
        elif persist_dir is not None:
            path = Path(persist_dir)
            path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(path))
        else:
            self._client = chromadb.EphemeralClient()

        self._collection = self._get_or_create_verified_collection()

    def _get_or_create_verified_collection(self) -> Any:
        collection = self._client.get_or_create_collection(
            name=self.collection_name,
            metadata={
                "hnsw:space": "cosine",
                "embedding_model": self.embedding_model,
            },
        )
        existing_meta = collection.metadata or {}
        stored_model = existing_meta.get("embedding_model")
        if stored_model and stored_model != self.embedding_model:
            raise EmbeddingModelMismatchError(
                f"Collection '{self.collection_name}' uses embedding model "
                f"'{stored_model}', cannot mix with '{self.embedding_model}'."
            )
        return collection

    @property
    def collection_metadata(self) -> dict[str, Any]:
        return dict(self._collection.metadata or {})

    def count(self) -> int:
        return int(self._collection.count())

    def upsert_chunks(
        self,
        chunks: list[KBChunk],
        embeddings: list[list[float]],
    ) -> int:
        """Idempotently upsert KB chunks and their precomputed embeddings."""
        if not chunks:
            return 0
        if len(chunks) != len(embeddings):
            raise ValueError(
                f"Chunk/embedding count mismatch: {len(chunks)} chunks vs {len(embeddings)} vectors."
            )

        self._collection.upsert(
            ids=[c.chunk_id for c in chunks],
            documents=[c.text for c in chunks],
            metadatas=[c.to_metadata() for c in chunks],
            embeddings=embeddings,
        )
        return len(chunks)

    def delete_by_document(self, document_name: str) -> None:
        """Delete all existing chunks belonging to a given document_name."""
        self._collection.delete(where={"document_name": document_name})

    def query(
        self,
        query_embedding: list[float],
        *,
        top_k: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[VectorQueryHit]:
        """Return top-k nearest chunks ranked by cosine similarity."""
        total = self.count()
        if total == 0:
            return []
        effective_k = min(max(1, top_k), total)

        kwargs: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": effective_k,
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where

        raw = self._collection.query(**kwargs)
        ids = (raw.get("ids") or [[]])[0]
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        dists = (raw.get("distances") or [[]])[0]

        hits: list[VectorQueryHit] = []
        for cid, doc, meta, dist in zip(ids, docs, metas, dists):
            hits.append(
                VectorQueryHit(
                    chunk_id=str(cid),
                    text=str(doc),
                    metadata=dict(meta or {}),
                    distance=float(dist),
                    score=cosine_distance_to_similarity(float(dist)),
                )
            )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits
