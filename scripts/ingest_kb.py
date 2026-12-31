"""CLI script to dry-run or ingest the official Alumnx Knowledge Base into ChromaDB.

Examples (run from repo root):
  Dry-run from a local file (no Gemini API call):
    .\\.venv\\Scripts\\python.exe scripts/ingest_kb.py --file path/to/kb.md --dry-run

  Dry-run from configured ALUMNX_KB_DOC_URL (downloads Google Doc text, no Gemini call):
    .\\.venv\\Scripts\\python.exe scripts/ingest_kb.py --dry-run

  Live ingestion (calls gemini-embedding-001 through competition gateway):
    .\\.venv\\Scripts\\python.exe scripts/ingest_kb.py --file path/to/kb.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.rag.chunker import DEFAULT_OVERLAP_CHARS, DEFAULT_TARGET_CHARS  # noqa: E402
from app.rag.ingestion import (  # noqa: E402
    fetch_google_doc_text,
    ingest_text,
    load_text_file,
)
from app.rag.vector_store import ChromaVectorStore  # noqa: E402
from app.services.gemini_client import (  # noqa: E402
    MAX_EMBEDDING_BATCH_SIZE,
    GeminiGatewayClient,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Chunk, estimate cost, and ingest the Alumnx Knowledge Base into ChromaDB."
    )
    source_group = parser.add_mutually_exclusive_group()
    source_group.add_argument(
        "--file",
        type=Path,
        help="Path to a local UTF-8 .txt or .md KB file.",
    )
    source_group.add_argument(
        "--doc-url",
        type=str,
        help="Public Google Doc URL (defaults to ALUMNX_KB_DOC_URL in .env).",
    )
    parser.add_argument("--document-name", default="alumnx_official_kb")
    parser.add_argument("--source", default="official_alumnx_kb")
    parser.add_argument("--chunk-chars", type=int, default=DEFAULT_TARGET_CHARS)
    parser.add_argument("--overlap-chars", type=int, default=DEFAULT_OVERLAP_CHARS)
    parser.add_argument("--batch-size", type=int, default=MAX_EMBEDDING_BATCH_SIZE)
    parser.add_argument("--persist-dir", type=str, default=None)
    parser.add_argument("--collection", type=str, default=None)
    parser.add_argument(
        "--no-replace",
        action="store_true",
        help="Upsert without deleting prior chunks for the same document_name.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chunk and estimate tokens/cost only. Makes zero Gemini calls and zero DB writes.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings()

    if args.file is not None:
        raw_text = load_text_file(args.file)
        source_label = str(args.file)
    else:
        doc_url = (args.doc_url or settings.alumnx_kb_doc_url).strip()
        if not doc_url:
            print("ERROR: Provide --file or set ALUMNX_KB_DOC_URL in .env.", file=sys.stderr)
            return 2
        raw_text = fetch_google_doc_text(doc_url)
        source_label = "google_doc_export"

    if args.dry_run:
        report = ingest_text(
            raw_text,
            document_name=args.document_name,
            source=args.source,
            embedding_model=settings.gemini_embedding_model,
            target_chars=args.chunk_chars,
            overlap_chars=args.overlap_chars,
            dry_run=True,
        )
    else:
        vector_store = ChromaVectorStore(
            persist_dir=args.persist_dir or settings.chroma_persist_dir,
            collection_name=args.collection or settings.chroma_collection_name,
            embedding_model=settings.gemini_embedding_model,
        )
        gemini_client = GeminiGatewayClient(settings=settings)
        report = ingest_text(
            raw_text,
            document_name=args.document_name,
            source=args.source,
            embedding_model=settings.gemini_embedding_model,
            target_chars=args.chunk_chars,
            overlap_chars=args.overlap_chars,
            batch_size=args.batch_size,
            replace_document=not args.no_replace,
            dry_run=False,
            vector_store=vector_store,
            embedding_client=gemini_client,
        )

    mode = "DRY RUN" if report.dry_run else "LIVE INGESTION"
    print(f"=== Alumnx KB {mode} ===")
    print(f"Source:           {source_label}")
    print(f"Document name:    {report.document_name}")
    print(f"Embedding model:  {report.embedding_model}")
    print(f"Chunks:           {report.chunk_count}")
    print(f"Total chars:      {report.total_chars:,}")
    print(f"Est. tokens:      {report.estimated_input_tokens:,}")
    print(f"Est. cost (USD):  ${report.estimated_cost_usd:.6f}")
    if not report.dry_run:
        print(f"Upserted chunks:  {report.upserted_count}")
    print(f"Sections ({len(report.section_titles)}):")
    for title in report.section_titles[:25]:
        print(f"  - {title}")
    if len(report.section_titles) > 25:
        print(f"  ... (+{len(report.section_titles) - 25} more)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
