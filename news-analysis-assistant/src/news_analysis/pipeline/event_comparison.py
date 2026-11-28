"""Cited, reviewable comparison of grounded claims in one event cluster."""

from __future__ import annotations

import json
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from sqlalchemy.orm import Session

from news_analysis.core.exceptions import EventComparisonError, EventComparisonPreconditionError
from news_analysis.core.model_client import ModelClient, ModelResponse
from news_analysis.core.retry import RetryPolicy, execute_with_retry
from news_analysis.db.models import Article, EventCluster, Run
from news_analysis.pipeline.prompts import EVENT_COMPARISON_PROMPT_VERSION, build_event_comparison_prompt


@dataclass(frozen=True)
class ComparisonCitation:
    article_id: int
    canonical_article_id: int
    title: str | None
    outlet_name: str | None
    published_at: str | None
    paragraph_index: int
    quote: str
    claim_text: str


@dataclass(frozen=True)
class ComparisonPoint:
    statement: str
    citations: list[ComparisonCitation]


@dataclass(frozen=True)
class OpenQuestion:
    question: str
    citations: list[ComparisonCitation]


@dataclass(frozen=True)
class CoverageGap:
    topic: str
    citations: list[ComparisonCitation]
    unmentioned_article_ids: list[int]


@dataclass(frozen=True)
class EventComparisonOutcome:
    cluster_id: int
    event_label: str
    provider: str
    model: str
    prompt_version: str
    attempts: int
    run_ids: list[int]
    agreements: list[ComparisonPoint]
    differences: list[ComparisonPoint]
    open_questions: list[OpenQuestion]
    coverage_gaps: list[CoverageGap]
    rejected_item_count: int


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _parse_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EventComparisonError(f"Comparison output is not valid JSON: {exc.msg}.") from exc
    if not isinstance(data, dict):
        raise EventComparisonError("Comparison output must be a JSON object.")
    for key in ("agreements", "differences", "open_questions", "coverage_gaps"):
        if key not in data or not isinstance(data[key], list):
            raise EventComparisonError(f'Comparison output must include a "{key}" list.')
    return data


def _article_canonical_id(article: Article) -> int:
    duplicate = article.duplicate_record
    if duplicate is not None and duplicate.duplicate_type:
        return duplicate.canonical_article_id
    return article.id


def _verified_claim_payload(
    articles: list[Article],
    selected_claim_ids: set[int] | None = None,
) -> tuple[list[dict[str, Any]], dict[tuple[int, int, str], ComparisonCitation]]:
    payload: list[dict[str, Any]] = []
    citations: dict[tuple[int, int, str], ComparisonCitation] = {}
    for article in articles:
        paragraphs = {paragraph.index: paragraph.text for paragraph in article.paragraphs}
        canonical_id = _article_canonical_id(article)
        for claim in article.claims:
            if selected_claim_ids is not None and claim.id not in selected_claim_ids:
                continue
            paragraph = paragraphs.get(claim.paragraph_index)
            if paragraph is None or claim.quote not in paragraph:
                raise EventComparisonPreconditionError(
                    f"Article {article.id} has a claim that no longer matches paragraph {claim.paragraph_index}."
                )
            citation = ComparisonCitation(
                article_id=article.id,
                canonical_article_id=canonical_id,
                title=article.title,
                outlet_name=article.outlet.name if article.outlet else None,
                published_at=article.published_at,
                paragraph_index=claim.paragraph_index,
                quote=claim.quote,
                claim_text=claim.claim_text,
            )
            citations[(article.id, claim.paragraph_index, claim.quote)] = citation
            payload.append({
                "article_id": article.id,
                "canonical_article_id": canonical_id,
                "outlet_name": article.outlet.name if article.outlet else None,
                "outlet_domain": article.outlet.domain if article.outlet else None,
                "title": article.title,
                "published_at": article.published_at,
                "claim_id": claim.id,
                "paragraph_index": claim.paragraph_index,
                "quote": claim.quote,
                "claim_text": claim.claim_text,
            })
    if len({item["canonical_article_id"] for item in payload}) < 2:
        raise EventComparisonPreconditionError(
            "At least two distinct non-duplicate articles with grounded claims are required for comparison."
        )
    return payload, citations


def _validate_citations(
    raw_citations: Any,
    valid_citations: dict[tuple[int, int, str], ComparisonCitation],
) -> list[ComparisonCitation] | None:
    if not isinstance(raw_citations, list) or not raw_citations:
        return None
    validated: list[ComparisonCitation] = []
    seen: set[tuple[int, int, str]] = set()
    for item in raw_citations:
        if not isinstance(item, dict):
            return None
        article_id = item.get("article_id")
        paragraph_index = item.get("paragraph_index")
        quote = item.get("quote")
        if (
            isinstance(article_id, bool) or not isinstance(article_id, int)
            or isinstance(paragraph_index, bool) or not isinstance(paragraph_index, int)
            or not isinstance(quote, str)
        ):
            return None
        key = (article_id, paragraph_index, quote)
        citation = valid_citations.get(key)
        if citation is None:
            return None
        if key not in seen:
            validated.append(citation)
            seen.add(key)
    return validated


