"""Cost-cap behavior and the PRD's ten-article report timing check."""

from __future__ import annotations

import hashlib
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings
from news_analysis.db.models import Article, ArticleEventMembership, Claim, EventCluster, Paragraph, Source
from news_analysis.db.session import run_migrations

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT_ROOT / "fixtures" / "report_export_article.txt"


class TestReportCostAndTenArticleBenchmark(unittest.TestCase):
    def test_ten_article_report_is_under_90_seconds_and_visibly_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(
                database_url=f"sqlite:///{Path(tmp) / 'benchmark.db'}",
                models_config_path=PROJECT_ROOT / "config" / "models.yaml",
                report_cost_cap_usd=0.15,
            )
            app = create_app(settings=settings)
            run_migrations(settings.database_url)
            body = FIXTURE.read_text(encoding="utf-8").split("\n", 1)[-1].strip()
            quote = body.split("\n\n", 1)[0]
            with app.state.session_factory() as session:
                cluster = EventCluster(label="Ten article benchmark event")
                session.add(cluster)
                session.flush()
                article_ids: list[int] = []
                claim_ids: list[int] = []
                for index in range(10):
                    source = Source(name=f"Outlet {index + 1}", domain=f"outlet{index + 1}.example")
                    session.add(source)
                    session.flush()
                    article = Article(
                        outlet_id=source.id,
                        title=f"Benchmark article {index + 1}",
                        raw_text=body,
                        content_hash=hashlib.sha256(f"{index}:{body}".encode()).hexdigest(),
                        status="ingested",
                        ingest_mode="manual",
                        published_at="2026-11-27",
                    )
                    session.add(article)
                    session.flush()
                    session.add(Paragraph(article_id=article.id, index=0, text=quote))
                    session.flush()
                    claim = Claim(
                        article_id=article.id,
                        paragraph_index=0,
                        quote=quote,
                        claim_text=f"Reviewed benchmark development {index + 1}.",
                        source_flag="sourced",
                    )
                    session.add(claim)
                    session.flush()
                    session.add(ArticleEventMembership(cluster_id=cluster.id, article_id=article.id))
                    article_ids.append(article.id)
                    claim_ids.append(claim.id)
                session.commit()
                cluster_id = cluster.id

            with TestClient(app) as client:
                started = time.perf_counter()
                response = client.post("/api/reports", json={"event_cluster_id": cluster_id, "claim_ids": claim_ids})
                measured_seconds = time.perf_counter() - started
                self.assertEqual(response.status_code, 201, response.text)
                content = response.json()["content"]
                cost = content["cost_control"]
                self.assertEqual(cost["article_count"], 10)
                self.assertEqual(cost["budget_usd"], 0.15)
                self.assertEqual(cost["known_cost_usd"], 0.0)
                self.assertTrue(cost["known_cost_complete"])
                self.assertTrue(cost["truncated"])
                self.assertIn("protect the per-report cost cap", cost["truncation_reason"])
                self.assertLess(measured_seconds, 90.0, f"10-article report took {measured_seconds:.3f}s")
                self.assertTrue(cost["runtime_target_met"])
                self.assertEqual(len(content["sources"]), 10)
                self.assertFalse(content["differences"])
                self.assertFalse(content["open_questions"])
                print(f"10-article report benchmark: {measured_seconds:.3f}s (target <90s)")


if __name__ == "__main__":
    unittest.main()
