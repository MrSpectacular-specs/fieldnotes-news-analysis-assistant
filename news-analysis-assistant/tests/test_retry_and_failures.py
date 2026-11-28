"""Offline unit tests for Step 9 failure and retry policy across all pipeline stages."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import (
    EmbeddingConfig,
    ModelConfig,
    Settings,
    load_embedding_config,
    load_model_config,
)
from news_analysis.core.embedding_client import EmbeddingResponse, build_embedding_client
from news_analysis.core.exceptions import (
    ClaimClassificationError,
    ClaimClassificationPreconditionError,
    ClaimExtractionError,
    ClaimExtractionPreconditionError,
    FetchError,
    InvalidFeedError,
    InvalidUrlError,
    ModelUnavailableError,
    SummaryValidationError,
)
from news_analysis.core.model_client import ModelResponse, build_model_client
from news_analysis.core.retry import DEFAULT_RETRY_POLICY, RetryPolicy, execute_with_retry
from news_analysis.db.base import Base
from news_analysis.db.models import (
    Article,
    ArticleDuplicate,
    ArticleFeedProvenance,
    ArticleUploadProvenance,
    Claim,
    IngestionFailure,
    ModelCacheEntry,
    Paragraph,
    RemovedClaim,
    Run,
    Source,
)
from news_analysis.db.session import create_engine_for_url, create_session_factory
from news_analysis.ingest.hashing import compute_content_hash
from news_analysis.ingest.service import (
    ingest_manual_article,
    ingest_rss_feed,
    ingest_url_article,
)
from news_analysis.pipeline.cache import (
    CACHE_OP_CLAIM_EXTRACTION,
    CACHE_OP_SUMMARY,
    CacheKey,
    set_cached_payload,
)
from news_analysis.pipeline.claims import extract_claims_for_article
from news_analysis.pipeline.classification import classify_claims_for_article
from news_analysis.pipeline.dedup import EMBEDDING_PROMPT_VERSION, run_deduplication
from news_analysis.pipeline.prompts import (
    CLAIM_CLASSIFICATION_PROMPT_VERSION,
    CLAIM_EXTRACTION_PROMPT_VERSION,
    SUMMARY_PROMPT_VERSION,
)
from news_analysis.pipeline.summary import decode_article_summary, summarize_article
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"

VALID_ARTICLE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Municipal Water District Approves Reservoir Upgrade</title>
</head>
<body>
  <article>
    <h1>Municipal Water District Approves Reservoir Upgrade</h1>
    <p>The municipal water district board voted 6-1 on Monday to fund a $95 million reservoir spillway upgrade across two northern basins.</p>
    <p>Chief Engineer Maria Chen stated in the public engineering dossier that reinforced concrete walls will raise flood capacity by 40 percent.</p>
    <p>Local agricultural cooperatives welcomed the timeline while requesting quarterly inspection updates from district staff.</p>
  </article>
</body>
</html>
"""

VALID_SUMMARY_JSON = json.dumps(
    {
        "bullets": [
            "Water district board voted 6-1 to fund a $95 million spillway upgrade.",
            "Chief Engineer Maria Chen said reinforced concrete raises flood capacity by 40 percent.",
            "Agricultural cooperatives requested quarterly inspection updates from district staff.",
        ]
    }
)


