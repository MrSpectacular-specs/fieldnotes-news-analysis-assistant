"""Step 3 claim sourcing classification with grounding re-check and atomic batch validation."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_analysis.core.exceptions import (
    ClaimClassificationError,
    ClaimClassificationPreconditionError,
    ModelUnavailableError,
)
from news_analysis.core.model_client import ModelClient, ModelResponse
from news_analysis.core.retry import (
    RetryPolicy,
    execute_with_retry,
    format_attempt_error,
    get_retry_attempts,
    is_retryable_failure,
)
from news_analysis.db.models import Article, Claim, Paragraph, Run
from news_analysis.pipeline.grounding import ground_claims
from news_analysis.pipeline.prompts import (
    CLAIM_CLASSIFICATION_PROMPT_VERSION,
    build_claim_classification_prompt,
)

SOURCE_FLAG_SOURCED = "sourced"
SOURCE_FLAG_PARTIALLY_SOURCED = "partially sourced"
SOURCE_FLAG_UNSOURCED = "unsourced"

VALID_SOURCE_FLAGS: frozenset[str] = frozenset(
    {
        SOURCE_FLAG_SOURCED,
        SOURCE_FLAG_PARTIALLY_SOURCED,
        SOURCE_FLAG_UNSOURCED,
    }
)


@dataclass(frozen=True)
class ClaimClassificationOutcome:
    """Result of classifying all grounded persisted claims for an article."""

    article_id: int
    claims: list[Claim]
    prompt_version: str
    run_id: int
    attempts: int = 1


def _strip_outer_code_fences(raw_output: str) -> str:
    text = raw_output.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def validate_source_flag(label: object) -> str:
    """Validate that a returned sourcing label matches one of the exact PRD labels."""
    if not isinstance(label, str) or label not in VALID_SOURCE_FLAGS:
        allowed = ", ".join(sorted(VALID_SOURCE_FLAGS))
        raise ClaimClassificationError(
            f"Invalid source_flag {label!r}; expected one of: {allowed}."
        )
    return label


def parse_and_validate_classifications(
    raw_output: str,
    expected_claim_ids: Sequence[int],
) -> dict[int, str]:
    """Parse classifier JSON list output and validate every label atomically.

    Raises ClaimClassificationError if JSON is malformed, not a list, missing any
    expected claim_id, contains duplicate/unknown claim_ids, or has any invalid
    source_flag label.
    """
    cleaned = _strip_outer_code_fences(raw_output)
    if not cleaned:
        raise ClaimClassificationError("Classifier returned an empty response.")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ClaimClassificationError(
            f"Classifier output is not valid JSON: {exc.msg}."
        ) from exc

    if not isinstance(parsed, list):
        raise ClaimClassificationError(
            "Classifier output must be a JSON list of classification objects."
        )

    expected_set = set(expected_claim_ids)
    validated: dict[int, str] = {}

    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise ClaimClassificationError(
                f"Classification item at index {idx} must be a JSON object."
            )

        raw_claim_id = item.get("claim_id")
        if (
            "claim_id" not in item
            or raw_claim_id is None
            or isinstance(raw_claim_id, bool)
            or not isinstance(raw_claim_id, int)
        ):
            raise ClaimClassificationError(
                f"Classification item at index {idx} has missing or invalid claim_id."
            )

        if raw_claim_id not in expected_set:
            raise ClaimClassificationError(
                f"Classifier returned unexpected claim_id {raw_claim_id}."
            )

        if raw_claim_id in validated:
            raise ClaimClassificationError(
                f"Classifier returned duplicate classification for claim_id {raw_claim_id}."
            )

        label = validate_source_flag(item.get("source_flag"))
        validated[raw_claim_id] = label

    missing = [cid for cid in expected_claim_ids if cid not in validated]
    if missing:
        raise ClaimClassificationError(
            f"Classifier omitted classifications for claim_id(s): {missing}."
        )

    return validated


def _verify_claims_still_grounded(
    claims: Sequence[Claim],
    paragraphs_by_index: dict[int, str],
) -> None:
    """Re-verify every persisted claim against the existing code-only grounding gate.

    Never repairs or alters a claim. Raises ClaimClassificationError if any claim
    fails grounding against its stored paragraph.
    """
    candidates = [
        {
            "paragraph_index": c.paragraph_index,
            "quote": c.quote,
            "claim_text": c.claim_text,
        }
        for c in claims
    ]
    result = ground_claims(candidates, paragraphs_by_index)
    if result.rejected:
        details = "; ".join(
            f"claim_id={claims[r.item_index].id} ({r.reason})"
            for r in result.rejected
        )
        raise ClaimClassificationPreconditionError(
            f"Cannot classify ungrounded claim(s): {details}"
        )


def classify_claims_for_article(
    session: Session,
    article: Article,
    model_client: ModelClient,
    *,
    retry_policy: RetryPolicy | None = None,
) -> ClaimClassificationOutcome:
    """Classify sourcing for all grounded persisted claims on an article.

    - Re-checks every claim through the existing grounding gate before invoking
      the model. Never alters quote, claim_text, or paragraph_index, and never
      repairs a failing claim. Precondition failures are never retried.
    - Reads provider and model from `model_client.config` (from `config/models.yaml`).
    - Retries retryable failures up to twice after the initial attempt (max 3 total),
      recording every actual model attempt in `runs` with unavailable tokens/cost NULL.
    - Validates all returned labels atomically before updating any row. When retries
      are exhausted, zero claims are updated, the article is marked `partial` with
      visible error and attempt count, and all stored data is preserved.
    """
    claims = list(
        session.scalars(
            select(Claim)
            .where(Claim.article_id == article.id)
            .order_by(Claim.paragraph_index, Claim.id)
        ).all()
    )
    if not claims:
        raise ClaimClassificationPreconditionError(
            f"Article {article.id} has no persisted grounded claims to classify."
        )

    paragraphs = list(
        session.scalars(
            select(Paragraph)
            .where(Paragraph.article_id == article.id)
            .order_by(Paragraph.index)
        ).all()
    )
    paragraphs_by_index = {p.index: p.text for p in paragraphs}

    # Hard pre-check: every claim must still pass exact-substring grounding.
    _verify_claims_still_grounded(claims, paragraphs_by_index)

    system_prompt, user_prompt = build_claim_classification_prompt(
        [(c.id, c.paragraph_index, c.quote, c.claim_text) for c in claims],
        title=article.title,
    )

    provider = model_client.config.provider
    model = model_client.config.model
    expected_ids = [c.id for c in claims]

    def _attempt(_attempt_num: int) -> tuple[ModelResponse, dict[int, str], float]:
        started = time.perf_counter()
        response: ModelResponse | None = None
        try:
            response = model_client.generate(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=0.0,
            )
            latency_ms = (
                response.latency_ms
                if response.latency_ms > 0
                else (time.perf_counter() - started) * 1000.0
            )
            labels = parse_and_validate_classifications(
                response.text,
                expected_ids,
            )
            return response, labels, latency_ms
        except (ModelUnavailableError, ClaimClassificationError, Exception) as exc:
            elapsed_ms = (
                response.latency_ms
                if response is not None and response.latency_ms > 0
                else (time.perf_counter() - started) * 1000.0
            )
            session.add(
                Run(
                    article_id=article.id,
                    provider=(response.provider if response and response.provider else provider),
                    model=(response.model if response and response.model else model),
                    tokens=response.tokens if response is not None else None,
                    cost=response.cost if response is not None else None,
                    latency=elapsed_ms,
                    prompt_version=CLAIM_CLASSIFICATION_PROMPT_VERSION,
                    status="failed",
                    error_message=str(exc),
                )
            )
            session.flush()
            raise

    try:
        retry_outcome = execute_with_retry(
            _attempt,
            is_retryable=is_retryable_failure,
            policy=retry_policy,
        )
    except (ModelUnavailableError, ClaimClassificationError, Exception) as exc:
        attempts_made = get_retry_attempts(exc)
        article.status = "partial"
        article.error_message = format_attempt_error(
            "Claim classification",
            exc,
            attempts_made,
        )
        session.commit()
        session.refresh(article)
        raise

    response, validated_labels, latency_ms = retry_outcome.value

    # All labels passed strict validation; now apply ONLY source_flag updates atomically.
    for claim in claims:
        claim.source_flag = validated_labels[claim.id]

    run = Run(
        article_id=article.id,
        provider=response.provider or provider,
        model=response.model or model,
        tokens=response.tokens,
        cost=response.cost,
        latency=latency_ms,
        prompt_version=CLAIM_CLASSIFICATION_PROMPT_VERSION,
        status="succeeded",
        error_message=None,
    )
    session.add(run)
    session.commit()

    for claim in claims:
        session.refresh(claim)
    session.refresh(run)

    return ClaimClassificationOutcome(
        article_id=article.id,
        claims=claims,
        prompt_version=CLAIM_CLASSIFICATION_PROMPT_VERSION,
        run_id=run.id,
        attempts=retry_outcome.attempts,
    )
