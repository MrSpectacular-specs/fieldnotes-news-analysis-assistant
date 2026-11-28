"""Offline evaluator for an optional human-labeled golden set.

This module validates a machine-readable golden set JSON file against the Step 6
The documented evaluation contract without calling any LLM or mutating source data:
- Requires `human_labeled: true` and at least one human annotator.
- Requires exactly 20 unique events with 5 unique articles each (100 articles total).
- Requires every article to have non-empty paragraphs and at least one human-labeled claim.
- Runs every labeled claim strictly through the existing code-only `ground_claims` gate.
- Runs any supplied negative cases (e.g., altered quotes, wrong paragraph indexes)
  through `ground_claims` and fails if any negative case is unexpectedly accepted.
- Passes (`gate_passed=True`, `m3_cleared=True`) ONLY when all 100 articles are
  represented with zero completeness errors and a 100% quote-match rate.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from news_analysis.ingest.paragraphs import split_paragraphs
from news_analysis.pipeline.grounding import ground_claims

GOLDEN_SET_SCHEMA_VERSION = "golden-set-v1"
REQUIRED_EVENT_COUNT = 20
REQUIRED_ARTICLES_PER_EVENT = 5
REQUIRED_TOTAL_ARTICLES = REQUIRED_EVENT_COUNT * REQUIRED_ARTICLES_PER_EVENT

ALLOWED_NEGATIVE_REJECTION_KINDS: frozenset[str] = frozenset(
    {
        "altered_quote",
        "wrong_paragraph_index",
        "out_of_range_paragraph_index",
        "empty_quote",
        "missing_claim_text",
    }
)


def default_golden_set_path() -> Path:
    """Return the canonical repository path for the human-labeled golden set."""
    project_root = Path(__file__).resolve().parents[3]
    return project_root / "golden_set" / "golden_set.json"


def default_golden_schema_path() -> Path:
    """Return the path to the machine-readable JSON Schema for the golden set."""
    project_root = Path(__file__).resolve().parents[3]
    return project_root / "golden_set" / "golden_set.schema.json"


@dataclass(frozen=True)
class GoldenClaimFailure:
    """A human-labeled claim that failed the code-only grounding gate."""

    event_id: str
    article_id: str
    item_index: int
    paragraph_index: Any
    quote: Any
    claim_text: Any
    reason: str


@dataclass(frozen=True)
class NegativeCaseFailure:
    """A negative test case that was unexpectedly accepted by the grounding gate."""

    event_id: str
    article_id: str
    item_index: int
    expected_rejection_kind: str
    paragraph_index: Any
    quote: Any
    claim_text: Any


@dataclass(frozen=True)
class GoldenEvaluationReport:
    """Structured report returned by the Step 6 golden-set evaluation harness."""

    dataset_path: str
    dataset_exists: bool
    human_labeled: bool
    event_count: int
    article_count: int
    articles_per_event: dict[str, int]
    total_labeled_claims: int
    matched_claims: int
    rejected_claims: int
    quote_match_rate: float | None
    negative_cases_total: int
    negative_cases_rejected: int
    negative_cases_unexpectedly_accepted: int
    completeness_errors: list[str]
    claim_failures: list[GoldenClaimFailure]
    negative_case_failures: list[NegativeCaseFailure]
    gate_passed: bool
    m3_cleared: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_article_paragraphs(
    article: dict[str, Any],
    *,
    article_label: str,
    errors: list[str],
) -> dict[int, str]:
    raw_paragraphs = article.get("paragraphs")
    raw_text = article.get("raw_text")

    if raw_paragraphs is not None:
        if not isinstance(raw_paragraphs, list) or not raw_paragraphs:
            errors.append(
                f"{article_label}: 'paragraphs' must be a non-empty list of non-empty strings."
            )
            return {}
        paragraphs_by_index: dict[int, str] = {}
        for idx, text in enumerate(raw_paragraphs):
            if not isinstance(text, str) or not text.strip():
                errors.append(
                    f"{article_label}: paragraph at index {idx} must be a non-empty string."
                )
                return {}
            paragraphs_by_index[idx] = text
        return paragraphs_by_index

    if isinstance(raw_text, str) and raw_text.strip():
        parts = split_paragraphs(raw_text)
        if not parts:
            errors.append(f"{article_label}: 'raw_text' produced zero paragraphs.")
            return {}
        return {idx: text for idx, text in enumerate(parts)}

    errors.append(
        f"{article_label}: must provide either non-empty 'paragraphs' or non-empty 'raw_text'."
    )
    return {}


def evaluate_golden_set_data(
    payload: Any,
    *,
    dataset_path: str = "<in-memory>",
) -> GoldenEvaluationReport:
    """Validate golden-set structure and evaluate all claims through code-only `ground_claims`."""
    completeness_errors: list[str] = []
    claim_failures: list[GoldenClaimFailure] = []
    negative_case_failures: list[NegativeCaseFailure] = []
    articles_per_event: dict[str, int] = {}

    if not isinstance(payload, dict):
        completeness_errors.append("Golden set root JSON value must be an object.")
        return GoldenEvaluationReport(
            dataset_path=dataset_path,
            dataset_exists=True,
            human_labeled=False,
            event_count=0,
            article_count=0,
            articles_per_event={},
            total_labeled_claims=0,
            matched_claims=0,
            rejected_claims=0,
            quote_match_rate=None,
            negative_cases_total=0,
            negative_cases_rejected=0,
            negative_cases_unexpectedly_accepted=0,
            completeness_errors=completeness_errors,
            claim_failures=[],
            negative_case_failures=[],
            gate_passed=False,
            m3_cleared=False,
        )

    schema_version = payload.get("schema_version")
    if schema_version != GOLDEN_SET_SCHEMA_VERSION:
        completeness_errors.append(
            f"Unsupported or missing schema_version {schema_version!r}; "
            f"expected {GOLDEN_SET_SCHEMA_VERSION!r}."
        )

    dataset_name = payload.get("dataset_name")
    if not isinstance(dataset_name, str) or not dataset_name.strip():
        completeness_errors.append("Missing or empty 'dataset_name'.")

    human_labeled = payload.get("human_labeled") is True
    if not human_labeled:
        completeness_errors.append(
            "Dataset must declare 'human_labeled': true; synthetic or unlabeled sets cannot pass this evaluation."
        )

    annotators = payload.get("annotators")
    if (
        not isinstance(annotators, list)
        or not annotators
        or not all(isinstance(a, str) and a.strip() for a in annotators)
    ):
        completeness_errors.append(
            "Dataset must include a non-empty 'annotators' list of human annotator identifiers."
        )

    raw_events = payload.get("events")
    if not isinstance(raw_events, list):
        completeness_errors.append("Field 'events' must be a JSON list of 20 event objects.")
        raw_events = []

    seen_event_ids: set[str] = set()
    seen_article_ids: set[str] = set()
    total_articles = 0
    total_labeled_claims = 0
    matched_claims = 0
    rejected_claims = 0
    negative_cases_total = 0
    negative_cases_rejected = 0
    negative_cases_unexpectedly_accepted = 0

    for event_idx, event in enumerate(raw_events):
        if not isinstance(event, dict):
            completeness_errors.append(f"events[{event_idx}]: event entry must be a JSON object.")
            continue

        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            event_id = f"<missing-event-{event_idx}>"
            completeness_errors.append(f"events[{event_idx}]: missing non-empty 'event_id'.")
        elif event_id in seen_event_ids:
            completeness_errors.append(f"Duplicate event_id {event_id!r}.")
        else:
            seen_event_ids.add(event_id)

        title = event.get("title")
        if not isinstance(title, str) or not title.strip():
            completeness_errors.append(f"Event {event_id!r}: missing non-empty 'title'.")

        raw_articles = event.get("articles")
        if not isinstance(raw_articles, list):
            completeness_errors.append(
                f"Event {event_id!r}: 'articles' must be a list of {REQUIRED_ARTICLES_PER_EVENT} articles."
            )
            articles_per_event[event_id] = 0
            continue

        articles_per_event[event_id] = len(raw_articles)
        if len(raw_articles) != REQUIRED_ARTICLES_PER_EVENT:
            completeness_errors.append(
                f"Event {event_id!r}: expected exactly {REQUIRED_ARTICLES_PER_EVENT} articles, "
                f"found {len(raw_articles)}."
            )

        for art_idx, article in enumerate(raw_articles):
            if not isinstance(article, dict):
                completeness_errors.append(
                    f"Event {event_id!r} articles[{art_idx}]: article must be a JSON object."
                )
                continue

            total_articles += 1
            article_id = article.get("article_id")
            if not isinstance(article_id, str) or not article_id.strip():
                article_id = f"<missing-article-{event_idx}-{art_idx}>"
                completeness_errors.append(
                    f"Event {event_id!r} articles[{art_idx}]: missing non-empty 'article_id'."
                )
            elif article_id in seen_article_ids:
                completeness_errors.append(f"Duplicate article_id {article_id!r}.")
            else:
                seen_article_ids.add(article_id)

            article_label = f"Event {event_id!r} / Article {article_id!r}"

            for required_str in ("title", "outlet"):
                val = article.get(required_str)
                if not isinstance(val, str) or not val.strip():
                    completeness_errors.append(
                        f"{article_label}: missing non-empty '{required_str}'."
                    )

            paragraphs_by_index = _extract_article_paragraphs(
                article,
                article_label=article_label,
                errors=completeness_errors,
            )

            raw_claims = article.get("labeled_claims")
            if not isinstance(raw_claims, list) or len(raw_claims) == 0:
                completeness_errors.append(
                    f"{article_label}: 'labeled_claims' must contain at least 1 human-labeled claim."
                )
            else:
                total_labeled_claims += len(raw_claims)
                grounding_result = ground_claims(raw_claims, paragraphs_by_index)
                matched_claims += len(grounding_result.accepted)
                rejected_claims += len(grounding_result.rejected)
                for rej in grounding_result.rejected:
                    claim_failures.append(
                        GoldenClaimFailure(
                            event_id=event_id,
                            article_id=article_id,
                            item_index=rej.item_index,
                            paragraph_index=rej.paragraph_index,
                            quote=rej.quote,
                            claim_text=rej.claim_text,
                            reason=rej.reason,
                        )
                    )

            raw_negatives = article.get("negative_cases")
            if raw_negatives is not None:
                if not isinstance(raw_negatives, list):
                    completeness_errors.append(
                        f"{article_label}: 'negative_cases' must be a JSON list when provided."
                    )
                else:
                    for neg_idx, neg_case in enumerate(raw_negatives):
                        negative_cases_total += 1
                        if not isinstance(neg_case, dict):
                            completeness_errors.append(
                                f"{article_label} negative_cases[{neg_idx}]: must be a JSON object."
                            )
                            continue
                        kind = neg_case.get("expected_rejection_kind")
                        if kind not in ALLOWED_NEGATIVE_REJECTION_KINDS:
                            completeness_errors.append(
                                f"{article_label} negative_cases[{neg_idx}]: invalid "
                                f"expected_rejection_kind {kind!r}."
                            )
                        neg_result = ground_claims([neg_case], paragraphs_by_index)
                        if neg_result.rejected:
                            negative_cases_rejected += 1
                        else:
                            negative_cases_unexpectedly_accepted += 1
                            negative_case_failures.append(
                                NegativeCaseFailure(
                                    event_id=event_id,
                                    article_id=article_id,
                                    item_index=neg_idx,
                                    expected_rejection_kind=str(kind),
                                    paragraph_index=neg_case.get("paragraph_index"),
                                    quote=neg_case.get("quote"),
                                    claim_text=neg_case.get("claim_text"),
                                )
                            )

    event_count = len(seen_event_ids)
    if len(raw_events) != REQUIRED_EVENT_COUNT or event_count != REQUIRED_EVENT_COUNT:
        completeness_errors.append(
            f"Expected exactly {REQUIRED_EVENT_COUNT} unique events, found {event_count} "
            f"(raw list length {len(raw_events)})."
        )

    if total_articles != REQUIRED_TOTAL_ARTICLES or len(seen_article_ids) != REQUIRED_TOTAL_ARTICLES:
        completeness_errors.append(
            f"Expected exactly {REQUIRED_TOTAL_ARTICLES} unique articles "
            f"({REQUIRED_EVENT_COUNT} events × {REQUIRED_ARTICLES_PER_EVENT} articles), "
            f"found {len(seen_article_ids)} unique ({total_articles} total entries)."
        )

    quote_match_rate: float | None = (
        matched_claims / total_labeled_claims if total_labeled_claims > 0 else None
    )

    gate_passed = (
        human_labeled
        and event_count == REQUIRED_EVENT_COUNT
        and len(seen_article_ids) == REQUIRED_TOTAL_ARTICLES
        and total_articles == REQUIRED_TOTAL_ARTICLES
        and total_labeled_claims >= REQUIRED_TOTAL_ARTICLES
        and rejected_claims == 0
        and quote_match_rate == 1.0
        and negative_cases_unexpectedly_accepted == 0
        and len(completeness_errors) == 0
    )

    return GoldenEvaluationReport(
        dataset_path=dataset_path,
        dataset_exists=True,
        human_labeled=human_labeled,
        event_count=event_count,
        article_count=len(seen_article_ids),
        articles_per_event=articles_per_event,
        total_labeled_claims=total_labeled_claims,
        matched_claims=matched_claims,
        rejected_claims=rejected_claims,
        quote_match_rate=quote_match_rate,
        negative_cases_total=negative_cases_total,
        negative_cases_rejected=negative_cases_rejected,
        negative_cases_unexpectedly_accepted=negative_cases_unexpectedly_accepted,
        completeness_errors=completeness_errors,
        claim_failures=claim_failures,
        negative_case_failures=negative_case_failures,
        gate_passed=gate_passed,
        m3_cleared=gate_passed,
    )


def evaluate_golden_set_file(path: Path | str | None = None) -> GoldenEvaluationReport:
    """Load a golden set JSON file read-only and evaluate it against the optional dataset contract."""
    target = Path(path) if path is not None else default_golden_set_path()
    if not target.is_file():
        return GoldenEvaluationReport(
            dataset_path=str(target),
            dataset_exists=False,
            human_labeled=False,
            event_count=0,
            article_count=0,
            articles_per_event={},
            total_labeled_claims=0,
            matched_claims=0,
            rejected_claims=0,
            quote_match_rate=None,
            negative_cases_total=0,
            negative_cases_rejected=0,
            negative_cases_unexpectedly_accepted=0,
            completeness_errors=[
                (
                    f"Human-labeled golden set not found at {target}. "
                    f"Evaluation requires {REQUIRED_EVENT_COUNT} distinct events with "
                    f"{REQUIRED_ARTICLES_PER_EVENT} articles each ({REQUIRED_TOTAL_ARTICLES} articles total) "
                    f"and human-labeled claims following golden_set/golden_set.schema.json."
                )
            ],
            claim_failures=[],
            negative_case_failures=[],
            gate_passed=False,
            m3_cleared=False,
        )

    try:
        raw_content = target.read_text(encoding="utf-8")
        payload = json.loads(raw_content)
    except (OSError, json.JSONDecodeError) as exc:
        return GoldenEvaluationReport(
            dataset_path=str(target),
            dataset_exists=True,
            human_labeled=False,
            event_count=0,
            article_count=0,
            articles_per_event={},
            total_labeled_claims=0,
            matched_claims=0,
            rejected_claims=0,
            quote_match_rate=None,
            negative_cases_total=0,
            negative_cases_rejected=0,
            negative_cases_unexpectedly_accepted=0,
            completeness_errors=[f"Failed to read or parse golden set JSON at {target}: {exc}"],
            claim_failures=[],
            negative_case_failures=[],
            gate_passed=False,
            m3_cleared=False,
        )

    return evaluate_golden_set_data(payload, dataset_path=str(target))


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint printing a JSON evaluation report; exits 0 only if the dataset passes."""
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0]) if args else default_golden_set_path()
    report = evaluate_golden_set_file(target)
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    return 0 if report.gate_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
