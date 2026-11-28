"""Offline unit tests for Step 5 exact and near duplicate detection, embedding validation, and migration."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings, load_embedding_config, load_model_config
from news_analysis.core.embedding_client import build_embedding_client
from news_analysis.core.exceptions import InvalidEmbeddingError, ModelUnavailableError
from news_analysis.db.base import Base
from news_analysis.db.models import (
    Article,
    ArticleDuplicate,
    Claim,
    ModelCacheEntry,
    Paragraph,
    RemovedClaim,
    Run,
    Source,
)
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.service import ingest_manual_article
from news_analysis.pipeline.cache import CACHE_OP_SUMMARY, CacheKey, set_cached_payload
from news_analysis.pipeline.dedup import (
    DUPLICATE_TYPE_EXACT,
    DUPLICATE_TYPE_NEAR,
    EMBEDDING_PROMPT_VERSION,
    NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
    cosine_similarity,
    detect_exact_duplicates,
    is_near_duplicate,
    run_deduplication,
    validate_embedding_vector,
)
from news_analysis.pipeline.prompts import SUMMARY_PROMPT_VERSION
from tests.fakes import FakeEmbeddingClient, FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = PROJECT_ROOT / "fixtures"


class TestEmbeddingConfigAndMath(unittest.TestCase):
    def test_loads_embedding_config_from_models_yaml_without_hardcoding(self) -> None:
        default_cfg = load_embedding_config(PROJECT_ROOT / "config" / "models.yaml")
        self.assertEqual(default_cfg.provider, "groq")
        self.assertEqual(default_cfg.model, "Qwen3.8-27B")
        self.assertFalse(default_cfg.configured)

        client = build_embedding_client(default_cfg)
        with self.assertRaises(ModelUnavailableError) as ctx:
            client.embed("sample article text")
        self.assertIn("groq", str(ctx.exception))
        self.assertIn("Qwen3.8-27B", str(ctx.exception))

        with tempfile.TemporaryDirectory() as tmpdir:
            custom_yaml = Path(tmpdir) / "models.yaml"
            custom_yaml.write_text(
                'provider: antigravity\nmodel: "Qwen3.8-27B"\n'
                'embeddings:\n  provider: custom-embed\n  model: "Embed-v2"\n',
                encoding="utf-8",
            )
            custom_cfg = load_embedding_config(custom_yaml)
            self.assertEqual(custom_cfg.provider, "custom-embed")
            self.assertEqual(custom_cfg.model, "Embed-v2")
            self.assertTrue(custom_cfg.configured)

    def test_cosine_similarity_and_strict_095_threshold(self) -> None:
        base = [1.0, 0.0]

        # Strictly greater than 0.95 -> near duplicate
        above = [0.96, math.sqrt(1.0 - 0.96**2)]
        matched_above, sim_above = is_near_duplicate(base, above)
        self.assertTrue(matched_above)
        self.assertGreater(sim_above, NEAR_DUPLICATE_SIMILARITY_THRESHOLD)

        # Exactly 0.95 -> NOT a near duplicate (strict > 0.95)
        exact_095 = [0.95, math.sqrt(1.0 - 0.95**2)]
        matched_exact, sim_exact = is_near_duplicate(base, exact_095)
        self.assertAlmostEqual(sim_exact, 0.95, places=12)
        self.assertFalse(matched_exact)

        # Below 0.95 -> NOT a near duplicate
        below = [0.90, math.sqrt(1.0 - 0.90**2)]
        matched_below, sim_below = is_near_duplicate(base, below)
        self.assertFalse(matched_below)
        self.assertLess(sim_below, NEAR_DUPLICATE_SIMILARITY_THRESHOLD)

    def test_rejects_invalid_embedding_vectors(self) -> None:
        with self.assertRaises(InvalidEmbeddingError):
            validate_embedding_vector([])
        with self.assertRaises(InvalidEmbeddingError):
            validate_embedding_vector([0.0, 0.0, 0.0])
        with self.assertRaises(InvalidEmbeddingError):
            validate_embedding_vector([1.0, float("nan")])
        with self.assertRaises(InvalidEmbeddingError):
            validate_embedding_vector([1.0, float("inf")])
        with self.assertRaises(InvalidEmbeddingError):
            validate_embedding_vector([True, 1.0])
        with self.assertRaises(InvalidEmbeddingError):
            cosine_similarity([1.0, 0.0, 0.0], [1.0, 0.0])


class TestDeduplicationPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine_for_url("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = create_session_factory(self.engine)
        self.embedding_config = load_embedding_config(PROJECT_ROOT / "config" / "models.yaml")

        self.original_text = (FIXTURES_DIR / "dedup_wire_original.txt").read_text(encoding="utf-8")
        self.rewrite_text = (FIXTURES_DIR / "dedup_wire_syndicated_edit.txt").read_text(encoding="utf-8")
        self.distinct_text = (FIXTURES_DIR / "dedup_distinct_story.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_exact_duplicates_marked_by_content_hash_and_all_articles_preserved(self) -> None:
        with self.Session() as session:
            a1 = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Tacoma Freight Yard Opens",
                outlet_name="Pacific Wire",
            )
            a2 = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Tacoma Freight Yard Opens (Syndicated Copy)",
                outlet_name="Harbor Daily",
            )
            a3 = ingest_manual_article(
                session,
                raw_text=self.distinct_text,
                title="Snowpack Melt Report",
                outlet_name="Mountain Dispatch",
            )

            matches = detect_exact_duplicates(session)
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].article_id, a2.id)
            self.assertEqual(matches[0].canonical_article_id, a1.id)
            self.assertEqual(matches[0].duplicate_type, DUPLICATE_TYPE_EXACT)
            self.assertEqual(matches[0].similarity, 1.0)

            # All 3 articles and their paragraphs remain persisted.
            all_articles = list(session.scalars(select(Article).order_by(Article.id.asc())).all())
            self.assertEqual([a.id for a in all_articles], [a1.id, a2.id, a3.id])
            for article in all_articles:
                self.assertEqual(len(article.paragraphs), 4)

            rec1 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a1.id))
            rec2 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a2.id))
            rec3 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a3.id))
            assert rec1 and rec2 and rec3

            self.assertIsNone(rec1.duplicate_type)
            self.assertEqual(rec1.canonical_article_id, a1.id)
            self.assertEqual(rec2.duplicate_type, DUPLICATE_TYPE_EXACT)
            self.assertEqual(rec2.canonical_article_id, a1.id)
            self.assertEqual(rec2.similarity, 1.0)
            self.assertIsNone(rec3.duplicate_type)
            self.assertEqual(rec3.canonical_article_id, a3.id)

    def test_near_duplicates_strictly_above_095_and_boundary_095_not_marked(self) -> None:
        with self.Session() as session:
            a_orig = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Original Wire",
                outlet_name="Pacific Wire",
            )
            a_near = ingest_manual_article(
                session,
                raw_text=self.rewrite_text,
                title="Near-Duplicate Rewrite",
                outlet_name="Valley Chronicle",
            )
            # Construct a boundary article with exact cosine similarity == 0.95 to a_orig
            a_boundary = ingest_manual_article(
                session,
                raw_text="Port authority regional rail budget review.\n\nAnalysts reviewed Tacoma freight projections.",
                title="Boundary 0.95 Story",
                outlet_name="Regional Ledger",
            )
            a_distinct = ingest_manual_article(
                session,
                raw_text=self.distinct_text,
                title="Distinct Snowpack Story",
                outlet_name="Mountain Dispatch",
            )

            vec_orig = [1.0, 0.0, 0.0]
            vec_near = [0.98, math.sqrt(1.0 - 0.98**2), 0.0]  # cosine = 0.98 > 0.95
            vec_boundary = [0.95, 0.0, math.sqrt(1.0 - 0.95**2)]  # cosine = 0.95 (NOT > 0.95)
            vec_distinct = [0.0, 1.0, 0.0]  # cosine = 0.0

            def resolver(text: str) -> list[float]:
                if "Central Rail Corridor Opens" in text:
                    return vec_orig
                if "Tacoma Automated Rail Interchange" in text:
                    return vec_near
                if "Port authority regional rail budget review" in text:
                    return vec_boundary
                return vec_distinct

            fake_embed = FakeEmbeddingClient(
                self.embedding_config,
                vector_resolver=resolver,
                tokens=None,
                cost=None,
            )

            outcome = run_deduplication(session, embedding_client=fake_embed)
            self.assertEqual(outcome.near_dedup_status, "completed")
            self.assertIsNone(outcome.near_dedup_error)
            self.assertEqual(len(outcome.exact_duplicates), 0)
            self.assertEqual(len(outcome.near_duplicates), 1)
            self.assertEqual(outcome.near_duplicates[0].article_id, a_near.id)
            self.assertEqual(outcome.near_duplicates[0].canonical_article_id, a_orig.id)
            self.assertEqual(outcome.near_duplicates[0].duplicate_type, DUPLICATE_TYPE_NEAR)
            self.assertGreater(outcome.near_duplicates[0].similarity, 0.95)

            # Canonical articles exclude the near duplicate, and INCLUDE both exact-0.95 boundary and distinct story.
            self.assertEqual(
                outcome.canonical_article_ids,
                [a_orig.id, a_boundary.id, a_distinct.id],
            )

            # Verify actual embedding runs logged with NULL tokens/cost (never estimated)
            runs = list(session.scalars(select(Run).order_by(Run.id.asc())).all())
            self.assertEqual(len(runs), 4)
            self.assertEqual(len(outcome.run_ids), 4)
            for run in runs:
                self.assertEqual(run.provider, self.embedding_config.provider)
                self.assertEqual(run.model, self.embedding_config.model)
                self.assertEqual(run.prompt_version, EMBEDDING_PROMPT_VERSION)
                self.assertEqual(run.status, "succeeded")
                self.assertIsNone(run.tokens)
                self.assertIsNone(run.cost)

            # Verify Step 4 model_cache scope was NOT expanded to store embeddings
            cache_entries = list(session.scalars(select(ModelCacheEntry)).all())
            self.assertEqual(len(cache_entries), 0)

    def test_invalid_zero_norm_and_mismatched_dimensions_surfaced_explicitly(self) -> None:
        with self.Session() as session:
            a1 = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Valid Vector Story",
            )
            a2 = ingest_manual_article(
                session,
                raw_text=self.rewrite_text,
                title="Zero-Norm Vector Story",
            )
            a3 = ingest_manual_article(
                session,
                raw_text=self.distinct_text,
                title="Wrong-Dimension Vector Story",
            )

            def resolver(text: str) -> list[float]:
                if "Central Rail Corridor Opens" in text:
                    return [1.0, 0.0, 0.0]
                if "Tacoma Automated Rail Interchange" in text:
                    return [0.0, 0.0, 0.0]  # Invalid zero-norm vector
                return [1.0, 0.0]  # Mismatched dimension (2 vs 3)

            fake_embed = FakeEmbeddingClient(
                self.embedding_config,
                vector_resolver=resolver,
                tokens=None,
                cost=None,
            )

            outcome = run_deduplication(session, embedding_client=fake_embed)
            self.assertEqual(outcome.near_dedup_status, "error")
            self.assertIsNotNone(outcome.near_dedup_error)
            invalid_by_id = {rec.article_id: rec.reason for rec in outcome.invalid_articles}
            self.assertIn(a2.id, invalid_by_id)
            self.assertIn("zero norm", invalid_by_id[a2.id].lower())
            self.assertIn(a3.id, invalid_by_id)
            self.assertIn("dimension mismatch", invalid_by_id[a3.id].lower())

            # Invalid articles must NEVER be silently labeled as verified non-duplicates.
            self.assertNotIn(a2.id, outcome.canonical_article_ids)
            self.assertNotIn(a3.id, outcome.canonical_article_ids)

            rec1 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a1.id))
            rec2 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a2.id))
            rec3 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a3.id))
            assert rec1 and rec2 and rec3

            self.assertEqual(rec2.near_dedup_status, "error")
            self.assertIsNotNone(rec2.near_dedup_error)
            self.assertEqual(rec3.near_dedup_status, "error")
            self.assertIsNotNone(rec3.near_dedup_error)
            # Even a1 is marked 'incomplete' rather than falsely 'checked' because a2/a3 could not be compared.
            self.assertEqual(rec1.near_dedup_status, "incomplete")
            self.assertIsNotNone(rec1.near_dedup_error)

            # All 3 articles remain stored.
            self.assertEqual(len(list(session.scalars(select(Article)).all())), 3)

    def test_exact_deduplication_works_when_embedding_provider_is_unavailable(self) -> None:
        with self.Session() as session:
            a1 = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Original Wire",
                outlet_name="Pacific Wire",
            )
            a2 = ingest_manual_article(
                session,
                raw_text=self.original_text,
                title="Exact Reprint",
                outlet_name="Metro Gazette",
            )
            a3 = ingest_manual_article(
                session,
                raw_text=self.rewrite_text,
                title="Different Hash Story",
                outlet_name="Valley Chronicle",
            )

            unavailable_client = build_embedding_client(self.embedding_config)
            outcome = run_deduplication(session, embedding_client=unavailable_client)

            # Exact duplicate IS detected and persisted.
            self.assertEqual(len(outcome.exact_duplicates), 1)
            self.assertEqual(outcome.exact_duplicates[0].article_id, a2.id)
            self.assertEqual(outcome.exact_duplicates[0].canonical_article_id, a1.id)
            self.assertEqual(outcome.exact_duplicates[0].duplicate_type, DUPLICATE_TYPE_EXACT)

            # Near deduplication is explicitly surfaced as unavailable (never silently claimed working).
            self.assertEqual(outcome.near_dedup_status, "unavailable")
            self.assertIsNotNone(outcome.near_dedup_error)
            assert outcome.near_dedup_error is not None
            self.assertIn("unavailable", outcome.near_dedup_error.lower())
            self.assertEqual(outcome.near_duplicates, [])

            # Failed embedding run recorded with NULL tokens/cost.
            runs = list(session.scalars(select(Run)).all())
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].status, "failed")
            self.assertEqual(runs[0].prompt_version, EMBEDDING_PROMPT_VERSION)
            self.assertIsNone(runs[0].tokens)
            self.assertIsNone(runs[0].cost)

            # Persisted records reflect exact duplicate + unavailable near-dedup for non-exact articles.
            rec1 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a1.id))
            rec2 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a2.id))
            rec3 = session.scalar(select(ArticleDuplicate).where(ArticleDuplicate.article_id == a3.id))
            assert rec1 and rec2 and rec3

            self.assertEqual(rec2.duplicate_type, DUPLICATE_TYPE_EXACT)
            self.assertEqual(rec2.canonical_article_id, a1.id)
            self.assertEqual(rec1.near_dedup_status, "unavailable")
            self.assertEqual(rec3.near_dedup_status, "unavailable")
            self.assertEqual(len(list(session.scalars(select(Article)).all())), 3)


class TestStep5ApiUiAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "step5_test.db"
        self.db_url = f"sqlite:///{self.db_path}"
        self.settings = Settings(
            database_url=self.db_url,
            models_config_path=PROJECT_ROOT / "config" / "models.yaml",
        )
        self.model_config = load_model_config(self.settings.models_config_path)
        self.embedding_config = load_embedding_config(self.settings.models_config_path)
        self.original_text = (FIXTURES_DIR / "dedup_wire_original.txt").read_text(encoding="utf-8")
        self.rewrite_text = (FIXTURES_DIR / "dedup_wire_syndicated_edit.txt").read_text(encoding="utf-8")
        self.distinct_text = (FIXTURES_DIR / "dedup_distinct_story.txt").read_text(encoding="utf-8")

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_api_and_ui_surface_duplicate_status_canonical_links_and_unavailability(self) -> None:
        summary_fake = FakeModelClient(self.model_config)
        # Default app uses UnavailableEmbeddingClient when embedding_client is omitted.
        app_unavail = create_app(settings=self.settings, model_client=summary_fake)

        with TestClient(app_unavail) as client:
            r1 = client.post(
                "/api/articles/manual",
                json={"raw_text": self.original_text, "title": "Wire Original", "outlet_name": "Pacific Wire"},
            )
            r2 = client.post(
                "/api/articles/manual",
                json={"raw_text": self.original_text, "title": "Wire Copy", "outlet_name": "Harbor Daily"},
            )
            r3 = client.post(
                "/api/articles/manual",
                json={"raw_text": self.rewrite_text, "title": "Syndicated Edit", "outlet_name": "Valley News"},
            )
            self.assertEqual(r1.status_code, 201)
            self.assertEqual(r2.status_code, 201)
            self.assertEqual(r3.status_code, 201)

            id1, id2, id3 = r1.json()["id"], r2.json()["id"], r3.json()["id"]

            # Exact duplicate was detected immediately on ingest.
            self.assertFalse(r1.json()["is_duplicate"])
            self.assertTrue(r2.json()["is_duplicate"])
            self.assertEqual(r2.json()["duplicate_type"], "exact")
            self.assertEqual(r2.json()["canonical_article_id"], id1)

            # Running deduplication via JSON API with default unavailable provider preserves exact dup and surfaces unavailability.
            dedup_res = client.post("/api/deduplication/run")
            self.assertEqual(dedup_res.status_code, 200)
            body = dedup_res.json()
            self.assertEqual(len(body["exact_duplicates"]), 1)
            self.assertEqual(body["exact_duplicates"][0]["article_id"], id2)
            self.assertEqual(body["exact_duplicates"][0]["canonical_article_id"], id1)
            self.assertEqual(body["near_dedup_status"], "unavailable")
            self.assertIsNotNone(body["near_dedup_error"])
            self.assertEqual(len(body["articles"]), 3)

            # HTML UI shows duplicate status, canonical reference, and unavailability banner.
            html_run = client.post("/deduplication/run")
            self.assertEqual(html_run.status_code, 200)
            self.assertIn(f"Exact duplicate of #{id1}", html_run.text)
            self.assertIn("Near-Duplicate Detection Unavailable", html_run.text)

            detail_html = client.get(f"/articles/{id2}")
            self.assertEqual(detail_html.status_code, 200)
            self.assertIn("exact duplicate", detail_html.text)
            self.assertIn(f"Article #{id1}", detail_html.text)

        # Now re-open with a configured FakeEmbeddingClient and verify near duplicate is surfaced in API and UI.
        def resolver(text: str) -> list[float]:
            if "Central Rail Corridor Opens" in text:
                return [1.0, 0.0]
            if "Tacoma Automated Rail Interchange" in text:
                return [0.99, math.sqrt(1.0 - 0.99**2)]
            return [0.0, 1.0]

        fake_embed = FakeEmbeddingClient(self.embedding_config, vector_resolver=resolver)
        app_fake_embed = create_app(
            settings=self.settings,
            model_client=summary_fake,
            embedding_client=fake_embed,
        )
        with TestClient(app_fake_embed) as client:
            res = client.post("/api/deduplication/run")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data["near_dedup_status"], "completed")
            self.assertEqual(len(data["exact_duplicates"]), 1)
            self.assertEqual(len(data["near_duplicates"]), 1)
            self.assertEqual(data["near_duplicates"][0]["article_id"], id3)
            self.assertEqual(data["near_duplicates"][0]["canonical_article_id"], id1)
            self.assertEqual(data["canonical_article_ids"], [id1])

            status_res = client.get("/api/deduplication")
            self.assertEqual(status_res.status_code, 200)
            self.assertEqual(len(status_res.json()["articles"]), 3)

            article3_res = client.get(f"/api/articles/{id3}")
            self.assertEqual(article3_res.status_code, 200)
            self.assertTrue(article3_res.json()["is_duplicate"])
            self.assertEqual(article3_res.json()["duplicate_type"], "near")
            self.assertEqual(article3_res.json()["canonical_article_id"], id1)

    def test_alembic_upgrade_from_step4_to_step5_preserves_existing_data(self) -> None:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", self.db_url)

        # Migrate only to Step 4 revision and seed all Steps 1–4 tables.
        command.upgrade(alembic_cfg, "0003_step4_cache_and_runs_nullable")

        engine = create_engine_for_url(self.db_url)
        try:
            self.assertNotIn("article_duplicates", set(inspect(engine).get_table_names()))
            Session = create_session_factory(engine)
            with Session() as session:
                article = ingest_manual_article(
                    session,
                    raw_text=self.original_text,
                    title="Step 4 Seeded Article",
                    outlet_name="Pacific Wire",
                )
                article.summary_json = json.dumps(
                    [
                        "Northwest Freight Authority opened an automated rail yard in Tacoma.",
                        "Director Priya Nair said the $310 million yard handles 450,000 containers annually.",
                        "Construction finished six weeks behind schedule due to signaling software audits.",
                    ]
                )
                article.summary_prompt_version = SUMMARY_PROMPT_VERSION
                article.status = "summarized"

                claim = Claim(
                    article_id=article.id,
                    paragraph_index=2,
                    quote="Agency director Priya Nair said in a dedication statement",
                    claim_text="Priya Nair spoke in a dedication statement.",
                    source_flag="sourced",
                )
                session.add(claim)
                session.add(
                    RemovedClaim(
                        article_id=article.id,
                        paragraph_index=3,
                        quote="six weeks behind the original October schedule",
                        claim_text="Removed claim tombstone.",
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
                        latency=15.0,
                        prompt_version=SUMMARY_PROMPT_VERSION,
                        status="succeeded",
                    )
                )
                session.commit()
                article_id = article.id

            # Upgrade forward to Step 5 head.
            run_migrations(self.db_url)
            self.assertIn("article_duplicates", set(inspect(engine).get_table_names()))

            with Session() as session:
                self.assertEqual(len(list(session.scalars(select(Source)).all())), 1)
                reloaded = session.get(Article, article_id)
                assert reloaded is not None
                self.assertEqual(reloaded.title, "Step 4 Seeded Article")
                self.assertEqual(reloaded.status, "summarized")
                self.assertEqual(len(list(session.scalars(select(Paragraph)).all())), 4)
                claims = list(session.scalars(select(Claim)).all())
                self.assertEqual(len(claims), 1)
                self.assertEqual(claims[0].source_flag, "sourced")
                self.assertEqual(len(list(session.scalars(select(RemovedClaim)).all())), 1)
                self.assertEqual(len(list(session.scalars(select(ModelCacheEntry)).all())), 1)
                runs = list(session.scalars(select(Run)).all())
                self.assertEqual(len(runs), 1)
                self.assertIsNone(runs[0].tokens)
                self.assertIsNone(runs[0].cost)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
