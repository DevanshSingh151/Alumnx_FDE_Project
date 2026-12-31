export type HumanFeedbackValue = "happy" | "neutral" | "not_happy";

export interface CitationItem {
  chunk_id: string;
  document_name: string;
  section_title: string;
  source: string;
  score: number;
}

export interface NormalizedJob {
  mcp_job_id: string;
  title: string;
  company: string | null;
  location: string | null;
  job_url: string;
  description_summary: string | null;
  required_skills: string[];
  min_experience_years: number | null;
  qualifications: string[];
  source_tool: "search_jobs_by_keyword" | "search_jobs_by_resume";
}

export interface JobRecommendationItem {
  rank_position: number;
  job: NormalizedJob;
  overall_score: number;
  skill_score: number;
  experience_score: number;
  qualification_score: number;
  matched_skills: string[];
  missing_skills: string[];
  match_explanation: string;
  improvement_suggestions: string;
}

export interface UsageInfo {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
}

export interface ConversationTotals {
  total_input_tokens: number;
  total_output_tokens: number;
  total_estimated_cost_usd: number;
}

export interface ChatResponse {
  conversation_id: string;
  message_id: string;
  response: string;
  intent: string;
  question_category: string;
  citations: CitationItem[];
  job_recommendations: JobRecommendationItem[];
  usage: UsageInfo;
  conversation_totals: ConversationTotals;
}

export interface ConversationSummary {
  id: string;
  title: string | null;
  last_intent: string | null;
  total_input_tokens: number;
  total_output_tokens: number;
  total_estimated_cost_usd: number;
  updated_at: string | null;
}

export interface ResumeUploadResponse {
  conversation_id: string;
  resume_id: string;
  candidate_profile_id: string;
  metadata: {
    filename: string;
    file_type: "pdf" | "docx";
    file_size_bytes: number;
    sha256_hash: string;
    parse_status: string;
  };
  profile: {
    skills: string[];
    total_years_experience: number | null;
    extraction_confidence: number;
  };
  safe_summary: string;
  page_count: number;
}

export interface AnalyticsSummary {
  totals: {
    conversations: number;
    messages: number;
    resumes_parsed: number;
    job_searches: number;
    llm_calls: number;
    input_tokens: number;
    output_tokens: number;
    total_cost_usd: number;
    monthly_budget_usd: number;
    budget_used_pct: number;
    avg_latency_ms: number;
  };
  human_feedback: {
    counts: Record<string, number>;
    total: number;
    series: { label: string; key: string; count: number }[];
  };
  ai_sentiment: {
    counts: Record<string, number>;
    total: number;
    avg_confidence: number;
    series: { label: string; key: string; count: number }[];
  };
  question_categories: { category: string; count: number }[];
  usage_by_stage: {
    stage: string;
    calls: number;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
    avg_latency_ms: number;
  }[];
  tool_metrics: {
    tool_name: string;
    status: string;
    count: number;
    avg_latency_ms: number;
  }[];
  recent_conversations: ConversationSummary[];
}