class ScriptedModelClient:
    """ModelClient test double returning a sequence of outcomes (responses or exceptions)."""

    def __init__(
        self,
        config: ModelConfig,
        outcomes: Sequence[ModelResponse | Exception | Callable[[int], ModelResponse]],
    ) -> None:
        self.config = config
        self._outcomes = list(outcomes)
        self.call_count = 0

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        idx = self.call_count
        self.call_count += 1
        outcome = self._outcomes[min(idx, len(self._outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return outcome(self.call_count)
        return outcome


class ScriptedEmbeddingClient:
    """EmbeddingClient test double supporting flaky/failing responses per text input."""

    def __init__(
        self,
        config: EmbeddingConfig,
        resolver: Callable[[str, int], EmbeddingResponse],
    ) -> None:
        self.config = config
        self._resolver = resolver
        self.calls: list[str] = []
        self.calls_by_text: dict[str, int] = {}

    def embed(self, text: str) -> EmbeddingResponse:
        self.calls.append(text)
        count = self.calls_by_text.get(text, 0) + 1
        self.calls_by_text[text] = count
        return self._resolver(text, count)


def _zero_sleep_policy(recorded_delays: list[float]) -> RetryPolicy:
    return RetryPolicy(
        max_retries=2,
        base_delay_seconds=0.05,
        max_delay_seconds=0.25,
        sleep_fn=recorded_delays.append,
    )


class TestRetryPolicyCore(unittest.TestCase):
    def test_default_retry_policy_has_three_total_attempts_and_short_bounded_delays(self) -> None:
        self.assertEqual(DEFAULT_RETRY_POLICY.max_retries, 2)
        self.assertEqual(DEFAULT_RETRY_POLICY.max_attempts, 3)
        self.assertLessEqual(DEFAULT_RETRY_POLICY.delay_for_retry(1), 0.25)
        self.assertLessEqual(DEFAULT_RETRY_POLICY.delay_for_retry(2), 0.25)

    def test_execute_with_retry_stops_immediately_upon_success(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        attempts_seen: list[int] = []

        def flaky(attempt: int) -> str:
            attempts_seen.append(attempt)
            if attempt == 1:
                raise RuntimeError("transient glitch")
            return "ok"

        result = execute_with_retry(flaky, policy=policy)
        self.assertEqual(result.value, "ok")
        self.assertEqual(result.attempts, 2)
        self.assertEqual(attempts_seen, [1, 2])
        self.assertEqual(len(delays), 1)

    def test_execute_with_retry_exhausts_at_three_attempts(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        attempts_seen: list[int] = []

        def always_fails(attempt: int) -> str:
            attempts_seen.append(attempt)
            raise RuntimeError(f"boom {attempt}")

        with self.assertRaises(RuntimeError) as ctx:
            execute_with_retry(always_fails, policy=policy)

        self.assertEqual(attempts_seen, [1, 2, 3])
        self.assertEqual(len(delays), 2)
        self.assertEqual(getattr(ctx.exception, "attempts_made", None), 3)
        self.assertEqual(getattr(ctx.exception, "max_attempts", None), 3)


class TestUrlAndRssRetries(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_url_fetch_retries_transient_error_and_stops_on_success(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        request_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal request_count
            request_count += 1
            if request_count == 1:
                return httpx.Response(503, text="Temporary outage")
            return httpx.Response(
                200,
                text=VALID_ARTICLE_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            with self.Session() as session:
                article = ingest_url_article(
                    session,
                    url="https://news.example/reservoir-upgrade",
                    http_client=http_client,
                    retry_policy=policy,
                )
                self.assertEqual(request_count, 2)
                self.assertEqual(len(delays), 1)
                self.assertEqual(article.status, "ingested")
                self.assertGreaterEqual(len(article.paragraphs), 3)

                failures = list(session.scalars(select(IngestionFailure)).all())
                self.assertEqual(len(failures), 0)

    def test_url_fetch_exhaustion_retains_visible_partial_failure_record(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        request_count = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal request_count
            request_count += 1
            return httpx.Response(502, text="Bad Gateway")

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            with self.Session() as session:
                with self.assertRaises(FetchError) as ctx:
                    ingest_url_article(
                        session,
                        url="https://news.example/unreachable-story",
                        outlet_name="Example News",
                        http_client=http_client,
                        retry_policy=policy,
                    )

                self.assertEqual(request_count, 3)
                self.assertEqual(len(delays), 2)
                self.assertEqual(getattr(ctx.exception, "attempts_made", None), 3)

                articles = list(session.scalars(select(Article)).all())
                self.assertEqual(len(articles), 0)

                failures = list(session.scalars(select(IngestionFailure)).all())
                self.assertEqual(len(failures), 1)
                rec = failures[0]
                self.assertEqual(rec.url, "https://news.example/unreachable-story")
                self.assertEqual(rec.outlet_name, "Example News")
                self.assertEqual(rec.ingest_mode, "url")
                self.assertEqual(rec.stage, "url_fetch")
                self.assertEqual(rec.status, "partial")
                self.assertEqual(rec.attempts, 3)
                self.assertIn("502", rec.error_message)

    def test_invalid_url_fails_without_retrying_or_recording_fetch_failure(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        request_count = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal request_count
            request_count += 1
            return httpx.Response(200, text=VALID_ARTICLE_HTML)

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            with self.Session() as session:
                with self.assertRaises(InvalidUrlError):
                    ingest_url_article(
                        session,
                        url="ftp://invalid.example/not-http",
                        http_client=http_client,
                        retry_policy=policy,
                    )

                self.assertEqual(request_count, 0)
                self.assertEqual(len(delays), 0)
                self.assertEqual(len(list(session.scalars(select(IngestionFailure)).all())), 0)

    def test_rss_feed_invalid_xml_does_not_retry(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        feed_requests = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal feed_requests
            feed_requests += 1
            return httpx.Response(
                200,
                content=b"<rss><channel><title>Broken<item></rss>",
                headers={"content-type": "application/xml"},
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            with self.Session() as session:
                with self.assertRaises(InvalidFeedError):
                    ingest_rss_feed(
                        session,
                        feed_url="https://feed.example/broken.xml",
                        http_client=http_client,
                        retry_policy=policy,
                    )

        self.assertEqual(feed_requests, 1)
        self.assertEqual(len(delays), 0)

    def test_rss_batch_retries_each_item_independently_and_preserves_other_items(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        counts: dict[str, int] = {}

        rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Regional Civic Wire</title>
    <link>https://wire.example</link>
    <description>Synthetic Step 9 retry test feed</description>
    <item>
      <title>Immediate Success Story</title>
      <link>https://wire.example/articles/ok</link>
      <description>Short lead.</description>
    </item>
    <item>
      <title>Transient Flaky Story</title>
      <link>https://wire.example/articles/flaky</link>
      <description>Short lead.</description>
    </item>
    <item>
      <title>Fallback Partial Excerpt Story</title>
      <link>https://wire.example/articles/excerpt-only</link>
      <description>County auditors published a preliminary twelve-page infrastructure review covering storm drains, bridge bearings, and pump station upgrades for the coming fiscal year.</description>
    </item>
    <item>
      <title>Persistent Failure No Excerpt</title>
      <link>https://wire.example/articles/always-fails</link>
      <description></description>
    </item>
  </channel>
</rss>
"""

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            counts[url] = counts.get(url, 0) + 1
            if url == "https://wire.example/rss.xml":
                # Feed fetch itself recovers on attempt 2.
                if counts[url] == 1:
                    return httpx.Response(503, text="Feed temporarily unavailable")
                return httpx.Response(
                    200,
                    content=rss_xml,
                    headers={"content-type": "application/rss+xml; charset=utf-8"},
                )
            if url == "https://wire.example/articles/ok":
                return httpx.Response(200, text=VALID_ARTICLE_HTML, headers={"content-type": "text/html"})
            if url == "https://wire.example/articles/flaky":
                if counts[url] == 1:
                    return httpx.Response(503, text="Temporary error")
                return httpx.Response(
                    200,
                    text=VALID_ARTICLE_HTML.replace("Reservoir Upgrade", "Flaky Story Recovered"),
                    headers={"content-type": "text/html"},
                )
            if url == "https://wire.example/articles/excerpt-only":
                return httpx.Response(500, text="Origin timeout")
            if url == "https://wire.example/articles/always-fails":
                return httpx.Response(502, text="Upstream down")
            return httpx.Response(404, text="Not found")

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            with self.Session() as session:
                outcome = ingest_rss_feed(
                    session,
                    feed_url="https://wire.example/rss.xml",
                    http_client=http_client,
                    retry_policy=policy,
                )

                # Feed retried once (2 calls), ok=1, flaky=2, excerpt-only=3, always-fails=3.
                self.assertEqual(counts["https://wire.example/rss.xml"], 2)
                self.assertEqual(counts["https://wire.example/articles/ok"], 1)
                self.assertEqual(counts["https://wire.example/articles/flaky"], 2)
                self.assertEqual(counts["https://wire.example/articles/excerpt-only"], 3)
                self.assertEqual(counts["https://wire.example/articles/always-fails"], 3)
                # Total retry waits: 1 (feed) + 0 (ok) + 1 (flaky) + 2 (excerpt) + 2 (fail) = 6.
                self.assertEqual(len(delays), 6)

                self.assertEqual(outcome.ingested_count, 2)
                self.assertEqual(outcome.partial_excerpt_count, 1)
                self.assertEqual(outcome.failed_count, 1)

                by_url = {item.url: item for item in outcome.items}
                self.assertEqual(by_url["https://wire.example/articles/ok"].outcome, "ingested")
                self.assertEqual(by_url["https://wire.example/articles/ok"].attempts, 1)

                self.assertEqual(by_url["https://wire.example/articles/flaky"].outcome, "ingested")
                self.assertEqual(by_url["https://wire.example/articles/flaky"].attempts, 2)

                excerpt_item = by_url["https://wire.example/articles/excerpt-only"]
                self.assertEqual(excerpt_item.outcome, "partial_excerpt")
                self.assertEqual(excerpt_item.attempts, 3)
                self.assertTrue(excerpt_item.is_partial_excerpt)
                self.assertIsNotNone(excerpt_item.article)
                self.assertEqual(excerpt_item.article.status, "partial")

                failed_item = by_url["https://wire.example/articles/always-fails"]
                self.assertEqual(failed_item.outcome, "failed")
                self.assertEqual(failed_item.attempts, 3)
                self.assertIsNone(failed_item.article)

                failures = list(session.scalars(select(IngestionFailure)).all())
                self.assertEqual(len(failures), 1)
                self.assertEqual(failures[0].url, "https://wire.example/articles/always-fails")
                self.assertEqual(failures[0].ingest_mode, "rss")
                self.assertEqual(failures[0].stage, "rss_article_fetch")
                self.assertEqual(failures[0].attempts, 3)
                self.assertEqual(failures[0].status, "partial")


class TestModelAndEmbeddingRetries(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.embedding_config = load_embedding_config(PROJECT_ROOT / "config" / "models.yaml")
        self.fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_summary_flaky_succeeds_on_second_attempt_and_cache_hit_never_retries(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        client = ScriptedModelClient(
            self.model_config,
            outcomes=[
                RuntimeError("transient provider timeout"),
                ModelResponse(
                    text=VALID_SUMMARY_JSON,
                    provider=self.model_config.provider,
                    model=self.model_config.model,
                    tokens=None,
                    cost=None,
                    latency_ms=10.0,
                ),
            ],
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            bullets = summarize_article(session, article, client, retry_policy=policy)

            self.assertEqual(len(bullets), 3)
            self.assertEqual(client.call_count, 2)
            self.assertEqual(len(delays), 1)
            self.assertEqual(article.status, "summarized")
            self.assertIsNone(article.error_message)

            runs = list(
                session.scalars(
                    select(Run)
                    .where(Run.article_id == article.id, Run.prompt_version == SUMMARY_PROMPT_VERSION)
                    .order_by(Run.id.asc())
                ).all()
            )
            self.assertEqual(len(runs), 2)
            self.assertEqual([r.status for r in runs], ["failed", "succeeded"])
            self.assertIsNone(runs[0].tokens)
            self.assertIsNone(runs[0].cost)
            self.assertIsNone(runs[1].tokens)
            self.assertIsNone(runs[1].cost)

            # Second call with a failing client must hit cache: 0 model calls, 0 retries, 0 new runs.
            failing_client = ScriptedModelClient(
                self.model_config,
                outcomes=[RuntimeError("must not be called on cache hit")],
            )
            delays_before = len(delays)
            cached_bullets = summarize_article(
                session, article, failing_client, retry_policy=policy
            )
            self.assertEqual(cached_bullets, bullets)
            self.assertEqual(failing_client.call_count, 0)
            self.assertEqual(len(delays), delays_before)

            runs_after = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == SUMMARY_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(runs_after), 2)

    def test_summary_exhaustion_marks_partial_records_three_runs_and_preserves_paragraphs(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        client = ScriptedModelClient(
            self.model_config,
            outcomes=[RuntimeError("upstream 503")],
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            para_count = len(article.paragraphs)

            with self.assertRaises(RuntimeError) as ctx:
                summarize_article(session, article, client, retry_policy=policy)

            self.assertEqual(client.call_count, 3)
            self.assertEqual(len(delays), 2)
            self.assertEqual(getattr(ctx.exception, "attempts_made", None), 3)

            stored = session.get(Article, article.id)
            assert stored is not None
            self.assertEqual(stored.status, "partial")
            self.assertIn("3 attempts", stored.error_message or "")
            self.assertEqual(len(stored.paragraphs), para_count)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 3)
            self.assertTrue(all(r.status == "failed" for r in runs))
            self.assertTrue(all(r.tokens is None and r.cost is None for r in runs))

    def test_model_unavailable_does_not_retry_across_summary_claims_classification(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)
        unavailable = build_model_client(self.model_config)

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)

            with self.assertRaises(ModelUnavailableError):
                summarize_article(session, article, unavailable, retry_policy=policy)
            self.assertEqual(len(delays), 0)

            with self.assertRaises(ModelUnavailableError):
                extract_claims_for_article(session, article, unavailable, retry_policy=policy)
            self.assertEqual(len(delays), 0)

            # Seed one grounded claim so classification reaches the model call.
            p0 = sorted(article.paragraphs, key=lambda p: p.index)[0]
            quote = p0.text[:40]
            session.add(
                Claim(
                    article_id=article.id,
                    paragraph_index=0,
                    quote=quote,
                    claim_text="Seeded grounded claim.",
                )
            )
            session.commit()
            session.refresh(article)

            with self.assertRaises(ModelUnavailableError):
                classify_claims_for_article(session, article, unavailable, retry_policy=policy)
            self.assertEqual(len(delays), 0)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 3)  # Exactly 1 attempt per stage, never retried.
            self.assertTrue(all(r.status == "failed" for r in runs))

    def test_claim_extraction_retries_flaky_failure_exhaustion_preserves_summary_and_cache_hit_skips_retries(
        self,
    ) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            summary_client = FakeModelClient(self.model_config)
            expected_bullets = summarize_article(session, article, summary_client, retry_policy=policy)
            p0 = sorted(article.paragraphs, key=lambda p: p.index)[0]
            exact_quote = p0.text[:60]

            # 1) Flaky claim extraction fails twice, succeeds on 3rd attempt.
            valid_claims_json = json.dumps(
                [
                    {
                        "paragraph_index": 0,
                        "quote": exact_quote,
                        "claim_text": "Grounded claim from paragraph zero.",
                    }
                ]
            )
            flaky_extractor = ScriptedModelClient(
                self.model_config,
                outcomes=[
                    RuntimeError("timeout 1"),
                    ModelResponse(
                        text="not valid json",
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency_ms=5.0,
                    ),
                    ModelResponse(
                        text=valid_claims_json,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency_ms=7.0,
                    ),
                ],
            )
            outcome = extract_claims_for_article(
                session, article, flaky_extractor, retry_policy=policy
            )
            self.assertEqual(flaky_extractor.call_count, 3)
            self.assertEqual(len(delays), 2)
            self.assertEqual(outcome.attempts, 3)
            self.assertFalse(outcome.cache_hit)
            self.assertEqual(len(outcome.accepted_claims), 1)

            claim_runs = list(
                session.scalars(
                    select(Run)
                    .where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_EXTRACTION_PROMPT_VERSION,
                    )
                    .order_by(Run.id.asc())
                ).all()
            )
            self.assertEqual([r.status for r in claim_runs], ["failed", "failed", "succeeded"])

            # 2) Cache hit on second extraction: 0 model calls, 0 retries, 0 new runs.
            failing_client = ScriptedModelClient(
                self.model_config,
                outcomes=[RuntimeError("must not invoke model on cache hit")],
            )
            delays_before = len(delays)
            cached_outcome = extract_claims_for_article(
                session, article, failing_client, retry_policy=policy
            )
            self.assertTrue(cached_outcome.cache_hit)
            self.assertEqual(cached_outcome.attempts, 0)
            self.assertEqual(failing_client.call_count, 0)
            self.assertEqual(len(delays), delays_before)
            claim_runs_after = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_EXTRACTION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(claim_runs_after), 3)

            # 3) Exhausted claim extraction on a fresh summarized article preserves summary, paragraphs, cache, runs.
            article2 = ingest_manual_article(
                session, raw_text=self.fixture_text + "\n\nDistinct trailing paragraph for article two."
            )
            summarize_article(session, article2, summary_client, retry_policy=policy)
            existing_bullets2 = decode_article_summary(article2)
            self.assertEqual(existing_bullets2, expected_bullets)

            always_bad = ScriptedModelClient(
                self.model_config,
                outcomes=[
                    ModelResponse(
                        text=json.dumps({"wrong": "object"}),
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency_ms=4.0,
                    )
                ],
            )
            delays2: list[float] = []
            with self.assertRaises(ClaimExtractionError) as ctx:
                extract_claims_for_article(
                    session, article2, always_bad, retry_policy=_zero_sleep_policy(delays2)
                )

            self.assertEqual(always_bad.call_count, 3)
            self.assertEqual(len(delays2), 2)
            self.assertEqual(getattr(ctx.exception, "attempts_made", None), 3)

            reloaded2 = session.get(Article, article2.id)
            assert reloaded2 is not None
            self.assertEqual(reloaded2.status, "partial")
            self.assertIn("3 attempts", reloaded2.error_message or "")
            self.assertEqual(decode_article_summary(reloaded2), expected_bullets)
            self.assertGreater(len(reloaded2.paragraphs), 0)

            # Precondition failure (article with no paragraphs) must not retry or call model.
            empty_para_article = Article(
                raw_text="orphan",
                content_hash=compute_content_hash("orphan"),
                ingest_mode="manual",
                status="ingested",
            )
            session.add(empty_para_article)
            session.commit()
            session.refresh(empty_para_article)

            delays_pre: list[float] = []
            spy = ScriptedModelClient(self.model_config, outcomes=[RuntimeError("should not run")])
            with self.assertRaises(ClaimExtractionPreconditionError):
                extract_claims_for_article(
                    session, empty_para_article, spy, retry_policy=_zero_sleep_policy(delays_pre)
                )
            self.assertEqual(spy.call_count, 0)
            self.assertEqual(len(delays_pre), 0)

    def test_claim_classification_retries_exhaustion_preserves_claims_and_preconditions_do_not_retry(
        self,
    ) -> None:
        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            summary_client = FakeModelClient(self.model_config)
            bullets = summarize_article(session, article, summary_client)

            # Precondition: classifying an article with 0 claims does not call model or retry.
            delays_pre: list[float] = []
            spy = ScriptedModelClient(self.model_config, outcomes=[RuntimeError("must not call")])
            with self.assertRaises(ClaimClassificationPreconditionError):
                classify_claims_for_article(
                    session, article, spy, retry_policy=_zero_sleep_policy(delays_pre)
                )
            self.assertEqual(spy.call_count, 0)
            self.assertEqual(len(delays_pre), 0)

            # Seed 2 grounded claims.
            paras = sorted(article.paragraphs, key=lambda p: p.index)
            c1 = Claim(
                article_id=article.id,
                paragraph_index=0,
                quote=paras[0].text[:50],
                claim_text="Claim 1",
            )
            c2 = Claim(
                article_id=article.id,
                paragraph_index=1,
                quote=paras[1].text[:50],
                claim_text="Claim 2",
            )
            session.add_all([c1, c2])
            session.commit()
            session.refresh(article)

            # Persistent failure -> 3 attempts, 3 failed runs (NULL tokens/cost), claims untouched, summary preserved, article partial.
            delays_fail: list[float] = []
            always_fail = ScriptedModelClient(
                self.model_config,
                outcomes=[RuntimeError("classifier service 500")],
            )
            with self.assertRaises(RuntimeError) as ctx:
                classify_claims_for_article(
                    session, article, always_fail, retry_policy=_zero_sleep_policy(delays_fail)
                )
            self.assertEqual(always_fail.call_count, 3)
            self.assertEqual(len(delays_fail), 2)
            self.assertEqual(getattr(ctx.exception, "attempts_made", None), 3)

            stored = session.get(Article, article.id)
            assert stored is not None
            self.assertEqual(stored.status, "partial")
            self.assertIn("3 attempts", stored.error_message or "")
            self.assertEqual(decode_article_summary(stored), bullets)
            stored_claims = list(
                session.scalars(select(Claim).where(Claim.article_id == article.id)).all()
            )
            self.assertEqual(len(stored_claims), 2)
            self.assertTrue(all(c.source_flag is None for c in stored_claims))

            class_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_CLASSIFICATION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(class_runs), 3)
            self.assertTrue(all(r.status == "failed" and r.tokens is None and r.cost is None for r in class_runs))

            # Flaky classifier succeeds on attempt 2 -> stops retrying and updates claims.
            delays_ok: list[float] = []
            ok_payload = json.dumps(
                [
                    {"claim_id": c1.id, "source_flag": "sourced"},
                    {"claim_id": c2.id, "source_flag": "unsourced"},
                ]
            )
            flaky_classifier = ScriptedModelClient(
                self.model_config,
                outcomes=[
                    RuntimeError("transient error"),
                    ModelResponse(
                        text=ok_payload,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency_ms=8.0,
                    ),
                ],
            )
            outcome = classify_claims_for_article(
                session, article, flaky_classifier, retry_policy=_zero_sleep_policy(delays_ok)
            )
            self.assertEqual(flaky_classifier.call_count, 2)
            self.assertEqual(len(delays_ok), 1)
            self.assertEqual(outcome.attempts, 2)
            self.assertEqual(
                {c.id: c.source_flag for c in outcome.claims},
                {c1.id: "sourced", c2.id: "unsourced"},
            )

    def test_near_dedup_embedding_retries_flaky_and_exhaustion_preserves_exact_dedup_and_data(
        self,
    ) -> None:
        with self.Session() as session:
            text_a = "First unique article about municipal transit rail upgrades.\n\nDetails from paragraph two."
            text_b = "Second near-duplicate article about municipal transit rail upgrades.\n\nDetails from paragraph two."
            text_c = "Third article whose embedding call always fails.\n\nDetails from paragraph two."

            a1 = ingest_manual_article(session, raw_text=text_a, title="Canonical A")
            a1_exact = ingest_manual_article(session, raw_text=text_a, title="Exact Copy of A")
            a2 = ingest_manual_article(session, raw_text=text_b, title="Flaky Near Copy")
            a3 = ingest_manual_article(session, raw_text=text_c, title="Always Fails Embedding")

            summary_client = FakeModelClient(self.model_config)
            bullets_a3 = summarize_article(session, a3, summary_client)

            delays: list[float] = []
            policy = _zero_sleep_policy(delays)

            def resolve_embedding(text: str, attempt_for_text: int) -> EmbeddingResponse:
                if text == a2.raw_text and attempt_for_text == 1:
                    raise RuntimeError("transient embedding timeout")
                if text == a3.raw_text:
                    raise RuntimeError("embedding provider 503")
                return EmbeddingResponse(
                    vector=[1.0, 0.0, 0.0],
                    provider=self.embedding_config.provider,
                    model=self.embedding_config.model,
                    tokens=None,
                    cost=None,
                    latency_ms=3.5,
                )

            emb_client = ScriptedEmbeddingClient(self.embedding_config, resolve_embedding)
            outcome = run_deduplication(session, embedding_client=emb_client, retry_policy=policy)

            # Exact duplicate still detected in code without embedding call for a1_exact.
            self.assertEqual(len(outcome.exact_duplicates), 1)
            self.assertEqual(outcome.exact_duplicates[0].article_id, a1_exact.id)
            self.assertEqual(outcome.exact_duplicates[0].canonical_article_id, a1.id)

            # Flaky a2 succeeded on attempt 2 and was detected as near duplicate (> 0.95).
            self.assertEqual(emb_client.calls_by_text[a1.raw_text], 1)
            self.assertEqual(emb_client.calls_by_text[a2.raw_text], 2)
            self.assertEqual(emb_client.calls_by_text[a3.raw_text], 3)
            self.assertEqual(len(delays), 3)  # 1 retry for a2 + 2 retries for a3.

            self.assertEqual(len(outcome.near_duplicates), 1)
            self.assertEqual(outcome.near_duplicates[0].article_id, a2.id)
            self.assertEqual(outcome.near_duplicates[0].canonical_article_id, a1.id)

            # Exhausted a3 is marked partial with attempt count, existing summary & paragraphs preserved.
            self.assertEqual(outcome.near_dedup_status, "error")
            self.assertEqual(len(outcome.invalid_articles), 1)
            self.assertEqual(outcome.invalid_articles[0].article_id, a3.id)
            self.assertEqual(outcome.invalid_articles[0].attempts, 3)

            stored_a3 = session.get(Article, a3.id)
            assert stored_a3 is not None
            self.assertEqual(stored_a3.status, "partial")
            self.assertIn("3 attempts", stored_a3.error_message or "")
            self.assertEqual(decode_article_summary(stored_a3), bullets_a3)
            self.assertEqual(len(stored_a3.paragraphs), 2)

            a3_emb_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == a3.id,
                        Run.prompt_version == EMBEDDING_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(a3_emb_runs), 3)
            self.assertTrue(all(r.status == "failed" and r.tokens is None and r.cost is None for r in a3_emb_runs))

            # Unavailable embedding provider does NOT retry and keeps exact dedup operational.
            delays_unavail: list[float] = []
            unavail_client = build_embedding_client(self.embedding_config)
            unavail_outcome = run_deduplication(
                session,
                embedding_client=unavail_client,
                retry_policy=_zero_sleep_policy(delays_unavail),
            )
            self.assertEqual(len(delays_unavail), 0)
            self.assertEqual(unavail_outcome.near_dedup_status, "unavailable")
            self.assertEqual(len(unavail_outcome.exact_duplicates), 1)


class TestStep9ApiUiAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step9_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_api_and_ui_surface_url_failure_record_and_model_run_attempts(self) -> None:
        delays: list[float] = []
        policy = _zero_sleep_policy(delays)

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://news.example/down":
                return httpx.Response(503, text="Service unavailable")
            return httpx.Response(200, text=VALID_ARTICLE_HTML, headers={"content-type": "text/html"})

        always_fail_claims = ScriptedModelClient(
            self.model_config,
            outcomes=[RuntimeError("claim model timeout")],
        )
        summary_client = FakeModelClient(self.model_config)

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            app = create_app(
                settings=self.settings,
                model_client=summary_client,
                claim_model_client=always_fail_claims,
                http_client=http_client,
                retry_policy=policy,
                apply_migrations=True,
            )
            with TestClient(app) as client:
                # 1) Exhausted URL fetch via JSON API returns 502 + attempts=3 + failure_record.
                resp = client.post(
                    "/api/articles/url",
                    json={"url": "https://news.example/down", "outlet_name": "Down Wire"},
                )
                self.assertEqual(resp.status_code, 502)
                body = resp.json()
                self.assertEqual(body["attempts"], 3)
                self.assertIsNotNone(body["failure_record"])
                self.assertEqual(body["failure_record"]["url"], "https://news.example/down")
                self.assertEqual(body["failure_record"]["status"], "partial")
                self.assertEqual(body["failure_record"]["attempts"], 3)

                # 2) GET /api/ingestion-failures and GET / surface the retained partial/failure record.
                failures_resp = client.get("/api/ingestion-failures")
                self.assertEqual(failures_resp.status_code, 200)
                self.assertEqual(len(failures_resp.json()), 1)

                home_resp = client.get("/")
                self.assertEqual(home_resp.status_code, 200)
                self.assertIn("Failed / Partial URL Fetches", home_resp.text)
                self.assertIn("https://news.example/down", home_resp.text)

                # 3) Ingest a working URL, then exhaust claim extraction -> article marked partial + 3 runs visible on article page.
                ok_resp = client.post(
                    "/api/articles/url",
                    json={"url": "https://news.example/ok", "outlet_name": "Good Wire"},
                )
                self.assertEqual(ok_resp.status_code, 201)
                article_id = ok_resp.json()["id"]

                extract_resp = client.post(f"/api/articles/{article_id}/claims/extract")
                self.assertEqual(extract_resp.status_code, 503)
                extract_body = extract_resp.json()
                self.assertEqual(extract_body["attempts"], 3)
                self.assertEqual(extract_body["article_status"], "partial")
                self.assertIn("3 attempts", extract_body["detail"])

                detail_resp = client.get(f"/articles/{article_id}")
                self.assertEqual(detail_resp.status_code, 200)
                self.assertIn("Model Run Attempts", detail_resp.text)
                self.assertIn("3 attempts", detail_resp.text)
                self.assertIn("partial", detail_resp.text)

    def test_alembic_upgrade_from_step8_to_step9_preserves_all_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Upgrade to Step 8 revision and populate every Steps 1-8 table.
        command.upgrade(alembic_cfg, "0006_step8_rss_provenance")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("ingestion_failures", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                source = Source(name="Civic Desk", domain="civic.example")
                session.add(source)
                session.flush()

                text = "Paragraph zero verified sentence.\n\nParagraph one supporting details."
                article = Article(
                    url="https://civic.example/story-1",
                    outlet_id=source.id,
                    title="Civic Story",
                    raw_text=text,
                    content_hash=compute_content_hash(text),
                    ingest_mode="rss",
                    status="summarized",
                    summary_json=json.dumps(json.loads(VALID_SUMMARY_JSON)["bullets"]),
                    summary_prompt_version=SUMMARY_PROMPT_VERSION,
                )
                session.add(article)
                session.flush()

                session.add_all(
                    [
                        Paragraph(article_id=article.id, index=0, text="Paragraph zero verified sentence."),
                        Paragraph(article_id=article.id, index=1, text="Paragraph one supporting details."),
                    ]
                )
                session.flush()
                session.add(
                    Claim(
                        article_id=article.id,
                        paragraph_index=0,
                        quote="Paragraph zero verified sentence.",
                        claim_text="Verified claim.",
                        source_flag="unsourced",
                    )
                )
                session.add(
                    RemovedClaim(
                        article_id=article.id,
                        paragraph_index=1,
                        quote="Paragraph one supporting details.",
                        claim_text="Removed claim.",
                    )
                )
                set_cached_payload(
                    session,
                    CacheKey(
                        operation=CACHE_OP_SUMMARY,
                        content_hash=article.content_hash,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                    ),
                    VALID_SUMMARY_JSON,
                )
                set_cached_payload(
                    session,
                    CacheKey(
                        operation=CACHE_OP_CLAIM_EXTRACTION,
                        content_hash=article.content_hash,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        prompt_version=CLAIM_EXTRACTION_PROMPT_VERSION,
                    ),
                    json.dumps([]),
                )
                session.add(
                    ArticleDuplicate(
                        article_id=article.id,
                        canonical_article_id=article.id,
                        duplicate_type=None,
                        similarity=None,
                        near_dedup_status="not_checked",
                    )
                )
                session.add(
                    ArticleUploadProvenance(
                        article_id=article.id,
                        source_filename="brief.pdf",
                        raw_file_hash="a" * 64,
                        page_count=1,
                    )
                )
                session.add(
                    ArticleFeedProvenance(
                        article_id=article.id,
                        feed_url="https://civic.example/rss.xml",
                        feed_title="Civic Wire",
                        is_partial_excerpt=False,
                    )
                )
                session.add(
                    Run(
                        article_id=article.id,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=120,
                        cost=0.0002,
                        latency=15.0,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                        status="succeeded",
                    )
                )
                session.commit()
                article_id = article.id
        finally:
            engine.dispose()

        # Upgrade to Step 9 head and verify all tables & data remain intact.
        command.upgrade(alembic_cfg, "head")

        engine2 = create_engine_for_url(self.db_url)
        try:
            tables = set(inspect(engine2).get_table_names())
            self.assertIn("ingestion_failures", tables)
            Session2 = create_session_factory(engine2)
            with Session2() as session:
                self.assertEqual(len(list(session.scalars(select(Source)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(Article)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(Paragraph)).all())), 2)
                self.assertEqual(len(list(session.scalars(select(Claim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(RemovedClaim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ModelCacheEntry)).all())), 2)
                self.assertEqual(len(list(session.scalars(select(ArticleDuplicate)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleUploadProvenance)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleFeedProvenance)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(Run)).all())), 1)

                stored_article = session.get(Article, article_id)
                assert stored_article is not None
                self.assertEqual(stored_article.title, "Civic Story")
                self.assertEqual(decode_article_summary(stored_article), json.loads(VALID_SUMMARY_JSON)["bullets"])

                # Confirm new ingestion_failures table is writable after migration.
                session.add(
                    IngestionFailure(
                        url="https://civic.example/down",
                        ingest_mode="url",
                        stage="url_fetch",
                        status="partial",
                        attempts=3,
                        error_message="HTTP 503 after 3 attempts",
                    )
                )
                session.commit()
                self.assertEqual(len(list(session.scalars(select(IngestionFailure)).all())), 1)
        finally:
            engine2.dispose()


if __name__ == "__main__":
    unittest.main()
