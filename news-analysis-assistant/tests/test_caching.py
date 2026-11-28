"""Unit tests for Step 4 persistent caching, grounding on cache hits, review persistence, and run telemetry."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import ModelConfig, Settings, load_model_config
from news_analysis.core.exceptions import (
    ClaimExtractionError,
    ModelUnavailableError,
    SummaryValidationError,
)
from news_analysis.core.model_client import build_model_client
from news_analysis.db.base import Base
from news_analysis.db.models import Article, Claim, ModelCacheEntry, Paragraph, Run, Source
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.service import ingest_manual_article
from news_analysis.pipeline.cache import (
    CACHE_OP_CLAIM_EXTRACTION,
    CACHE_OP_SUMMARY,
    CacheKey,
    set_cached_payload,
)
from news_analysis.pipeline.claims import delete_claim_for_article, extract_claims_for_article
from news_analysis.pipeline.classification import classify_claims_for_article
from news_analysis.pipeline.prompts import (
    CLAIM_EXTRACTION_PROMPT_VERSION,
    SUMMARY_PROMPT_VERSION,
)
from news_analysis.pipeline.summary import summarize_article
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestSummaryAndClaimCaching(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.grid_text = (FIXTURES_DIR / "energy_grid_article.txt").read_text(encoding="utf-8")
        self.port_text = (FIXTURES_DIR / "port_expansion_article.txt").read_text(encoding="utf-8")

        self.valid_quote_1 = (
            "deploy 1.4 gigawatts of utility-scale battery storage across four coastal "
            "substations before summer 2028."
        )
        self.valid_quote_2 = (
            "estimated total capital costs at $890 million, roughly 12 percent higher "
            "than the agency's initial March projection."
        )

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_identical_keys_hit_cache_without_second_model_call_or_run_record(self) -> None:
        summary_client = FakeModelClient(self.model_config, tokens=140, cost=0.0003)
        claim_payload = json.dumps(
            [
                {
                    "paragraph_index": 1,
                    "quote": self.valid_quote_1,
                    "claim_text": "Pacific Grid Authority will deploy 1.4 GW of battery storage.",
                },
                {
                    "paragraph_index": 3,
                    "quote": self.valid_quote_2,
                    "claim_text": "Western Energy Institute estimated capital costs at $890 million.",
                },
            ]
        )
        claim_client = FakeModelClient(
            self.model_config,
            response_text=claim_payload,
            tokens=260,
            cost=0.0008,
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.grid_text, title="Grid Plan")

            # Summary: first call misses cache; second call hits cache.
            bullets_1 = summarize_article(session, article, summary_client)
            bullets_2 = summarize_article(session, article, summary_client)
            self.assertEqual(bullets_1, bullets_2)
            self.assertEqual(len(summary_client.calls), 1)

            summary_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == SUMMARY_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(summary_runs), 1)

            # Claim extraction: first call misses cache; second call hits cache.
            out_1 = extract_claims_for_article(session, article, claim_client)
            out_2 = extract_claims_for_article(session, article, claim_client)
            self.assertFalse(out_1.cache_hit)
            self.assertIsNotNone(out_1.run_id)
            self.assertTrue(out_2.cache_hit)
            self.assertIsNone(out_2.run_id)
            self.assertEqual(len(claim_client.calls), 1)
            self.assertEqual(len(out_1.accepted_claims), 2)
            self.assertEqual(len(out_2.accepted_claims), 2)

            claim_runs = list(
                session.scalars(
                    select(Run).where(
                        Run.article_id == article.id,
                        Run.prompt_version == CLAIM_EXTRACTION_PROMPT_VERSION,
                    )
                ).all()
            )
            self.assertEqual(len(claim_runs), 1)

            # Confirm both operations occupy separate cache entries.
            entries = list(session.scalars(select(ModelCacheEntry)).all())
            self.assertEqual(
                {e.operation for e in entries},
                {CACHE_OP_SUMMARY, CACHE_OP_CLAIM_EXTRACTION},
            )

    def test_key_changes_produce_cache_misses_across_all_dimensions(self) -> None:
        base_client = FakeModelClient(self.model_config)
        alt_model_config = ModelConfig(
            provider=self.model_config.provider,
            model="Alternate Model X",
            config_path=self.model_config.config_path,
        )
        alt_provider_config = ModelConfig(
            provider="alternate-provider",
            model=self.model_config.model,
            config_path=self.model_config.config_path,
        )
        alt_model_client = FakeModelClient(alt_model_config)
        alt_provider_client = FakeModelClient(alt_provider_config)

        with self.Session() as session:
            article_a = ingest_manual_article(session, raw_text=self.grid_text, title="Grid")
            article_b = ingest_manual_article(session, raw_text=self.port_text, title="Port")

            # 1. Baseline call -> miss
            summarize_article(session, article_a, base_client)
            self.assertEqual(len(base_client.calls), 1)

            # 2. Different content_hash -> miss
            summarize_article(session, article_b, base_client)
            self.assertEqual(len(base_client.calls), 2)

            # 3. Different model -> miss
            summarize_article(session, article_a, alt_model_client)
            self.assertEqual(len(alt_model_client.calls), 1)

            # 4. Different provider -> miss
            summarize_article(session, article_a, alt_provider_client)
            self.assertEqual(len(alt_provider_client.calls), 1)

            # 5. Different prompt_version -> miss
            summarize_article(session, article_a, base_client, prompt_version="summary-v2")
            self.assertEqual(len(base_client.calls), 3)

            # 6. Different operation (claim_extraction on same content_hash/provider/model) -> miss
            claim_client = FakeModelClient(
                self.model_config,
                response_text=json.dumps(
                    [
                        {
                            "paragraph_index": 1,
                            "quote": self.valid_quote_1,
                            "claim_text": "1.4 GW battery deployment planned.",
                        }
                    ]
                ),
            )
            outcome = extract_claims_for_article(session, article_a, claim_client)
            self.assertFalse(outcome.cache_hit)
            self.assertEqual(len(claim_client.calls), 1)

            # 7. Different prompt_version for claim extraction -> miss
            outcome_v2 = extract_claims_for_article(
                session,
                article_a,
                claim_client,
                prompt_version="claims-v2",
            )
            self.assertFalse(outcome_v2.cache_hit)
            self.assertEqual(len(claim_client.calls), 2)

    def test_failed_and_invalid_outputs_are_never_cached(self) -> None:
        unavailable = build_model_client(self.model_config)
        invalid_summary_client = FakeModelClient(
            self.model_config,
            response_text=json.dumps({"bullets": ["Only one bullet."]}),
        )
        malformed_claims_client = FakeModelClient(
            self.model_config,
            response_text="{not valid json",
        )
        non_list_claims_client = FakeModelClient(
            self.model_config,
            response_text=json.dumps({"claims": []}),
        )
        all_invalid_claims_client = FakeModelClient(
            self.model_config,
            response_text=json.dumps(
                [
                    {
                        "paragraph_index": 1,
                        "quote": "fabricated quote absent from paragraph",
                        "claim_text": "Fabricated claim.",
                    }
                ]
            ),
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.grid_text)

            with self.assertRaises(ModelUnavailableError):
                summarize_article(session, article, unavailable)
            with self.assertRaises(SummaryValidationError):
                summarize_article(session, article, invalid_summary_client)
            with self.assertRaises(ModelUnavailableError):
                extract_claims_for_article(session, article, unavailable)
            with self.assertRaises(ClaimExtractionError):
                extract_claims_for_article(session, article, malformed_claims_client)
            with self.assertRaises(ClaimExtractionError):
                extract_claims_for_article(session, article, non_list_claims_client)

            # All-invalid extraction response returns 0 accepted, 1 rejected, and is NOT cached.
            bad_outcome = extract_claims_for_article(session, article, all_invalid_claims_client)
            self.assertEqual(len(bad_outcome.accepted_claims), 0)
            self.assertEqual(len(bad_outcome.rejected_claims), 1)

            cache_entries = list(session.scalars(select(ModelCacheEntry)).all())
            self.assertEqual(len(cache_entries), 0)

    def test_claim_cache_hit_still_runs_grounding_gate_and_rejects_invalid_quote(self) -> None:
        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.grid_text)

            # Pre-seed persistent cache with 1 exact valid quote + 1 altered/invalid quote.
            cached_items = [
                {
                    "paragraph_index": 1,
                    "quote": self.valid_quote_1,
                    "claim_text": "Pacific Grid Authority will deploy 1.4 GW of battery storage.",
                },
                {
                    "paragraph_index": 1,
                    "quote": "deploy 9.9 gigawatts of altered quote text",
                    "claim_text": "Altered quote must be rejected even on cache hit.",
                },
            ]
            set_cached_payload(
                session,
                CacheKey(
                    operation=CACHE_OP_CLAIM_EXTRACTION,
                    content_hash=article.content_hash,
                    provider=self.model_config.provider,
                    model=self.model_config.model,
                    prompt_version=CLAIM_EXTRACTION_PROMPT_VERSION,
                ),
                json.dumps(cached_items),
            )
            session.commit()

            # Use UnavailableModelClient to prove the model is NEVER called on cache hit.
            unavailable = build_model_client(self.model_config)
            outcome = extract_claims_for_article(session, article, unavailable)

            self.assertTrue(outcome.cache_hit)
            self.assertIsNone(outcome.run_id)
            self.assertEqual(len(outcome.accepted_claims), 1)
            self.assertEqual(outcome.accepted_claims[0].quote, self.valid_quote_1)
            self.assertEqual(len(outcome.rejected_claims), 1)
            self.assertIn("not an exact substring", outcome.rejected_claims[0].reason)

            stored_claims = list(
                session.scalars(select(Claim).where(Claim.article_id == article.id)).all()
            )
            self.assertEqual(len(stored_claims), 1)
            self.assertEqual(stored_claims[0].quote, self.valid_quote_1)

            # No model run row created for the cache hit.
            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 0)

    def test_repeated_extraction_does_not_duplicate_or_restore_removed_claims(self) -> None:
        claim_payload = json.dumps(
            [
                {
                    "paragraph_index": 1,
                    "quote": self.valid_quote_1,
                    "claim_text": "Pacific Grid Authority will deploy 1.4 GW of battery storage.",
                },
                {
                    "paragraph_index": 3,
                    "quote": self.valid_quote_2,
                    "claim_text": "Western Energy Institute estimated capital costs at $890 million.",
                },
            ]
        )
        claim_client = FakeModelClient(self.model_config, response_text=claim_payload)

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.grid_text)

            first = extract_claims_for_article(session, article, claim_client)
            self.assertEqual(len(first.accepted_claims), 2)
            claim_to_keep = first.accepted_claims[0]
            claim_to_remove = first.accepted_claims[1]

            # Classify claims (Step 3) before removing one to ensure Step 3 label survives re-extraction.
            cls_client = FakeModelClient(
                self.model_config,
                response_text=json.dumps(
                    [
                        {"claim_id": claim_to_keep.id, "source_flag": "sourced"},
                        {"claim_id": claim_to_remove.id, "source_flag": "sourced"},
                    ]
                ),
            )
            classify_claims_for_article(session, article, cls_client)

            # User removes second claim during review.
            deleted = delete_claim_for_article(
                session,
                article_id=article.id,
                claim_id=claim_to_remove.id,
            )
            self.assertTrue(deleted)

            # Repeated extraction hits cache: must NOT duplicate kept claim or restore removed claim.
            second = extract_claims_for_article(session, article, claim_client)
            self.assertTrue(second.cache_hit)
            self.assertIsNone(second.run_id)
            self.assertEqual(len(claim_client.calls), 1)
            self.assertEqual(len(second.accepted_claims), 1)
            self.assertEqual(second.accepted_claims[0].id, claim_to_keep.id)
            self.assertEqual(second.accepted_claims[0].source_flag, "sourced")

            stored = list(
                session.scalars(select(Claim).where(Claim.article_id == article.id)).all()
            )
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].id, claim_to_keep.id)

            # Even if user removes the remaining claim, repeated extraction keeps it removed.
            delete_claim_for_article(session, article_id=article.id, claim_id=claim_to_keep.id)
            third = extract_claims_for_article(session, article, claim_client)
            self.assertTrue(third.cache_hit)
            self.assertEqual(len(third.accepted_claims), 0)
            self.assertEqual(
                len(list(session.scalars(select(Claim).where(Claim.article_id == article.id)).all())),
                0,
            )

    def test_actual_model_calls_leave_unavailable_tokens_and_cost_null(self) -> None:
        no_usage_summary = FakeModelClient(
            self.model_config,
            tokens=None,
            cost=None,
            latency_ms=19.4,
        )
        no_usage_claims = FakeModelClient(
            self.model_config,
            response_text=json.dumps(
                [
                    {
                        "paragraph_index": 1,
                        "quote": self.valid_quote_1,
                        "claim_text": "1.4 GW of battery storage will be deployed.",
                    }
                ]
            ),
            tokens=None,
            cost=None,
            latency_ms=22.8,
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.grid_text)
            summarize_article(session, article, no_usage_summary)
            extract_claims_for_article(session, article, no_usage_claims)

            runs = list(
                session.scalars(
                    select(Run).where(Run.article_id == article.id).order_by(Run.id)
                ).all()
            )
            self.assertEqual(len(runs), 2)

            self.assertEqual(runs[0].prompt_version, SUMMARY_PROMPT_VERSION)
            self.assertIsNone(runs[0].tokens)
            self.assertIsNone(runs[0].cost)
            self.assertGreater(runs[0].latency, 0.0)

            self.assertEqual(runs[1].prompt_version, CLAIM_EXTRACTION_PROMPT_VERSION)
            self.assertIsNone(runs[1].tokens)
            self.assertIsNone(runs[1].cost)
            self.assertGreater(runs[1].latency, 0.0)


class TestCachePersistenceAndStep4Migration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step4_persist.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.grid_text = (FIXTURES_DIR / "energy_grid_article.txt").read_text(encoding="utf-8")
        self.valid_quote = (
            "deploy 1.4 gigawatts of utility-scale battery storage across four coastal "
            "substations before summer 2028."
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_cache_persists_across_app_reinitialization(self) -> None:
        summary_fake_1 = FakeModelClient(self.model_config, tokens=120, cost=0.0002)
        claim_fake_1 = FakeModelClient(
            self.model_config,
            response_text=json.dumps(
                [
                    {
                        "paragraph_index": 1,
                        "quote": self.valid_quote,
                        "claim_text": "1.4 GW battery storage deployment planned.",
                    }
                ]
            ),
            tokens=210,
            cost=0.0005,
        )

        # First app lifecycle populates SQLite cache.
        app_1 = create_app(
            settings=self.settings,
            model_client=summary_fake_1,
            claim_model_client=claim_fake_1,
        )
        with TestClient(app_1) as client_1:
            ingest_1 = client_1.post(
                "/api/articles/manual",
                json={"raw_text": self.grid_text, "title": "First Process Story"},
            )
            self.assertEqual(ingest_1.status_code, 201)
            article_1_id = ingest_1.json()["id"]

            ext_1 = client_1.post(f"/api/articles/{article_1_id}/claims/extract")
            self.assertEqual(ext_1.status_code, 200)
            self.assertFalse(ext_1.json()["cache_hit"])
            self.assertEqual(len(summary_fake_1.calls), 1)
            self.assertEqual(len(claim_fake_1.calls), 1)

        # Second completely fresh app instance (simulating process restart) hits persisted cache.
        summary_fake_2 = FakeModelClient(self.model_config)
        claim_fake_2 = FakeModelClient(self.model_config, response_text="[]")
        app_2 = create_app(
            settings=self.settings,
            model_client=summary_fake_2,
            claim_model_client=claim_fake_2,
        )
        with TestClient(app_2) as client_2:
            # Ingest a second article with identical text -> summary cache hit, 0 model calls!
            ingest_2 = client_2.post(
                "/api/articles/manual",
                json={"raw_text": self.grid_text, "title": "Second Process Story"},
            )
            self.assertEqual(ingest_2.status_code, 201)
            article_2_data = ingest_2.json()
            self.assertEqual(article_2_data["status"], "summarized")
            self.assertEqual(len(article_2_data["summary_bullets"]), 3)
            self.assertEqual(len(article_2_data["runs"]), 0)
            self.assertEqual(len(summary_fake_2.calls), 0)

            # Claim extraction on article_2 hits persisted cache -> 0 model calls, 0 new runs!
            ext_2 = client_2.post(f"/api/articles/{article_2_data['id']}/claims/extract")
            self.assertEqual(ext_2.status_code, 200)
            self.assertTrue(ext_2.json()["cache_hit"])
            self.assertIsNone(ext_2.json()["run_id"])
            self.assertEqual(len(ext_2.json()["accepted_claims"]), 1)
            self.assertEqual(ext_2.json()["accepted_claims"][0]["quote"], self.valid_quote)
            self.assertEqual(len(claim_fake_2.calls), 0)

            reloaded_2 = client_2.get(f"/api/articles/{article_2_data['id']}").json()
            self.assertEqual(len(reloaded_2["runs"]), 0)

    def test_alembic_upgrade_from_step2_to_step4_preserves_all_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Upgrade only to Step 2/3 schema and populate sources, articles, paragraphs, summary, claims (classified), runs.
        command.upgrade(alembic_cfg, "0002_step2_claims")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("model_cache", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                article = ingest_manual_article(
                    session,
                    raw_text=self.grid_text,
                    title="Pre-Step4 Story",
                    outlet_name="Grid Desk",
                )
                article.summary_json = json.dumps(["Bullet 1.", "Bullet 2.", "Bullet 3."])
                article.summary_prompt_version = SUMMARY_PROMPT_VERSION
                article.status = "summarized"
                claim = Claim(
                    article_id=article.id,
                    paragraph_index=1,
                    quote=self.valid_quote,
                    claim_text="Battery storage deployment planned.",
                    source_flag="sourced",
                )
                run = Run(
                    article_id=article.id,
                    provider="antigravity",
                    model="Qwen3.8-27B",
                    tokens=150,
                    cost=0.0003,
                    latency=11.0,
                    prompt_version=SUMMARY_PROMPT_VERSION,
                    status="succeeded",
                )
                session.add_all([claim, run])
                session.commit()
                article_id = article.id

            # Upgrade forward to Step 4 head.
            run_migrations(self.db_url)

            tables = set(inspect(engine).get_table_names())
            self.assertTrue({"model_cache", "removed_claims", "claims", "runs"}.issubset(tables))

            run_cols = {c["name"]: c for c in inspect(engine).get_columns("runs")}
            self.assertTrue(run_cols["tokens"]["nullable"])
            self.assertTrue(run_cols["cost"]["nullable"])

            with Session() as session:
                self.assertEqual(len(list(session.scalars(select(Source)).all())), 1)
                reloaded_article = session.get(Article, article_id)
                self.assertIsNotNone(reloaded_article)
                self.assertEqual(reloaded_article.title, "Pre-Step4 Story")
                self.assertEqual(reloaded_article.status, "summarized")
                self.assertEqual(
                    len(list(session.scalars(select(Paragraph).where(Paragraph.article_id == article_id)).all())),
                    5,
                )
                claims = list(session.scalars(select(Claim).where(Claim.article_id == article_id)).all())
                self.assertEqual(len(claims), 1)
                self.assertEqual(claims[0].source_flag, "sourced")
                self.assertEqual(claims[0].quote, self.valid_quote)
                runs = list(session.scalars(select(Run).where(Run.article_id == article_id)).all())
                self.assertEqual(len(runs), 1)
                self.assertEqual(runs[0].tokens, 150)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
