"""Unit tests for Step 3 claim sourcing classification, grounding pre-check, atomic batch updates, and UI/API."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings, load_model_config
from news_analysis.core.exceptions import ClaimClassificationError, ModelUnavailableError
from news_analysis.core.model_client import build_model_client
from news_analysis.db.base import Base
from news_analysis.db.models import Article, Claim, Run
from news_analysis.db.session import create_engine_for_url, create_session_factory
from news_analysis.ingest.service import ingest_manual_article
from news_analysis.pipeline.claims import extract_claims_for_article
from news_analysis.pipeline.classification import (
    SOURCE_FLAG_PARTIALLY_SOURCED,
    SOURCE_FLAG_SOURCED,
    SOURCE_FLAG_UNSOURCED,
    classify_claims_for_article,
    validate_source_flag,
)
from news_analysis.pipeline.prompts import CLAIM_CLASSIFICATION_PROMPT_VERSION
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class _ExplodingModelClient:
    """Fake model client that raises an unexpected runtime error during classification."""

    def __init__(self, config) -> None:
        self.config = config
        self.called = False

    def generate(self, *, prompt: str, system_prompt: str | None = None, temperature: float = 0.0):
        self.called = True
        raise RuntimeError("Simulated upstream classifier failure")


class TestClaimClassificationPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.fixture_text = (FIXTURES_DIR / "port_expansion_article.txt").read_text(encoding="utf-8")

        self.quote_sourced_person = (
            "Port Director Hannah Sato said at Wednesday's board hearing that the "
            "2026 Maritime Environmental Assessment cleared Phase One berth construction "
            "to begin in May 2027."
        )
        self.quote_partial = (
            "Container crane deliveries could slip by six months if steel tariffs widen, "
            "according to shipping industry officials familiar with the contract negotiations."
        )
        self.quote_unsourced = (
            "Dredging operations will expand berth capacity by 22 percent and add "
            "450 permanent terminal jobs over three years."
        )
        self.quote_sourced_doc = (
            "The State Auditor's November 2026 Fiscal Review concluded that port lease "
            "revenues will cover 78 percent of projected bond repayments through 2035."
        )

    def tearDown(self) -> None:
        self.engine.dispose()

    def _seed_grounded_claims(self, session) -> tuple[Article, list[Claim]]:
        article = ingest_manual_article(
            session,
            raw_text=self.fixture_text,
            title="Harbor Authority Moves Forward With Deepwater Port Expansion",
            outlet_name="Maritime Ledger",
        )
        extractor_payload = json.dumps(
            [
                {
                    "paragraph_index": 1,
                    "quote": self.quote_sourced_person,
                    "claim_text": "Phase One berth construction was cleared to begin in May 2027.",
                },
                {
                    "paragraph_index": 2,
                    "quote": self.quote_partial,
                    "claim_text": "Container crane deliveries could be delayed by six months if steel tariffs widen.",
                },
                {
                    "paragraph_index": 3,
                    "quote": self.quote_unsourced,
                    "claim_text": "Dredging will expand berth capacity by 22 percent and add 450 permanent jobs.",
                },
                {
                    "paragraph_index": 4,
                    "quote": self.quote_sourced_doc,
                    "claim_text": "Port lease revenues will cover 78 percent of projected bond repayments through 2035.",
                },
            ]
        )
        extractor = FakeModelClient(self.model_config, response_text=extractor_payload)
        outcome = extract_claims_for_article(session, article, extractor)
        return article, outcome.accepted_claims

    def test_validate_source_flag_accepts_exact_prd_labels_only(self) -> None:
        self.assertEqual(validate_source_flag("sourced"), SOURCE_FLAG_SOURCED)
        self.assertEqual(validate_source_flag("partially sourced"), SOURCE_FLAG_PARTIALLY_SOURCED)
        self.assertEqual(validate_source_flag("unsourced"), SOURCE_FLAG_UNSOURCED)

        for bad_label in ("partial", "Sourced", "UNSOURCED", "verified", "", None, 123):
            with self.assertRaises(ClaimClassificationError):
                validate_source_flag(bad_label)

    def test_classifies_all_three_labels_preserves_fields_and_logs_run(self) -> None:
        with self.Session() as session:
            article, claims = self._seed_grounded_claims(session)
            # Confirm unclassified claims start nullable.
            self.assertTrue(all(c.source_flag is None for c in claims))

            original_snapshots = [
                (c.id, c.paragraph_index, c.quote, c.claim_text)
                for c in claims
            ]

            classifier_payload = json.dumps(
                [
                    {"claim_id": claims[0].id, "source_flag": "sourced"},
                    {"claim_id": claims[1].id, "source_flag": "partially sourced"},
                    {"claim_id": claims[2].id, "source_flag": "unsourced"},
                    {"claim_id": claims[3].id, "source_flag": "sourced"},
                ]
            )
            fake_classifier = FakeModelClient(
                self.model_config,
                response_text=classifier_payload,
                tokens=245,
                cost=0.0007,
                latency_ms=18.2,
            )

            outcome = classify_claims_for_article(session, article, fake_classifier)

            self.assertEqual(outcome.prompt_version, CLAIM_CLASSIFICATION_PROMPT_VERSION)
            self.assertEqual(len(fake_classifier.calls), 1)
            self.assertEqual(fake_classifier.calls[0].temperature, 0.0)

            stored = list(
                session.scalars(
                    select(Claim)
                    .where(Claim.article_id == article.id)
                    .order_by(Claim.paragraph_index, Claim.id)
                ).all()
            )
            self.assertEqual(
                [c.source_flag for c in stored],
                ["sourced", "partially sourced", "unsourced", "sourced"],
            )
            # Quote, paragraph_index, and claim_text must remain byte-for-byte unchanged.
            self.assertEqual(
                [(c.id, c.paragraph_index, c.quote, c.claim_text) for c in stored],
                original_snapshots,
            )

            classification_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_CLASSIFICATION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(classification_runs), 1)
            self.assertEqual(classification_runs[0].provider, "groq")
            self.assertEqual(classification_runs[0].model, "Qwen3.8-27B")
            self.assertEqual(classification_runs[0].status, "succeeded")
            self.assertEqual(classification_runs[0].tokens, 245)

    def test_invalid_label_in_batch_does_not_partially_update_any_claim(self) -> None:
        with self.Session() as session:
            article, claims = self._seed_grounded_claims(session)

            # First 3 labels are valid, 4th label is invalid ("partial" instead of "partially sourced").
            bad_batch_payload = json.dumps(
                [
                    {"claim_id": claims[0].id, "source_flag": "sourced"},
                    {"claim_id": claims[1].id, "source_flag": "partially sourced"},
                    {"claim_id": claims[2].id, "source_flag": "unsourced"},
                    {"claim_id": claims[3].id, "source_flag": "partial"},
                ]
            )
            fake_classifier = FakeModelClient(self.model_config, response_text=bad_batch_payload)

            with self.assertRaises(ClaimClassificationError) as ctx:
                classify_claims_for_article(session, article, fake_classifier)
            self.assertIn("Invalid source_flag", str(ctx.exception))

            # Every single claim must remain unclassified (NULL); zero partial updates!
            stored = list(
                session.scalars(
                    select(Claim).where(Claim.article_id == article.id)
                ).all()
            )
            self.assertTrue(all(c.source_flag is None for c in stored))

            failed_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_CLASSIFICATION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(failed_runs), 3)
            self.assertTrue(all(r.status == "failed" for r in failed_runs))

    def test_classifier_failure_and_missing_claim_id_leave_claims_unclassified(self) -> None:
        with self.Session() as session:
            article, claims = self._seed_grounded_claims(session)

            # Case 1: Classifier raises runtime failure.
            exploding = _ExplodingModelClient(self.model_config)
            with self.assertRaises(RuntimeError):
                classify_claims_for_article(session, article, exploding)
            self.assertTrue(exploding.called)

            # Case 2: Classifier omits one claim from the batch.
            incomplete_payload = json.dumps(
                [
                    {"claim_id": claims[0].id, "source_flag": "sourced"},
                    {"claim_id": claims[1].id, "source_flag": "partially sourced"},
                    {"claim_id": claims[2].id, "source_flag": "unsourced"},
                ]
            )
            incomplete_client = FakeModelClient(self.model_config, response_text=incomplete_payload)
            with self.assertRaises(ClaimClassificationError) as ctx:
                classify_claims_for_article(session, article, incomplete_client)
            self.assertIn("omitted", str(ctx.exception).lower())

            stored = list(
                session.scalars(
                    select(Claim).where(Claim.article_id == article.id)
                ).all()
            )
            self.assertTrue(all(c.source_flag is None for c in stored))

    def test_rejects_ungrounded_persisted_claim_without_repairing_or_calling_model(self) -> None:
        with self.Session() as session:
            article, claims = self._seed_grounded_claims(session)

            # Corrupt a persisted claim's quote so it no longer matches its stored paragraph.
            corrupted_quote = "Port Director Hannah Sato altered quote not in paragraph"
            claims[0].quote = corrupted_quote
            session.commit()

            fake_classifier = FakeModelClient(
                self.model_config,
                response_text=json.dumps(
                    [{"claim_id": c.id, "source_flag": "sourced"} for c in claims]
                ),
            )

            with self.assertRaises(ClaimClassificationError) as ctx:
                classify_claims_for_article(session, article, fake_classifier)

            self.assertIn("ungrounded", str(ctx.exception).lower())
            # Model must NOT be invoked when pre-classification grounding check fails.
            self.assertEqual(len(fake_classifier.calls), 0)

            # Corrupted quote must NOT be repaired and all claims remain unclassified.
            reloaded = list(
                session.scalars(
                    select(Claim)
                    .where(Claim.article_id == article.id)
                    .order_by(Claim.paragraph_index, Claim.id)
                ).all()
            )
            self.assertEqual(reloaded[0].quote, corrupted_quote)
            self.assertTrue(all(c.source_flag is None for c in reloaded))

    def test_model_unavailable_preserves_claims_and_logs_failed_run(self) -> None:
        unavailable = build_model_client(self.model_config)

        with self.Session() as session:
            article, claims = self._seed_grounded_claims(session)
            with self.assertRaises(ModelUnavailableError):
                classify_claims_for_article(session, article, unavailable)

            stored = list(
                session.scalars(
                    select(Claim).where(Claim.article_id == article.id)
                ).all()
            )
            self.assertEqual(len(stored), len(claims))
            self.assertTrue(all(c.source_flag is None for c in stored))

            runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_CLASSIFICATION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].status, "failed")
            self.assertIn("Qwen3.8-27B", runs[0].error_message or "")


class TestStep3ApiAndUi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step3_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.fixture_text = (FIXTURES_DIR / "port_expansion_article.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_api_and_html_classification_display_and_manual_removal(self) -> None:
        summary_fake = FakeModelClient(self.model_config)
        claim_extract_fake = FakeModelClient(
            self.model_config,
            response_text=json.dumps(
                [
                    {
                        "paragraph_index": 1,
                        "quote": "Port Director Hannah Sato said at Wednesday's board hearing",
                        "claim_text": "Port Director Hannah Sato spoke at Wednesday's board hearing.",
                    },
                    {
                        "paragraph_index": 2,
                        "quote": "according to shipping industry officials familiar with the contract negotiations.",
                        "claim_text": "Shipping industry officials warned of possible crane delivery delays.",
                    },
                    {
                        "paragraph_index": 3,
                        "quote": "Dredging operations will expand berth capacity by 22 percent",
                        "claim_text": "Dredging will increase berth capacity by 22 percent.",
                    },
                ]
            ),
        )

        # Dynamic fake classifier inspecting claim IDs from prompt JSON so IDs always match.
        class DynamicFakeClassifier:
            def __init__(self, config) -> None:
                self.config = config
                self.labels = ["sourced", "partially sourced", "unsourced"]

            def generate(self, *, prompt: str, system_prompt: str | None = None, temperature: float = 0.0):
                start = prompt.index("[")
                end = prompt.rindex("]") + 1
                items = json.loads(prompt[start:end])
                out = [
                    {"claim_id": item["claim_id"], "source_flag": self.labels[i]}
                    for i, item in enumerate(items)
                ]
                return FakeModelClient(self.config, response_text=json.dumps(out)).generate(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                )

        app = create_app(
            settings=self.settings,
            model_client=summary_fake,
            claim_model_client=claim_extract_fake,
            classification_model_client=DynamicFakeClassifier(self.model_config),
        )

        with TestClient(app) as client:
            ingest_res = client.post(
                "/api/articles/manual",
                json={"raw_text": self.fixture_text, "title": "Port Expansion"},
            )
            self.assertEqual(ingest_res.status_code, 201)
            article_id = ingest_res.json()["id"]

            ext_res = client.post(f"/api/articles/{article_id}/claims/extract")
            self.assertEqual(ext_res.status_code, 200)
            self.assertEqual(len(ext_res.json()["accepted_claims"]), 3)

            # Before classification, HTML page shows "unclassified" and "Classify Claims" action.
            before_html = client.get(f"/articles/{article_id}")
            self.assertEqual(before_html.status_code, 200)
            self.assertIn("Classify Claims", before_html.text)
            self.assertIn("unclassified", before_html.text)

            # JSON classification endpoint classifies all three claims.
            cls_res = client.post(f"/api/articles/{article_id}/claims/classify")
            self.assertEqual(cls_res.status_code, 200)
            cls_body = cls_res.json()
            self.assertEqual(cls_body["prompt_version"], CLAIM_CLASSIFICATION_PROMPT_VERSION)
            self.assertEqual(
                [c["source_flag"] for c in cls_body["claims"]],
                ["sourced", "partially sourced", "unsourced"],
            )

            # HTML detail page shows all three sourcing labels.
            after_html = client.get(f"/articles/{article_id}")
            self.assertEqual(after_html.status_code, 200)
            self.assertIn(">sourced<", after_html.text)
            self.assertIn(">partially sourced<", after_html.text)
            self.assertIn(">unsourced<", after_html.text)

            # Manual removal via HTML review button still works cleanly.
            claim_to_remove = cls_body["claims"][2]["id"]
            del_html = client.post(
                f"/articles/{article_id}/claims/{claim_to_remove}/delete",
                follow_redirects=True,
            )
            self.assertEqual(del_html.status_code, 200)
            remaining = client.get(f"/api/articles/{article_id}/claims").json()
            self.assertEqual(len(remaining), 2)

    def test_api_and_html_surface_model_unavailable_for_classification(self) -> None:
        # Use fake extractor to seed a grounded claim, but default UnavailableModelClient for classification.
        summary_fake = FakeModelClient(self.model_config)
        claim_extract_fake = FakeModelClient(
            self.model_config,
            response_text=json.dumps(
                [
                    {
                        "paragraph_index": 1,
                        "quote": "Port Director Hannah Sato said at Wednesday's board hearing",
                        "claim_text": "Port Director Hannah Sato spoke at Wednesday's board hearing.",
                    }
                ]
            ),
        )
        unavailable_classifier = build_model_client(self.model_config)

        app = create_app(
            settings=self.settings,
            model_client=summary_fake,
            claim_model_client=claim_extract_fake,
            classification_model_client=unavailable_classifier,
        )

        with TestClient(app) as client:
            article_id = client.post(
                "/api/articles/manual",
                json={"raw_text": self.fixture_text, "title": "Port Expansion"},
            ).json()["id"]
            client.post(f"/api/articles/{article_id}/claims/extract")

            # JSON classification returns 503 ModelUnavailableError and leaves claim unclassified.
            api_res = client.post(f"/api/articles/{article_id}/claims/classify")
            self.assertEqual(api_res.status_code, 503)
            self.assertEqual(api_res.json()["error"], "ModelUnavailableError")
            self.assertIn("Qwen3.8-27B", api_res.json()["detail"])

            # HTML classification returns 503 with explicit alert and preserves claim as unclassified.
            html_res = client.post(f"/articles/{article_id}/claims/classify")
            self.assertEqual(html_res.status_code, 503)
            self.assertIn("Claim Classification Error", html_res.text)
            self.assertIn("Qwen3.8-27B", html_res.text)
            self.assertIn("unclassified", html_res.text)

            claims = client.get(f"/api/articles/{article_id}/claims").json()
            self.assertEqual(len(claims), 1)
            self.assertIsNone(claims[0]["source_flag"])


if __name__ == "__main__":
    unittest.main()
