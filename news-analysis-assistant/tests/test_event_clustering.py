"""Focused tests for local event suggestions, event APIs, and migration safety."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings
from news_analysis.db.models import Article, ArticleEventMembership, EventCluster
from news_analysis.db.session import create_engine_for_url, create_session_factory
from news_analysis.pipeline.event_clustering import suggest_event_clusters

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = PROJECT_ROOT / "fixtures"


def fixture_article(path: str, article_id: int = 0) -> Article:
    text = (FIXTURE_DIR / path).read_text(encoding="utf-8")
    title, _, body = text.partition("\n")
    return Article(
        id=article_id,
        title=title,
        raw_text=body.strip(),
        content_hash=f"{article_id:064x}",
        status="ingested",
        ingest_mode="manual",
    )


class TestEventSuggestionGrouping(unittest.TestCase):
    def test_related_rail_coverage_groups_and_unrelated_story_stays_out(self) -> None:
        articles = [
            fixture_article("event_cluster_rail_a.txt", 1),
            fixture_article("event_cluster_rail_b.txt", 2),
            fixture_article("event_cluster_budget.txt", 3),
        ]

        suggestions = suggest_event_clusters(articles)

        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0].article_ids, [1, 2])
        self.assertTrue(suggestions[0].suggested_label)
        self.assertGreaterEqual(suggestions[0].similarity, 0.22)
        self.assertTrue(suggestions[0].shared_terms)

    def test_threshold_validation_and_no_match(self) -> None:
        unrelated = [fixture_article("event_cluster_rail_a.txt", 1), fixture_article("event_cluster_budget.txt", 2)]
        self.assertEqual(suggest_event_clusters(unrelated), [])
        with self.assertRaises(ValueError):
            suggest_event_clusters(unrelated, threshold=0.01)


class TestEventClusterApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "events.db"
        self.db_url = f"sqlite:///{db_path}"
        self.settings = Settings(database_url=self.db_url, models_config_path=PROJECT_ROOT / "config" / "models.yaml")
        self.app = create_app(settings=self.settings, apply_migrations=True)
        self.client_context = TestClient(self.app)
        self.client = self.client_context.__enter__()
        self.engine = self.app.state.engine
        self.Session = create_session_factory(self.engine)
        with self.Session() as session:
            session.add_all([
                fixture_article("event_cluster_rail_a.txt", 1),
                fixture_article("event_cluster_rail_b.txt", 2),
                fixture_article("event_cluster_budget.txt", 3),
            ])
            session.commit()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        self.tmpdir.cleanup()

    def test_suggest_create_edit_membership_and_delete(self) -> None:
        suggestions = self.client.post("/api/clusters/suggest", json={})
        self.assertEqual(suggestions.status_code, 200, suggestions.text)
        suggestion = suggestions.json()[0]
        self.assertEqual(suggestion["article_ids"], [1, 2])

        created = self.client.post(
            "/api/clusters",
            json={"label": "Harbor rail expansion", "article_ids": [1, 2]},
        )
        self.assertEqual(created.status_code, 201, created.text)
        cluster_id = created.json()["id"]
        self.assertEqual(created.json()["label"], "Harbor rail expansion")
        self.assertEqual([item["id"] for item in created.json()["articles"]], [1, 2])

        edited = self.client.put(
            f"/api/clusters/{cluster_id}",
            json={"label": "Updated Harbor rail event", "article_ids": [1, 3]},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["label"], "Updated Harbor rail event")
        self.assertEqual([item["id"] for item in edited.json()["articles"]], [1, 3])

        listing = self.client.get("/api/clusters")
        self.assertEqual(listing.status_code, 200)
        payload = listing.json()
        self.assertEqual(payload["clustered_article_count"], 2)
        self.assertEqual([item["id"] for item in payload["unclustered_articles"]], [2])

        deleted = self.client.delete(f"/api/clusters/{cluster_id}")
        self.assertEqual(deleted.status_code, 204)
        after_delete = self.client.get("/api/clusters").json()
        self.assertEqual(after_delete["clusters"], [])
        self.assertEqual(len(after_delete["unclustered_articles"]), 3)

    def test_membership_validation_rejects_duplicates_conflicts_and_missing_articles(self) -> None:
        duplicate_ids = self.client.post("/api/clusters", json={"label": "Duplicate ids", "article_ids": [1, 1]})
        self.assertEqual(duplicate_ids.status_code, 422)

        created = self.client.post("/api/clusters", json={"label": "Existing event", "article_ids": [1, 2]})
        self.assertEqual(created.status_code, 201, created.text)
        conflict = self.client.post("/api/clusters", json={"label": "Overlap", "article_ids": [2, 3]})
        self.assertEqual(conflict.status_code, 409)
        self.assertIn("already belongs", conflict.json()["detail"])

        missing = self.client.post("/api/clusters", json={"label": "Missing", "article_ids": [90, 91]})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.client.get("/api/clusters").json()["clustered_article_count"], 2)

        blank_label = self.client.put(
            f"/api/clusters/{created.json()['id']}",
            json={"label": "   ", "article_ids": [1, 2]},
        )
        self.assertEqual(blank_label.status_code, 422)


class TestEventClusterMigration(unittest.TestCase):
    def test_upgrade_from_step9_preserves_existing_article_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_url = f"sqlite:///{Path(tmpdir) / 'migration.db'}"
            alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
            alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            alembic_cfg.set_main_option("sqlalchemy.url", db_url)
            command.upgrade(alembic_cfg, "0007_step9_ingestion_failures")

            engine = create_engine_for_url(db_url)
            Session = create_session_factory(engine)
            try:
                with Session() as session:
                    article = fixture_article("event_cluster_rail_a.txt", 0)
                    article.id = None
                    session.add(article)
                    session.flush()
                    article_id = article.id
                    original_hash = article.content_hash
                    original_text = article.raw_text
                    session.commit()

                command.upgrade(alembic_cfg, "head")
                tables = set(inspect(engine).get_table_names())
                self.assertIn("event_clusters", tables)
                self.assertIn("article_event_memberships", tables)

                with Session() as session:
                    preserved = session.get(Article, article_id)
                    self.assertIsNotNone(preserved)
                    self.assertEqual(preserved.content_hash, original_hash)
                    self.assertEqual(preserved.raw_text, original_text)
                    self.assertEqual(session.scalars(select(EventCluster)).all(), [])
                    self.assertEqual(session.scalars(select(ArticleEventMembership)).all(), [])
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
