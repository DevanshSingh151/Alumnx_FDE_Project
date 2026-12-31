# ADR-002: Direct `google-genai` Gateway Wrapper & Single LangGraph Orchestrator

- **Status:** Accepted
- **Date:** 2026-12-31
- **Context:** The Alumnx FDE Talent Hunt requires all Gemini requests to pass through the competition custom gateway (`https://fde-talent-hunt-geminikeys.onrender.com`) with strict limits (`₹50 / $0.55` monthly budget, `30 RPM`, `4,096` max output tokens, `200 KB` max request size). Organisers can view all requests and responses.

## Decisions

1. **Direct `google-genai` SDK wrapper (`GeminiGatewayClient`)**
   - Always constructs `genai.Client(api_key=..., http_options={"base_url": settings.gemini_base_url})`.
   - Avoids third-party LangChain wrappers that may silently fall back to the default Google endpoint or hide token usage metadata.
   - Enforces central guards before every call: 200 KB payload cap, `<= 4,096` output token clamp, sliding-window RPM rate limiter, exponential backoff retry on transient errors, and budget threshold warnings/stops.
   - Tracks actual `usage_metadata` tokens when returned; otherwise computes a conservative heuristic and marks `is_estimated=True`.

2. **Model configuration**
   - Default LLM: `gemini-3.5-flash-lite` (user-selected & gateway-recommended).
   - Fallback lower-cost LLM: `gemini-3.1-flash-lite`.
   - Locked embedding model: `gemini-embedding-001` (supports ~2,000-token chunks and batches up to 100 texts per call, minimizing RPM usage).

3. **Single LangGraph orchestrator**
   - One conditional-routing graph manages context loading, safety checks, rules-first intent classification (Gemini fallback only when ambiguous), RAG, resume/MCP/ranking, feedback/sentiment, response validation, and persistence.
   - Avoids unnecessary multi-agent LLM chatter that wastes tokens and latency.

4. **PII minimisation**
   - Local resume parsing and regex PII redaction (`redact_pii`) run before prompts reach the gateway.
