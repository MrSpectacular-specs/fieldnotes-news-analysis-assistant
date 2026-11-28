"""Article ingestion service for manual text paste and URL fetching."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from news_analysis.core.exceptions import (
    ExtractionError,
    FetchError,
    IngestionError,
    PermanentInputError,
)
from news_analysis.core.retry import (
    RetryOutcome,
    RetryPolicy,
    execute_with_retry,
    format_attempt_error,
    get_retry_attempts,
    is_retryable_failure,
)
from news_analysis.db.models import (
    Article,
    ArticleFeedProvenance,
    ArticleUploadProvenance,
    IngestionFailure,
    Paragraph,
    Source,
)
from news_analysis.ingest.extractor import ExtractedArticle, extract_article_from_html
from news_analysis.ingest.fetcher import FetchedPage, fetch_article_html, validate_article_url
from news_analysis.ingest.hashing import compute_content_hash
from news_analysis.ingest.paragraphs import split_paragraphs
from news_analysis.ingest.pdf_extractor import extract_article_from_pdf
from news_analysis.ingest.rss import fetch_and_parse_rss_feed


def _extract_domain(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    return host or None


def _get_or_create_source(
    session: Session,
    *,
    outlet_name: str | None,
    domain: str | None,
) -> Source | None:
    cleaned_name = outlet_name.strip() if outlet_name and outlet_name.strip() else None
    cleaned_domain = domain.strip().lower() if domain and domain.strip() else None

    if not cleaned_name and not cleaned_domain:
        return None

    if cleaned_domain:
        existing = session.scalar(select(Source).where(Source.domain == cleaned_domain))
        if existing is not None:
            return existing

    if cleaned_name and not cleaned_domain:
        existing = session.scalar(
            select(Source).where(Source.name == cleaned_name, Source.domain.is_(None))
        )
        if existing is not None:
            return existing

    source = Source(
        name=cleaned_name or cleaned_domain or "Unknown Outlet",
        domain=cleaned_domain,
    )
    session.add(source)
    session.flush()
    return source


def _persist_article_and_paragraphs(
    session: Session,
    *,
    raw_text: str,
    ingest_mode: str,
    url: str | None = None,
    title: str | None = None,
    outlet_name: str | None = None,
    author: str | None = None,
    published_at: str | None = None,
    language: str | None = None,
    raw_html_hash: str | None = None,
) -> Article:
    paragraphs = split_paragraphs(raw_text)
    if not paragraphs:
        raise IngestionError("Article text cannot be empty.")

    canonical_text = "\n\n".join(paragraphs)
    content_hash = compute_content_hash(canonical_text)
    domain = _extract_domain(url)
    source = _get_or_create_source(session, outlet_name=outlet_name, domain=domain)

    article = Article(
        url=url.strip() if url and url.strip() else None,
        outlet_id=source.id if source is not None else None,
        title=title.strip() if title and title.strip() else None,
        author=author.strip() if author and author.strip() else None,
        published_at=published_at.strip() if published_at and published_at.strip() else None,
        raw_text=canonical_text,
        content_hash=content_hash,
        raw_html_hash=raw_html_hash,
        language=language.strip() if language and language.strip() else None,
        ingest_mode=ingest_mode,
        status="ingested",
        error_message=None,
    )
    session.add(article)
    session.flush()

    for idx, paragraph_text in enumerate(paragraphs):
        session.add(
            Paragraph(
                article_id=article.id,
                index=idx,
                text=paragraph_text,
            )
        )

    session.commit()
    session.refresh(article)
    # Eagerly access paragraphs so callers have ordered paragraphs attached.
    _ = list(article.paragraphs)
    return article


def ingest_manual_article(
    session: Session,
    *,
    raw_text: str,
    title: str | None = None,
    outlet_name: str | None = None,
    url: str | None = None,
    author: str | None = None,
    published_at: str | None = None,
    language: str | None = None,
) -> Article:
    """Ingest an article pasted manually by the user and store its paragraphs."""
    return _persist_article_and_paragraphs(
        session,
        raw_text=raw_text,
        ingest_mode="manual",
        url=url,
        title=title,
        outlet_name=outlet_name,
        author=author,
        published_at=published_at,
        language=language,
        raw_html_hash=None,
    )


def record_ingestion_failure(
    session: Session,
    *,
    url: str,
    outlet_name: str | None = None,
    ingest_mode: str = "url",
    stage: str = "url_fetch",
    attempts: int = 1,
    error_message: str,
) -> IngestionFailure:
    """Persist a visible partial/failure record when initial URL or RSS fetch exhausts retries."""
    failure = IngestionFailure(
        url=url.strip(),
        outlet_name=outlet_name.strip() if outlet_name and outlet_name.strip() else None,
        ingest_mode=ingest_mode,
        stage=stage,
        status="partial",
        attempts=attempts,
        error_message=error_message,
    )
    session.add(failure)
    session.commit()
    session.refresh(failure)
    return failure


def _fetch_and_extract_url_with_retry(
    url: str,
    *,
    http_client: httpx.Client | None = None,
    timeout: float = 15.0,
    retry_policy: RetryPolicy | None = None,
) -> RetryOutcome[tuple[FetchedPage, ExtractedArticle]]:
    """Fetch a URL and extract readable body text using the shared bounded retry policy."""
    validated_url = validate_article_url(url)

    def _attempt(_attempt_num: int) -> tuple[FetchedPage, ExtractedArticle]:
        fetched = fetch_article_html(validated_url, client=http_client, timeout=timeout)
        extracted = extract_article_from_html(fetched.raw_html, url=fetched.final_url)
        return fetched, extracted

    return execute_with_retry(
        _attempt,
        is_retryable=is_retryable_failure,
        policy=retry_policy,
    )


def ingest_url_article(
    session: Session,
    *,
    url: str,
    outlet_name: str | None = None,
    http_client: httpx.Client | None = None,
    timeout: float = 15.0,
    ingest_mode: str = "url",
    fallback_title: str | None = None,
    fallback_author: str | None = None,
    fallback_published_at: str | None = None,
    retry_policy: RetryPolicy | None = None,
    record_failure: bool = True,
) -> Article:
    """Fetch a URL, extract readable article body (with bounded retries), hash raw HTML, and store paragraphs."""
    validated_url = validate_article_url(url)
    try:
        outcome = _fetch_and_extract_url_with_retry(
            validated_url,
            http_client=http_client,
            timeout=timeout,
            retry_policy=retry_policy,
        )
    except (FetchError, ExtractionError) as exc:
        attempts = get_retry_attempts(exc)
        if record_failure and not isinstance(exc, PermanentInputError):
            stage = "html_extraction" if isinstance(exc, ExtractionError) else "url_fetch"
            formatted = format_attempt_error("URL ingestion", exc, attempts)
            failure_record = record_ingestion_failure(
                session,
                url=validated_url,
                outlet_name=outlet_name,
                ingest_mode=ingest_mode,
                stage=stage,
                attempts=attempts,
                error_message=formatted,
            )
            setattr(exc, "failure_record", failure_record)
        raise

    fetched, extracted = outcome.value
    article = _persist_article_and_paragraphs(
        session,
        raw_text=extracted.text,
        ingest_mode=ingest_mode,
        url=fetched.final_url,
        title=extracted.title or (fallback_title.strip() if fallback_title and fallback_title.strip() else None),
        outlet_name=outlet_name or extracted.sitename,
        author=extracted.author or (fallback_author.strip() if fallback_author and fallback_author.strip() else None),
        published_at=(
            extracted.published_at
            or (fallback_published_at.strip() if fallback_published_at and fallback_published_at.strip() else None)
        ),
        language=extracted.language,
        raw_html_hash=fetched.raw_html_hash,
    )
    setattr(article, "_ingest_attempts", outcome.attempts)
    return article


def ingest_pdf_article(
    session: Session,
    *,
    pdf_bytes: bytes,
    filename: str | None,
    title: str | None = None,
    outlet_name: str | None = None,
    author: str | None = None,
    published_at: str | None = None,
    language: str | None = None,
) -> Article:
    """Extract text from an uploaded PDF, store paragraphs, and record file provenance without fabricating a URL."""
    extracted = extract_article_from_pdf(pdf_bytes, filename=filename)

    article = _persist_article_and_paragraphs(
        session,
        raw_text=extracted.text,
        ingest_mode="pdf",
        url=None,
        title=(title.strip() if title and title.strip() else None) or extracted.title,
        outlet_name=outlet_name,
        author=(author.strip() if author and author.strip() else None) or extracted.author,
        published_at=published_at,
        language=language,
        raw_html_hash=None,
    )

    provenance = ArticleUploadProvenance(
        article_id=article.id,
        source_filename=extracted.filename,
        raw_file_hash=extracted.raw_file_hash,
        page_count=extracted.page_count,
    )
    session.add(provenance)
    session.commit()
    session.refresh(article)
    _ = list(article.paragraphs)
    _ = article.upload_provenance
    return article


@dataclass(frozen=True)
class RssItemOutcome:
    """Per-item outcome from ingesting an RSS/Atom feed."""

    item_index: int
    title: str | None
    url: str | None
    author: str | None
    published_at: str | None
    outcome: str  # "ingested" | "partial_excerpt" | "failed"
    is_partial_excerpt: bool
    article: Article | None
    error: str | None = None
    attempts: int = 1


@dataclass(frozen=True)
class RssFeedIngestionOutcome:
    """Aggregated result of fetching, parsing, and ingesting all items from an RSS feed."""

    feed_url: str
    feed_title: str | None
    items: list[RssItemOutcome]

    @property
    def ingested_count(self) -> int:
        return sum(1 for item in self.items if item.outcome == "ingested")

    @property
    def partial_excerpt_count(self) -> int:
        return sum(1 for item in self.items if item.outcome == "partial_excerpt")

    @property
    def failed_count(self) -> int:
        return sum(1 for item in self.items if item.outcome == "failed")


def ingest_rss_feed(
    session: Session,
    *,
    feed_url: str,
    outlet_name: str | None = None,
    http_client: httpx.Client | None = None,
    timeout: float = 15.0,
    retry_policy: RetryPolicy | None = None,
) -> RssFeedIngestionOutcome:
    """Fetch and parse an RSS feed and ingest each item via the existing URL-ingestion path.

    - Applies the shared retry policy (max 3 attempts) to feed fetches and each item's article fetch.
    - Preserves available item metadata (title, URL, author, published_at) without fabricating missing fields.
    - Reports per-item failures and attempt counts explicitly so one failed item never hides succeeded items.
    - When full-article fetch/extraction fails and the feed supplies usable readable text,
      stores it strictly as a clearly marked partial RSS excerpt (`is_partial_excerpt=True`,
      `status='partial'`) rather than presenting it as a full article.
    - When full-article fetch/extraction fails and no usable excerpt exists, retains a visible
      `IngestionFailure` record (for valid URLs) and reports the failed item without silently dropping it.
    """
    parsed_feed = fetch_and_parse_rss_feed(
        feed_url,
        http_client=http_client,
        timeout=timeout,
        retry_policy=retry_policy,
    )
    effective_outlet = (
        outlet_name.strip()
        if outlet_name and outlet_name.strip()
        else parsed_feed.title
    )

    outcomes: list[RssItemOutcome] = []

    for item in parsed_feed.items:
        fetch_or_extract_error: str | None = None
        article: Article | None = None
        is_partial_excerpt = False
        item_attempts = 1
        item_was_permanent_input = False

        if item.url:
            try:
                article = ingest_url_article(
                    session,
                    url=item.url,
                    outlet_name=effective_outlet,
                    http_client=http_client,
                    timeout=timeout,
                    ingest_mode="rss",
                    fallback_title=item.title,
                    fallback_author=item.author,
                    fallback_published_at=item.published_at,
                    retry_policy=retry_policy,
                    record_failure=False,
                )
                item_attempts = int(getattr(article, "_ingest_attempts", 1))
            except (FetchError, ExtractionError, IngestionError) as exc:
                item_attempts = get_retry_attempts(exc)
                item_was_permanent_input = isinstance(exc, PermanentInputError)
                fetch_or_extract_error = format_attempt_error(
                    "RSS article fetch",
                    exc,
                    item_attempts,
                )
        else:
            item_was_permanent_input = True
            fetch_or_extract_error = "RSS item did not include an article URL."

        if article is not None:
            provenance = ArticleFeedProvenance(
                article_id=article.id,
                feed_url=parsed_feed.final_url,
                feed_title=parsed_feed.title,
                entry_guid=item.guid,
                is_partial_excerpt=False,
                fetch_error=None,
            )
            session.add(provenance)
            session.commit()
            session.refresh(article)
            _ = list(article.paragraphs)
            _ = article.feed_provenance
            outcomes.append(
                RssItemOutcome(
                    item_index=item.item_index,
                    title=article.title or item.title,
                    url=article.url or item.url,
                    author=article.author or item.author,
                    published_at=article.published_at or item.published_at,
                    outcome="ingested",
                    is_partial_excerpt=False,
                    article=article,
                    error=None,
                    attempts=item_attempts,
                )
            )
            continue

        # Full article ingestion failed; store usable RSS text ONLY as a clearly marked partial excerpt.
        if item.excerpt_text:
            partial_article = _persist_article_and_paragraphs(
                session,
                raw_text=item.excerpt_text,
                ingest_mode="rss",
                url=item.url,
                title=item.title,
                outlet_name=effective_outlet,
                author=item.author,
                published_at=item.published_at,
                raw_html_hash=None,
            )
            partial_article.status = "partial"
            partial_article.error_message = (
                f"Partial RSS excerpt only — full article fetch/extraction failed: "
                f"{fetch_or_extract_error}"
            )
            provenance = ArticleFeedProvenance(
                article_id=partial_article.id,
                feed_url=parsed_feed.final_url,
                feed_title=parsed_feed.title,
                entry_guid=item.guid,
                is_partial_excerpt=True,
                fetch_error=fetch_or_extract_error,
            )
            session.add(provenance)
            session.commit()
            session.refresh(partial_article)
            _ = list(partial_article.paragraphs)
            _ = partial_article.feed_provenance
            is_partial_excerpt = True
            outcomes.append(
                RssItemOutcome(
                    item_index=item.item_index,
                    title=partial_article.title or item.title,
                    url=partial_article.url or item.url,
                    author=partial_article.author or item.author,
                    published_at=partial_article.published_at or item.published_at,
                    outcome="partial_excerpt",
                    is_partial_excerpt=is_partial_excerpt,
                    article=partial_article,
                    error=fetch_or_extract_error,
                    attempts=item_attempts,
                )
            )
            continue

        # Neither full article nor usable RSS excerpt could be obtained — retain visible failure record & report.
        final_error = (
            fetch_or_extract_error
            or "Article ingestion failed and feed item had no usable text."
        )
        if item.url and not item_was_permanent_input:
            record_ingestion_failure(
                session,
                url=item.url,
                outlet_name=effective_outlet,
                ingest_mode="rss",
                stage="rss_article_fetch",
                attempts=item_attempts,
                error_message=final_error,
            )
        outcomes.append(
            RssItemOutcome(
                item_index=item.item_index,
                title=item.title,
                url=item.url,
                author=item.author,
                published_at=item.published_at,
                outcome="failed",
                is_partial_excerpt=False,
                article=None,
                error=final_error,
                attempts=item_attempts,
            )
        )

    return RssFeedIngestionOutcome(
        feed_url=parsed_feed.final_url,
        feed_title=parsed_feed.title,
        items=outcomes,
    )