def _parse_points(
    items: list[Any],
    valid_citations: dict[tuple[int, int, str], ComparisonCitation],
    *,
    require_two_sources: bool,
) -> tuple[list[ComparisonPoint], int]:
    accepted: list[ComparisonPoint] = []
    rejected = 0
    for item in items:
        if not isinstance(item, dict):
            rejected += 1
            continue
        statement = _clean_text(item.get("statement"))
        citations = _validate_citations(item.get("citations"), valid_citations)
        if not statement or citations is None:
            rejected += 1
            continue
        if require_two_sources and len({cite.canonical_article_id for cite in citations}) < 2:
            rejected += 1
            continue
        accepted.append(ComparisonPoint(statement=statement, citations=citations))
    return accepted, rejected


def _parse_gaps(
    items: list[Any],
    valid_citations: dict[tuple[int, int, str], ComparisonCitation],
    member_ids: set[int],
) -> tuple[list[CoverageGap], int]:
    accepted: list[CoverageGap] = []
    rejected = 0
    for item in items:
        if not isinstance(item, dict):
            rejected += 1
            continue
        topic = _clean_text(item.get("topic"))
        citations = _validate_citations(item.get("citations"), valid_citations)
        raw_missing = item.get("unmentioned_article_ids")
        if not topic or citations is None or not isinstance(raw_missing, list):
            rejected += 1
            continue
        missing: list[int] = []
        invalid = False
        for article_id in raw_missing:
            if isinstance(article_id, bool) or not isinstance(article_id, int) or article_id not in member_ids:
                invalid = True
                break
            if article_id in {cite.article_id for cite in citations}:
                invalid = True
                break
            missing.append(article_id)
        if invalid or not missing:
            rejected += 1
            continue
        accepted.append(CoverageGap(topic=topic, citations=citations, unmentioned_article_ids=sorted(set(missing))))
    return accepted, rejected


def _parse_open_questions(
    items: list[Any],
    valid_citations: dict[tuple[int, int, str], ComparisonCitation],
) -> tuple[list[OpenQuestion], int]:
    accepted: list[OpenQuestion] = []
    rejected = 0
    for item in items:
        if not isinstance(item, dict):
            rejected += 1
            continue
        question = _clean_text(item.get("question"))
        citations = _validate_citations(item.get("citations"), valid_citations)
        if not question or not question.endswith("?") or citations is None:
            rejected += 1
            continue
        accepted.append(OpenQuestion(question=question, citations=citations))
    return accepted, rejected


def compare_event_coverage(
    session: Session,
    cluster: EventCluster,
    articles: list[Article],
    model_client: ModelClient,
    *,
    retry_policy: RetryPolicy | None = None,
    selected_claim_ids: set[int] | None = None,
) -> EventComparisonOutcome:
    """Compare grounded event claims, log every model attempt, and drop invalid citations."""
    if len(articles) < 2:
        raise EventComparisonPreconditionError("An event needs at least two articles to compare coverage.")
    payload, valid_citations = _verified_claim_payload(articles, selected_claim_ids)
    system_prompt, user_prompt = build_event_comparison_prompt(cluster.label, payload)
    response_runs: list[Run] = []
    provider, model = model_client.config.provider, model_client.config.model

    def call_model(_attempt: int) -> ModelResponse:
        started = perf_counter()
        try:
            response = model_client.generate(prompt=user_prompt, system_prompt=system_prompt, temperature=0.0)
        except Exception as exc:
            session.add(Run(
                article_id=None, provider=provider, model=model, tokens=None, cost=None,
                latency=perf_counter() - started, prompt_version=EVENT_COMPARISON_PROMPT_VERSION,
                status="failed", error_message=str(exc),
            ))
            session.flush()
            raise
        run = Run(
            article_id=None, provider=response.provider, model=response.model,
            tokens=response.tokens, cost=response.cost,
            latency=max(response.latency_ms / 1000.0, perf_counter() - started),
            prompt_version=EVENT_COMPARISON_PROMPT_VERSION,
            status="succeeded",
        )
        session.add(run)
        session.flush()
        response_runs.append(run)
        return response

    try:
        retry_outcome = execute_with_retry(call_model, policy=retry_policy)
    except Exception:
        session.commit()
        raise

    try:
        raw = _parse_json(retry_outcome.value.text)
        agreements, rejected_agreements = _parse_points(raw["agreements"], valid_citations, require_two_sources=True)
        differences, rejected_differences = _parse_points(raw["differences"], valid_citations, require_two_sources=True)
        open_questions, rejected_questions = _parse_open_questions(raw["open_questions"], valid_citations)
        member_ids = {article.id for article in articles}
        gaps, rejected_gaps = _parse_gaps(raw["coverage_gaps"], valid_citations, member_ids)
    except Exception as exc:
        if response_runs:
            response_runs[-1].status = "invalid_output"
            response_runs[-1].error_message = str(exc)
        session.commit()
        if isinstance(exc, EventComparisonError):
            raise
        raise EventComparisonError(f"Could not validate comparison output ({type(exc).__name__}).") from exc

    session.commit()
    return EventComparisonOutcome(
        cluster_id=cluster.id,
        event_label=cluster.label,
        provider=provider,
        model=model,
        prompt_version=EVENT_COMPARISON_PROMPT_VERSION,
        attempts=retry_outcome.attempts,
        run_ids=[run.id for run in response_runs],
        agreements=agreements,
        differences=differences,
        coverage_gaps=gaps,
        open_questions=open_questions,
        rejected_item_count=rejected_agreements + rejected_differences + rejected_questions + rejected_gaps,
    )
