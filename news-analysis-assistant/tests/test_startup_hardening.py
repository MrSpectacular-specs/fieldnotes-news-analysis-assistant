"""Fresh-startup and automatic-upgrade smoke checks."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings
from news_analysis.db.models import Article
from news_analysis.db.session import create_engine_for_url, create_session_factory

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def migration_head() -> str:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    if len(heads) != 1:
        raise AssertionError(f"Expected one Alembic head, found {heads}")
    return heads[0]


class TestStartupHardening(unittest.TestCase):
    def test_fresh_startup_migrates_to_head_and_serves_ui_and_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_url = f"sqlite:///{Path(tmp) / 'fresh.db'}"
            app = create_app(settings=Settings(database_url=db_url, models_config_path=PROJECT_ROOT / "config" / "models.yaml"))
            with TestClient(app) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 200, health.text)
                self.assertEqual(health.json()["status"], "ok")
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                self.assertIn("News Analysis Assistant", home.text)
                with app.state.engine.connect() as connection:
                    current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                self.assertEqual(current, migration_head())
                tables = set(inspect(app.state.engine).get_table_names())
                self.assertTrue({"articles", "event_clusters", "article_event_memberships", "reports", "report_items"}.issubset(tables))

    def test_startup_upgrades_existing_database_without_losing_article(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_url = f"sqlite:///{Path(tmp) / 'existing.db'}"
            config = Config(str(PROJECT_ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
            config.set_main_option("sqlalchemy.url", db_url)
            # Simulate an installation left at the previous milestone.
            command.upgrade(config, "0007_step9_ingestion_failures")
            engine = create_engine_for_url(db_url)
            Session = create_session_factory(engine)
            article_hash = hashlib.sha256(b"preserve me").hexdigest()
            with Session() as session:
                article = Article(
                    title="Preserved startup record",
                    raw_text="Preserve me.",
                    content_hash=article_hash,
                    status="ingested",
                    ingest_mode="manual",
                )
                session.add(article)
                session.commit()
                article_id = article.id
            engine.dispose()

            app = create_app(settings=Settings(database_url=db_url, models_config_path=PROJECT_ROOT / "config" / "models.yaml"))
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").status_code, 200)
                with app.state.engine.connect() as connection:
                    current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                self.assertEqual(current, migration_head())
                with app.state.session_factory() as session:
                    preserved = session.scalar(select(Article).where(Article.id == article_id))
                    self.assertIsNotNone(preserved)
                    self.assertEqual(preserved.content_hash, article_hash)
                    self.assertEqual(preserved.raw_text, "Preserve me.")
                tables = set(inspect(app.state.engine).get_table_names())
                self.assertTrue({"event_clusters", "reports", "report_items"}.issubset(tables))


if __name__ == "__main__":
    unittest.main()
