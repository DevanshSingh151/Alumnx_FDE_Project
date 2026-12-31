-- =============================================================================
-- Alumnx Connect AI — Initial PostgreSQL Schema Migration (Supabase)
-- Version: 001
-- Notes:
--   * Dual-compatible with SQLAlchemy models (backend/app/models/entities.py).
--   * Vectors live in ChromaDB; raw resume files are never persisted here.
--   * human_feedback (feedback table) and ai_sentiment (sentiment_evaluations)
--     are strictly separated.
--   * Run manually against Supabase ONLY after review and approval.
-- =============================================================================

CREATE TABLE IF NOT EXISTS users (
    id VARCHAR(36) PRIMARY KEY,
    external_id VARCHAR(128) NOT NULL UNIQUE,
    role VARCHAR(16) NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    display_label VARCHAR(120),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_users_external_id ON users (external_id);

CREATE TABLE IF NOT EXISTS sessions (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(128) NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_sessions_expires_at ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS conversations (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id VARCHAR(36) REFERENCES sessions(id) ON DELETE SET NULL,
    title VARCHAR(200),
    last_intent VARCHAR(64),
    total_input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_input_tokens >= 0),
    total_output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_output_tokens >= 0),
    total_estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (total_estimated_cost_usd >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_conversations_user_id ON conversations (user_id);
CREATE INDEX IF NOT EXISTS ix_conversations_session_id ON conversations (session_id);
CREATE INDEX IF NOT EXISTS ix_conversations_updated_at ON conversations (updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role VARCHAR(16) NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    intent VARCHAR(64),
    question_category VARCHAR(64),
    citations_json JSONB,
    metadata_json JSONB,
    latency_ms INTEGER,
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (estimated_cost_usd >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_messages_conv_created ON messages (conversation_id, created_at);
CREATE INDEX IF NOT EXISTS ix_messages_question_category ON messages (question_category);

CREATE TABLE IF NOT EXISTS resumes (
    id VARCHAR(36) PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id VARCHAR(36) REFERENCES conversations(id) ON DELETE SET NULL,
    filename VARCHAR(255) NOT NULL,
    file_type VARCHAR(16) NOT NULL CHECK (file_type IN ('pdf', 'docx')),
    file_size_bytes INTEGER NOT NULL CHECK (file_size_bytes >= 0),
    sha256_hash VARCHAR(64) NOT NULL,
    parse_status VARCHAR(16) NOT NULL CHECK (parse_status IN ('parsed', 'failed', 'duplicate')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_resumes_sha256_hash ON resumes (sha256_hash);
CREATE INDEX IF NOT EXISTS ix_resumes_user_id ON resumes (user_id);

CREATE TABLE IF NOT EXISTS candidate_profiles (
    id VARCHAR(36) PRIMARY KEY,
    resume_id VARCHAR(36) NOT NULL UNIQUE REFERENCES resumes(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    skills_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    experience_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    education_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    projects_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    certifications_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    total_years_experience DOUBLE PRECISION,
    extraction_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (extraction_confidence >= 0 AND extraction_confidence <= 1),
    parser_version VARCHAR(32) NOT NULL DEFAULT 'v1',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_candidate_profiles_user_id ON candidate_profiles (user_id);

CREATE TABLE IF NOT EXISTS jobs (
    id VARCHAR(36) PRIMARY KEY,
    mcp_job_id VARCHAR(200) NOT NULL UNIQUE,
    title VARCHAR(255) NOT NULL,
    company VARCHAR(200),
    location VARCHAR(200),
    job_url VARCHAR(1024) NOT NULL,
    description_summary TEXT,
    required_skills_json JSONB,
    min_experience_years DOUBLE PRECISION,
    qualifications_json JSONB,
    source_tool VARCHAR(64) NOT NULL CHECK (source_tool IN ('search_jobs_by_keyword', 'search_jobs_by_resume')),
    fetched_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_jobs_mcp_job_id ON jobs (mcp_job_id);
CREATE INDEX IF NOT EXISTS ix_jobs_company ON jobs (company);

CREATE TABLE IF NOT EXISTS job_searches (
    id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    candidate_profile_id VARCHAR(36) REFERENCES candidate_profiles(id) ON DELETE SET NULL,
    search_tool VARCHAR(64) NOT NULL CHECK (search_tool IN ('search_jobs_by_keyword', 'search_jobs_by_resume')),
    query_params_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    raw_result_count INTEGER NOT NULL DEFAULT 0,
    returned_result_count INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    status VARCHAR(32) NOT NULL DEFAULT 'success',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_job_searches_conversation_id ON job_searches (conversation_id);
CREATE INDEX IF NOT EXISTS ix_job_searches_created_at ON job_searches (created_at DESC);

CREATE TABLE IF NOT EXISTS job_recommendations (
    id VARCHAR(36) PRIMARY KEY,
    job_search_id VARCHAR(36) NOT NULL REFERENCES job_searches(id) ON DELETE CASCADE,
    job_id VARCHAR(36) NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    rank_position INTEGER NOT NULL CHECK (rank_position >= 1),
    overall_score DOUBLE PRECISION NOT NULL CHECK (overall_score >= 0 AND overall_score <= 100),
    skill_score DOUBLE PRECISION NOT NULL CHECK (skill_score >= 0 AND skill_score <= 100),
    experience_score DOUBLE PRECISION NOT NULL CHECK (experience_score >= 0 AND experience_score <= 100),
    qualification_score DOUBLE PRECISION NOT NULL CHECK (qualification_score >= 0 AND qualification_score <= 100),
    missing_skills_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    matched_skills_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    match_explanation TEXT,
    improvement_suggestions TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_job_rec_search_rank ON job_recommendations (job_search_id, rank_position);
CREATE INDEX IF NOT EXISTS ix_job_rec_conversation_id ON job_recommendations (conversation_id);

CREATE TABLE IF NOT EXISTS feedback (
    id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id VARCHAR(36) REFERENCES messages(id) ON DELETE SET NULL,
    human_feedback VARCHAR(16) NOT NULL CHECK (human_feedback IN ('happy', 'neutral', 'not_happy')),
    feedback_text TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_feedback_conversation_id ON feedback (conversation_id);
CREATE INDEX IF NOT EXISTS ix_feedback_human_feedback ON feedback (human_feedback);
CREATE INDEX IF NOT EXISTS ix_feedback_created_at ON feedback (created_at);

CREATE TABLE IF NOT EXISTS sentiment_evaluations (
    id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id VARCHAR(36) REFERENCES messages(id) ON DELETE SET NULL,
    ai_sentiment VARCHAR(16) NOT NULL CHECK (ai_sentiment IN ('positive', 'neutral', 'negative')),
    sentiment_confidence DOUBLE PRECISION NOT NULL CHECK (sentiment_confidence >= 0 AND sentiment_confidence <= 1),
    source_text_snippet VARCHAR(280),
    model_name VARCHAR(64) NOT NULL,
    prompt_version VARCHAR(32) NOT NULL DEFAULT 'v1',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sentiment_conversation_id ON sentiment_evaluations (conversation_id);
CREATE INDEX IF NOT EXISTS ix_sentiment_ai_sentiment ON sentiment_evaluations (ai_sentiment);
CREATE INDEX IF NOT EXISTS ix_sentiment_created_at ON sentiment_evaluations (created_at);

CREATE TABLE IF NOT EXISTS llm_usage (
    id VARCHAR(36) PRIMARY KEY,
    request_id VARCHAR(64) NOT NULL,
    conversation_id VARCHAR(36) REFERENCES conversations(id) ON DELETE SET NULL,
    message_id VARCHAR(36) REFERENCES messages(id) ON DELETE SET NULL,
    stage VARCHAR(64) NOT NULL,
    model_name VARCHAR(64) NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    total_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0 CHECK (estimated_cost_usd >= 0),
    is_estimated BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms INTEGER,
    status VARCHAR(32) NOT NULL DEFAULT 'success',
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_llm_usage_request_id ON llm_usage (request_id);
CREATE INDEX IF NOT EXISTS ix_llm_usage_conversation_id ON llm_usage (conversation_id);
CREATE INDEX IF NOT EXISTS ix_llm_usage_stage ON llm_usage (stage);
CREATE INDEX IF NOT EXISTS ix_llm_usage_created_at ON llm_usage (created_at);

CREATE TABLE IF NOT EXISTS tool_execution_logs (
    id VARCHAR(36) PRIMARY KEY,
    request_id VARCHAR(64) NOT NULL,
    conversation_id VARCHAR(36) REFERENCES conversations(id) ON DELETE SET NULL,
    message_id VARCHAR(36) REFERENCES messages(id) ON DELETE SET NULL,
    tool_name VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('success', 'error', 'blocked', 'timeout')),
    latency_ms INTEGER,
    result_count INTEGER,
    error_type TEXT,
    safe_metadata_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_tool_logs_request_id ON tool_execution_logs (request_id);
CREATE INDEX IF NOT EXISTS ix_tool_logs_tool_name ON tool_execution_logs (tool_name);
CREATE INDEX IF NOT EXISTS ix_tool_logs_status ON tool_execution_logs (status);
CREATE INDEX IF NOT EXISTS ix_tool_logs_created_at ON tool_execution_logs (created_at);

CREATE TABLE IF NOT EXISTS analytics_events (
    id VARCHAR(36) PRIMARY KEY,
    conversation_id VARCHAR(36) REFERENCES conversations(id) ON DELETE SET NULL,
    user_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    event_type VARCHAR(64) NOT NULL,
    category VARCHAR(64),
    payload_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_analytics_events_event_type ON analytics_events (event_type);
CREATE INDEX IF NOT EXISTS ix_analytics_events_created_at ON analytics_events (created_at DESC);

-- Enable Row Level Security (RLS) on all tables.
-- Backend connects using service/postgres role; browser/anon keys have no direct table access.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE resumes ENABLE ROW LEVEL SECURITY;
ALTER TABLE candidate_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_searches ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_recommendations ENABLE ROW LEVEL SECURITY;
ALTER TABLE feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE sentiment_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE llm_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE tool_execution_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE analytics_events ENABLE ROW LEVEL SECURITY;
