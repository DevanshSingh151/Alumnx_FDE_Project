"use client";

import React, { useState } from "react";
import Link from "next/link";
import { ArrowLeft, KeyRound, RefreshCw, ShieldCheck } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fetchAdminAnalytics } from "@/lib/api";
import type { AnalyticsSummary } from "@/types/api";

const HUMAN_COLORS = ["#10b981", "#94a3b8", "#f43f5e"];
const AI_COLORS = ["#0ea5e9", "#94a3b8", "#f97316"];

export default function AdminDashboardPage() {
  const [adminKey, setAdminKey] = useState("");
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [data, setData] = useState<AnalyticsSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAnalytics = async (keyToUse: string) => {
    setLoading(true);
    setError(null);
    try {
      const summary = await fetchAdminAnalytics(keyToUse);
      setData(summary);
      setActiveKey(keyToUse);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authorization failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#f0f2f5] pb-12">
      <header className="bg-[#075e54] px-6 py-4 text-white shadow-sm">
        <div className="mx-auto flex max-w-6xl items-center justify-between">
          <div className="flex items-center gap-3">
            <Link
              href="/"
              className="rounded-lg bg-white/10 p-1.5 transition hover:bg-white/20"
              title="Back to Chat"
            >
              <ArrowLeft className="h-4 w-4" />
            </Link>
            <div>
              <h1 className="text-base font-bold">Admin Analytics Dashboard</h1>
              <p className="text-xs text-emerald-100">
                Scope 3 · Human Feedback vs. Independent AI Sentiment &amp; Cost Ledger
              </p>
            </div>
          </div>

          {activeKey && (
            <button
              onClick={() => loadAnalytics(activeKey)}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-lg bg-white/15 px-3 py-1.5 text-xs font-medium transition hover:bg-white/25"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 pt-6">
        {!data ? (
          <div className="mx-auto mt-10 max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="mb-3 flex items-center gap-2 text-[#075e54]">
              <ShieldCheck className="h-5 w-5" />
              <h2 className="text-sm font-bold">Backend-Protected Admin Access</h2>
            </div>
            <p className="text-xs leading-relaxed text-slate-600">
              Enter your backend <code className="rounded bg-slate-100 px-1">ADMIN_API_KEY</code>.
              It is kept in memory only and verified by FastAPI on every request.
            </p>
            <div className="mt-4 flex gap-2">
              <div className="relative flex-1">
                <KeyRound className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                <input
                  type="password"
                  value={adminKey}
                  onChange={(e) => setAdminKey(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && adminKey.trim()) loadAnalytics(adminKey.trim());
                  }}
                  placeholder="Enter ADMIN_API_KEY"
                  className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm focus:border-[#00a884] focus:outline-none"
                />
              </div>
              <button
                onClick={() => loadAnalytics(adminKey.trim())}
                disabled={loading || !adminKey.trim()}
                className="rounded-lg bg-[#00a884] px-4 py-2 text-xs font-semibold text-white transition hover:bg-[#075e54] disabled:opacity-50"
              >
                {loading ? "Checking…" : "Unlock"}
              </button>
            </div>
            {error && <p className="mt-3 text-xs text-rose-600">{error}</p>}
          </div>
        ) : (
          <div className="space-y-6">
            {/* KPI Strip */}
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
              {[
                { label: "Conversations", value: data.totals.conversations },
                { label: "Messages", value: data.totals.messages },
                { label: "Resumes Parsed", value: data.totals.resumes_parsed },
                { label: "Job Searches", value: data.totals.job_searches },
                {
                  label: "Spend / Budget",
                  value: `$${data.totals.total_cost_usd.toFixed(4)} / $${data.totals.monthly_budget_usd.toFixed(2)}`,
                },
              ].map((kpi) => (
                <div
                  key={kpi.label}
                  className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
                >
                  <p className="text-[11px] font-medium text-slate-500">{kpi.label}</p>
                  <p className="mt-1 text-lg font-bold text-slate-900">{kpi.value}</p>
                </div>
              ))}
            </div>

            {/* Budget Progress */}
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-slate-700">
                  Gemini Competition Budget Usage
                </span>
                <span className="font-bold text-emerald-700">
                  {data.totals.budget_used_pct.toFixed(2)}% used ·{" "}
                  {(data.totals.input_tokens + data.totals.output_tokens).toLocaleString()} total
                  tokens · {data.totals.avg_latency_ms}ms avg latency
                </span>
              </div>
              <div className="mt-2 h-2.5 w-full rounded-full bg-slate-100">
                <div
                  className="h-2.5 rounded-full bg-[#00a884]"
                  style={{ width: `${Math.min(100, data.totals.budget_used_pct)}%` }}
                />
              </div>
            </div>

            {/* Side-by-Side Scope 3 Charts */}
            <div className="grid gap-6 lg:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="mb-3 flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">Explicit Human Feedback</h3>
                    <p className="text-[11px] text-slate-500">
                      User-clicked buttons only ({data.human_feedback.total} total)
                    </p>
                  </div>
                </div>
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.human_feedback.series}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="label" tick={{ fontSize: 12 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                      <Tooltip />
                      <Bar dataKey="count" radius={[6, 6, 0, 0]}>
                        {data.human_feedback.series.map((_, idx) => (
                          <Cell key={idx} fill={HUMAN_COLORS[idx % HUMAN_COLORS.length]} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="mb-3 flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">Independent AI Sentiment</h3>
                    <p className="text-[11px] text-slate-500">
                      Text-only evaluation ({data.ai_sentiment.total} total · avg conf{" "}
                      {Math.round(data.ai_sentiment.avg_confidence * 100)}%)
                    </p>
                  </div>
                </div>
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.ai_sentiment.series}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="label" tick={{ fontSize: 12 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                      <Tooltip />
                      <Bar dataKey="count" radius={[6, 6, 0, 0]}>
                        {data.ai_sentiment.series.map((_, idx) => (
                          <Cell key={idx} fill={AI_COLORS[idx % AI_COLORS.length]} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>

            {/* Question Categories & Stage Ledger */}
            <div className="grid gap-6 lg:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <h3 className="mb-3 text-sm font-bold text-slate-900">Question Categories</h3>
                {data.question_categories.length === 0 ? (
                  <p className="text-xs text-slate-400">No user questions recorded yet.</p>
                ) : (
                  <div className="h-56 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={data.question_categories} layout="vertical">
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11 }} />
                        <YAxis dataKey="category" type="category" width={95} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Bar dataKey="count" fill="#075e54" radius={[0, 6, 6, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <h3 className="mb-3 text-sm font-bold text-slate-900">Token &amp; Cost by Stage</h3>
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-slate-500">
                        <th className="py-2 pr-2">Stage</th>
                        <th className="py-2 pr-2">Calls</th>
                        <th className="py-2 pr-2">Tokens</th>
                        <th className="py-2 pr-2">Cost (USD)</th>
                        <th className="py-2">Latency</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {data.usage_by_stage.map((s) => (
                        <tr key={s.stage}>
                          <td className="py-2 pr-2 font-mono text-[11px]">{s.stage}</td>
                          <td className="py-2 pr-2">{s.calls}</td>
                          <td className="py-2 pr-2">{s.input_tokens + s.output_tokens}</td>
                          <td className="py-2 pr-2">${s.estimated_cost_usd.toFixed(6)}</td>
                          <td className="py-2">{s.avg_latency_ms}ms</td>
                        </tr>
                      ))}
                      {data.usage_by_stage.length === 0 && (
                        <tr>
                          <td colSpan={5} className="py-4 text-center text-slate-400">
                            No LLM calls logged yet.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
