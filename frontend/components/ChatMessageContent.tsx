"use client";

import React from "react";

/**
 * Lightweight, XSS-safe Markdown renderer for chat bubbles.
 * Renders headings, **bold**, *italic*, `code`, bullet lists, and numbered lists
 * using pure React nodes (never dangerouslySetInnerHTML).
 */

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong
          key={`${keyPrefix}-b-${idx}`}
          className="font-bold text-slate-950"
        >
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={`${keyPrefix}-c-${idx}`}
          className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[12px] text-[#075e54]"
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={`${keyPrefix}-i-${idx}`} className="italic text-slate-700">
          {token.slice(1, -1)}
        </em>
      );
    }
    lastIndex = match.index + token.length;
    idx += 1;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

export function ChatMessageContent({
  content,
  isUser = false,
}: {
  content: string;
  isUser?: boolean;
}) {
  if (isUser) {
    return <p className="whitespace-pre-wrap break-words">{content}</p>;
  }

  const lines = content.replace(/\r\n/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Markdown headings (#, ##, ###, ...)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const headingText = headingMatch[2].replace(/\*\*/g, "").trim();
      const sizeClass =
        level === 1
          ? "text-[15px] font-bold text-[#075e54] mt-2 first:mt-0"
          : level === 2
          ? "text-[14px] font-bold text-slate-950 mt-2 first:mt-0"
          : "text-[13px] font-bold text-slate-900 mt-1.5 first:mt-0";
      blocks.push(
        <h3 key={`h-${i}`} className={`${sizeClass} leading-snug`}>
          {headingText}
        </h3>
      );
      i += 1;
      continue;
    }

    // Standalone label heading line ending with ":" (e.g., "Key Highlights:")
    if (
      /^[A-Z][A-Za-z0-9 &/,()'-]{2,60}:$/.test(trimmed) &&
      !trimmed.includes(".")
    ) {
      blocks.push(
        <h4
          key={`lbl-${i}`}
          className="mt-2 first:mt-0 text-[13px] font-bold text-slate-950"
        >
          {trimmed}
        </h4>
      );
      i += 1;
      continue;
    }

    // Bullet list block (- item or * item)
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: React.ReactNode[] = [];
      let startIdx = i;
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        const itemText = lines[i].trim().replace(/^[-*•]\s+/, "");
        items.push(
          <li key={`li-${i}`} className="pl-0.5 leading-relaxed">
            {renderInline(itemText, `ul-${i}`)}
          </li>
        );
        i += 1;
      }
      blocks.push(
        <ul
          key={`ul-${startIdx}`}
          className="my-1 ml-4 list-disc space-y-1 marker:text-[#00a884]"
        >
          {items}
        </ul>
      );
      continue;
    }

    // Numbered list block (1. item)
    if (/^\d+[.)]\s+/.test(trimmed)) {
      const items: React.ReactNode[] = [];
      let startIdx = i;
      while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
        const itemText = lines[i].trim().replace(/^\d+[.)]\s+/, "");
        items.push(
          <li key={`oli-${i}`} className="pl-0.5 leading-relaxed">
            {renderInline(itemText, `ol-${i}`)}
          </li>
        );
        i += 1;
      }
      blocks.push(
        <ol
          key={`ol-${startIdx}`}
          className="my-1 ml-4 list-decimal space-y-1 marker:font-semibold marker:text-[#075e54]"
        >
          {items}
        </ol>
      );
      continue;
    }

    // Regular paragraph (combine consecutive non-special lines)
    const paraLines: string[] = [];
    const startIdx = i;
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^(#{1,4})\s+/.test(lines[i].trim()) &&
      !/^[-*•]\s+/.test(lines[i].trim()) &&
      !/^\d+[.)]\s+/.test(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <p key={`p-${startIdx}`} className="whitespace-pre-wrap break-words leading-relaxed">
        {renderInline(paraLines.join("\n"), `p-${startIdx}`)}
      </p>
    );
  }

  return <div className="space-y-1.5">{blocks}</div>;
}
