# Alumnx Connect AI

**An Intelligent Career & Learning Assistant** built for the **Alumnx AI Labs FDE Talent Hunt**.

A production-minded, observable, and cost-aware agentic AI application delivering a WhatsApp-style conversational experience powered by a single **LangGraph** orchestrator, grounded **ChromaDB RAG**, local **resume intelligence**, **Alumnx MCP** job discovery with deterministic **50/30/20 ranking**, and **human feedback vs. AI sentiment analytics**.

---

## Architecture (6 Layers)

1. **User Interface (Next.js + TypeScript + Tailwind + Shadcn UI + Recharts):** WhatsApp-style chat, inline PDF/DOCX resume upload, ranked job cards with links, feedback controls, and admin analytics dashboard.
2. **Application Layer (FastAPI):** REST API, input validation, authentication/session management, rate limiting, and protected admin routes.
3. **Agent Layer (LangGraph):** Single conditional-routing orchestrator with session memory, rules-first intent classification (Gemini fallback), prompt injection guardrails, and response validation.
4. **Tools & Processing Layer:** Heading-aware RAG retrieval (`search_knowledge_base`), local resume parser (`parse_resume`), allowlisted Alumnx MCP client (`search_jobs_by_keyword`, `search_jobs_by_resume`), deterministic `rank_jobs` engine (50% Skill / 30% Experience / 20% Qualification), `submit_feedback`, and independent `evaluate_sentiment`.
5. **External Services & Data Layer:** Competition Gemini Gateway (`google-genai`), Alumnx Official Knowledge Base, Alumnx Jobs MCP server, ChromaDB vector store, and Supabase PostgreSQL.
6. **Monitoring & Analytics Layer:** Query- and conversation-level token/cost/latency ledger, question categories, job activity, tool logs, and side-by-side `human_feedback` vs. `ai_sentiment` analytics.

---

## Technology Stack

- **Frontend:** Next.js, TypeScript, Tailwind CSS, Shadcn UI, Recharts
- **Backend:** Python 3.12+, FastAPI, Pydantic, SQLAlchemy
- **Agent & AI:** LangGraph, `google-genai` (`gemini-3.5-flash-lite` & `gemini-embedding-001`)
- **Data:** Supabase PostgreSQL, ChromaDB
- **Resume Parsing:** PyMuPDF, `python-docx`
- **Deployment:** Vercel (frontend), Render (backend), Supabase (PostgreSQL)

---

## Project Structure

```text
Alumnx_Project/
├── frontend/          # Next.js WhatsApp-style UI & Admin Analytics Dashboard
├── backend/
│   ├── app/
│   │   ├── api/       # FastAPI routes
│   │   ├── agents/    # Agent logic & intent classification
│   │   ├── graphs/    # LangGraph orchestrator & state schemas
│   │   ├── tools/     # RAG, resume, MCP, ranking, feedback tools
│   │   ├── rag/       # KB ingestion, heading-aware chunking, ChromaDB
│   │   ├── prompts/   # Versioned prompt templates
│   │   ├── services/  # Gemini gateway client, budget/usage tracker
│   │   ├── models/    # SQLAlchemy models
│   │   ├── schemas/   # Pydantic schemas
│   │   ├── repositories/
│   │   ├── core/      # Config, security, logging
│   │   └── observability/
│   ├── evals/         # RAG, agent, ranking, sentiment, security harnesses
│   ├── tests/         # Unit & integration tests
│   └── migrations/    # SQL / Alembic migrations
├── docs/              # Architecture, DB ER diagram, prompts, evals, ADRs
├── scripts/           # Offline ingestion & utility scripts
├── .env.example
├── .gitignore
├── AGENTS.md
└── README.md
```

---

## Environment Setup

1. Copy `.env.example` to `.env` (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Populate required secrets in `.env`:
   - `GEMINI_FDE_TALENT_HUNT_KEY`
   - `ALUMNX_MCP_URL` (backend only)
   - `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_KEY`
   - `ADMIN_API_KEY`, `SESSION_SECRET_KEY`
3. *Full local run, ingestion, testing, and deployment instructions:*

### Run Locally (Backend + Frontend)
```powershell
# 1. Start FastAPI Backend (http://127.0.0.1:8000)
.\.venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000

# 2. Start Next.js Frontend (http://localhost:3000)
cd frontend; npm run dev
```

### Offline Verification (Zero Gemini API Spend)
```powershell
# Unit & integration tests (43 tests)
$env:PYTHONPATH="backend"; .\.venv\Scripts\python.exe -m pytest backend/tests -v

# Deterministic offline evaluation harness
.\.venv\Scripts\python.exe backend/evals/run_offline_evals.py

# KB ingestion dry-run cost estimate
.\.venv\Scripts\python.exe scripts/ingest_kb.py --dry-run
```

### Deployment
- **Backend (Render):** configured in [render.yaml](./render.yaml) (set secret env vars in Render dashboard).
- **Frontend (Vercel):** configured in [frontend/vercel.json](./frontend/vercel.json) (set `NEXT_PUBLIC_API_BASE_URL`).
- **Database (Supabase PostgreSQL):** apply [backend/migrations/001_initial_schema.sql](./backend/migrations/001_initial_schema.sql).

---

## Security Notes

- All API keys, MCP endpoints, and database credentials stay strictly in backend environment variables (`.env` is git-ignored).
- Only read-only MCP job search tools (`search_jobs_by_keyword`, `search_jobs_by_resume`) are permitted; `post_job` is explicitly blocked.
- Resumes are parsed locally to minimise PII sent to the competition Gemini gateway.
- Admin analytics endpoints require backend authentication.

---

## Git Branching

`main` (stable) ← `develop` (integration) ← `feature/*` branches for each module. See [AGENTS.md](./AGENTS.md) for the full branch list and workflow rules.
