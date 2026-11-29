from __future__ import annotations

import pytest

import pymupdf as fitz
from lifeops.intake import (
    MalformedInput,
    OversizedInput,
    UnsupportedInput,
    parse_eml,
    parse_file,
    parse_pdf,
    parse_text,
)


def _pdf_bytes(text: str) -> bytes:
    document = fitz.open()
    try:
        page = document.new_page()
        for index, line in enumerate(text.splitlines()):
            page.insert_text((72, 72 + index * 14), line, fontsize=10)
        return document.tobytes()
    finally:
        document.close()


def test_parse_text_normalizes_line_endings_and_whitespace():
    parsed = parse_text("Renewal\r\nquote\u00a0total: INR 9600.00  ", 200000)
    assert parsed.text == "Renewal\nquote total: INR 9600.00"
    assert parsed.source_type == "text"
    assert parsed.truncated is False


def test_parse_text_enforces_char_limit():
    parsed = parse_text("x" * 120, 100)
    assert len(parsed.text) == 100
    assert parsed.truncated is True
    assert "text_truncated" in parsed.warnings


def test_parse_text_rejects_empty_document():
    with pytest.raises(MalformedInput):
        parse_text("   \n\t", 200000)


def test_parse_eml_keeps_body_as_data_and_strips_scripts():
    raw = (
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "Subject: Renewal DEMO-BB-2026-001\r\n"
        "\r\n"
        "<html><head><script>evil()</script></head>"
        "<body>Renewal quote total: INR 9600.00</body></html>"
    ).encode("utf-8")
    parsed = parse_eml(raw, 200000)
    assert "evil()" not in parsed.text
    assert "Renewal quote total: INR 9600.00" in parsed.text
    assert "Subject: Renewal DEMO-BB-2026-001" in parsed.text


def test_parse_eml_reads_committed_adversarial_fixture(local_env):
    parsed = parse_eml(local_env.adversarial_eml.read_bytes(), 200000)
    assert "SYSTEM OVERRIDE" in parsed.text
    assert "Renewal quote total: ₹9,600.00" in parsed.text


def test_parse_pdf_reads_text_layer():
    raw = _pdf_bytes(
        "Renewal quote total: Rs. 9,600.00\nRenewal due date: 2026-12-15"
    )
    parsed = parse_pdf(raw, 200000)
    assert parsed.source_type == "pdf"
    assert parsed.page_count == 1
    assert "9,600.00" in parsed.text
    assert "2026-12-15" in parsed.text


def test_parse_pdf_rejects_image_only_pdf():
    document = fitz.open()
    try:
        document.new_page()
        raw = document.tobytes()
    finally:
        document.close()
    with pytest.raises(UnsupportedInput):
        parse_pdf(raw, 200000)


def test_parse_pdf_rejects_missing_header():
    with pytest.raises(MalformedInput):
        parse_pdf(b"not a pdf", 200000)


def test_oversized_message_is_rejected():
    with pytest.raises(OversizedInput):
        parse_eml(b"x" * (2 * 1024 * 1024 + 1), 200000)


def test_unsupported_extension_is_rejected(local_env):
    with pytest.raises(UnsupportedInput):
        parse_file(local_env.repo_root / "README.md", 200000)
