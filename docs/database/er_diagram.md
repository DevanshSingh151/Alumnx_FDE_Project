# Database ER Diagram & Schema Specification

**Status:** Proposed (Phase 2a — awaiting approval before migration & SQLAlchemy implementation)  
**Production Store:** Supabase PostgreSQL (`DATABASE_URL` in ignored `.env`)  
**Unit Test Store:** SQLite (`sqlite:///:memory:` via `TEST_DATABASE_URL`)  
**Vector Store:** ChromaDB (separate persistent collection — **never** stored in PostgreSQL tables)

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ sessions : has
    users ||--o{ conversations : owns
    users ||--o{ resumes : uploads
    sessions ||--o{ conversations : scopes
    conversations ||--o{ messages : contains
    conversations ||--o{ feedback : receives
    conversations ||--o{ sentiment_evaluations : evaluated_in
    conversations ||--o{ llm_usage : incurs
    conversations ||--o{ tool_execution_logs : logs
    messages ||--o{ feedback : targets
    messages ||--o{ sentiment_evaluations : evaluates
    messages ||--o{ llm_usage : attributes
    messages ||--o{ tool_execution_logs : triggers
    resumes ||--o| candidate_profiles : parses_into
    candidate_profiles ||--o{ job_searches : initiates
    job_searches ||--o{ job_recommendations : produces
    jobs ||--o{ job_recommendations : ranked_as

    users {
        string id PK
        string external_id UK
        string role
        string display_label
        datetime created_at
        datetime updated_at
    }

    sessions {
        string id PK
        string user_id FK
        string token_hash UK
        datetime expires_at
        datetime last_seen_at
        datetime created_at
    }

    conversations {
        string id PK
        string user_id FK
        string session_id FK
        string title
        string last_intent
        int total_input_tokens
        int total_output_tokens
        float total_estimated_cost_usd
        datetime created_at
        datetime updated_at
    }

    messages {
        string id PK
        string conversation_id FK
        string role
        text content
        string intent
        string question_category
        json citations_json
        json metadata_json
        int latency_ms
        int input_tokens
        int output_tokens
        float estimated_cost_usd
        datetime created_at
    }

    resumes {
        string id PK
        string user_id FK
        string conversation_id FK
        string filename
        string file_type
        int file_size_bytes
        string sha256_hash
        string parse_status
        text error_message
        datetime created_at
    }

    candidate_profiles {
        string id PK
        string resume_id FK, UK
        string user_id FK
        json skills_json
        json experience_json
        json education_json
        json projects_json
        json certifications_json
        float total_years_experience
        float extraction_confidence
        string parser_version
        datetime created_at
    }

    jobs {
        string id PK
        string mcp_job_id UK
        string title
        string company
        string location
        string job_url
        text description_summary
        json required_skills_json
        float min_experience_years
        json qualifications_json
        string source_tool
        datetime fetched_at
    }

    job_searches {
        string id PK
        string conversation_id FK
        string candidate_profile_id FK
        string search_tool
        json query_params_json
        int raw_result_count
        int returned_result_count
        int latency_ms
        string status
        datetime created_at
    }

    job_recommendations {
        string id PK
        string job_search_id FK
        string job_id FK
        string conversation_id FK
        int rank_position
        float overall_score
        float skill_score
        float experience_score
        float qualification_score
        json missing_skills_json
        json matched_skills_json
        text match_explanation
        text improvement_suggestions
        datetime created_at
    }

    feedback {
        string id PK
        string conversation_id FK
        string message_id FK
        string human_feedback
        text feedback_text
        datetime created_at
    }

    sentiment_evaluations {
        string id PK
        string conversation_id FK
        string message_id FK
        string ai_sentiment
        float sentiment_confidence
        text source_text_snippet
        string model_name
        string prompt_version
        datetime created_at
    }

    llm_usage {
        string id PK
        string request_id
        string conversation_id FK
        string message_id FK
        string stage
        string model_name
        int input_tokens
        int output_tokens
        int total_tokens
        float estimated_cost_usd
        bool is_estimated
        int latency_ms
        string status
        text error_code
        datetime created_at
    }

    tool_execution_logs {
        string id PK
        string request_id
        string conversation_id FK
        string message_id FK
        string tool_name
        string status
        int latency_ms
        int result_count
        text error_type
        json safe_metadata_json
        datetime created_at
    }

    analytics_events {
        string id PK
        string conversation_id FK
        string user_id FK
        string event_type
        string category
        json payload_json
        datetime created_at
    }
```

---

## 2. Design Principles & Portability (PostgreSQL + SQLite)

- **Dual-DB compatibility:** All primary/foreign keys use `VARCHAR(36)` UUID strings (`String(36)` in SQLAlchemy), and structured attributes use SQLAlchemy `JSON` (compiled as `JSONB` on PostgreSQL and `JSON`/TEXT on SQLite). No PostgreSQL-only extensions are required for unit tests.
- **No raw resumes stored:** `resumes` stores only metadata (`filename`, `file_type`, `file_size_bytes`, `sha256_hash`, `parse_status`). Parsed text is processed locally in memory, distilled into `candidate_profiles`, and never persisted raw or forwarded whole to Gemini.
- **No vector embeddings stored in PostgreSQL:** Embeddings live exclusively in ChromaDB, referenced only by `chunk_id` / `source_doc_id` inside `messages.citations_json`.
- **Strict Scope 3 separation:**
  - `feedback.human_feedback` stores ONLY the user's explicit selection (`happy` | `neutral` | `not_happy`).
  - `sentiment_evaluations.ai_sentiment` stores ONLY the AI-evaluated classification (`positive` | `neutral` | `negative`) plus `sentiment_confidence` (`0.0–1.0`).
  - Foreign keys allow both tables to reference the same `conversation_id` / `message_id` for side-by-side comparison **without** coupling or overwriting one with the other.

---

## 3. Table Details, Constraints & Indexes

| Table | Primary Key | Key Foreign Keys | Key Constraints | Recommended Indexes |
|---|---|---|---|---|
| `users` | `id` | — | `external_id UNIQUE`, `role IN ('user','admin')` | `external_id` |
| `sessions` | `id` | `user_id -> users.id` | `token_hash UNIQUE` | `user_id`, `expires_at` |
| `conversations` | `id` | `user_id -> users.id`, `session_id -> sessions.id` | token/cost totals `>= 0` | `user_id`, `session_id`, `updated_at DESC` |
| `messages` | `id` | `conversation_id -> conversations.id` | `role IN ('user','assistant','system')` | `(conversation_id, created_at)`, `question_category` |
| `resumes` | `id` | `user_id -> users.id`, `conversation_id -> conversations.id` | `file_type IN ('pdf','docx')`, `parse_status IN ('parsed','failed','duplicate')` | `sha256_hash`, `user_id` |
| `candidate_profiles` | `id` | `resume_id -> resumes.id` (UNIQUE), `user_id -> users.id` | `extraction_confidence BETWEEN 0 AND 1` | `user_id` |
| `jobs` | `id` | — | `mcp_job_id UNIQUE`, `source_tool IN ('search_jobs_by_keyword','search_jobs_by_resume')` | `mcp_job_id`, `company` |
| `job_searches` | `id` | `conversation_id`, `candidate_profile_id` (nullable) | `search_tool IN ('search_jobs_by_keyword','search_jobs_by_resume')` | `conversation_id`, `created_at DESC` |
| `job_recommendations` | `id` | `job_search_id`, `job_id`, `conversation_id` | all scores `BETWEEN 0 AND 100`, `rank_position >= 1` | `(job_search_id, rank_position)`, `conversation_id` |
| `feedback` | `id` | `conversation_id`, `message_id` (nullable) | `human_feedback IN ('happy','neutral','not_happy')` | `conversation_id`, `human_feedback`, `created_at` |
| `sentiment_evaluations` | `id` | `conversation_id`, `message_id` (nullable) | `ai_sentiment IN ('positive','neutral','negative')`, `sentiment_confidence BETWEEN 0 AND 1` | `conversation_id`, `ai_sentiment`, `created_at` |
| `llm_usage` | `id` | `conversation_id` (nullable), `message_id` (nullable) | `stage` e.g. `intent`, `rag`, `job_explanation`, `sentiment`, `category`; tokens & cost `>= 0` | `conversation_id`, `stage`, `created_at` |
| `tool_execution_logs` | `id` | `conversation_id` (nullable), `message_id` (nullable) | `status IN ('success','error','blocked','timeout')` | `tool_name`, `status`, `created_at` |
| `analytics_events` | `id` | `conversation_id` (nullable), `user_id` (nullable) | `event_type NOT NULL` | `event_type`, `created_at DESC` |

*All tables carry UTC `created_at` timestamps; mutable tables (`users`, `conversations`) also carry `updated_at`.*

---

## 4. LangGraph Session Mapping

- Each HTTP client receives an anonymous/authenticated `session_id` (stored server-side as `token_hash` in `sessions`).
- Every LangGraph invocation loads state using `conversation_id`:
  - Recent N turns (`configurable window`) are queried from `messages` ordered by `created_at DESC`.
  - If the user previously uploaded a resume in that conversation/user scope, the latest `candidate_profiles` record is loaded (structured JSON only — no raw file).
- At the end of the graph run, the persistence node atomically writes:
  1. New user and assistant rows into `messages` (including citations, category, latency, tokens, cost).
  2. Per-stage rows into `llm_usage` (separate rows for intent fallback, RAG generation, job explanation, sentiment, category).
  3. Tool rows into `tool_execution_logs` (MCP calls never log credentials or raw URL tokens).
  4. Updated rollup counters on `conversations` (`total_input_tokens`, `total_output_tokens`, `total_estimated_cost_usd`).
  5. Event row into `analytics_events`.

---

## 5. Ownership, Security & Retention Rules

- **Access Control:**
  - All user queries scope strictly to `user_id` / `session_id`.
  - Admin analytics endpoints require backend verification of `ADMIN_API_KEY` (never frontend-only gating).
  - On Supabase PostgreSQL, enable Row Level Security (RLS) on all tables with backend service-role access only (frontend never queries Supabase directly).
- **Privacy & Redaction:**
  - No API keys, MCP tokens, raw resumes, or passwords are stored in any table or `safe_metadata_json`.
  - `sentiment_evaluations.source_text_snippet` is capped (e.g., max 280 chars) and redacted of email/phone patterns if present.
- **Deletion:**
  - Deleting a `user` or `conversation` cascades to dependent `messages`, `feedback`, `sentiment_evaluations`, `job_searches`, `job_recommendations`, and `resumes`/`candidate_profiles` metadata.
