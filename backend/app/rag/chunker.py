"""Heading-aware, deterministic chunker for Alumnx Knowledge Base documents."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.services.gemini_client import estimate_tokens

# Defaults tuned for gemini-embedding-001 (~2,048 token limit per text):
# 4,800 chars ~= 1,200 tokens, leaving safe headroom below the model limit.
DEFAULT_TARGET_CHARS = 4800
DEFAULT_OVERLAP_CHARS = 600
MIN_CHUNK_CHARS = 120

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^(?:\d+(?:\.\d+)*[.)]\s+)([A-Z][^\n]{2,90})$")
_UPPERCASE_HEADING_RE = re.compile(r"^[A-Z][A-Z0-9 &/,:'\"()\-]{3,80}$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class KBChunk:
    """Single heading-aware knowledge base chunk with deterministic metadata."""

    chunk_id: str
    document_name: str
    section_title: str
    source: str
    text: str
    chunk_index: int
    char_count: int
    approx_tokens: int
    content_hash: str

    def to_metadata(self) -> dict[str, str | int]:
        """Return ChromaDB-compatible flat metadata dict."""
        return {
            "chunk_id": self.chunk_id,
            "document_name": self.document_name,
            "section_title": self.section_title,
            "source": self.source,
            "chunk_index": self.chunk_index,
            "char_count": self.char_count,
            "approx_tokens": self.approx_tokens,
            "content_hash": self.content_hash,
        }


def _slugify(value: str, max_len: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return (slug[:max_len].strip("-") or "kb")


def _sha256_short(text: str, length: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _detect_heading(line: str) -> tuple[int, str] | None:
    """Detect Markdown, numbered, or uppercase section headings.

    Returns (level, cleaned_title) or None if the line is body prose.
    """
    stripped = line.strip()
    if not stripped or len(stripped) > 120:
        return None

    md_match = _MD_HEADING_RE.match(stripped)
    if md_match:
        level = len(md_match.group(1))
        title = md_match.group(2).strip()
        return (level, title) if title else None

    if stripped.endswith((".", "?", ";", ",")):
        return None

    numbered_match = _NUMBERED_HEADING_RE.match(stripped)
    if numbered_match and len(stripped.split()) <= 12:
        return (2, stripped)

    if _UPPERCASE_HEADING_RE.match(stripped) and any(ch.isalpha() for ch in stripped):
        # Avoid flagging short acronyms or all-caps URLs/codes with no spaces
        words = stripped.split()
        if 1 <= len(words) <= 10 and "://" not in stripped:
            return (1, stripped.title())

    return None


def _split_into_sections(text: str, default_title: str = "General") -> list[tuple[str, str]]:
    """Split normalized document text into (section_breadcrumb, body_text) pairs."""
    sections: list[tuple[str, str]] = []
    heading_stack: list[tuple[int, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            title = " > ".join(h for _, h in heading_stack) if heading_stack else default_title
            sections.append((title, body))
        buffer.clear()

    for raw_line in text.splitlines():
        heading = _detect_heading(raw_line)
        if heading is not None:
            level, title = heading
            flush()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
        else:
            buffer.append(raw_line)

    flush()
    return sections


def _split_oversized_paragraph(paragraph: str, target_chars: int) -> list[str]:
    """Break a single paragraph exceeding target_chars on sentence or hard boundaries."""
    if len(paragraph) <= target_chars:
        return [paragraph]

    sentences = _SENTENCE_SPLIT_RE.split(paragraph)
    pieces: list[str] = []
    current = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > target_chars:
            if current:
                pieces.append(current)
                current = ""
            # Hard-split extraordinarily long unbroken text
            for start in range(0, len(sentence), target_chars):
                pieces.append(sentence[start : start + target_chars].strip())
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= target_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = sentence

    if current:
        pieces.append(current)
    return pieces


def _pack_section_text(
    body: str,
    target_chars: int,
    overlap_chars: int,
) -> list[str]:
    """Pack paragraphs into chunks up to target_chars with tail overlap."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", body) if p.strip()]
    atomic_units: list[str] = []
    for para in paragraphs:
        atomic_units.extend(_split_oversized_paragraph(para, target_chars))

    if not atomic_units:
        return []

    chunks: list[str] = []
    current = ""

    for unit in atomic_units:
        candidate = f"{current}\n\n{unit}" if current else unit
        if len(candidate) <= target_chars:
            current = candidate
            continue

        if current:
            chunks.append(current.strip())
            if overlap_chars > 0:
                tail = current[-overlap_chars:].strip()
                # Prefer starting overlap on a whitespace boundary
                space_idx = tail.find(" ")
                if 0 < space_idx < len(tail) // 2:
                    tail = tail[space_idx + 1 :].strip()
                candidate_with_overlap = f"{tail}\n\n{unit}" if tail else unit
                if len(candidate_with_overlap) <= target_chars:
                    current = candidate_with_overlap
                else:
                    current = unit
            else:
                current = unit
        else:
            current = unit

    if current.strip():
        chunks.append(current.strip())

    return chunks


def chunk_document(
    text: str,
    *,
    document_name: str = "alumnx_kb",
    source: str = "official_alumnx_kb",
    target_chars: int = DEFAULT_TARGET_CHARS,
    overlap_chars: int = DEFAULT_OVERLAP_CHARS,
) -> list[KBChunk]:
    """Deterministically chunk a normalized KB document preserving section headings."""
    if not text or not text.strip():
        return []
    if target_chars < MIN_CHUNK_CHARS:
        raise ValueError(f"target_chars must be >= {MIN_CHUNK_CHARS}, got {target_chars}")
    if overlap_chars < 0 or overlap_chars >= target_chars:
        raise ValueError("overlap_chars must satisfy 0 <= overlap_chars < target_chars")

    sections = _split_into_sections(text)
    doc_slug = _slugify(document_name)
    chunks: list[KBChunk] = []
    chunk_index = 0

    for section_title, body in sections:
        packed_pieces = _pack_section_text(
            body,
            target_chars=target_chars,
            overlap_chars=overlap_chars,
        )
        for piece in packed_pieces:
            chunk_text = f"Section: {section_title}\n\n{piece}"
            content_hash = _sha256_short(chunk_text)
            chunk_id = f"{doc_slug}-{chunk_index:04d}-{content_hash[:8]}"
            chunks.append(
                KBChunk(
                    chunk_id=chunk_id,
                    document_name=document_name,
                    section_title=section_title,
                    source=source,
                    text=chunk_text,
                    chunk_index=chunk_index,
                    char_count=len(chunk_text),
                    approx_tokens=estimate_tokens(chunk_text),
                    content_hash=content_hash,
                )
            )
            chunk_index += 1

    return chunks
