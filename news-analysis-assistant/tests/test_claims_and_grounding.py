"""Unit tests for Step 2 claim extraction, exact-substring grounding gate, migration, and API/UI."""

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
from news_analysis.core.config import Settings, load_model_config
from news_analysis.core.exceptions import ClaimExtractionError, ModelUnavailableError
from news_analysis.core.model_client import UnavailableModelClient, build_model_client
from news_analysis.db.base import Base
from news_analysis.db.models import Article, Claim, Paragraph, Run, Source
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.service import ingest_manual_article
from news_analysis.pipeline.claims import extract_claims_for_article
from news_analysis.pipeline.grounding import ground_claims
from news_analysis.pipeline.prompts import CLAIM_EXTRACTION_PROMPT_VERSION, SUMMARY_PROMPT_VERSION
from news_analysis.pipeline.summary import summarize_article
from tests.fakes import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestGroundingGate(unittest.TestCase):
    def setUp(self) -> None:
        self.paragraphs = {
            0: "Coastal Grid Operator Announces 1.4 Gigawatt Battery Reserve Plan",
            1: (
                "The Pacific Grid Authority announced on Thursday that it will deploy "
                "1.4 gigawatts of utility-scale battery storage across four coastal "
                "substations before summer 2028."
            ),
            2: (
                "Chief Operations Officer Marcus Chen stated in a press briefing that "
                "the batteries will absorb midday solar surpluses and discharge during "
                "the 5 p.m. to 9 p.m. evening peak."
            ),
            3: (
                "An independent review by the Western Energy Institute estimated total "
                "capital costs at $890 million, roughly 12 percent higher than the "
                "agency's initial March projection."
            ),
        }

    def test_accepts_exact_verbatim_quote_unchanged(self) -> None:
        exact_quote = "deploy 1.4 gigawatts of utility-scale battery storage across four coastal substations"
        result = ground_claims(
            [
                {
                    "paragraph_index": 1,
                    "quote": exact_quote,
                    "claim_text": "Pacific Grid Authority plans to deploy 1.4 GW of battery storage across four coastal substations.",
                }
            ],
            self.paragraphs,
        )

        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(len(result.rejected), 0)
        self.assertEqual(result.accepted[0].paragraph_index, 1)
        self.assertEqual(result.accepted[0].quote, exact_quote)

    def test_rejects_wrong_paragraph_index_even_when_quote_exists_elsewhere(self) -> None:
        quote_from_para_2 = "absorb midday solar surpluses and discharge during the 5 p.m. to 9 p.m. evening peak"
        result = ground_claims(
            [
                {
                    "paragraph_index": 1,  # Wrong paragraph! Quote is actually in paragraph 2.
                    "quote": quote_from_para_2,
                    "claim_text": "Batteries will absorb midday solar surpluses.",
                }
            ],
            self.paragraphs,
        )

        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), 1)
        self.assertIn("not an exact substring of paragraph 1", result.rejected[0].reason)

    def test_rejects_missing_out_of_range_and_invalid_paragraph_indexes(self) -> None:
        valid_quote = "estimated total capital costs at $890 million"
        candidates = [
            {"quote": valid_quote, "claim_text": "Missing index."},
            {"paragraph_index": None, "quote": valid_quote, "claim_text": "Null index."},
            {"paragraph_index": "3", "quote": valid_quote, "claim_text": "String index."},
            {"paragraph_index": True, "quote": valid_quote, "claim_text": "Bool index."},
            {"paragraph_index": -1, "quote": valid_quote, "claim_text": "Negative index."},
            {"paragraph_index": 99, "quote": valid_quote, "claim_text": "Out-of-range index."},
        ]

        result = ground_claims(candidates, self.paragraphs)
        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), len(candidates))

    def test_rejects_missing_empty_and_whitespace_quotes(self) -> None:
        candidates = [
            {"paragraph_index": 1, "claim_text": "Missing quote key."},
            {"paragraph_index": 1, "quote": None, "claim_text": "Null quote."},
            {"paragraph_index": 1, "quote": "", "claim_text": "Empty quote."},
            {"paragraph_index": 1, "quote": "   \t\n ", "claim_text": "Whitespace quote."},
        ]

        result = ground_claims(candidates, self.paragraphs)
        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), len(candidates))
        for item in result.rejected:
            self.assertIn("quote", item.reason.lower())

    def test_rejects_altered_quotes_without_normalization_or_repair(self) -> None:
        # Each candidate makes a subtle alteration (case, extra space, trailing space,
        # punctuation, or synonym) that normalization/fuzzy matching would wrongly accept.
        candidates = [
            {
                "paragraph_index": 1,
                "quote": "the pacific grid authority announced on thursday",  # case altered
                "claim_text": "Case changed.",
            },
            {
                "paragraph_index": 1,
                "quote": "deploy  1.4 gigawatts",  # extra internal space
                "claim_text": "Whitespace altered.",
            },
            {
                "paragraph_index": 1,
                "quote": " deploy 1.4 gigawatts ",  # leading/trailing whitespace not in substring? Wait: verify exact!
                "claim_text": "Leading/trailing spaces.",
            },
            {
                "paragraph_index": 3,
                "quote": "estimated total capital costs at $890 million.",  # period instead of comma
                "claim_text": "Punctuation altered.",
            },
            {
                "paragraph_index": 3,
                "quote": "roughly 12% higher than the agency's initial March projection",  # % instead of percent
                "claim_text": "Symbol substituted.",
            },
            {
                "paragraph_index": 2,
                "quote": "batteries will cut residential electricity bills by 20 percent",  # absent/hallucinated
                "claim_text": "Completely fabricated claim.",
            },
        ]

        # Note: " deploy 1.4 gigawatts " actually IS a substring of "...will deploy 1.4 gigawatts of..."!
        # Let's specifically test a leading space that is NOT in the paragraph (before start of paragraph).
        candidates[2]["quote"] = " The Pacific Grid Authority announced"

        result = ground_claims(candidates, self.paragraphs)
        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), len(candidates))
        for item in result.rejected:
            self.assertIn("not an exact substring", item.reason)

    def test_rejects_missing_or_empty_claim_text(self) -> None:
        valid_quote = "1.4 gigawatts of utility-scale battery storage"
        candidates = [
            {"paragraph_index": 1, "quote": valid_quote},
            {"paragraph_index": 1, "quote": valid_quote, "claim_text": None},
            {"paragraph_index": 1, "quote": valid_quote, "claim_text": ""},
            {"paragraph_index": 1, "quote": valid_quote, "claim_text": "   "},
        ]

        result = ground_claims(candidates, self.paragraphs)
        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), len(candidates))
        for item in result.rejected:
            self.assertIn("claim_text", item.reason)


class TestClaimExtractionPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.model_config = load_model_config(PROJECT_ROOT / "config" / "models.yaml")
        self.fixture_text = (FIXTURES_DIR / "energy_grid_article.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_persists_only_accepted_claims_and_never_persists_rejected_claims(self) -> None:
        exact_quote_1 = "deploy 1.4 gigawatts of utility-scale battery storage across four coastal substations before summer 2028."
        exact_quote_3 = "estimated total capital costs at $890 million, roughly 12 percent higher than the agency's initial March projection."

        raw_response = json.dumps(
            [
                {
                    "paragraph_index": 1,
                    "quote": exact_quote_1,
                    "claim_text": "Pacific Grid Authority will deploy 1.4 GW of battery storage across four coastal substations before summer 2028.",
                },
                {
                    "paragraph_index": 2,
                    "quote": exact_quote_3,  # Wrong paragraph (belongs to para 3)
                    "claim_text": "Capital costs are estimated at $890 million.",
                },
                {
                    "paragraph_index": 3,
                    "quote": exact_quote_3,
                    "claim_text": "Western Energy Institute estimated total capital costs at $890 million.",
                },
                {
                    "paragraph_index": 4,
                    "quote": "ratepayer cost-recovery schedule by February 16, 2027",  # Altered date (16 vs 15)
                    "claim_text": "Commissioners must vote by February 16, 2027.",
                },
                {
                    "paragraph_index": 99,
                    "quote": exact_quote_1,
                    "claim_text": "Out of range paragraph index.",
                },
                {
                    "paragraph_index": 1,
                    "quote": exact_quote_1,
                    "claim_text": "",  # Empty claim_text
                },
            ]
        )

        fake_client = FakeModelClient(self.model_config, response_text=raw_response, tokens=310, cost=0.0009)

        with self.Session() as session:
            article = ingest_manual_article(
                session,
                raw_text=self.fixture_text,
                title="Coastal Grid Operator Announces 1.4 Gigawatt Battery Reserve Plan",
                outlet_name="Pacific Energy Monitor",
            )

            outcome = extract_claims_for_article(session, article, fake_client)

            self.assertEqual(outcome.prompt_version, CLAIM_EXTRACTION_PROMPT_VERSION)
            self.assertEqual(len(outcome.accepted_claims), 2)
            self.assertEqual(len(outcome.rejected_claims), 4)

            # Verify DB contains ONLY the 2 accepted claims, never the 4 rejected ones.
            stored_claims = list(
                session.scalars(
                    select(Claim)
                    .where(Claim.article_id == article.id)
                    .order_by(Claim.paragraph_index, Claim.id)
                ).all()
            )
            self.assertEqual(len(stored_claims), 2)
            self.assertEqual(stored_claims[0].paragraph_index, 1)
            self.assertEqual(stored_claims[0].quote, exact_quote_1)
            self.assertIsNone(stored_claims[0].claim_type)
            self.assertIsNone(stored_claims[0].source_flag)
            self.assertEqual(stored_claims[1].paragraph_index, 3)
            self.assertEqual(stored_claims[1].quote, exact_quote_3)
            self.assertIsNone(stored_claims[1].claim_type)
            self.assertIsNone(stored_claims[1].source_flag)

            # Verify run metadata uses config/models.yaml provider/model and claims prompt version.
            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].provider, "groq")
            self.assertEqual(runs[0].model, "Qwen3.8-27B")
            self.assertEqual(runs[0].prompt_version, CLAIM_EXTRACTION_PROMPT_VERSION)
            self.assertEqual(runs[0].status, "succeeded")
            self.assertEqual(runs[0].tokens, 310)
            self.assertEqual(fake_client.calls[0].temperature, 0.0)

    def test_model_unavailable_preserves_article_and_paragraphs_and_logs_failed_run(self) -> None:
        unavailable = build_model_client(self.model_config)

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text, title="Grid Plan")
            original_para_count = len(article.paragraphs)

            with self.assertRaises(ModelUnavailableError):
                extract_claims_for_article(session, article, unavailable)

            reloaded = session.get(Article, article.id)
            self.assertIsNotNone(reloaded)
            self.assertEqual(len(reloaded.paragraphs), original_para_count)
            self.assertEqual(
                len(list(session.scalars(select(Claim).where(Claim.article_id == article.id)).all())),
                0,
            )

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].status, "failed")
            self.assertEqual(runs[0].prompt_version, CLAIM_EXTRACTION_PROMPT_VERSION)
            self.assertIn("Qwen3.8-27B", runs[0].error_message or "")

    def test_rejects_non_list_json_output_with_claim_extraction_error(self) -> None:
        bad_client = FakeModelClient(
            self.model_config,
            response_text=json.dumps({"claims": []}),
        )

        with self.Session() as session:
            article = ingest_manual_article(session, raw_text=self.fixture_text)
            with self.assertRaises(ClaimExtractionError):
                extract_claims_for_article(session, article, bad_client)

            runs = list(session.scalars(select(Run).where(Run.article_id == article.id)).all())
            self.assertEqual(len(runs), 3)
            self.assertTrue(all(r.status == "failed" for r in runs))


