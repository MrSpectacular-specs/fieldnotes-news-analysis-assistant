"""Offline verification of report PDF/DOCX exports and citation gates."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

from news_analysis.api.app import create_app
from news_analysis.core.config import Settings
from news_analysis.db.models import Article, Paragraph, Report, ReportItem

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT_ROOT / "fixtures" / "report_export_article.txt"
EXACT_QUOTE = "The city council approved funding for the Harbor rail extension on Tuesday"


def report_content(article_id: int, quote: str = EXACT_QUOTE) -> dict:
    citation = {
        "article_id": article_id,
        "canonical_article_id": article_id,
        "title": "Harbor rail project receives council approval",
        "outlet_name": "Civic Wire",
        "published_at": "2026-11-26",
        "paragraph_index": 0,
        "quote": quote,
        "claim_text": "The city council approved funding for a Harbor rail extension.",
    }
    claim = {
        "claim_text": citation["claim_text"],
        "source_flag": "sourced",
        "citation": citation,
    }
    return {
        "header": {"topic": "Harbor rail extension", "date": "2026-11-27", "source_count": 1},
        "situation": [{"text": claim["claim_text"], "citation": citation}],
        "what_happened": [{"text": claim["claim_text"], "citation": citation}],
        "claim_ledger": [claim],
        "differences": [],
        "open_questions": [],
        "coverage_gaps": [],
        "coverage_gap_disclaimer": "Ledger-only gap note.",
        "cost_control": {
            "budget_usd": 0.15, "article_count": 1, "known_cost_usd": 0.0,
            "known_cost_complete": True, "truncated": False, "truncation_reason": None,
            "elapsed_seconds": 0.01, "target_seconds": 90.0,
            "runtime_target_met": True, "model_run_ids": [],
        },
        "sources": [{
            "article_id": article_id,
            "canonical_article_id": article_id,
            "title": citation["title"],
            "outlet_name": "Civic Wire",
            "outlet_domain": "civicwire.example",
            "url": "https://civicwire.example/harbor-rail",
            "published_at": "2026-11-26",
            "is_duplicate": False,
        }],
    }


class TestReportExports(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{Path(self.tmpdir.name) / 'exports.db'}"
        settings = Settings(database_url=self.db_url, models_config_path=PROJECT_ROOT / "config" / "models.yaml")
        self.app = create_app(settings=settings)
        self.context = TestClient(self.app)
        self.client = self.context.__enter__()
        raw = FIXTURE.read_text(encoding="utf-8")
        title, _, body = raw.partition("\n")
        paragraph_text = body.strip().split("\n\n")[0]
        with self.app.state.session_factory() as session:
            article = Article(
                title=title,
                raw_text=body.strip(),
                content_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                status="ingested",
                ingest_mode="manual",
                published_at="2026-11-26",
            )
            session.add(article)
            session.flush()
            session.add(Paragraph(article_id=article.id, index=0, text=paragraph_text))
            content = report_content(article.id)
            report = Report(
                template="news-brief-v1",
                params_json=json.dumps({"claim_ids": [123]}),
                content_json=json.dumps(content),
            )
            session.add(report)
            session.flush()
            session.add(ReportItem(report_id=report.id, claim_id=None, article_id=article.id, paragraph_index=0, ordinal=0))
            session.commit()
            self.report_id = report.id
            self.article_id = article.id

    def tearDown(self) -> None:
        self.context.__exit__(None, None, None)
        self.tmpdir.cleanup()

    def test_pdf_and_docx_exports_have_citations_but_not_article_body(self) -> None:
        pdf = self.client.get(f"/api/reports/{self.report_id}/export.pdf")
        self.assertEqual(pdf.status_code, 200, pdf.text)
        self.assertEqual(pdf.headers["content-type"], "application/pdf")
        self.assertIn("attachment", pdf.headers["content-disposition"])
        pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn("Article #1", pdf_text)
        self.assertIn("Paragraph 1", pdf_text)
        self.assertIn("The city council approved funding", pdf_text)
        self.assertIn("Cost and runtime", pdf_text)
        self.assertIn("budget $0.15", pdf_text)
        self.assertNotIn(EXACT_QUOTE, pdf_text)
        self.assertNotIn("FULL_BODY_SENTINEL", pdf_text)

        docx = self.client.get(f"/api/reports/{self.report_id}/export.docx")
        self.assertEqual(docx.status_code, 200, docx.text)
        self.assertIn("wordprocessingml.document", docx.headers["content-type"])
        document = Document(BytesIO(docx.content))
        docx_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        docx_text += "\n" + "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
        self.assertIn("Article #1", docx_text)
        self.assertIn("Paragraph 1", docx_text)
        self.assertIn("Cost and runtime", docx_text)
        self.assertIn("budget $0.15", docx_text)
        self.assertNotIn(EXACT_QUOTE, docx_text)
        self.assertNotIn("FULL_BODY_SENTINEL", docx_text)

    def test_exports_fail_closed_when_quote_no_longer_matches_stored_paragraph(self) -> None:
        report = self.client.get(f"/api/reports/{self.report_id}")
        bad_content = report.json()["content"]
        bad_content["situation"][0]["citation"]["quote"] = "This quote was altered."
        with self.app.state.session_factory() as session:
            saved = session.get(Report, self.report_id)
            saved.content_json = json.dumps(bad_content)
            session.commit()
        for suffix in ("pdf", "docx"):
            response = self.client.get(f"/api/reports/{self.report_id}/export.{suffix}")
            self.assertEqual(response.status_code, 409)
            self.assertIn("citation failed verification", response.json()["detail"])

    def test_missing_report_returns_404(self) -> None:
        self.assertEqual(self.client.get("/api/reports/999999/export.pdf").status_code, 404)
        self.assertEqual(self.client.get("/api/reports/999999/export.docx").status_code, 404)


if __name__ == "__main__":
    unittest.main()
