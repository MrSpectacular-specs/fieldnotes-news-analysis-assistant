"""Offline unit tests for Step 8 RSS feed ingestion, per-item reporting, partial excerpts, and migration."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings, load_model_config
from news_analysis.core.exceptions import ExtractionError, FetchError
from news_analysis.core.model_client import UnavailableModelClient
from news_analysis.db.base import Base
from news_analysis.db.models import (
    Article,
    ArticleDuplicate,
    ArticleFeedProvenance,
    ArticleUploadProvenance,
    Claim,
    ModelCacheEntry,
    Paragraph,
    RemovedClaim,
    Run,
    Source,
)
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.hashing import compute_content_hash
from news_analysis.ingest.rss import parse_rss_feed_bytes
from news_analysis.ingest.service import ingest_manual_article, ingest_pdf_article, ingest_rss_feed
from news_analysis.pipeline.cache import CACHE_OP_SUMMARY, CacheKey, set_cached_payload
from news_analysis.pipeline.prompts import SUMMARY_PROMPT_VERSION
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"

TRANSIT_ARTICLE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>City Council Approves Regional Transit Funding Package</title>
</head>
<body>
  <article>
    <h1>City Council Approves Regional Transit Funding Package</h1>
    <p>City council members voted seven to two on Tuesday morning to authorize a forty-two million dollar regional transit funding package aimed at bus rapid transit corridors.</p>
    <p>Transit Director Clara Soto presented the multi-year capital ledger showing that fourteen electric buses and six signal-priority intersections are scheduled for procurement in the first phase.</p>
    <p>According to the municipal finance office memo released after the session, matching state grants are expected to cover thirty percent of total rolling stock costs.</p>
  </article>
</body>
</html>
"""

PARK_ARTICLE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Neighborhood Park Maintenance Schedule Released</title>
</head>
<body>
  <article>
    <h1>Neighborhood Park Maintenance Schedule Released</h1>
    <p>The municipal parks department published its winter maintenance timetable covering twelve neighborhood playgrounds, three footbridges, and public athletic fields across the district.</p>
    <p>Crews will prioritize drainage channel clearing and pathway resurfacing before January frost conditions arrive, with updated weekly notices posted at park kiosks.</p>
  </article>
