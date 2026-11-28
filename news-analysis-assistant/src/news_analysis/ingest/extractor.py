"""Readable article body extraction from fetched HTML using trafilatura."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import trafilatura

from news_analysis.core.exceptions import ExtractionError


@dataclass(frozen=True)
class ExtractedArticle:
    """Extracted article text and metadata."""

    text: str
    title: str | None = None
    author: str | None = None
    published_at: str | None = None
    language: str | None = None
    sitename: str | None = None


def _get_field(result: Any, name: str) -> str | None:
    if isinstance(result, dict):
        value = result.get(name)
    else:
        value = getattr(result, name, None)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


MIN_EXTRACTED_CHARS = 80
MIN_EXTRACTED_WORDS = 15


def extract_article_from_html(
    raw_html: str,
    *,
    url: str | None = None,
    min_chars: int = MIN_EXTRACTED_CHARS,
    min_words: int = MIN_EXTRACTED_WORDS,
) -> ExtractedArticle:
    """Extract readable body text and metadata from HTML.

    Raises ExtractionError if no readable article body can be extracted.
    """
    if not raw_html or not raw_html.strip():
        raise ExtractionError("Cannot extract article text from empty HTML.")

    try:
        result = trafilatura.bare_extraction(
            raw_html,
            url=url,
            include_comments=False,
            include_tables=False,
            with_metadata=True,
        )
    except Exception as exc:  # pragma: no cover - defensive wrap around parser errors
        raise ExtractionError(f"HTML extraction failed: {exc}") from exc

    if result is None:
        raise ExtractionError(
            "Could not extract readable article body from the fetched page. "
            "Try pasting the article text manually."
        )

    body_text = _get_field(result, "text")
    if not body_text:
        raise ExtractionError(
            "Fetched HTML contained no readable article body. "
            "Try pasting the article text manually."
        )

    word_count = len(body_text.split())
    if len(body_text) < min_chars or word_count < min_words:
        raise ExtractionError(
            f"Extracted text is too short ({word_count} words, {len(body_text)} chars) "
            "to be a readable article body. The page may be paywalled, JS-rendered, "
            "or navigation-only; try pasting the article text manually."
        )

    return ExtractedArticle(
        text=body_text,
        title=_get_field(result, "title"),
        author=_get_field(result, "author"),
        published_at=_get_field(result, "date"),
        language=_get_field(result, "language"),
        sitename=_get_field(result, "sitename"),
    )
