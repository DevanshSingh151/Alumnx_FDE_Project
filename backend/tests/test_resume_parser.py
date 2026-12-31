"""Deterministic offline unit tests for local PDF/DOCX resume parsing."""

from __future__ import annotations

import io
from pathlib import Path

import docx
import pymupdf
import pytest

from app.tools.resume_parser import (
    PARSER_VERSION,
    ResumeParseError,
    ResumeValidationError,
    parse_resume_bytes,
    parse_resume_file,
    parse_resume_text,
    validate_resume_bytes,
)

SAMPLE_RESUME_TEXT = """Priya Sharma
priya.sharma@example.com | +91-9876543210

Summary
Applied AI engineer with strong production experience building RAG and FastAPI backends.

Skills
Python, FastAPI, PostgreSQL, Docker, LangGraph, RAG, ChromaDB, Next.js, TypeScript, C++, CI/CD

Experience
AI Engineer | Acme Labs | Jan 2023 - Dec 2025
- Built grounded RAG assistant with ChromaDB and Gemini.
- Reduced API latency by 35% using async FastAPI services.

Data Analyst Intern | Beta Corp | Jun 2022 - Dec 2022
- Designed SQL dashboards and Python ETL pipelines.

Education
B.Tech in Computer Science | IIT Example | 2022

Projects
Alumnx Connect: Built a LangGraph career assistant using Python, FastAPI, and React.
- Added automated pytest evaluation harness.

Certifications
AWS Certified Cloud Practitioner
"""


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), text, fontsize=10)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _make_docx_bytes(text: str, include_table_skill: str | None = None) -> bytes:
    document = docx.Document()
    for line in text.splitlines():
        document.add_paragraph(line)
    if include_table_skill:
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Bonus Tool"
        table.cell(0, 1).text = include_table_skill
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def test_parse_pdf_resume_extracts_profile_and_redacts_pii():
    pdf_bytes = _make_pdf_bytes(SAMPLE_RESUME_TEXT)
    result = parse_resume_bytes("../uploads/priya_resume.pdf", pdf_bytes)

    assert result.metadata.filename == "priya_resume.pdf"
    assert result.metadata.file_type == "pdf"
    assert result.metadata.file_size_bytes == len(pdf_bytes)
    assert len(result.metadata.sha256_hash) == 64
    assert result.metadata.parse_status == "parsed"
    assert result.page_count == 1
    assert result.char_count > 100

    profile = result.profile
    assert profile.parser_version == PARSER_VERSION
    assert profile.extraction_confidence >= 0.85
    for expected_skill in ("Python", "FastAPI", "PostgreSQL", "Docker", "LangGraph", "RAG", "C++", "CI/CD"):
        assert expected_skill in profile.skills

    assert len(profile.experience) == 2
    assert profile.experience[0].title == "AI Engineer"
    assert profile.experience[0].company == "Acme Labs"
    assert profile.total_years_experience is not None
    assert 3.0 <= profile.total_years_experience <= 4.0

    assert len(profile.education) == 1
    assert "B.Tech" in profile.education[0].degree
    assert profile.education[0].year == 2022

    assert len(profile.projects) == 1
    assert profile.projects[0].name == "Alumnx Connect"
    assert "Pytest" in profile.projects[0].technologies

    assert profile.certifications == ["AWS Certified Cloud Practitioner"]

    # Ensure zero PII leaks into safe summary or structured profile
    summary = profile.to_safe_summary()
    assert "priya.sharma@example.com" not in summary
    assert "9876543210" not in summary
    assert "Skills:" in summary
    assert "Experience:" in summary


def test_parse_docx_resume_reads_paragraphs_and_tables():
    docx_bytes = _make_docx_bytes(SAMPLE_RESUME_TEXT, include_table_skill="Kubernetes")
    result = parse_resume_bytes("candidate.docx", docx_bytes)

    assert result.metadata.file_type == "docx"
    assert "Kubernetes" in result.profile.skills
    assert "Python" in result.profile.skills
    assert "FastAPI" in result.profile.skills
    assert result.profile.education[0].year == 2022
    assert "priya.sharma@example.com" not in result.profile.to_safe_summary()


def test_parse_resume_file_from_disk(tmp_path: Path):
    pdf_path = tmp_path / "disk_resume.pdf"
    pdf_path.write_bytes(_make_pdf_bytes(SAMPLE_RESUME_TEXT))
    result = parse_resume_file(pdf_path)
    assert result.metadata.filename == "disk_resume.pdf"
    assert "Python" in result.profile.skills


def test_parse_resume_text_merges_overlapping_experience_and_explicit_years():
    overlapping = """Experience
Backend Engineer | Co A | 2021 - 2024
Mentor | Co B | 2022 - 2023
"""
    profile_overlap = parse_resume_text(overlapping)
    assert profile_overlap.total_years_experience is not None
    # Inclusive Jan 2021-Dec 2024 = 4.0 years; 2022-2023 overlaps inside it (not 6.0)
    assert profile_overlap.total_years_experience == 4.0

    explicit_only = "Summary\nSenior developer with 5.5 years of experience in Python and AWS.\n"
    profile_explicit = parse_resume_text(explicit_only)
    assert profile_explicit.total_years_experience == 5.5
    assert "Python" in profile_explicit.skills
    assert "AWS" in profile_explicit.skills


def test_validate_resume_bytes_rejects_bad_types_headers_and_sizes():
    with pytest.raises(ResumeValidationError, match="Unsupported file type"):
        validate_resume_bytes("notes.txt", b"hello")

    with pytest.raises(ResumeValidationError, match="empty"):
        validate_resume_bytes("empty.pdf", b"")

    with pytest.raises(ResumeValidationError, match="exceeds maximum limit"):
        validate_resume_bytes("big.pdf", b"%PDF-1.4" + b"x" * 2048, max_bytes=1024)

    with pytest.raises(ResumeValidationError, match="valid PDF header"):
        validate_resume_bytes("fake.pdf", b"not really a pdf")

    with pytest.raises(ResumeValidationError, match="valid DOCX archive header"):
        validate_resume_bytes("fake.docx", b"not a zip archive")


def test_parse_empty_pdf_raises_parse_error():
    doc = pymupdf.open()
    doc.new_page()
    blank_pdf = doc.tobytes()
    doc.close()

    with pytest.raises(ResumeParseError, match="No readable text"):
        parse_resume_bytes("blank.pdf", blank_pdf)


def test_parse_corrupt_docx_raises_parse_error():
    with pytest.raises(ResumeParseError, match="Failed to parse DOCX"):
        parse_resume_bytes("corrupt.docx", b"PK\x03\x04corruptedbytes")
