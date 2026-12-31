# ADR-001: Supabase PostgreSQL, SQLite Testing, ChromaDB, and Feedback/Sentiment Separation

- **Status:** Proposed
- **Date:** 2026-12-31
- **Context:** Alumnx Connect AI requires structured persistence for conversations, query- and conversation-level LLM cost tracking, candidate profiles, ranked job recommendations, tool execution traces, and strictly separated feedback vs. sentiment analytics — alongside semantic vector retrieval over the official Alumnx Knowledge Base.

## Decisions

1. **Supabase PostgreSQL for structured production data**
   - Supports relational integrity, indexes, aggregations for the Recharts admin dashboard, and Row Level Security (RLS).
   - Accessed exclusively from the FastAPI backend via SQLAlchemy using `DATABASE_URL` stored in `.env` (never exposed to the frontend).

2. **SQLite for deterministic local unit tests**
   - Configured via `TEST_DATABASE_URL=sqlite:///:memory:`.
   - Keeps unit/integration tests fast, offline, and repeatable without touching production Supabase tables.
   - Enforced by using portable SQLAlchemy types (`String(36)` UUID keys, standard `JSON`, UTC timestamps) across all ORM models.

3. **ChromaDB for vector embeddings (separate from PostgreSQL)**
   - Lightweight, Python-native, supports persistent storage and metadata filtering (`document_name`, `section_title`, `source`, `chunk_id`).
   - Uses `gemini-embedding-001` consistently (never mixed with other embedding models in the same collection).

4. **Strict separation of `feedback` and `sentiment_evaluations`**
   - `feedback.human_feedback` holds explicit user choices (`happy`, `neutral`, `not_happy`).
   - `sentiment_evaluations.ai_sentiment` holds independent LLM evaluations (`positive`, `neutral`, `negative` + `sentiment_confidence`).
   - Prevents accidental leakage or conflation between human feedback and AI sentiment in analytics queries and UI comparisons.

5. **Minimal PII persistence (no raw resumes)**
   - `resumes` stores only file metadata and SHA-256 hash; parsed attributes live in `candidate_profiles`. Raw resume bytes are never stored in PostgreSQL or sent to Gemini.

## Consequences

- **Positive:** Fast offline CI/unit tests, clean production database, verifiable separation of Scope 3 metrics, and strong privacy posture.
- **Trade-off:** Migrations must remain SQLite-testable (or tested on SQLAlchemy `create_all` in unit tests and SQL migration scripts against Supabase PostgreSQL in staging/prod).
