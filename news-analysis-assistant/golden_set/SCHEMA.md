# Optional Golden Set Evaluation Format

## Purpose

This format is available for optional offline quality evaluation. The product does not require a golden-set file to ingest articles, review claims, or proceed with clustering and reports. Exact quote matching remains enforced in code for each saved claim.

- **20 distinct news events** (`events` length = 20, unique `event_id`)
- **5 distinct articles per event** (`articles` length = 5 per event, **100 unique articles total**)
- **Human-labeled claims** for every article (`human_labeled: true`, at least 1 human-labeled claim per article, with annotator provenance)
- **100% quote-match rate** through the existing code-only exact-substring grounding gate (`news_analysis.pipeline.grounding.ground_claims`) with zero LLM calls, zero fuzzy matching, zero normalization, and zero quote repair
- **Negative rejection cases** demonstrating that altered quotes and wrong paragraph indexes are rejected

## Default File Location

Place the completed human-labeled dataset at:

```text
golden_set/golden_set.json
```

The repository intentionally does **not** ship a synthetic or fake `golden_set/golden_set.json`. The optional machine-readable schema lives at `golden_set/golden_set.schema.json`.

## Top-Level JSON Structure

```json
{
  "schema_version": "golden-set-v1",
  "dataset_name": "news-analysis-human-golden-v1",
  "human_labeled": true,
  "annotators": ["annotator-1"],
  "events": [
    {
      "event_id": "evt-01",
      "title": "Human-curated event title",
      "articles": [
        {
          "article_id": "evt-01-art-01",
          "title": "Article headline",
          "outlet": "Outlet Name",
          "url": "https://example.org/story",
          "published_at": "2026-01-15",
          "paragraphs": [
            "Paragraph 0 text...",
            "Paragraph 1 text..."
          ],
          "labeled_claims": [
            {
              "paragraph_index": 1,
              "quote": "exact verbatim substring from paragraph 1",
              "claim_text": "Concise factual statement supported by the quote.",
              "source_flag": "sourced",
              "annotator": "annotator-1"
            }
          ],
          "negative_cases": [
            {
              "paragraph_index": 1,
              "quote": "slightly altered quote not present verbatim",
              "claim_text": "Must be rejected by exact substring check.",
              "expected_rejection_kind": "altered_quote"
            },
            {
              "paragraph_index": 0,
              "quote": "exact verbatim substring from paragraph 1",
              "claim_text": "Must be rejected for wrong paragraph index.",
              "expected_rejection_kind": "wrong_paragraph_index"
            }
          ]
        }
      ]
    }
  ]
}
```

### Field Notes

- Each article may provide either explicit 0-indexed `paragraphs` (preferred for exact reproducibility) or `raw_text` (which the harness splits deterministically using `news_analysis.ingest.paragraphs.split_paragraphs`). If both are provided, `paragraphs` is used directly and must not be empty.
- Every `labeled_claims` item is evaluated strictly through `ground_claims` (`quote in paragraphs[paragraph_index]`).
- `source_flag` is optional metadata (`"sourced"`, `"partially sourced"`, `"unsourced"`, or `null`).
- Any `negative_cases` supplied are also evaluated through `ground_claims`; if any negative case is unexpectedly accepted, the gate fails.

## Running the Offline Evaluation Harness

Run from `/app/applet`:

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" \
  python3 -m news_analysis.pipeline.golden_eval
```

Pass an explicit file path as the first argument to evaluate an optional dataset stored elsewhere. The command reads the file read-only, makes no network or model calls, prints evaluation counts and quote-match results, and exits `0` only when the complete 20×5 human-labeled dataset passes. This result is an evaluation report and does not control product access to M3 features.