</body>
</html>
"""


def _build_mock_http_client(
    sample_feed_bytes: bytes,
    empty_feed_bytes: bytes,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://civicwire.example/rss.xml":
            return httpx.Response(
                200,
                content=sample_feed_bytes,
                headers={"content-type": "application/rss+xml; charset=utf-8"},
            )
        if url == "https://civicwire.example/empty.xml":
            return httpx.Response(
                200,
                content=empty_feed_bytes,
                headers={"content-type": "application/rss+xml; charset=utf-8"},
            )
        if url == "https://civicwire.example/malformed.xml":
            return httpx.Response(
                200,
                content=b"<rss version='2.0'><channel><title>Broken<item><title>Unclosed",
                headers={"content-type": "application/xml"},
            )
        if url == "https://civicwire.example/not-a-feed.html":
            return httpx.Response(
                200,
                text="<html><body><p>Regular webpage, not an RSS feed.</p></body></html>",
                headers={"content-type": "text/html"},
            )
        if url == "https://civicwire.example/error.xml":
            return httpx.Response(500, text="Internal Server Error")
        if url == "https://civicwire.example/articles/transit-funding":
            return httpx.Response(
                200,
                text=TRANSIT_ARTICLE_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
            )
        if url == "https://civicwire.example/articles/park-budget":
            return httpx.Response(
                200,
                text=PARK_ARTICLE_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
            )
        if url == "https://civicwire.example/articles/grid-modernization":
            return httpx.Response(403, text="Forbidden")
        if url == "https://civicwire.example/articles/water-advisory":
            return httpx.Response(404, text="Not Found")
        return httpx.Response(404, text="Unknown URL")

    return httpx.Client(transport=httpx.MockTransport(handler))


class TestRssParsingAndService(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.sample_feed_bytes = (FIXTURES_DIR / "sample_feed.xml").read_bytes()
        self.empty_feed_bytes = (FIXTURES_DIR / "empty_feed.xml").read_bytes()
        self.http_client = _build_mock_http_client(
            self.sample_feed_bytes,
            self.empty_feed_bytes,
        )

    def tearDown(self) -> None:
        self.http_client.close()
        self.engine.dispose()

    def test_valid_feed_parsing_preserves_metadata_and_does_not_fabricate_missing_fields(self) -> None:
        parsed = parse_rss_feed_bytes(
            self.sample_feed_bytes,
            feed_url="https://civicwire.example/rss.xml",
        )
        self.assertEqual(parsed.title, "Civic Wire Municipal Feed")
        self.assertEqual(len(parsed.items), 4)

        # Item 0 has full metadata
        item0 = parsed.items[0]
        self.assertEqual(item0.title, "City Council Approves Regional Transit Funding Package")
        self.assertEqual(item0.url, "https://civicwire.example/articles/transit-funding")
        self.assertEqual(item0.author, "Elena Navarro")
        self.assertEqual(item0.published_at, "Tue, 24 Nov 2026 09:30:00 GMT")
        self.assertIsNone(item0.excerpt_text)  # Short teaser does not qualify as usable excerpt

        # Item 1 has NO author and NO published date — must remain None (never fabricated)
        item1 = parsed.items[1]
        self.assertEqual(item1.title, "Neighborhood Park Maintenance Schedule Released")
        self.assertEqual(item1.url, "https://civicwire.example/articles/park-budget")
        self.assertIsNone(item1.author)
        self.assertIsNone(item1.published_at)

        # Item 2 has usable multi-paragraph excerpt text
        item2 = parsed.items[2]
        self.assertIsNotNone(item2.excerpt_text)
        assert item2.excerpt_text is not None
        self.assertIn("substation modernization outline", item2.excerpt_text)
        self.assertIn("initial engineering assessments", item2.excerpt_text)

        # Item 3 has only a tiny unusable description
        item3 = parsed.items[3]
        self.assertIsNone(item3.excerpt_text)

    def test_ingest_rss_feed_handles_full_partial_excerpt_and_failed_items_together(self) -> None:
        with self.Session() as session:
            outcome = ingest_rss_feed(
                session,
                feed_url="https://civicwire.example/rss.xml",
                http_client=self.http_client,
            )

            self.assertEqual(outcome.feed_url, "https://civicwire.example/rss.xml")
            self.assertEqual(outcome.feed_title, "Civic Wire Municipal Feed")
            self.assertEqual(len(outcome.items), 4)
            self.assertEqual(outcome.ingested_count, 2)
            self.assertEqual(outcome.partial_excerpt_count, 1)
            self.assertEqual(outcome.failed_count, 1)

            # Item 0: Full article ingested via existing URL path with preserved RSS metadata
            i0 = outcome.items[0]
            self.assertEqual(i0.outcome, "ingested")
            self.assertFalse(i0.is_partial_excerpt)
            assert i0.article is not None
            self.assertEqual(i0.article.ingest_mode, "rss")
            self.assertEqual(i0.article.url, "https://civicwire.example/articles/transit-funding")
            self.assertEqual(i0.article.title, "City Council Approves Regional Transit Funding Package")
            self.assertEqual(i0.article.author, "Elena Navarro")
            self.assertEqual(i0.article.published_at, "Tue, 24 Nov 2026 09:30:00 GMT")
            self.assertEqual(
                i0.article.raw_html_hash,
                hashlib.sha256(TRANSIT_ARTICLE_HTML.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(
                i0.article.content_hash,
                compute_content_hash(i0.article.raw_text),
            )
            self.assertGreaterEqual(len(i0.article.paragraphs), 2)
            assert i0.article.feed_provenance is not None
            self.assertFalse(i0.article.feed_provenance.is_partial_excerpt)
            self.assertEqual(
                i0.article.feed_provenance.feed_url,
                "https://civicwire.example/rss.xml",
            )

            # Item 1: Full article ingested without fabricating missing author or published_at
            i1 = outcome.items[1]
            self.assertEqual(i1.outcome, "ingested")
            assert i1.article is not None
            self.assertEqual(i1.article.title, "Neighborhood Park Maintenance Schedule Released")
            self.assertIsNone(i1.article.author)
            self.assertIsNone(i1.article.published_at)
            self.assertGreaterEqual(len(i1.article.paragraphs), 2)

            # Item 2: Article URL returned 403, usable RSS excerpt stored ONLY as marked partial excerpt
            i2 = outcome.items[2]
            self.assertEqual(i2.outcome, "partial_excerpt")
            self.assertTrue(i2.is_partial_excerpt)
            self.assertIsNotNone(i2.error)
            self.assertIn("403", i2.error or "")
            assert i2.article is not None
            self.assertEqual(i2.article.ingest_mode, "rss")
            self.assertEqual(i2.article.status, "partial")
            self.assertIsNone(i2.article.raw_html_hash)
            self.assertEqual(i2.article.author, "Marcus Lindholm")
            self.assertEqual(i2.article.published_at, "Tue, 24 Nov 2026 11:00:00 GMT")
            self.assertIn("Partial RSS excerpt", i2.article.error_message or "")
            assert i2.article.feed_provenance is not None
            self.assertTrue(i2.article.feed_provenance.is_partial_excerpt)
            self.assertIn("403", i2.article.feed_provenance.fetch_error or "")
            self.assertEqual(len(i2.article.paragraphs), 2)

            # Item 3: Article URL returned 404 and feed had no usable text -> reported failed, not dropped
            i3 = outcome.items[3]
            self.assertEqual(i3.outcome, "failed")
            self.assertFalse(i3.is_partial_excerpt)
            self.assertIsNone(i3.article)
            self.assertEqual(i3.title, "Evening Water Main Inspection Notice")
            self.assertEqual(i3.url, "https://civicwire.example/articles/water-advisory")
            self.assertIn("404", i3.error or "")

            # Total stored articles = 3 (2 full + 1 marked partial excerpt)
            stored_articles = list(session.scalars(select(Article)).all())
            self.assertEqual(len(stored_articles), 3)

    def test_empty_malformed_non_feed_and_http_error_feeds_raise_explicit_errors(self) -> None:
        with self.Session() as session:
            existing = ingest_manual_article(
                session,
                raw_text="Retained Headline\n\nExisting paragraph that must survive RSS failures.",
                title="Retained Story",
            )
            existing_id = existing.id

            # 1. Empty valid RSS feed (0 items)
            with self.assertRaises(ExtractionError) as empty_ctx:
                ingest_rss_feed(
                    session,
                    feed_url="https://civicwire.example/empty.xml",
                    http_client=self.http_client,
                )
            self.assertIn("no items", str(empty_ctx.exception).lower())

            # 2. Malformed XML feed
            with self.assertRaises(ExtractionError) as malformed_ctx:
                ingest_rss_feed(
                    session,
                    feed_url="https://civicwire.example/malformed.xml",
                    http_client=self.http_client,
                )
            self.assertIn("malformed", str(malformed_ctx.exception).lower())

            # 3. Regular HTML page instead of RSS/Atom
            with self.assertRaises(ExtractionError):
                ingest_rss_feed(
                    session,
                    feed_url="https://civicwire.example/not-a-feed.html",
                    http_client=self.http_client,
                )

            # 4. HTTP 500 fetching feed
            with self.assertRaises(FetchError) as http_ctx:
                ingest_rss_feed(
                    session,
                    feed_url="https://civicwire.example/error.xml",
                    http_client=self.http_client,
                )
            self.assertIn("500", str(http_ctx.exception))

            # Existing article remains untouched
            stored = list(session.scalars(select(Article)).all())
            self.assertEqual([a.id for a in stored], [existing_id])


class TestRssApiUiAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step8_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.sample_feed_bytes = (FIXTURES_DIR / "sample_feed.xml").read_bytes()
        self.empty_feed_bytes = (FIXTURES_DIR / "empty_feed.xml").read_bytes()
        self.sample_pdf_bytes = (FIXTURES_DIR / "sample_article.pdf").read_bytes()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_api_and_html_rss_ingestion_summaries_partial_markings_dedup_and_errors(self) -> None:
        bullets = [
            "First grounded summary bullet for RSS item.",
            "Second grounded summary bullet for RSS item.",
            "Third grounded summary bullet for RSS item.",
        ]
        fake_model = FakeModelClient(self.model_config, bullets=bullets)
        http_client = _build_mock_http_client(self.sample_feed_bytes, self.empty_feed_bytes)
        app = create_app(
            settings=self.settings,
            model_client=fake_model,
            http_client=http_client,
        )

        try:
            with TestClient(app) as client:
                # 1. JSON API RSS ingestion
                res = client.post(
                    "/api/articles/rss",
                    json={"feed_url": "https://civicwire.example/rss.xml"},
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["feed_title"], "Civic Wire Municipal Feed")
                self.assertEqual(body["total_items"], 4)
                self.assertEqual(body["ingested_count"], 2)
                self.assertEqual(body["partial_excerpt_count"], 1)
                self.assertEqual(body["failed_count"], 1)
                self.assertEqual(body["summary_unavailable_count"], 0)
                self.assertIsNone(body["model_error"])

                items = body["items"]
                self.assertEqual(items[0]["outcome"], "ingested")
                self.assertEqual(items[0]["summary_status"], "summarized")
                self.assertEqual(items[0]["article"]["status"], "summarized")
                self.assertFalse(items[0]["article"]["is_partial_excerpt"])
                self.assertEqual(items[0]["article"]["author"], "Elena Navarro")

                # Item 1 has no fabricated metadata
                self.assertEqual(items[1]["outcome"], "ingested")
                self.assertIsNone(items[1]["article"]["author"])
                self.assertIsNone(items[1]["article"]["published_at"])

                # Item 2 is a partial RSS excerpt: even after summarizing, status MUST remain "partial"
                # and is_partial_excerpt MUST remain True (never presented as a full article!)
                self.assertEqual(items[2]["outcome"], "partial_excerpt")
                self.assertTrue(items[2]["is_partial_excerpt"])
                self.assertEqual(items[2]["summary_status"], "summarized")
                self.assertEqual(items[2]["article"]["status"], "partial")
                self.assertTrue(items[2]["article"]["is_partial_excerpt"])
                self.assertIn("403", items[2]["article"]["rss_fetch_error"])
                self.assertEqual(len(items[2]["article"]["summary_bullets"]), 3)

                # Item 3 failed explicitly and was not silently dropped
                self.assertEqual(items[3]["outcome"], "failed")
                self.assertIsNone(items[3]["article_id"])
                self.assertEqual(items[3]["summary_status"], "skipped")
                self.assertIn("404", items[3]["error"])

                # Check HTML detail page for partial RSS excerpt shows explicit warning
                partial_id = items[2]["article_id"]
                detail_res = client.get(f"/articles/{partial_id}")
                self.assertEqual(detail_res.status_code, 200)
                self.assertIn("Partial RSS Excerpt", detail_res.text)
                self.assertIn("Not the Full Article", detail_res.text)
                self.assertIn("https://civicwire.example/rss.xml", detail_res.text)

                # 2. Re-ingesting the same feed via HTML form triggers exact deduplication
                # and surfaces per-item report including the failed item
                html_res = client.post(
                    "/ingest/rss",
                    data={"feed_url": "https://civicwire.example/rss.xml"},
                )
                self.assertEqual(html_res.status_code, 200)
                self.assertIn("RSS Feed Ingestion Report", html_res.text)
                self.assertIn("Evening Water Main Inspection Notice", html_res.text)
                self.assertIn("Partial RSS Excerpt", html_res.text)
                self.assertIn("Exact duplicate", html_res.text)

                # 3. Empty & malformed feeds return 422; HTTP 500 returns 502 on API
                empty_api = client.post(
                    "/api/articles/rss",
                    json={"feed_url": "https://civicwire.example/empty.xml"},
                )
                self.assertEqual(empty_api.status_code, 422)
                self.assertIn("no items", empty_api.json()["detail"].lower())

                malformed_api = client.post(
                    "/api/articles/rss",
                    json={"feed_url": "https://civicwire.example/malformed.xml"},
                )
                self.assertEqual(malformed_api.status_code, 422)

                err_api = client.post(
                    "/api/articles/rss",
                    json={"feed_url": "https://civicwire.example/error.xml"},
                )
                self.assertEqual(err_api.status_code, 502)

                empty_html = client.post(
                    "/ingest/rss",
                    data={"feed_url": "https://civicwire.example/empty.xml"},
                )
                self.assertEqual(empty_html.status_code, 422)
                self.assertIn("Ingestion Error", empty_html.text)
        finally:
            http_client.close()

    def test_rss_ingestion_preserves_articles_and_paragraphs_when_model_unavailable(self) -> None:
        http_client = _build_mock_http_client(self.sample_feed_bytes, self.empty_feed_bytes)
        # Keep this scenario offline even when the developer has a live provider key configured.
        app = create_app(
            settings=self.settings,
            model_client=UnavailableModelClient(self.model_config, "GROQ_API_KEY is unavailable in this offline test."),
            http_client=http_client,
        )

        try:
            with TestClient(app) as client:
                res = client.post(
                    "/api/articles/rss",
                    json={"feed_url": "https://civicwire.example/rss.xml"},
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["ingested_count"], 2)
                self.assertEqual(body["partial_excerpt_count"], 1)
                self.assertEqual(body["failed_count"], 1)
                self.assertEqual(body["summary_unavailable_count"], 3)
                self.assertIsNotNone(body["model_error"])
                self.assertIn("GROQ_API_KEY", body["model_error"])

                # Every ingested article & its paragraphs are retained with status="partial"
                for idx in (0, 1, 2):
                    item = body["items"][idx]
                    self.assertEqual(item["summary_status"], "unavailable")
                    self.assertIn("GROQ_API_KEY", item["summary_error"])
                    article = item["article"]
                    assert article is not None
                    self.assertEqual(article["status"], "partial")
                    self.assertGreaterEqual(len(article["paragraphs"]), 2)

                # Verify persisted in DB via GET /api/articles
                listed = client.get("/api/articles")
                self.assertEqual(listed.status_code, 200)
                self.assertEqual(len(listed.json()), 3)

                # HTML route surfaces Summary Model Unavailable explicitly too
                html_res = client.post(
                    "/ingest/rss",
                    data={"feed_url": "https://civicwire.example/rss.xml"},
                )
                self.assertEqual(html_res.status_code, 200)
                self.assertIn("Summary Model Unavailable", html_res.text)
                self.assertIn("GROQ_API_KEY", html_res.text)
        finally:
            http_client.close()

    def test_alembic_upgrade_from_step7_to_step8_preserves_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Upgrade only to Step 7 revision and populate all Steps 1–7 tables.
        command.upgrade(alembic_cfg, "0005_step7_pdf_provenance")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("article_feed_provenance", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                manual_article = ingest_manual_article(
                    session,
                    raw_text="Pre-Step8 Headline\n\nPre-Step8 paragraph with exact verifiable quote.",
                    title="Pre-Step8 Manual Story",
                    outlet_name="Harbor Ledger",
                )
                manual_article.summary_json = json.dumps(
                    [
                        "First factual bullet preserved across Step 8 migration.",
                        "Second factual bullet preserved across Step 8 migration.",
                        "Third factual bullet preserved across Step 8 migration.",
                    ]
                )
                manual_article.summary_prompt_version = SUMMARY_PROMPT_VERSION
                manual_article.status = "summarized"

                pdf_article = ingest_pdf_article(
                    session,
                    pdf_bytes=self.sample_pdf_bytes,
                    filename="pre_step8.pdf",
                    outlet_name="Riverbend Bulletin",
                )

                session.add(
                    Claim(
                        article_id=manual_article.id,
                        paragraph_index=1,
                        quote="exact verifiable quote",
                        claim_text="A claim preserved across Step 8 migration.",
                        source_flag="unsourced",
                    )
                )
                session.add(
                    RemovedClaim(
                        article_id=manual_article.id,
                        paragraph_index=1,
                        quote="Pre-Step8 paragraph",
                        claim_text="Removed claim tombstone.",
                    )
                )
                session.add(
                    ArticleDuplicate(
                        article_id=manual_article.id,
                        canonical_article_id=manual_article.id,
                        duplicate_type=None,
                        similarity=None,
                        near_dedup_status="not_checked",
                        near_dedup_error=None,
                    )
                )
                set_cached_payload(
                    session,
                    CacheKey(
                        operation=CACHE_OP_SUMMARY,
                        content_hash=manual_article.content_hash,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                    ),
                    manual_article.summary_json,
                )
                session.add(
                    Run(
                        article_id=manual_article.id,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency=12.5,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                        status="succeeded",
                    )
                )
                session.commit()
                manual_id = manual_article.id
                pdf_id = pdf_article.id

            # Upgrade to Step 8 head.
            run_migrations(self.db_url)
            self.assertIn("article_feed_provenance", set(inspect(engine).get_table_names()))

            with Session() as session:
                self.assertEqual(len(list(session.scalars(select(Source)).all())), 2)
                reloaded_manual = session.get(Article, manual_id)
                reloaded_pdf = session.get(Article, pdf_id)
                assert reloaded_manual is not None
                assert reloaded_pdf is not None
                self.assertEqual(reloaded_manual.title, "Pre-Step8 Manual Story")
                self.assertEqual(reloaded_manual.status, "summarized")
                self.assertEqual(reloaded_pdf.ingest_mode, "pdf")
                self.assertEqual(len(list(session.scalars(select(Paragraph)).all())), 6)
                self.assertEqual(len(list(session.scalars(select(Claim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(RemovedClaim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleDuplicate)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleUploadProvenance)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ModelCacheEntry)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(Run)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleFeedProvenance)).all())), 0)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
