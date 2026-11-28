"""URL fetching and raw HTML hashing."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from news_analysis.core.exceptions import FetchError, InvalidUrlError
from news_analysis.ingest.hashing import compute_raw_html_hash

DEFAULT_USER_AGENT = "NewsAnalysisAssistant/0.1 (+https://local.news-analysis-assistant)"


@dataclass(frozen=True)
class FetchedPage:
    """Result of fetching an article URL."""

    url: str
    final_url: str
    status_code: int
    raw_html: str
    raw_html_bytes: bytes
    raw_html_hash: str
    content_type: str


def validate_article_url(url: str) -> str:
    """Validate that the input is an HTTP(S) URL with a non-empty hostname."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidUrlError(
            f"Invalid article URL '{url}': URL must start with http:// or https:// and include a host."
        )
    return cleaned


def fetch_article_html(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 15.0,
) -> FetchedPage:
    """Fetch HTML for an article URL and compute its SHA-256 raw HTML hash."""
    validated_url = validate_article_url(url)
    headers = {"User-Agent": DEFAULT_USER_AGENT}

    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
    )

    try:
        response = active_client.get(validated_url, headers=headers)
    except httpx.HTTPError as exc:
        raise FetchError(f"Failed to fetch URL '{validated_url}': {exc}") from exc
    finally:
        if owns_client:
            active_client.close()

    if response.status_code < 200 or response.status_code >= 300:
        raise FetchError(
            f"Failed to fetch URL '{validated_url}': HTTP {response.status_code}."
        )

    raw_bytes = response.content
    if not raw_bytes or not raw_bytes.strip():
        raise FetchError(f"Fetched URL '{validated_url}' returned an empty response body.")

    raw_html = response.text
    raw_html_hash = compute_raw_html_hash(raw_bytes)
    content_type = response.headers.get("content-type", "")

    return FetchedPage(
        url=validated_url,
        final_url=str(response.url),
        status_code=response.status_code,
        raw_html=raw_html,
        raw_html_bytes=raw_bytes,
        raw_html_hash=raw_html_hash,
        content_type=content_type,
    )
