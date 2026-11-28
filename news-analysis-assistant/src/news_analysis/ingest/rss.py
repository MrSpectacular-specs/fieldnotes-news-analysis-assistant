"""RSS/Atom feed fetching and parsing using feedparser."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
import re
from typing import Any

import feedparser
import httpx

from news_analysis.core.exceptions import InvalidFeedError
from news_analysis.core.retry import RetryPolicy, execute_with_retry, is_retryable_failure
from news_analysis.ingest.extractor import MIN_EXTRACTED_CHARS, MIN_EXTRACTED_WORDS
from news_analysis.ingest.fetcher import fetch_article_html, validate_article_url

_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_INLINE_SPACE_RE = re.compile(r"[ \t]+")
_BLOCK_TAGS = frozenset({"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"})


class _PlainTextExtractor(HTMLParser):
    """Strip HTML markup from RSS summary/content blocks while preserving paragraph boundaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        lines = [_INLINE_SPACE_RE.sub(" ", line).strip() for line in raw.split("\n")]
        joined = "\n".join(lines)
        joined = _MULTI_NEWLINE_RE.sub("\n\n", joined)
        return joined.strip()


def _clean_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = unescape(str(value)).strip()
    return text or None


def _html_to_plain_text(raw_html: str) -> str:
    parser = _PlainTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


def _extract_entry_author(entry: Any) -> str | None:
    direct = _clean_optional_text(entry.get("author"))
    if direct:
        return direct
    authors = entry.get("authors")
    if isinstance(authors, list):
        for item in authors:
            if isinstance(item, dict):
                name = _clean_optional_text(item.get("name"))
                if name:
                    return name
    return None


def _extract_usable_excerpt(
    entry: Any,
    *,
    min_chars: int = MIN_EXTRACTED_CHARS,
    min_words: int = MIN_EXTRACTED_WORDS,
) -> str | None:
    """Return cleaned fallback text from an RSS entry ONLY if it meets minimum readable thresholds."""
    candidates: list[str] = []

    content_list = entry.get("content")
    if isinstance(content_list, list):
        for block in content_list:
            if isinstance(block, dict) and block.get("value"):
                candidates.append(str(block["value"]))

    for key in ("summary", "description"):
        val = entry.get(key)
        if val:
            candidates.append(str(val))

    for candidate in candidates:
        cleaned = _html_to_plain_text(candidate)
        if not cleaned:
            continue
        word_count = len(cleaned.split())
        if len(cleaned) >= min_chars and word_count >= min_words:
            return cleaned

    return None


@dataclass(frozen=True)
class RssFeedItem:
    """Normalized metadata and optional fallback excerpt extracted from one RSS/Atom item."""

    item_index: int
    title: str | None
    url: str | None
    author: str | None
    published_at: str | None
    guid: str | None
    excerpt_text: str | None


@dataclass(frozen=True)
class ParsedRssFeed:
    """Parsed RSS/Atom feed metadata and ordered items."""

    feed_url: str
    final_url: str
    title: str | None
    items: list[RssFeedItem]


def parse_rss_feed_bytes(
    raw_bytes: bytes,
    *,
    feed_url: str,
    final_url: str | None = None,
) -> ParsedRssFeed:
    """Parse RSS/Atom XML bytes using feedparser, rejecting malformed or empty feeds."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidFeedError(f"RSS feed at '{feed_url}' returned an empty body.")

    parsed = feedparser.parse(raw_bytes)
    entries = list(parsed.entries or [])
    version = str(getattr(parsed, "version", "") or "").strip()

    if getattr(parsed, "bozo", False):
        bozo_exc = getattr(parsed, "bozo_exception", None)
        exc_name = bozo_exc.__class__.__name__ if bozo_exc is not None else ""
        if not entries or not version or exc_name in {"SAXParseException", "ExpatError"}:
            raise InvalidFeedError(
                f"Malformed or invalid RSS/Atom feed at '{feed_url}': {bozo_exc}"
            )

    if not version and not entries:
        raise InvalidFeedError(
            f"URL '{feed_url}' did not return a recognizable RSS or Atom feed."
        )

    if not entries:
        raise InvalidFeedError(f"RSS feed at '{feed_url}' contains no items.")

    feed_meta = getattr(parsed, "feed", {}) or {}
    feed_title = _clean_optional_text(feed_meta.get("title"))

    items: list[RssFeedItem] = []
    for idx, entry in enumerate(entries):
        items.append(
            RssFeedItem(
                item_index=idx,
                title=_clean_optional_text(entry.get("title")),
                url=_clean_optional_text(entry.get("link")),
                author=_extract_entry_author(entry),
                published_at=_clean_optional_text(
                    entry.get("published") or entry.get("updated")
                ),
                guid=_clean_optional_text(entry.get("id") or entry.get("guid")),
                excerpt_text=_extract_usable_excerpt(entry),
            )
        )

    return ParsedRssFeed(
        feed_url=feed_url,
        final_url=final_url or feed_url,
        title=feed_title,
        items=items,
    )


def fetch_and_parse_rss_feed(
    feed_url: str,
    *,
    http_client: httpx.Client | None = None,
    timeout: float = 15.0,
    retry_policy: RetryPolicy | None = None,
) -> ParsedRssFeed:
    """Fetch an RSS/Atom feed URL over HTTP with bounded retries and parse its entries via feedparser."""
    validated_url = validate_article_url(feed_url)

    def _attempt(_attempt_num: int) -> ParsedRssFeed:
        fetched = fetch_article_html(validated_url, client=http_client, timeout=timeout)
        return parse_rss_feed_bytes(
            fetched.raw_html_bytes,
            feed_url=fetched.url,
            final_url=fetched.final_url,
        )

    return execute_with_retry(
        _attempt,
        is_retryable=is_retryable_failure,
        policy=retry_policy,
    ).value
