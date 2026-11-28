"""Unit tests for three-bullet summary generation, strict validation, and failure visibility."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from sqlalchemy import select

from news_analysis.core.config import load_model_config
from news_analysis.core.exceptions import ModelUnavailableError, SummaryValidationError
from news_analysis.core.model_client import build_model_client
from news_analysis.db.base import Base
from news_analysis.db.models import Article, Run
from news_analysis.db.session import create_engine_for_url, create_session_factory
from news_analysis.ingest.service import ingest_manual_article
from news_analysis.pipeline.prompts import SUMMARY_PROMPT_VERSION
from news_analysis.pipeline.summary import (
    count_words,
    decode_article_summary,
    summarize_article,
    validate_summary_bullets,
)
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestSummaryPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.fixture_text = (FIXTURES_DIR / "sample_article.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_validate_summary_accepts_three_bullets_at_exact_25_word_limit(self) -> None:
        twenty_five_words = " ".join(f"word{i}" for i in range(1, 26))
        self.assertEqual(count_words(twenty_five_words), 25)

        validated = validate_summary_bullets(
            [
                twenty_five_words,
                "Second short factual bullet.",
                "Third concise factual bullet.",
            ]
        )
        self.assertEqual(len(validated), 3)

    def test_validate_summary_rejects_fewer_than_three_bullets(self) -> None:
        with self.assertRaises(SummaryValidationError) as ctx:
            validate_summary_bullets(["Bullet one.", "Bullet two."])
        self.assertIn("exactly 3 bullets", str(ctx.exception))

    def test_validate_summary_rejects_more_than_three_bullets(self) -> None:
        with self.assertRaises(SummaryValidationError) as ctx:
            validate_summary_bullets(["One.", "Two.", "Three.", "Four."])
        self.assertIn("exactly 3 bullets", str(ctx.exception))

    def test_validate_summary_rejects_bullet_exceeding_25_words(self) -> None:
        twenty_six_words = " ".join(f"word{i}" for i in range(1, 27))
        self.assertEqual(count_words(twenty_six_words), 26)

        with self.assertRaises(SummaryValidationError) as ctx:
            validate_summary_bullets(
                [
                    "Short first bullet.",
                    twenty_six_words,
                    "Short third bullet.",
                ]
            )
        self.assertIn("25-word limit", str(ctx.exception))
        self.assertIn("26 words", str(ctx.exception))

    def test_validate_summary_rejects_empty_bullet(self) -> None:
        with self.assertRaises(SummaryValidationError):
            validate_summary_bullets(["Valid bullet.", "   ", "Another valid bullet."])

    def test_summarize_article_persists_valid_summary_and_run_metadata(self) -> None:
        fake_client = FakeModelClient(self.model_config)

        with self.Session() as session:
            article = ingest_manual_article(
                session,
                raw_text=self.fixture_text,
                title="City Transit Authority Approves $420 Million Rail Modernization Package",
            )
            bullets = summarize_article(session, article, fake_client)

            self.assertEqual(len(bullets), 3)
            self.assertTrue(all(count_words(b) <= 25 for b in bullets))
            self.assertEqual(article.status, "summarized")
            self.assertIsNone(article.error_message)
            self.assertEqual(article.summary_prompt_version, SUMMARY_PROMPT_VERSION)
            self.assertEqual(decode_article_summary(article), bullets)

            self.assertEqual(len(fake_client.calls), 1)
            self.assertEqual(fake_client.calls[0].temperature, 0.0)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].provider, "groq")
            self.assertEqual(runs[0].model, "Qwen3.8-27B")
            self.assertEqual(runs[0].prompt_version, SUMMARY_PROMPT_VERSION)
            self.assertEqual(runs[0].status, "succeeded")
            self.assertEqual(runs[0].tokens, 180)
            self.assertGreater(runs[0].latency, 0.0)

    def test_summarize_article_rejects_invalid_model_output_and_keeps_article_partial(self) -> None:
        bad_client = FakeModelClient(
            self.model_config,
            response_text=json.dumps({"bullets": ["Only two bullets here.", "Missing a third bullet."]}),
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            with self.assertRaises(SummaryValidationError):
                summarize_article(session, article, bad_client)

            stored = session.get(Article, article.id)
            self.assertIsNotNone(stored)
            self.assertEqual(stored.status, "partial")
            self.assertIn("exactly 3 bullets", stored.error_message or "")
            self.assertEqual(len(stored.paragraphs), 5)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 3)
            self.assertTrue(all(r.status == "failed" for r in runs))

    def test_model_unavailable_preserves_article_and_surfaces_error(self) -> None:
        unavailable_client = build_model_client(self.model_config)

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            with self.assertRaises(ModelUnavailableError):
                summarize_article(session, article, unavailable_client)

            stored = session.get(Article, article.id)
            self.assertIsNotNone(stored)
            self.assertEqual(stored.status, "partial")
            self.assertIn("Qwen3.8-27B", stored.error_message or "")
            self.assertEqual(len(stored.paragraphs), 5)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].status, "failed")
            self.assertEqual(runs[0].provider, "groq")
            self.assertEqual(runs[0].model, "Qwen3.8-27B")


if __name__ == "__main__":
    unittest.main()
