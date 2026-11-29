from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

import pymupdf as fitz


MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PDF_PAGES = 20
SourceType = Literal["text", "eml", "pdf"]


class IntakeError(Exception):
    code = "INTAKE_ERROR"


class UnsupportedInput(IntakeError):
    code = "UNSUPPORTED_INPUT"


class MalformedInput(IntakeError):
    code = "MALFORMED_INPUT"


class OversizedInput(IntakeError):
    code = "OVERSIZED_INPUT"


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    source_type: SourceType
    page_count: int = 0
    truncated: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.lower() in {"script", "style", "head"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "head"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        return " ".join(self.parts)


def content_sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\u00a0", " ")
    normalized = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", normalized)
    return normalized.strip()


def _finalize(text: str, source_type: SourceType, max_chars: int, page_count: int = 0) -> ParsedDocument:
    normalized = normalize_text(text)
    truncated = len(normalized) > max_chars
    if truncated:
        normalized = normalized[:max_chars]
    warnings: list[str] = []
    if truncated:
        warnings.append("text_truncated")
    if not normalized:
        raise MalformedInput("document contains no usable text")
    return ParsedDocument(
        text=normalized,
        source_type=source_type,
        page_count=page_count,
        truncated=truncated,
        warnings=tuple(warnings),
    )


def parse_text(text: str, max_chars: int) -> ParsedDocument:
    return _finalize(text, "text", max_chars)


def parse_eml(raw: bytes, max_chars: int) -> ParsedDocument:
    if len(raw) > MAX_FILE_BYTES:
        raise OversizedInput("message exceeds 2 MB")
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception as exc:
        raise MalformedInput("could not parse .eml message") from exc

    parts: list[str] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        content = part.get_content()
        if not isinstance(content, str):
            continue
        if content_type == "text/html":
            extractor = _HTMLTextExtractor()
            extractor.feed(content)
            parts.append(extractor.text())
        else:
            parts.append(content)

    subject = str(message.get("Subject", ""))
    sender = str(message.get("From", ""))
    header = "\n".join(filter(None, [f"Subject: {subject}" if subject else "", f"From: {sender}" if sender else ""]))
    body = "\n\n".join(part for part in parts if part.strip())
    return _finalize(f"{header}\n\n{body}".strip(), "eml", max_chars)


def parse_pdf(raw: bytes, max_chars: int) -> ParsedDocument:
    if len(raw) > MAX_FILE_BYTES:
        raise OversizedInput("PDF exceeds 2 MB")
    if not raw.startswith(b"%PDF-"):
        raise MalformedInput("PDF header missing")

    document = None
    try:
        document = fitz.open(stream=raw, filetype="pdf")
        if document.needs_pass:
            raise UnsupportedInput("encrypted PDFs are unsupported")
        if document.page_count > MAX_PDF_PAGES:
            raise UnsupportedInput(f"PDF exceeds {MAX_PDF_PAGES} pages")
        pages = [page.get_text("text") for page in document]
    except UnsupportedInput:
        raise
    except Exception as exc:
        raise MalformedInput("could not parse text PDF") from exc
    finally:
        if document is not None:
            document.close()

    text = "\n".join(pages)
    if not text.strip():
        raise UnsupportedInput("scanned or image-only PDFs are unsupported in Phase 1")
    return _finalize(text, "pdf", max_chars, page_count=len(pages))


def parse_document(
    *,
    source_type: SourceType,
    text: str | None = None,
    raw: bytes | None = None,
    max_chars: int,
) -> ParsedDocument:
    if source_type == "text":
        if text is None:
            if raw is None:
                raise MalformedInput("text input is empty")
            text = raw.decode("utf-8", errors="replace")
        return parse_text(text, max_chars)
    if raw is None:
        raise MalformedInput("binary input is empty")
    if source_type == "eml":
        return parse_eml(raw, max_chars)
    return parse_pdf(raw, max_chars)


def parse_file(path: str | Path, max_chars: int) -> ParsedDocument:
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix not in {".txt", ".eml", ".pdf"}:
        raise UnsupportedInput(f"unsupported file extension: {suffix or '<none>'}")
    raw = file_path.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise OversizedInput("file exceeds 2 MB")
    if suffix == ".txt":
        return parse_document(source_type="text", raw=raw, max_chars=max_chars)
    if suffix == ".eml":
        return parse_document(source_type="eml", raw=raw, max_chars=max_chars)
    return parse_document(source_type="pdf", raw=raw, max_chars=max_chars)
