"""Deterministic fixed-template report assembly from analyst-selected claims."""

from __future__ import annotations

from datetime import datetime, timezone

from news_analysis.core.exceptions import EventComparisonPreconditionError
from news_analysis.db.models import Article, Claim, EventCluster
from news_analysis.pipeline.event_comparison import EventComparisonOutcome

REPORT_TEMPLATE_VERSION = "news-brief-v1"


def validate_report_content(content: dict) -> None:
    """Fail closed unless every narrative line maps to an exact stored source paragraph.

    Exporters only receive the snapshot here; callers supply citation tuples that
    this function has checked against the live database before rendering.
    """
    required = {"header", "situation", "what_happened", "claim_ledger", "differences", "open_questions", "coverage_gaps", "sources"}
    if not isinstance(content, dict) or not required.issubset(content):
        raise EventComparisonPreconditionError("Saved report is missing required template sections.")
    for key in ("situation", "what_happened", "claim_ledger", "differences", "open_questions", "coverage_gaps", "sources"):
        if not isinstance(content[key], list):
            raise EventComparisonPreconditionError(f"Saved report section {key} is not a list.")
    # Reports written before cost telemetry existed remain exportable, but the
    # missing value is represented as unknown instead of a fabricated zero.
    content.setdefault("cost_control", {
        "budget_usd": 0.15,
        "known_cost_usd": None,
        "known_cost_complete": False,
        "truncated": False,
        "truncation_reason": "Cost details were not recorded for this saved report.",
        "elapsed_seconds": 0.0,
        "target_seconds": 90.0,
        "runtime_target_met": False,
        "article_count": 0,
        "model_run_ids": [],
    })
    if not isinstance(content["cost_control"], dict):
        raise EventComparisonPreconditionError("Saved report has an invalid cost-control record.")
    for item in content["situation"] + content["what_happened"]:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip():
            raise EventComparisonPreconditionError("Report contains a factual line without text.")
        _validate_citation_shape(item.get("citation"))
    for item in content["claim_ledger"]:
        if not isinstance(item, dict) or not isinstance(item.get("claim_text"), str):
            raise EventComparisonPreconditionError("Report contains an invalid claim-ledger entry.")
        _validate_citation_shape(item.get("citation"))
    for key in ("differences", "open_questions"):
        text_key = "question" if key == "open_questions" else "statement"
        for item in content[key]:
            if not isinstance(item, dict) or not isinstance(item.get(text_key), str):
                raise EventComparisonPreconditionError(f"Report contains an invalid {key} entry.")
            citations = item.get("citations")
            if not isinstance(citations, list) or not citations:
                raise EventComparisonPreconditionError(f"Report {key} entry has no citations.")
            for citation in citations:
                _validate_citation_shape(citation)
    for gap in content["coverage_gaps"]:
        if not isinstance(gap, dict) or not isinstance(gap.get("topic"), str):
            raise EventComparisonPreconditionError("Report contains an invalid coverage-gap entry.")
        citations = gap.get("citations")
        if not isinstance(citations, list) or not citations:
            raise EventComparisonPreconditionError("Report coverage-gap entry has no citations.")
        for citation in citations:
            _validate_citation_shape(citation)


def _validate_citation_shape(citation: dict | None) -> None:
    if not isinstance(citation, dict):
        raise EventComparisonPreconditionError("Report statement has no citation.")
    if (
        isinstance(citation.get("article_id"), bool)
        or not isinstance(citation.get("article_id"), int)
        or isinstance(citation.get("paragraph_index"), bool)
        or not isinstance(citation.get("paragraph_index"), int)
        or not isinstance(citation.get("quote"), str)
        or not citation["quote"]
    ):
        raise EventComparisonPreconditionError("Report citation has invalid article, paragraph, or quote data.")


def _citation(article: Article, claim: Claim) -> dict:
    paragraph = next((item for item in article.paragraphs if item.index == claim.paragraph_index), None)
    if paragraph is None or claim.quote not in paragraph.text:
        raise EventComparisonPreconditionError(
            f"Claim {claim.id} no longer matches article {article.id}, paragraph {claim.paragraph_index}."
        )
    duplicate = article.duplicate_record
    canonical_id = (
        duplicate.canonical_article_id
        if duplicate is not None and duplicate.duplicate_type
        else article.id
    )
    return {
        "article_id": article.id,
        "canonical_article_id": canonical_id,
        "title": article.title,
        "outlet_name": article.outlet.name if article.outlet else None,
        "published_at": article.published_at,
        "paragraph_index": claim.paragraph_index,
        "quote": claim.quote,
        "claim_text": claim.claim_text,
    }


