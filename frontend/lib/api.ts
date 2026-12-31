import type {
  AnalyticsSummary,
  ChatResponse,
  ConversationSummary,
  HumanFeedbackValue,
  ResumeUploadResponse,
} from "@/types/api";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ||
  "http://127.0.0.1:8000/api/v1";

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) message = String(err.detail);
    } catch {
      // ignore non-json errors
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export async function sendChatMessage(params: {
  message: string;
  conversationId?: string | null;
}): Promise<ChatResponse> {
  const res = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message: params.message,
      conversation_id: params.conversationId || undefined,
    }),
  });
  return handleJson<ChatResponse>(res);
}

export async function fetchConversations(): Promise<ConversationSummary[]> {
  const res = await fetch(`${API_BASE}/conversations`, { cache: "no-store" });
  const data = await handleJson<{ conversations: ConversationSummary[] }>(res);
  return data.conversations;
}

export async function fetchConversationDetail(conversationId: string): Promise<{
  conversation: {
    id: string;
    title: string | null;
    total_input_tokens: number;
    total_output_tokens: number;
    total_estimated_cost_usd: number;
  };
  messages: {
    id: string;
    role: "user" | "assistant" | "system";
    content: string;
    intent: string | null;
    citations: {
      chunk_id: string;
      document_name: string;
      section_title: string;
      source: string;
      score: number;
    }[];
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
    latency_ms: number | null;
  }[];
}> {
  const res = await fetch(`${API_BASE}/conversations/${conversationId}`, {
    cache: "no-store",
  });
  return handleJson(res);
}

export async function uploadResumeFile(params: {
  file: File;
  conversationId?: string | null;
}): Promise<ResumeUploadResponse> {
  const form = new FormData();
  form.append("file", params.file);
  if (params.conversationId) {
    form.append("conversation_id", params.conversationId);
  }
  const res = await fetch(`${API_BASE}/resumes/upload`, {
    method: "POST",
    body: form,
  });
  return handleJson<ResumeUploadResponse>(res);
}

export async function submitHumanFeedback(params: {
  conversationId: string;
  messageId: string;
  humanFeedback: HumanFeedbackValue;
  feedbackText?: string;
}): Promise<{
  feedback_id: string;
  human_feedback: HumanFeedbackValue;
  ai_sentiment_evaluation: {
    ai_sentiment: string;
    sentiment_confidence: number;
    model_name: string;
  } | null;
}> {
  const res = await fetch(`${API_BASE}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      conversation_id: params.conversationId,
      message_id: params.messageId,
      human_feedback: params.humanFeedback,
      feedback_text: params.feedbackText?.trim() || undefined,
    }),
  });
  return handleJson(res);
}

export async function fetchAdminAnalytics(adminKey: string): Promise<AnalyticsSummary> {
  const res = await fetch(`${API_BASE}/admin/analytics/summary`, {
    headers: { "X-Admin-Key": adminKey },
    cache: "no-store",
  });
  return handleJson<AnalyticsSummary>(res);
}
