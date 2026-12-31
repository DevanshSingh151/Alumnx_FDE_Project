# Deployment Guide — Alumnx Connect AI

Production architecture:
- **Frontend:** Vercel (`frontend/`, Next.js + TypeScript + Tailwind + Recharts)
- **Backend:** Render (`backend/`, FastAPI + LangGraph + ChromaDB + SQLAlchemy)
- **Database:** Supabase PostgreSQL (`backend/migrations/001_initial_schema.sql`)

---

## 1. Supabase PostgreSQL Setup
1. Open your Supabase project → **SQL Editor**.
2. Run [001_initial_schema.sql](../backend/migrations/001_initial_schema.sql) to create all 14 tables, constraints, and indexes.
3. Copy your PostgreSQL connection string from **Project Settings → Database → Connection String (URI)**.
   - **Important:** Remove the square brackets `[` and `]` around `[YOUR-PASSWORD]`.
   - URL-encode any special characters in the password (`@` → `%40`, `#` → `%23`, `/` → `%2F`).
   - Backend auto-normalizes `postgres://` and `postgresql://` to `postgresql+psycopg://`.

---

## 2. Backend Deployment (Render)
1. Push your `develop` (or `main`) branch to GitHub.
2. In Render, choose **New → Blueprint** and select this repository — Render reads [render.yaml](../render.yaml) automatically.
3. Set these **secret** environment variables in Render Dashboard (`sync: false` in `render.yaml`):
   - `GEMINI_FDE_TALENT_HUNT_KEY`
   - `ALUMNX_MCP_URL`
   - `DATABASE_URL` (your cleaned Supabase URI)
   - `ADMIN_API_KEY` (generate via `python -c "import secrets; print(secrets.token_urlsafe(32))"`)
   - `SESSION_SECRET_KEY` (generate another random secret)
   - `ALLOWED_ORIGINS` (your Vercel URL, e.g. `https://alumnx-connect-ai.vercel.app`)
   - `ALUMNX_KB_DOC_URL` (official Google Doc URL)
4. Verify health after deploy: `GET https://<your-render-url>/api/v1/health`.
5. Populate ChromaDB on Render (from Shell or pre-build/startup job):
   ```bash
   python ../scripts/ingest_kb.py --dry-run   # confirm cost first (~$0.0012)
   python ../scripts/ingest_kb.py
   ```
   *(For persistence across Render restarts, attach a small Render Disk mounted at `/opt/render/project/src/backend/data` or run `scripts/ingest_kb.py` in a controlled one-shot job.)*

---

## 3. Frontend Deployment (Vercel)
1. In Vercel, click **Add New → Project** and import this GitHub repository.
2. Set **Root Directory** to `frontend` (Vercel reads [vercel.json](../frontend/vercel.json)).
3. Add **one** public environment variable:
   - `NEXT_PUBLIC_API_BASE_URL=https://<your-render-url>/api/v1`
   - **Never** add `GEMINI_FDE_TALENT_HUNT_KEY`, `ALUMNX_MCP_URL`, `DATABASE_URL`, or `ADMIN_API_KEY` to Vercel!
4. Deploy. Open the live Vercel URL and test:
   - Greeting (`hi` — 0 Gemini tokens)
   - Official KB question (grounded citations returned)
   - PDF/DOCX resume upload + job match cards
   - Explicit feedback + `/admin` analytics dashboard (unlock with `ADMIN_API_KEY`)

---

## 4. Pre-Deploy Security & Verification Checklist
- [ ] All backend unit tests pass (`pytest backend/tests -v`)
- [ ] Offline eval harness passes 100% (`python backend/evals/run_offline_evals.py`)
- [ ] `npm run build` in `frontend/` succeeds cleanly on patched Next.js 15
- [ ] `.env`, `.env.local`, `.env.txt`, `*.db`, and `chroma_db/` are **not** committed to Git
- [ ] `post_job` remains hard-blocked in `backend/app/tools/alumnx_mcp.py`
- [ ] `ALLOWED_ORIGINS` in Render matches your exact Vercel origin (no trailing slash)
