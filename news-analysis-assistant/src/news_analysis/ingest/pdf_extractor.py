"""Readable text extraction from text-based PDF uploads using pypdf (no OCR)."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from news_analysis.core.exceptions import ExtractionError
from news_analysis.ingest.extractor import MIN_EXTRACTED_CHARS, MIN_EXTRACTED_WORDS


@dataclass(frozen=True)
class ExtractedPdfArticle:
    """Extracted text, metadata, and file provenance from an uploaded PDF."""

    text: str
    filename: str
    raw_file_hash: str
    page_count: int
    title: str | None = None
    author: str | None = None


def sanitize_pdf_filename(filename: str | None) -> str:
    """Return a clean basename for uploaded PDF provenance without path components."""
    raw = (filename or "").replace("\\", "/").strip()
    base = Path(raw).name.strip() if raw else ""
    return base or "uploaded.pdf"


def _clean_metadata_value(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _extract_page_text(page: object) -> str:
    """Extract readable text from a pypdf page, preferring layout mode to preserve paragraph gaps."""
    try:
        text = page.extract_text(extraction_mode="layout")  # type: ignore[attr-defined]
        if text and text.strip():
            return text
    except Exception:
        pass

    fallback = page.extract_text()  # type: ignore[attr-defined]
    return fallback or ""


def extract_article_from_pdf(
    pdf_bytes: bytes,
    *,
    filename: str | None = None,
    min_chars: int = MIN_EXTRACTED_CHARS,
    min_words: int = MIN_EXTRACTED_WORDS,
) -> ExtractedPdfArticle:
    """Extract readable text from a text-based PDF using pypdf.

    Raises ExtractionError for empty, invalid/corrupt, encrypted, or image-only/no-text PDFs.
    OCR is intentionally not performed in v1.
    """
    if not pdf_bytes:
        raise ExtractionError("Uploaded PDF file is empty.")

    safe_filename = sanitize_pdf_filename(filename)
    raw_file_hash = hashlib.sha256(pdf_bytes).hexdigest()

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except (PdfReadError, Exception) as exc:
        raise ExtractionError(
            f"Uploaded file '{safe_filename}' is not a valid readable PDF: {exc}"
        ) from exc

    if reader.is_encrypted:
        raise ExtractionError(
            f"Uploaded PDF '{safe_filename}' is password-protected/encrypted and cannot be extracted."
        )

    page_count = len(reader.pages)
    if page_count == 0:
        raise ExtractionError(f"Uploaded PDF '{safe_filename}' contains no pages.")

    page_chunks: list[str] = []
    for page in reader.pages:
        try:
            page_text = _extract_page_text(page).strip()
        except Exception as exc:
            raise ExtractionError(
                f"Failed to extract text from PDF '{safe_filename}': {exc}"
            ) from exc
        if page_text:
            page_chunks.append(page_text)

    combined_text = "\n\n".join(page_chunks).strip()
    if not combined_text:
        raise ExtractionError(
            f"Uploaded PDF '{safe_filename}' contains no extractable text "
            "(it may be a scanned image-only PDF; OCR is not enabled). "
            "Try pasting the article text manually."
        )

    word_count = len(combined_text.split())
    if len(combined_text) < min_chars or word_count < min_words:
        raise ExtractionError(
            f"Extracted text from PDF '{safe_filename}' is too short "
            f"({word_count} words, {len(combined_text)} chars) to be a readable article body "
            "(the PDF may be image-only or contain only headers; OCR is not enabled)."
        )

    metadata = reader.metadata
    pdf_title = _clean_metadata_value(getattr(metadata, "title", None)) if metadata else None
    pdf_author = _clean_metadata_value(getattr(metadata, "author", None)) if metadata else None

    return ExtractedPdfArticle(
        text=combined_text,
        filename=safe_filename,
        raw_file_hash=raw_file_hash,
        page_count=page_count,
        title=pdf_title,
        author=pdf_author,
    )
