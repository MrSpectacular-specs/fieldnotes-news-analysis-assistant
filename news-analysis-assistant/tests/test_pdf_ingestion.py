"""Offline unit tests for Step 7 text-based PDF upload ingestion, provenance, error handling, and migration."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings, load_model_config
from news_analysis.core.exceptions import ExtractionError
from news_analysis.core.model_client import UnavailableModelClient
from news_analysis.db.base import Base
from news_analysis.db.models import (
    Article,
    ArticleDuplicate,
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
from news_analysis.ingest.pdf_extractor import extract_article_from_pdf, sanitize_pdf_filename
from news_analysis.ingest.service import ingest_manual_article, ingest_pdf_article
from news_analysis.pipeline.cache import CACHE_OP_SUMMARY, CacheKey, set_cached_payload
from news_analysis.pipeline.prompts import SUMMARY_PROMPT_VERSION
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestPdfExtractionAndService(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.sample_pdf_bytes = (FIXTURES_DIR / "sample_article.pdf").read_bytes()
        self.no_text_pdf_bytes = (FIXTURES_DIR / "no_text_scan.pdf").read_bytes()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_extracts_text_metadata_and_stores_stable_paragraphs_and_provenance(self) -> None:
        with self.Session() as session:
            article = ingest_pdf_article(
                session,
                pdf_bytes=self.sample_pdf_bytes,
                filename="../../reports/riverbend_sensors.pdf",
                outlet_name="Riverbend Bulletin",
            )

            self.assertEqual(article.ingest_mode, "pdf")
            # Must NEVER fabricate a URL for an uploaded PDF.
            self.assertIsNone(article.url)
            self.assertIsNone(article.raw_html_hash)
            self.assertEqual(
                article.title,
                "Riverbend Water District Deploys Automated Sensor Network",
            )
            self.assertEqual(article.author, "Hannah Morales")
            self.assertEqual(article.content_hash, compute_content_hash(article.raw_text))

            paragraphs = sorted(article.paragraphs, key=lambda p: p.index)
            self.assertEqual([p.index for p in paragraphs], [0, 1, 2, 3])
            self.assertIn("64 automated water-quality sensors", paragraphs[1].text)
            self.assertIn("Chief Engineer Samuel Okafor", paragraphs[2].text)
            self.assertIn("Civic Infrastructure Office", paragraphs[3].text)

            prov = article.upload_provenance
            assert prov is not None
            self.assertEqual(prov.source_filename, "riverbend_sensors.pdf")
            self.assertEqual(
                prov.raw_file_hash,
                hashlib.sha256(self.sample_pdf_bytes).hexdigest(),
            )
            self.assertEqual(prov.page_count, 2)

    def test_rejects_empty_invalid_and_image_only_pdfs_while_retaining_existing_articles(self) -> None:
        self.assertEqual(sanitize_pdf_filename(r"C:\docs\brief.pdf"), "brief.pdf")

        with self.Session() as session:
            existing = ingest_manual_article(
                session,
                raw_text="Existing Headline\n\nExisting stored article paragraph that must be retained.",
                title="Existing Story",
            )
            existing_id = existing.id

            # 1. Empty PDF upload
            with self.assertRaises(ExtractionError) as empty_ctx:
                ingest_pdf_article(session, pdf_bytes=b"", filename="empty.pdf")
            self.assertIn("empty", str(empty_ctx.exception).lower())

            # 2. Invalid/corrupt non-PDF bytes
            with self.assertRaises(ExtractionError) as invalid_ctx:
                ingest_pdf_article(
                    session,
                    pdf_bytes=b"not a real pdf binary payload",
                    filename="corrupt.pdf",
                )
            self.assertIn("not a valid readable pdf", str(invalid_ctx.exception).lower())

            # 3. Valid PDF with no extractable text (scanned image-only simulation, no OCR)
            with self.assertRaises(ExtractionError) as scan_ctx:
                ingest_pdf_article(
                    session,
                    pdf_bytes=self.no_text_pdf_bytes,
                    filename="no_text_scan.pdf",
                )
            self.assertIn("no extractable text", str(scan_ctx.exception).lower())
            self.assertIn("ocr", str(scan_ctx.exception).lower())

            # Existing article and paragraphs are completely untouched.
            articles = list(session.scalars(select(Article)).all())
            self.assertEqual([a.id for a in articles], [existing_id])
            self.assertEqual(len(articles[0].paragraphs), 2)
            self.assertEqual(len(list(session.scalars(select(ArticleUploadProvenance)).all())), 0)

    def test_extract_article_from_pdf_unit_helper(self) -> None:
        extracted = extract_article_from_pdf(
            self.sample_pdf_bytes,
            filename="sample_article.pdf",
        )
        self.assertEqual(extracted.filename, "sample_article.pdf")
        self.assertEqual(extracted.page_count, 2)
        self.assertIn("Riverbend Water District", extracted.text)


class TestPdfApiUiAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step7_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.sample_pdf_bytes = (FIXTURES_DIR / "sample_article.pdf").read_bytes()
        self.no_text_pdf_bytes = (FIXTURES_DIR / "no_text_scan.pdf").read_bytes()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_api_and_html_pdf_upload_summary_error_handling_and_exact_dedup(self) -> None:
        summary_bullets = [
            "Riverbend Water District installed 64 automated water-quality sensors under a $9.4 million bond.",
            "Chief Engineer Samuel Okafor said telemetry will alert operators to turbidity spikes within three minutes.",
            "A Civic Infrastructure Office audit found the rollout finished two months early and $420,000 under budget.",
        ]
        fake_model = FakeModelClient(self.model_config, bullets=summary_bullets)
        app = create_app(settings=self.settings, model_client=fake_model)

        with TestClient(app) as client:
            # 1. Valid PDF upload via JSON API
            res = client.post(
                "/api/articles/pdf",
                files={"file": ("riverbend_release.pdf", self.sample_pdf_bytes, "application/pdf")},
                data={"outlet_name": "Riverbend District Press"},
            )
            self.assertEqual(res.status_code, 201)
            body = res.json()
            self.assertEqual(body["ingest_mode"], "pdf")
            self.assertIsNone(body["url"])
            self.assertEqual(body["source_filename"], "riverbend_release.pdf")
            self.assertEqual(body["page_count"], 2)
            self.assertEqual(body["status"], "summarized")
            self.assertEqual(len(body["summary_bullets"]), 3)
            self.assertEqual(len(body["paragraphs"]), 4)
            article_id = body["id"]

            # 2. Uploading the same PDF via HTML form succeeds, redirects, and marks exact duplicate
            html_res = client.post(
                "/ingest/pdf",
                files={"file": ("riverbend_copy.pdf", self.sample_pdf_bytes, "application/pdf")},
                data={"outlet_name": "Civic Archive"},
                follow_redirects=False,
            )
            self.assertEqual(html_res.status_code, 303)
            second_location = html_res.headers["location"]
            detail_res = client.get(second_location)
            self.assertEqual(detail_res.status_code, 200)
            self.assertIn("riverbend_copy.pdf", detail_res.text)
            self.assertIn("Exact duplicate", detail_res.text)
            self.assertIn(f"Article #{article_id}", detail_res.text)

            # 3. Invalid and no-text PDFs return 422 and retain existing articles
            bad_api = client.post(
                "/api/articles/pdf",
                files={"file": ("broken.pdf", b"corrupt bytes", "application/pdf")},
            )
            self.assertEqual(bad_api.status_code, 422)

            scan_api = client.post(
                "/api/articles/pdf",
                files={"file": ("no_text_scan.pdf", self.no_text_pdf_bytes, "application/pdf")},
            )
            self.assertEqual(scan_api.status_code, 422)
            self.assertIn("no extractable text", scan_api.json()["detail"].lower())

            empty_html = client.post(
                "/ingest/pdf",
                files={"file": ("empty.pdf", b"", "application/pdf")},
            )
            self.assertEqual(empty_html.status_code, 422)
            self.assertIn("Ingestion Error", empty_html.text)

            # Both previously ingested PDF articles remain intact.
            listed = client.get("/api/articles")
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(len(listed.json()), 2)

    def test_pdf_upload_preserves_article_and_paragraphs_when_model_unavailable(self) -> None:
        # Keep this scenario offline even when the developer has a live provider key configured.
        offline_model = UnavailableModelClient(
            load_model_config(self.settings.models_config_path),
            "GROQ_API_KEY is unavailable in this offline test.",
        )
        app = create_app(settings=self.settings, model_client=offline_model)

        with TestClient(app) as client:
            res = client.post(
                "/api/articles/pdf",
                files={"file": ("sample_article.pdf", self.sample_pdf_bytes, "application/pdf")},
            )
            self.assertEqual(res.status_code, 503)
            payload = res.json()
            self.assertEqual(payload["error"], "ModelUnavailableError")
            self.assertIn("GROQ_API_KEY", payload["detail"])
            article = payload["article"]
            self.assertEqual(article["ingest_mode"], "pdf")
            self.assertIsNone(article["url"])
            self.assertEqual(article["source_filename"], "sample_article.pdf")
            self.assertEqual(article["status"], "partial")
            self.assertEqual(len(article["paragraphs"]), 4)

            # Stored article remains accessible via GET and HTML detail view.
            fetched = client.get(f"/api/articles/{article['id']}")
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.json()["source_filename"], "sample_article.pdf")

    def test_alembic_upgrade_from_step5_to_step7_preserves_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Upgrade only to Step 5 revision and populate all Steps 1–5 tables.
        command.upgrade(alembic_cfg, "0004_step5_deduplication")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("article_upload_provenance", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                article = ingest_manual_article(
                    session,
                    raw_text="Pre-Step7 Headline\n\nPre-Step7 paragraph one with exact verifiable quote.",
                    title="Pre-Step7 Story",
                    outlet_name="Harbor Ledger",
                )
                article.summary_json = json.dumps(
                    [
                        "First factual bullet preserved across migration.",
                        "Second factual bullet preserved across migration.",
                        "Third factual bullet preserved across migration.",
                    ]
                )
                article.summary_prompt_version = SUMMARY_PROMPT_VERSION
                article.status = "summarized"

                session.add(
                    Claim(
                        article_id=article.id,
                        paragraph_index=1,
                        quote="exact verifiable quote",
                        claim_text="A claim preserved across Step 7 migration.",
                        source_flag="unsourced",
                    )
                )
                session.add(
                    RemovedClaim(
                        article_id=article.id,
                        paragraph_index=1,
                        quote="Pre-Step7 paragraph one",
                        claim_text="Removed tombstone.",
                    )
                )
                session.add(
                    ArticleDuplicate(
                        article_id=article.id,
                        canonical_article_id=article.id,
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
                        content_hash=article.content_hash,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                    ),
                    article.summary_json,
                )
                session.add(
                    Run(
                        article_id=article.id,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=None,
                        cost=None,
                        latency=10.0,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                        status="succeeded",
                    )
                )
                session.commit()
                article_id = article.id

            # Upgrade to Step 7 head.
            run_migrations(self.db_url)
            self.assertIn("article_upload_provenance", set(inspect(engine).get_table_names()))

            with Session() as session:
                self.assertEqual(len(list(session.scalars(select(Source)).all())), 1)
                reloaded = session.get(Article, article_id)
                assert reloaded is not None
                self.assertEqual(reloaded.title, "Pre-Step7 Story")
                self.assertEqual(reloaded.status, "summarized")
                self.assertEqual(len(list(session.scalars(select(Paragraph)).all())), 2)
                self.assertEqual(len(list(session.scalars(select(Claim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(RemovedClaim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ArticleDuplicate)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ModelCacheEntry)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(Run)).all())), 1)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