class TestStep2MigrationAndApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step2_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.fixture_text = (FIXTURES_DIR / "energy_grid_article.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_alembic_upgrade_from_step1_to_step2_preserves_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Upgrade only to Step 1 revision and populate sources, articles, paragraphs, runs.
        command.upgrade(alembic_cfg, "0001_step1_initial_schema")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("claims", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                article = ingest_manual_article(
                    session,
                    raw_text=self.fixture_text,
                    title="Pre-Migration Grid Story",
                    outlet_name="Coastal Wire",
                )
                # Populate Step 1 summary and run rows directly on the 0001 schema
                # before migrating forward to head (which adds claims and model_cache).
                article.summary_json = json.dumps(
                    [
                        "Pacific Grid Authority announced a 1.4 gigawatt coastal battery storage plan.",
                        "Batteries will absorb midday solar surpluses and discharge during evening peaks.",
                        "An independent review estimated capital costs at $890 million before 2028.",
                    ]
                )
                article.summary_prompt_version = SUMMARY_PROMPT_VERSION
                article.status = "summarized"
                session.add(
                    Run(
                        article_id=article.id,
                        provider=self.model_config.provider,
                        model=self.model_config.model,
                        tokens=180,
                        cost=0.0004,
                        latency=0.012,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                        status="success",
                    )
                )
                session.commit()
                article_id = article.id

            # Now migrate forward to head.
            run_migrations(self.db_url)

            self.assertIn("claims", set(inspect(engine).get_table_names()))

            with Session() as session:
                sources = list(session.scalars(select(Source)).all())
                reloaded_article = session.get(Article, article_id)
                paragraphs = list(
                    session.scalars(select(Paragraph).where(Paragraph.article_id == article_id)).all()
                )
                runs = list(session.scalars(select(Run).where(Run.article_id == article_id)).all())

                self.assertEqual(len(sources), 1)
                self.assertEqual(sources[0].name, "Coastal Wire")
                self.assertIsNotNone(reloaded_article)
                self.assertEqual(reloaded_article.title, "Pre-Migration Grid Story")
                self.assertEqual(reloaded_article.status, "summarized")
                self.assertEqual(len(paragraphs), 5)
                self.assertEqual(len(runs), 1)
        finally:
            engine.dispose()

    def test_api_and_html_claim_extraction_and_review_actions(self) -> None:
        summary_fake = FakeModelClient(self.model_config)
        claim_response = json.dumps(
            [
                {
                    "paragraph_index": 2,
                    "quote": "Chief Operations Officer Marcus Chen stated in a press briefing",
                    "claim_text": "COO Marcus Chen addressed the battery plan at a press briefing.",
                },
                {
                    "paragraph_index": 2,
                    "quote": "this quote does not exist in paragraph 2",
                    "claim_text": "Hallucinated claim that must be rejected.",
                },
            ]
        )
        claim_fake = FakeModelClient(self.model_config, response_text=claim_response)

        app = create_app(
            settings=self.settings,
            model_client=summary_fake,
            claim_model_client=claim_fake,
        )

        with TestClient(app) as client:
            ingest_res = client.post(
                "/api/articles/manual",
                json={"raw_text": self.fixture_text, "title": "Coastal Grid Plan"},
            )
            self.assertEqual(ingest_res.status_code, 201)
            article_id = ingest_res.json()["id"]

            # JSON claim extraction returns accepted + rejected with reasons.
            extract_res = client.post(f"/api/articles/{article_id}/claims/extract")
            self.assertEqual(extract_res.status_code, 200)
            body = extract_res.json()
            self.assertEqual(body["prompt_version"], CLAIM_EXTRACTION_PROMPT_VERSION)
            self.assertEqual(len(body["accepted_claims"]), 1)
            self.assertEqual(len(body["rejected_claims"]), 1)
            self.assertIn("not an exact substring", body["rejected_claims"][0]["reason"])
            claim_id = body["accepted_claims"][0]["id"]

            # Only the accepted claim is persisted in GET /api/articles/{id}/claims.
            list_res = client.get(f"/api/articles/{article_id}/claims")
            self.assertEqual(list_res.status_code, 200)
            self.assertEqual(len(list_res.json()), 1)
            self.assertEqual(list_res.json()[0]["id"], claim_id)

            # HTML claim extraction renders accepted claim AND rejected-claim table.
            html_extract = client.post(f"/articles/{article_id}/claims/extract")
            self.assertEqual(html_extract.status_code, 200)
            self.assertIn("Grounded Claims (1)", html_extract.text)
            self.assertIn("Marcus Chen", html_extract.text)
            self.assertIn("Rejected by Grounding Gate (1)", html_extract.text)

            # Review removal via JSON DELETE removes the claim.
            new_claim_id = client.get(f"/api/articles/{article_id}/claims").json()[0]["id"]
            del_res = client.delete(f"/api/articles/{article_id}/claims/{new_claim_id}")
            self.assertEqual(del_res.status_code, 204)
            self.assertEqual(client.get(f"/api/articles/{article_id}/claims").json(), [])

    def test_api_and_html_surface_model_unavailable_without_dropping_article(self) -> None:
        # Keep this scenario offline even when the developer has a live provider key configured.
        app = create_app(
            settings=self.settings,
            model_client=UnavailableModelClient(
                self.model_config,
                f"GROQ_API_KEY is unavailable in this offline test for {self.model_config.model}.",
            ),
        )

        with TestClient(app) as client:
            ingest_res = client.post(
                "/api/articles/manual",
                json={"raw_text": self.fixture_text, "title": "Grid Story"},
            )
            self.assertEqual(ingest_res.status_code, 503)
            article_id = ingest_res.json()["article"]["id"]

            # JSON claim extraction returns explicit 503 ModelUnavailableError.
            api_extract = client.post(f"/api/articles/{article_id}/claims/extract")
            self.assertEqual(api_extract.status_code, 503)
            self.assertEqual(api_extract.json()["error"], "ModelUnavailableError")
            self.assertIn("Qwen3.8-27B", api_extract.json()["detail"])

            # HTML claim extraction returns explicit 503 error banner while preserving paragraphs.
            html_extract = client.post(f"/articles/{article_id}/claims/extract")
            self.assertEqual(html_extract.status_code, 503)
            self.assertIn("Claim Extraction Error", html_extract.text)
            self.assertIn("Qwen3.8-27B", html_extract.text)
            self.assertIn("Stored Paragraphs (5)", html_extract.text)

            # Stored article & paragraphs remain intact.
            article_res = client.get(f"/api/articles/{article_id}")
            self.assertEqual(article_res.status_code, 200)
            self.assertEqual(len(article_res.json()["paragraphs"]), 5)


if __name__ == "__main__":
    unittest.main()
