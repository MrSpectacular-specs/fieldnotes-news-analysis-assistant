"""Unit tests for Alembic migrations and Step 1 FastAPI HTML + JSON routes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings, load_model_config
from news_analysis.core.model_client import UnavailableModelClient
from news_analysis.db.models import Article
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.service import ingest_manual_article
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestMigrationsAndApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_alembic_migration_creates_schema_and_preserves_existing_data(self) -> None:
        run_migrations(self.db_url)

        engine = create_engine_for_url(self.db_url)
        try:
            tables = set(inspect(engine).get_table_names())
            self.assertTrue({"sources", "articles", "paragraphs", "runs", "alembic_version"}.issubset(tables))

            Session = create_session_factory(engine)
            fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")
            with Session() as session:
                article = ingest_manual_article(session, raw_text=fixture_text, title="Persisted Story")
                article_id = article.id

            # Re-running migrations must not lose existing data.
            run_migrations(self.db_url)

            with Session() as session:
                reloaded = session.scalar(select(Article).where(Article.id == article_id))
                self.assertIsNotNone(reloaded)
                self.assertEqual(reloaded.title, "Persisted Story")
                self.assertEqual(len(reloaded.paragraphs), 5)
        finally:
            engine.dispose()

    def test_api_manual_and_url_ingest_with_fake_model_and_mock_http(self) -> None:
        html_bytes = (FIXTURES_DIR / "sample_article.html").read_bytes()
        empty_html = (FIXTURES_DIR / "empty_page.html").read_bytes()

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/story":
                return httpx.Response(200, content=html_bytes, headers={"content-type": "text/html"})
            if request.url.path == "/empty":
                return httpx.Response(200, content=empty_html, headers={"content-type": "text/html"})
            return httpx.Response(500, text="Upstream error")

        mock_http = httpx.Client(transport=httpx.MockTransport(handler))
        fake_model = FakeModelClient(self.model_config)
        app = create_app(settings=self.settings, model_client=fake_model, http_client=mock_http)

        try:
            with TestClient(app) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["provider"], "groq")
                self.assertEqual(health.json()["model"], "Qwen3.8-27B")

                # Manual JSON ingest
                fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")
                res = client.post(
                    "/api/articles/manual",
                    json={"raw_text": fixture_text, "title": "Manual Story", "outlet_name": "Civic Wire"},
                )
                self.assertEqual(res.status_code, 201)
                data = res.json()
                self.assertEqual(data["status"], "summarized")
                self.assertEqual(len(data["summary_bullets"]), 3)
                self.assertEqual([p["index"] for p in data["paragraphs"]], [0, 1, 2, 3, 4])

                # URL JSON ingest
                url_res = client.post(
                    "/api/articles/url",
                    json={"url": "https://news.example.org/story"},
                )
                self.assertEqual(url_res.status_code, 201)
                url_data = url_res.json()
                self.assertEqual(url_data["status"], "summarized")
                self.assertIsNotNone(url_data["raw_html_hash"])
                self.assertGreaterEqual(len(url_data["paragraphs"]), 4)

                # Extraction failure returns clear 422 error
                empty_res = client.post(
                    "/api/articles/url",
                    json={"url": "https://news.example.org/empty"},
                )
                self.assertEqual(empty_res.status_code, 422)
                self.assertIn("readable article body", empty_res.json()["detail"].lower())

                # Fetch failure returns clear 502 error
                err_res = client.post(
                    "/api/articles/url",
                    json={"url": "https://news.example.org/broken"},
                )
                self.assertEqual(err_res.status_code, 502)

                # Server-rendered HTML views work cleanly
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                self.assertIn("News Analysis Assistant", home.text)
                self.assertIn("Manual Story", home.text)

                detail = client.get(f"/articles/{data['id']}")
                self.assertEqual(detail.status_code, 200)
                self.assertIn("Three-Bullet Summary", detail.text)
                self.assertIn("[0]", detail.text)
        finally:
            mock_http.close()

    def test_api_summary_retry_route_returns_article_and_summary(self) -> None:
        fake_model = FakeModelClient(self.model_config)
        app = create_app(settings=self.settings, model_client=fake_model)
        fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")

        with TestClient(app) as client:
            created = client.post(
                "/api/articles/manual",
                json={"raw_text": fixture_text, "title": "Summary Retry Route"},
            )
            self.assertEqual(created.status_code, 201)
            article_id = created.json()["id"]

            refreshed = client.post(f"/api/articles/{article_id}/summarize")
            self.assertEqual(refreshed.status_code, 200)
            self.assertEqual(refreshed.json()["id"], article_id)
            self.assertEqual(len(refreshed.json()["summary_bullets"]), 3)
            self.assertEqual(refreshed.json()["status"], "summarized")

    def test_default_unavailable_model_surfaces_error_and_preserves_article(self) -> None:
        app = create_app(
            settings=self.settings,
            model_client=UnavailableModelClient(self.model_config, "GROQ_API_KEY is unavailable in this offline test."),
        )
        fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")

        with TestClient(app) as client:
            # JSON endpoint surfaces 503 + ModelUnavailableError while keeping article saved
            api_res = client.post(
                "/api/articles/manual",
                json={"raw_text": fixture_text, "title": "Preserved Partial Story"},
            )
            self.assertEqual(api_res.status_code, 503)
            payload = api_res.json()
            self.assertEqual(payload["error"], "ModelUnavailableError")
            self.assertEqual(payload["article"]["status"], "partial")
            self.assertEqual(len(payload["article"]["paragraphs"]), 5)

            # HTML form submission redirects to detail page with visible error callout
            form_res = client.post(
                "/ingest/manual",
                data={"raw_text": fixture_text, "title": "HTML Partial Story"},
                follow_redirects=True,
            )
            self.assertEqual(form_res.status_code, 200)
            self.assertIn("Summary Unavailable / Partial Article", form_res.text)
            self.assertIn("Qwen3.8-27B", form_res.text)
            self.assertIn("[0]", form_res.text)



if __name__ == "__main__":
    unittest.main()
