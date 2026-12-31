"use client";

import { ExternalLink, MapPin, Building2, CheckCircle2, AlertCircle } from "lucide-react";
import type { JobRecommendationItem } from "@/types/api";

function ScoreBar({ label, value, color }: { label: string; value: number; color: string }) {
  const clamped = Math.max(0, Math.min(100, value));
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-[11px] text-slate-600">
        <span>{label}</span>
        <span className="font-semibold text-slate-800">{Math.round(clamped)}</span>
      </div>
      <div className="h-1.5 w-full rounded-full bg-slate-200">
        <div
          className={`h-1.5 rounded-full ${color}`}
          style={{ width: `${clamped}%` }}
        />
      </div>
    </div>
  );
}

export function JobCard({ item }: { item: JobRecommendationItem }) {
  const { job } = item;
  const badgeColor =
    item.overall_score >= 75
      ? "bg-emerald-100 text-emerald-800 border-emerald-200"
      : item.overall_score >= 50
      ? "bg-amber-100 text-amber-800 border-amber-200"
      : "bg-slate-100 text-slate-700 border-slate-200";

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm transition hover:border-emerald-300">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-[#075e54] text-[11px] font-bold text-white">
              {item.rank_position}
            </span>
            <h4 className="text-sm font-semibold text-slate-900">{job.title}</h4>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
            {job.company && (
              <span className="inline-flex items-center gap-1">
                <Building2 className="h-3.5 w-3.5 text-slate-400" />
                {job.company}
              </span>
            )}
            {job.location && (
              <span className="inline-flex items-center gap-1">
                <MapPin className="h-3.5 w-3.5 text-slate-400" />
                {job.location}
              </span>
            )}
          </div>
        </div>
        <span className={`shrink-0 rounded-full border px-2.5 py-0.5 text-xs font-bold ${badgeColor}`}>
          {Math.round(item.overall_score)}/100
        </span>
      </div>

      <div className="mt-3 grid grid-cols-3 gap-2.5">
        <ScoreBar label="Skill (50%)" value={item.skill_score} color="bg-emerald-500" />
        <ScoreBar label="Exp (30%)" value={item.experience_score} color="bg-sky-500" />
        <ScoreBar label="Qual (20%)" value={item.qualification_score} color="bg-violet-500" />
      </div>

      {(item.matched_skills.length > 0 || item.missing_skills.length > 0) && (
        <div className="mt-3 space-y-1.5">
          {item.matched_skills.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
              {item.matched_skills.slice(0, 6).map((skill) => (
                <span
                  key={skill}
                  className="rounded-md bg-emerald-50 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700"
                >
                  {skill}
                </span>
              ))}
            </div>
          )}
          {item.missing_skills.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <AlertCircle className="h-3.5 w-3.5 text-amber-600" />
              {item.missing_skills.slice(0, 6).map((skill) => (
                <span
                  key={skill}
                  className="rounded-md bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-800"
                >
                  Missing: {skill}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      <p className="mt-2.5 text-xs leading-relaxed text-slate-600">
        {item.improvement_suggestions}
      </p>

      <div className="mt-3 flex justify-end">
        <a
          href={job.job_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#00a884] px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-[#075e54]"
        >
          View Official Listing
          <ExternalLink className="h-3.5 w-3.5" />
        </a>
      </div>
    </div>
  );
}
