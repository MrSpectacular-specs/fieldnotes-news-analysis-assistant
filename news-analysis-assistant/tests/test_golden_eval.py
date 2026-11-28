"""Offline unit tests for the Step 6 golden-set grounding gate harness and schema.

These tests use only ephemeral in-memory / TemporaryDirectory structural test cases;
no fake human-labeled golden set is ever persisted to the repository.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from news_analysis.pipeline.golden_eval import (
    GOLDEN_SET_SCHEMA_VERSION,
    REQUIRED_ARTICLES_PER_EVENT,
    REQUIRED_EVENT_COUNT,
    REQUIRED_TOTAL_ARTICLES,
    default_golden_schema_path,
    default_golden_set_path,
    evaluate_golden_set_data,
    evaluate_golden_set_file,
    main as golden_eval_main,
)


def _build_structural_test_dataset(
    *,
    num_events: int = REQUIRED_EVENT_COUNT,
    articles_per_event: int = REQUIRED_ARTICLES_PER_EVENT,
    human_labeled: bool = True,
    corrupt_quote_at: tuple[int, int] | None = None,
    wrong_paragraph_at: tuple[int, int] | None = None,
    include_negative_cases: bool = True,
    bad_negative_case: bool = False,
) -> dict:
    """Build an ephemeral structural payload for unit-testing the harness logic only."""
    events = []
    for e_idx in range(num_events):
        event_id = f"test-evt-{e_idx:02d}"
        articles = []
        for a_idx in range(articles_per_event):
            article_id = f"{event_id}-art-{a_idx:02d}"
            p0 = f"Headline for {article_id}: Municipal agency publishes annual infrastructure bulletin."
            p1 = (
                f"In {article_id}, spokesperson Jordan Lee confirmed that phase {a_idx + 1} "
                f"of project {e_idx + 1} allocated $12 million for signal upgrades."
            )
            exact_quote = (
                f"spokesperson Jordan Lee confirmed that phase {a_idx + 1} "
                f"of project {e_idx + 1} allocated $12 million"
            )
            claim_quote = exact_quote
            claim_paragraph_index = 1

            if corrupt_quote_at == (e_idx, a_idx):
                claim_quote = exact_quote.replace("$12 million", "$12.0 million")
            if wrong_paragraph_at == (e_idx, a_idx):
                claim_paragraph_index = 0

            article_entry: dict = {
                "article_id": article_id,
                "title": f"Test Story {article_id}",
                "outlet": f"Test Outlet {a_idx + 1}",
                "url": f"https://example.test/{article_id}",
                "paragraphs": [p0, p1],
                "labeled_claims": [
                    {
                        "paragraph_index": claim_paragraph_index,
                        "quote": claim_quote,
                        "claim_text": f"Jordan Lee confirmed $12 million for phase {a_idx + 1}.",
                        "source_flag": "sourced",
                        "annotator": "test-reviewer",
                    }
                ],
            }

            if include_negative_cases and e_idx == 0 and a_idx == 0:
                neg_quote_altered = exact_quote.replace("allocated", "budgeted")
                neg_cases = [
                    {
                        "paragraph_index": 1,
                        "quote": exact_quote if bad_negative_case else neg_quote_altered,
                        "claim_text": "Altered quote must be rejected.",
                        "expected_rejection_kind": "altered_quote",
                    },
                    {
                        "paragraph_index": 0,
                        "quote": exact_quote,
                        "claim_text": "Wrong paragraph index must be rejected.",
                        "expected_rejection_kind": "wrong_paragraph_index",
                    },
                ]
                article_entry["negative_cases"] = neg_cases

            articles.append(article_entry)

        events.append(
            {
                "event_id": event_id,
                "title": f"Test Event {e_idx:02d}",
                "articles": articles,
            }
        )

    return {
        "schema_version": GOLDEN_SET_SCHEMA_VERSION,
        "dataset_name": "ephemeral-unit-test-structure",
        "human_labeled": human_labeled,
        "annotators": ["test-reviewer"],
        "events": events,
    }


class TestStep6GoldenSetHarness(unittest.TestCase):
    def test_repository_schema_exists_and_no_fake_golden_set_is_committed(self) -> None:
        schema_path = default_golden_schema_path()
        self.assertTrue(schema_path.is_file(), f"Missing schema file: {schema_path}")
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], GOLDEN_SET_SCHEMA_VERSION)
        self.assertEqual(schema["properties"]["events"]["minItems"], 20)
        self.assertEqual(schema["properties"]["events"]["maxItems"], 20)
        self.assertEqual(schema["$defs"]["event"]["properties"]["articles"]["minItems"], 5)
        self.assertEqual(schema["$defs"]["event"]["properties"]["articles"]["maxItems"], 5)

        # Repository must NOT fabricate a fake human-labeled golden_set.json.
        default_path = default_golden_set_path()
        self.assertFalse(default_path.exists())

        report = evaluate_golden_set_file(default_path)
        self.assertFalse(report.dataset_exists)
        self.assertFalse(report.gate_passed)
        self.assertFalse(report.m3_cleared)
        self.assertEqual(report.event_count, 0)
        self.assertEqual(report.article_count, 0)
        self.assertIsNone(report.quote_match_rate)
        self.assertTrue(any("20 distinct events" in err for err in report.completeness_errors))

    def test_passes_only_on_complete_20x5_dataset_at_100_percent_and_preserves_source_file(
        self,
    ) -> None:
        payload = _build_structural_test_dataset()
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "golden_set.json"
            serialized = json.dumps(payload, indent=2)
            file_path.write_text(serialized, encoding="utf-8")
            before_sha = hashlib.sha256(file_path.read_bytes()).hexdigest()

            report = evaluate_golden_set_file(file_path)
            after_sha = hashlib.sha256(file_path.read_bytes()).hexdigest()

            # Source file is never altered.
            self.assertEqual(before_sha, after_sha)

            self.assertTrue(report.dataset_exists)
            self.assertTrue(report.human_labeled)
            self.assertEqual(report.event_count, 20)
            self.assertEqual(report.article_count, 100)
            self.assertEqual(report.total_labeled_claims, 100)
            self.assertEqual(report.matched_claims, 100)
            self.assertEqual(report.rejected_claims, 0)
            self.assertEqual(report.quote_match_rate, 1.0)
            self.assertEqual(report.negative_cases_total, 2)
            self.assertEqual(report.negative_cases_rejected, 2)
            self.assertEqual(report.negative_cases_unexpectedly_accepted, 0)
            self.assertEqual(report.completeness_errors, [])
            self.assertTrue(report.gate_passed)
            self.assertTrue(report.m3_cleared)

    def test_rejects_altered_quote_and_fails_gate_below_100_percent(self) -> None:
        payload = _build_structural_test_dataset(corrupt_quote_at=(3, 2))
        report = evaluate_golden_set_data(payload)

        self.assertEqual(report.event_count, 20)
        self.assertEqual(report.article_count, 100)
        self.assertEqual(report.matched_claims, 99)
        self.assertEqual(report.rejected_claims, 1)
        self.assertAlmostEqual(report.quote_match_rate or 0.0, 0.99, places=6)
        self.assertEqual(len(report.claim_failures), 1)
        self.assertEqual(report.claim_failures[0].event_id, "test-evt-03")
        self.assertEqual(report.claim_failures[0].article_id, "test-evt-03-art-02")
        self.assertIn("not an exact substring", report.claim_failures[0].reason)
        self.assertFalse(report.gate_passed)
        self.assertFalse(report.m3_cleared)

    def test_rejects_wrong_paragraph_index_even_when_quote_exists_in_other_paragraph(self) -> None:
        payload = _build_structural_test_dataset(wrong_paragraph_at=(10, 4))
        report = evaluate_golden_set_data(payload)

        self.assertEqual(report.matched_claims, 99)
        self.assertEqual(report.rejected_claims, 1)
        self.assertEqual(len(report.claim_failures), 1)
        self.assertEqual(report.claim_failures[0].event_id, "test-evt-10")
        self.assertEqual(report.claim_failures[0].article_id, "test-evt-10-art-04")
        self.assertEqual(report.claim_failures[0].paragraph_index, 0)
        self.assertIn("paragraph 0", report.claim_failures[0].reason)
        self.assertFalse(report.gate_passed)
        self.assertFalse(report.m3_cleared)

    def test_rejects_incomplete_event_or_article_counts_and_non_human_labeled_sets(self) -> None:
        # Only 19 events -> fails even if all present quotes match at 100%.
        short_events = _build_structural_test_dataset(num_events=19)
        r_short = evaluate_golden_set_data(short_events)
        self.assertEqual(r_short.event_count, 19)
        self.assertEqual(r_short.article_count, 95)
        self.assertEqual(r_short.quote_match_rate, 1.0)
        self.assertFalse(r_short.gate_passed)
        self.assertFalse(r_short.m3_cleared)

        # Event with 4 articles instead of 5 -> fails.
        short_articles = _build_structural_test_dataset(articles_per_event=4)
        r_art = evaluate_golden_set_data(short_articles)
        self.assertEqual(r_art.article_count, 80)
        self.assertFalse(r_art.gate_passed)

        # Synthetic / human_labeled=False -> fails.
        not_human = _build_structural_test_dataset(human_labeled=False)
        r_synth = evaluate_golden_set_data(not_human)
        self.assertFalse(r_synth.human_labeled)
        self.assertFalse(r_synth.gate_passed)
        self.assertFalse(r_synth.m3_cleared)

        # Negative case unexpectedly accepted -> fails.
        bad_neg = _build_structural_test_dataset(bad_negative_case=True)
        r_neg = evaluate_golden_set_data(bad_neg)
        self.assertEqual(r_neg.negative_cases_unexpectedly_accepted, 1)
        self.assertFalse(r_neg.gate_passed)
        self.assertFalse(r_neg.m3_cleared)

    def test_cli_returns_nonzero_when_default_golden_set_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_path = Path(tmpdir) / "does_not_exist.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exit_code = golden_eval_main([str(missing_path)])
            self.assertEqual(exit_code, 1)
            output = json.loads(buf.getvalue())
            self.assertFalse(output["dataset_exists"])
            self.assertFalse(output["gate_passed"])
            self.assertFalse(output["m3_cleared"])


if __name__ == "__main__":
    unittest.main()
