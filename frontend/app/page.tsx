"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  BarChart3,
  FileText,
  Frown,
  Meh,
  MessageSquarePlus,
  Paperclip,
  Send,
  Smile,
  Sparkles,
  BookOpen,
} from "lucide-react";
import { ChatMessageContent } from "@/components/ChatMessageContent";
import { JobCard } from "@/components/JobCard";
import {
  fetchConversationDetail,
  fetchConversations,
  sendChatMessage,
  submitHumanFeedback,
  uploadResumeFile,
} from "@/lib/api";
import type {
  CitationItem,
  ConversationSummary,
  ConversationTotals,
  HumanFeedbackValue,
  JobRecommendationItem,
} from "@/types/api";

interface UIMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  intent?: string | null;
  citations?: CitationItem[];
  jobs?: JobRecommendationItem[];
  tokens?: number;
  costUsd?: number;
  latencyMs?: number | null;
  feedbackSubmitted?: HumanFeedbackValue;
  feedbackNote?: string;
}

const WELCOME_SUGGESTIONS = [
  "What programs does Alumnx AI Labs offer?",
  "Tell me about the FDE Talent Hunt process",
  "Find Python AI Engineer jobs",
  "Match jobs based on my resume",
];

export default function ChatPage() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UIMessage[]>([]);
  const [totals, setTotals] = useState<ConversationTotals>({
    total_input_tokens: 0,
    total_output_tokens: 0,
    total_estimated_cost_usd: 0,
  });
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [resumeBadge, setResumeBadge] = useState<{
    filename: string;
    skills: string[];
    years: number | null;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [commentDrafts, setCommentDrafts] = useState<Record<string, string>>({});
  const [openCommentFor, setOpenCommentFor] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadConversationList = async () => {
    try {
      const list = await fetchConversations();
      setConversations(list);
    } catch {
      // Backend might be warming up
    }
  };

  useEffect(() => {
    loadConversationList();
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const handleSelectConversation = async (id: string) => {
    setError(null);
    try {
      const detail = await fetchConversationDetail(id);
      setActiveConvId(id);
      setTotals({
        total_input_tokens: detail.conversation.total_input_tokens,
        total_output_tokens: detail.conversation.total_output_tokens,
        total_estimated_cost_usd: detail.conversation.total_estimated_cost_usd,
      });
      setMessages(
        detail.messages
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({
            id: m.id,
            role: m.role as "user" | "assistant",
            content: m.content,
            intent: m.intent,
            citations: m.citations || [],
            tokens: m.input_tokens + m.output_tokens,
            costUsd: m.estimated_cost_usd,
            latencyMs: m.latency_ms,
          }))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversation.");
    }
  };

  const handleNewChat = () => {
    setActiveConvId(null);
    setMessages([]);
    setResumeBadge(null);
    setTotals({
      total_input_tokens: 0,
      total_output_tokens: 0,
      total_estimated_cost_usd: 0,
    });
    setError(null);
  };

  const handleSend = async (presetText?: string) => {
    const text = (presetText ?? input).trim();
    if (!text || sending) return;
    setError(null);
    if (!presetText) setInput("");

    const tempUserId = `tmp-u-${Date.now()}`;
    setMessages((prev) => [...prev, { id: tempUserId, role: "user", content: text }]);
    setSending(true);

    try {
      const res = await sendChatMessage({
        message: text,
        conversationId: activeConvId,
      });
      setActiveConvId(res.conversation_id);
      setTotals(res.conversation_totals);
      setMessages((prev) => [
        ...prev,
        {
          id: res.message_id,
          role: "assistant",
          content: res.response,
          intent: res.intent,
          citations: res.citations,
          jobs: res.job_recommendations,
          tokens: res.usage.total_tokens,
          costUsd: res.usage.estimated_cost_usd,
          latencyMs: res.usage.latency_ms,
        },
      ]);
      loadConversationList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send message.");
    } finally {
      setSending(false);
    }
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    setUploading(true);
    setError(null);
    try {
      const res = await uploadResumeFile({
        file,
        conversationId: activeConvId,
      });
      setActiveConvId(res.conversation_id);
      setResumeBadge({
        filename: res.metadata.filename,
        skills: res.profile.skills,
        years: res.profile.total_years_experience,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: `resume-${res.resume_id}`,
          role: "assistant",
          content: `Parsed **${res.metadata.filename}** locally (zero raw upload sent to Gemini).\n\nDetected **${res.profile.skills.length} skills**: ${res.profile.skills.slice(0, 12).join(", ") || "none yet"}.\n\nAsk *"Match jobs based on my resume"* to get deterministic 50/30/20 ranked openings!`,
        },
      ]);
      loadConversationList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to parse resume.");
    } finally {
      setUploading(false);
    }
  };

  const handleFeedback = async (msg: UIMessage, value: HumanFeedbackValue) => {
    if (!activeConvId || msg.id.startsWith("resume-") || msg.id.startsWith("tmp-")) return;
    const comment = commentDrafts[msg.id]?.trim();
    try {
      const res = await submitHumanFeedback({
        conversationId: activeConvId,
        messageId: msg.id,
        humanFeedback: value,
        feedbackText: comment,
      });
      setMessages((prev) =>
        prev.map((m) =>
          m.id === msg.id
            ? {
                ...m,
                feedbackSubmitted: value,
                feedbackNote: res.ai_sentiment_evaluation
                  ? `Saved! Independent AI sentiment on comment: ${res.ai_sentiment_evaluation.ai_sentiment} (${Math.round(
                      res.ai_sentiment_evaluation.sentiment_confidence * 100
                    )}%)`
                  : "Thanks — human feedback saved.",
              }
            : m
        )
      );
      setOpenCommentFor(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save feedback.");
    }
  };

  return (
    <div className="flex h-screen overflow-hidden bg-[#f0f2f5]">
      {/* Left Sidebar */}
      <aside className="hidden w-72 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex items-center justify-between bg-[#075e54] px-4 py-3.5 text-white">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-white/15">
              <Sparkles className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-bold leading-tight">Alumnx Connect AI</h1>
              <p className="text-[11px] text-emerald-100">Career &amp; Learning Assistant</p>
            </div>
          </div>
        </div>

        <div className="space-y-2 border-b border-slate-100 p-3">
          <button
            onClick={handleNewChat}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#00a884] px-3 py-2 text-xs font-semibold text-white transition hover:bg-[#075e54]"
          >
            <MessageSquarePlus className="h-4 w-4" />
            New Conversation
          </button>
          <Link
            href="/admin"
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
          >
            <BarChart3 className="h-4 w-4 text-[#075e54]" />
            Admin Analytics
          </Link>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          <p className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
            Recent Chats
          </p>
          {conversations.length === 0 ? (
            <p className="px-2 py-4 text-xs text-slate-400">
              Your conversations will appear here.
            </p>
          ) : (
            <ul className="space-y-1">
              {conversations.map((c) => {
                const active = c.id === activeConvId;
                return (
                  <li key={c.id}>
                    <button
                      onClick={() => handleSelectConversation(c.id)}
                      className={`w-full rounded-lg px-3 py-2 text-left transition ${
                        active ? "bg-emerald-50 text-emerald-950" : "hover:bg-slate-50 text-slate-700"
                      }`}
                    >
                      <p className="truncate text-xs font-medium">
                        {c.title || "Untitled conversation"}
                      </p>
                      <p className="mt-0.5 text-[10px] text-slate-500">
                        {c.total_input_tokens + c.total_output_tokens} toks · $
                        {c.total_estimated_cost_usd.toFixed(5)}
                      </p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="flex flex-1 flex-col">
        {/* Header */}
        <header className="flex items-center justify-between border-b border-slate-200 bg-[#f0f2f5] px-4 py-2.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-[#075e54] text-sm font-bold text-white">
              AX
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">Alumnx Connect AI</h2>
              <p className="flex items-center gap-1.5 text-[11px] text-emerald-700">
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                Grounded RAG · Local Resume · Read-Only Jobs MCP
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {resumeBadge && (
              <span className="hidden items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-emerald-800 sm:inline-flex">
                <FileText className="h-3.5 w-3.5" />
                {resumeBadge.filename} ({resumeBadge.skills.length} skills)
              </span>
            )}
            <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600">
              <span className="font-semibold text-slate-800">
                {totals.total_input_tokens + totals.total_output_tokens}
              </span>{" "}
              toks ·{" "}
              <span className="font-semibold text-emerald-700">
                ${totals.total_estimated_cost_usd.toFixed(5)}
              </span>
            </div>
            <Link
              href="/admin"
              className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-700 md:hidden"
              title="Admin Analytics"
            >
              <BarChart3 className="h-4 w-4" />
            </Link>
          </div>
        </header>

        {/* Message Stream */}
        <section className="wa-wallpaper flex-1 overflow-y-auto px-4 py-5">
          <div className="mx-auto max-w-3xl space-y-4">
            {messages.length === 0 && (
              <div className="rounded-2xl border border-slate-200 bg-white/95 p-6 text-center shadow-sm">
                <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-emerald-100 text-[#075e54]">
                  <Sparkles className="h-6 w-6" />
                </div>
                <h3 className="text-base font-bold text-slate-900">
                  Welcome to Alumnx Connect AI
                </h3>
                <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-slate-600">
                  Ask anything from the official Alumnx Knowledge Base, upload your PDF/DOCX
                  resume locally, or discover deterministically ranked jobs (50% Skill / 30%
                  Experience / 20% Qualification).
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  {WELCOME_SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      onClick={() => handleSend(s)}
                      className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800 transition hover:bg-emerald-100"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => {
              const isUser = msg.role === "user";
              return (
                <div
                  key={msg.id}
                  className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
                >
                  <div
                    className={`max-w-[88%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed shadow-sm ${
                      isUser
                        ? "rounded-tr-sm bg-[#d9fdd3] text-slate-900"
                        : "rounded-tl-sm border border-slate-200 bg-white text-slate-800"
                    }`}
                  >
                    <ChatMessageContent content={msg.content} isUser={isUser} />

                    {!isUser && msg.citations && msg.citations.length > 0 && (
                      <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2">
                        {msg.citations.slice(0, 4).map((c) => (
                          <span
                            key={c.chunk_id}
                            className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600"
                          >
                            <BookOpen className="h-3 w-3 text-[#075e54]" />
                            {c.section_title} ({Math.round(c.score * 100)}%)
                          </span>
                        ))}
                      </div>
                    )}

                    {!isUser && (msg.tokens !== undefined || msg.latencyMs) && (
                      <div className="mt-1.5 flex items-center gap-2 text-[10px] text-slate-400">
                        {msg.intent && <span>{msg.intent}</span>}
                        {msg.tokens !== undefined && <span>{msg.tokens} toks</span>}
                        {msg.costUsd !== undefined && <span>${msg.costUsd.toFixed(6)}</span>}
                        {msg.latencyMs !== undefined && msg.latencyMs !== null && (
                          <span>{msg.latencyMs}ms</span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Ranked Job Cards */}
                  {!isUser && msg.jobs && msg.jobs.length > 0 && (
                    <div className="mt-2 grid w-full max-w-[92%] gap-2.5">
                      {msg.jobs.slice(0, 5).map((item) => (
                        <JobCard key={`${msg.id}-${item.job.mcp_job_id}`} item={item} />
                      ))}
                    </div>
                  )}

                  {/* Explicit Human Feedback Bar (Scope 3) */}
                  {!isUser && !msg.id.startsWith("resume-") && (
                    <div className="mt-1.5 flex flex-col gap-1.5 pl-1">
                      <div className="flex items-center gap-1.5">
                        {(
                          [
                            { val: "happy", label: "Happy", Icon: Smile },
                            { val: "neutral", label: "Neutral", Icon: Meh },
                            { val: "not_happy", label: "Not happy", Icon: Frown },
                          ] as const
                        ).map(({ val, label, Icon }) => {
                          const selected = msg.feedbackSubmitted === val;
                          return (
                            <button
                              key={val}
                              onClick={() => handleFeedback(msg, val)}
                              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition ${
                                selected
                                  ? "border-[#00a884] bg-emerald-50 font-semibold text-emerald-800"
                                  : "border-slate-200 bg-white text-slate-500 hover:bg-slate-50"
                              }`}
                            >
                              <Icon className="h-3 w-3" />
                              {label}
                            </button>
                          );
                        })}
                        <button
                          onClick={() =>
                            setOpenCommentFor((cur) => (cur === msg.id ? null : msg.id))
                          }
                          className="text-[11px] text-slate-500 underline-offset-2 hover:underline"
                        >
                          Add comment
                        </button>
                      </div>

                      {openCommentFor === msg.id && (
                        <input
                          type="text"
                          placeholder="Optional feedback comment (AI sentiment runs independently on this)..."
                          value={commentDrafts[msg.id] || ""}
                          onChange={(e) =>
                            setCommentDrafts((prev) => ({
                              ...prev,
                              [msg.id]: e.target.value,
                            }))
                          }
                          className="w-80 max-w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs focus:border-[#00a884] focus:outline-none"
                        />
                      )}

                      {msg.feedbackNote && (
                        <span className="text-[11px] text-emerald-700">{msg.feedbackNote}</span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}

            {sending && (
              <div className="flex items-start">
                <div className="rounded-2xl rounded-tl-sm border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-500 shadow-sm">
                  Thinking…
                </div>
              </div>
            )}

            <div ref={bottomRef} />
          </div>
        </section>

        {error && (
          <div className="border-t border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

        {/* Composer */}
        <footer className="border-t border-slate-200 bg-[#f0f2f5] px-4 py-3">
          <div className="mx-auto flex max-w-3xl items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.docx"
              onChange={handleFileChange}
              className="hidden"
            />
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              title="Upload PDF or DOCX resume (parsed locally)"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white text-slate-600 shadow-sm transition hover:bg-emerald-50 hover:text-[#075e54] disabled:opacity-50"
            >
              <Paperclip className="h-5 w-5" />
            </button>
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
              placeholder={
                uploading
                  ? "Parsing resume locally…"
                  : "Ask about Alumnx programs, FDE Talent Hunt, or search jobs…"
              }
              className="h-10 flex-1 rounded-full border border-slate-200 bg-white px-4 text-sm text-slate-800 shadow-sm focus:border-[#00a884] focus:outline-none"
            />
            <button
              onClick={() => handleSend()}
              disabled={sending || !input.trim()}
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#00a884] text-white shadow-sm transition hover:bg-[#075e54] disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
            </button>
          </div>
        </footer>
      </main>
    </div>
  );
}
