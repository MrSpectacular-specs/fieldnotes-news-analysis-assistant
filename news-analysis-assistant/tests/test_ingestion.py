"""Unit tests for manual ingestion, mocked URL fetching, extraction errors, hashing, and paragraph indexing."""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

import httpx

from news_analysis.core.exceptions import ExtractionError, FetchError, IngestionError
from news_analysis.db.base import Base
from news_analysis.db.session import create_engine_for_url, create_session_factory
from news_analysis.ingest.hashing import compute_content_hash, compute_raw_html_hash
from news_analysis.ingest.paragraphs import split_paragraphs
from news_analysis.ingest.service import ingest_manual_article, ingest_url_article

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class TestArticleIngestion(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_manual_ingestion_stores_metadata_hash_and_stable_paragraphs(self) -> None:
        fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")

        with self.Session() as session:
            article = ingest_manual_article(
                session,
                raw_text=fixture_text,
                title="City Transit Authority Approves $420 Million Rail Modernization Package",
                outlet_name="Metro Civic Desk",
                author="Jordan Patel",
                published_at="2026-11-24",
                language="en",
            )

            self.assertEqual(article.ingest_mode, "manual")
            self.assertEqual(article.status, "ingested")
            self.assertIsNone(article.raw_html_hash)
            self.assertEqual(article.author, "Jordan Patel")
            self.assertEqual(article.published_at, "2026-11-24")
            self.assertEqual(article.language, "en")
            self.assertIsNotNone(article.outlet)
            self.assertEqual(article.outlet.name, "Metro Civic Desk")
            self.assertEqual(article.content_hash, compute_content_hash(article.raw_text))

            paragraphs = sorted(article.paragraphs, key=lambda p: p.index)
            self.assertEqual(len(paragraphs), 5)
            self.assertEqual([p.index for p in paragraphs], [0, 1, 2, 3, 4])
            self.assertIn("$420 million rail modernization package", paragraphs[1].text)
            self.assertIn("March 2027", paragraphs[4].text)

    def test_manual_ingestion_rejects_empty_text(self) -> None:
        with self.Session() as session:
            with self.assertRaises(IngestionError):
                ingest_manual_article(session, raw_text="   \n\n\t  ")

    def test_stable_paragraph_indexes_are_deterministic(self) -> None:
        raw = "First paragraph.\r\n\r\nSecond   paragraph\nwrapped line.\n\n\nThird paragraph."
        first_run = split_paragraphs(raw)
        second_run = split_paragraphs(raw)

        self.assertEqual(first_run, second_run)
        self.assertEqual(
            first_run,
            [
                "First paragraph.",
                "Second paragraph wrapped line.",
                "Third paragraph.",
            ],
        )

    def test_url_ingestion_with_mocked_http_response_and_raw_html_hash(self) -> None:
        html_bytes = (FIXTURES_DIR / "sample_article.html").read_bytes()
        expected_html_hash = hashlib.sha256(html_bytes).hexdigest()
        article_url = "https://news.example.org/metro/rail-modernization-2026"

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), article_url)
            return httpx.Response(
                status_code=200,
                content=html_bytes,
                headers={"content-type": "text/html; charset=utf-8"},
            )

        mock_client = httpx.Client(transport=httpx.MockTransport(handler))
        try:
            with self.Session() as session:
                article = ingest_url_article(
                    session,
                    url=article_url,
                    http_client=mock_client,
                )

                self.assertEqual(article.ingest_mode, "url")
                self.assertEqual(article.url, article_url)
                self.assertEqual(article.raw_html_hash, expected_html_hash)
                self.assertEqual(article.raw_html_hash, compute_raw_html_hash(html_bytes))
                self.assertEqual(article.content_hash, compute_content_hash(article.raw_text))
                self.assertIsNotNone(article.outlet)
                self.assertEqual(article.outlet.domain, "news.example.org")
                self.assertIn("Rail Modernization Package", article.title or "")

                paragraphs = sorted(article.paragraphs, key=lambda p: p.index)
                self.assertGreaterEqual(len(paragraphs), 4)
                self.assertEqual([p.index for p in paragraphs], list(range(len(paragraphs))))
                combined = "\n".join(p.text for p in paragraphs)
                self.assertIn("Elena Alvarez", combined)
                self.assertIn("Regional Taxpayers Coalition", combined)
        finally:
            mock_client.close()

    def test_url_ingestion_handles_http_fetch_failure(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code=404, text="Not Found")

        mock_client = httpx.Client(transport=httpx.MockTransport(handler))
        try:
            with self.Session() as session:
                with self.assertRaises(FetchError) as ctx:
                    ingest_url_article(
                        session,
                        url="https://news.example.org/missing-story",
                        http_client=mock_client,
                    )
                self.assertIn("404", str(ctx.exception))
        finally:
            mock_client.close()

    def test_url_ingestion_rejects_invalid_url(self) -> None:
        with self.Session() as session:
            with self.assertRaises(FetchError):
                ingest_url_article(session, url="ftp://example.org/file.txt")

    def test_url_ingestion_handles_extraction_failure(self) -> None:
        empty_html = (FIXTURES_DIR / "empty_page.html").read_bytes()

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=200,
                content=empty_html,
                headers={"content-type": "text/html; charset=utf-8"},
            )

        mock_client = httpx.Client(transport=httpx.MockTransport(handler))
        try:
            with self.Session() as session:
                with self.assertRaises(ExtractionError):
                    ingest_url_article(
                        session,
                        url="https://news.example.org/empty",
                        http_client=mock_client,
                    )
        finally:
            mock_client.close()


if __name__ == "__main__":
    unittest.main()