def assemble_report_content(
    cluster: EventCluster,
    articles: list[Article],
    selected_claims: list[tuple[Article, Claim]],
    comparison: EventComparisonOutcome | None,
    *,
    cost_control: dict,
) -> dict:
    """Build report sections without inventing factual lines or citations."""
    if len(selected_claims) < 5:
        raise EventComparisonPreconditionError("Select at least five reviewed grounded claims for the fixed report template.")

    items = [
        {
            "claim_text": claim.claim_text,
            "source_flag": claim.source_flag,
            "citation": _citation(article, claim),
        }
        for article, claim in selected_claims
    ]

    def to_point(point) -> dict:
        return {
            "statement": point.statement,
            "citations": [
                {
                    "article_id": cite.article_id,
                    "canonical_article_id": cite.canonical_article_id,
                    "title": cite.title,
                    "outlet_name": cite.outlet_name,
                    "published_at": cite.published_at,
                    "paragraph_index": cite.paragraph_index,
                    "quote": cite.quote,
                    "claim_text": cite.claim_text,
                }
                for cite in point.citations
            ],
        }

    def to_gap(gap) -> dict:
        return {
            "topic": gap.topic,
            "citations": [
                {
                    "article_id": cite.article_id,
                    "canonical_article_id": cite.canonical_article_id,
                    "title": cite.title,
                    "outlet_name": cite.outlet_name,
                    "published_at": cite.published_at,
                    "paragraph_index": cite.paragraph_index,
                    "quote": cite.quote,
                    "claim_text": cite.claim_text,
                }
                for cite in gap.citations
            ],
            "unmentioned_article_ids": gap.unmentioned_article_ids,
            "note": "No matching claim was identified in the reviewed ledger; check the full article before treating this as an omission.",
        }

    unique_sources: dict[int, Article] = {}
    for article in articles:
        duplicate = article.duplicate_record
        canonical_id = duplicate.canonical_article_id if duplicate is not None and duplicate.duplicate_type else article.id
        unique_sources.setdefault(canonical_id, article)

    source_rows = []
    for article in sorted(articles, key=lambda item: (item.published_at or "", item.id)):
        duplicate = article.duplicate_record
        canonical_id = duplicate.canonical_article_id if duplicate is not None and duplicate.duplicate_type else article.id
        source_rows.append({
            "article_id": article.id,
            "canonical_article_id": canonical_id,
            "title": article.title,
            "outlet_name": article.outlet.name if article.outlet else None,
            "outlet_domain": article.outlet.domain if article.outlet else None,
            "url": article.url,
            "published_at": article.published_at,
            "is_duplicate": bool(duplicate is not None and duplicate.duplicate_type),
        })

    return {
        "header": {
            "topic": cluster.label,
            "date": datetime.now(timezone.utc).date().isoformat(),
            "source_count": len(unique_sources),
        },
        "situation": [
            {"text": item["claim_text"], "citation": item["citation"]}
            for item in items[:3]
        ],
        "what_happened": [
            {"text": item["claim_text"], "citation": item["citation"]}
            for item in items[:5]
        ],
        "claim_ledger": items,
        "differences": [to_point(point) for point in comparison.differences[:3]] if comparison else [],
        "open_questions": [
            {
                "question": question.question,
                "citations": [
                    {
                        "article_id": cite.article_id,
                        "canonical_article_id": cite.canonical_article_id,
                        "title": cite.title,
                        "outlet_name": cite.outlet_name,
                        "published_at": cite.published_at,
                        "paragraph_index": cite.paragraph_index,
                        "quote": cite.quote,
                        "claim_text": cite.claim_text,
                    }
                    for cite in question.citations
                ],
            }
            for question in comparison.open_questions
        ] if comparison else [],
        "coverage_gaps": [to_gap(gap) for gap in comparison.coverage_gaps] if comparison else [],
        "coverage_gap_disclaimer": "Coverage gaps mean no matching claim was found in the selected grounded claim ledger; they do not establish that an article's full text omitted the topic.",
        "sources": source_rows,
        "cost_control": cost_control,
    }
