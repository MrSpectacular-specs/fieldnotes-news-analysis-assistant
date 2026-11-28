"""Claim extraction pipeline with persistent caching, grounding gate, review tombstones, and run logging."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_analysis.core.exceptions import (
    ClaimExtractionError,
    ClaimExtractionPreconditionError,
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
from news_analysis.db.models import Article, Claim, Paragraph, RemovedClaim, Run
from news_analysis.pipeline.cache import (
    CACHE_OP_CLAIM_EXTRACTION,
    CacheKey,
    get_cached_payload,
    set_cached_payload,
)
from news_analysis.pipeline.grounding import RejectedClaim, ground_claims
from news_analysis.pipeline.prompts import (
    CLAIM_EXTRACTION_PROMPT_VERSION,
    build_claim_extraction_prompt,
)


@dataclass(frozen=True)
class ClaimExtractionOutcome:
    """Result of running claim extraction and the grounding gate for one article."""

    article_id: int
    accepted_claims: list[Claim]
    rejected_claims: list[RejectedClaim]
    prompt_version: str
    run_id: int | None
    cache_hit: bool = False
    attempts: int = 0


def _strip_outer_code_fences(raw_output: str) -> str:
    text = raw_output.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def parse_claim_extraction_output(raw_output: str) -> list[Any]:
    """Parse raw model output as a JSON list of claim items.

    Raises ClaimExtractionError if the output is empty, invalid JSON, or not a JSON list.
    """
    cleaned = _strip_outer_code_fences(raw_output)
    if not cleaned:
        raise ClaimExtractionError("Model returned an empty claim extraction response.")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ClaimExtractionError(
            f"Claim extraction output is not valid JSON: {exc.msg}."
        ) from exc

    if not isinstance(parsed, list):
        raise ClaimExtractionError(
            "Claim extraction output must be a JSON list of claim objects."
        )

    return parsed


def _claim_identity(paragraph_index: int, quote: str, claim_text: str) -> tuple[int, str, str]:
    return (paragraph_index, quote, claim_text)


def extract_claims_for_article(
    session: Session,
    article: Article,
    model_client: ModelClient,
    *,
    prompt_version: str = CLAIM_EXTRACTION_PROMPT_VERSION,
    retry_policy: RetryPolicy | None = None,
) -> ClaimExtractionOutcome:
    """Extract claims for an article, enforce the grounding gate, and persist only accepted claims.

    - Checks the persistent cache keyed by `(claim_extraction, content_hash, provider,
      model, prompt_version)`.
    - On cache hit: parses and validates the cached JSON list AND runs every item
      through the exact-substring grounding gate against the stored paragraphs; does
      not invoke the model, retry policy, or create a `runs` record.
    - On cache miss: invokes the model with bounded retries (max 3 attempts total for
      retryable failures), validates the JSON list, grounds all items, logs every
      actual model attempt in `runs` (preserving NULL for unavailable token/cost
      metadata), and caches only valid responses.
    - When retries are exhausted, marks the article `partial` with visible attempt
      count and error while preserving all stored paragraphs, summary, claims, cache
      entries, and run records.
    - Never duplicates accepted claims and never restores claims previously removed
      by the user during review.
    """
    paragraphs = list(
        session.scalars(
            select(Paragraph)
            .where(Paragraph.article_id == article.id)
            .order_by(Paragraph.index)
        ).all()
    )
    if not paragraphs:
        raise ClaimExtractionPreconditionError(
            f"Article {article.id} has no stored paragraphs for claim extraction."
        )

    paragraphs_by_index = {p.index: p.text for p in paragraphs}
    provider = model_client.config.provider
    model = model_client.config.model
    cache_key = CacheKey(
        operation=CACHE_OP_CLAIM_EXTRACTION,
        content_hash=article.content_hash,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
    )

    cached_payload = get_cached_payload(session, cache_key)
    cache_hit = cached_payload is not None
    run: Run | None = None
    attempts_made = 0

    if cache_hit:
        assert cached_payload is not None
        raw_items = parse_claim_extraction_output(cached_payload)
        grounding = ground_claims(raw_items, paragraphs_by_index)
    else:
        system_prompt, user_prompt = build_claim_extraction_prompt(
            [(p.index, p.text) for p in paragraphs],
            title=article.title,
        )

        def _attempt(_attempt_num: int) -> tuple[ModelResponse, list[Any], float]:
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
                parsed_items = parse_claim_extraction_output(response.text)
                return response, parsed_items, latency_ms
            except (ModelUnavailableError, ClaimExtractionError, Exception) as exc:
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
                        prompt_version=prompt_version,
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
        except (ModelUnavailableError, ClaimExtractionError, Exception) as exc:
            attempts_made = get_retry_attempts(exc)
            article.status = "partial"
            article.error_message = format_attempt_error(
                "Claim extraction",
                exc,
                attempts_made,
            )
            session.commit()
            session.refresh(article)
            raise

        response, raw_items, latency_ms = retry_outcome.value
        attempts_made = retry_outcome.attempts
        grounding = ground_claims(raw_items, paragraphs_by_index)

        # Cache only successful, valid extraction outputs (do not cache all-invalid batches).
        if grounding.accepted or len(raw_items) == 0:
            set_cached_payload(
                session,
                cache_key,
                json.dumps(raw_items, ensure_ascii=False),
            )

        run = Run(
            article_id=article.id,
            provider=response.provider or provider,
            model=response.model or model,
            tokens=response.tokens,
            cost=response.cost,
            latency=latency_ms,
            prompt_version=prompt_version,
            status="succeeded",
            error_message=None,
        )
        session.add(run)

    # Reconcile accepted claims without duplicating rows or restoring user-removed claims.
    existing_claims = list(
        session.scalars(
            select(Claim)
            .where(Claim.article_id == article.id)
            .order_by(Claim.paragraph_index, Claim.id)
        ).all()
    )
    existing_by_identity = {
        _claim_identity(c.paragraph_index, c.quote, c.claim_text): c
        for c in existing_claims
    }

    removed_rows = list(
        session.scalars(
            select(RemovedClaim).where(RemovedClaim.article_id == article.id)
        ).all()
    )
    removed_identities = {
        _claim_identity(r.paragraph_index, r.quote, r.claim_text)
        for r in removed_rows
    }

    desired_identities: set[tuple[int, str, str]] = set()
    active_claims: list[Claim] = []

    for item in grounding.accepted:
        identity = _claim_identity(item.paragraph_index, item.quote, item.claim_text)
        if identity in removed_identities or identity in desired_identities:
            continue
        desired_identities.add(identity)

        existing = existing_by_identity.get(identity)
        if existing is not None:
            active_claims.append(existing)
        else:
            claim = Claim(
                article_id=article.id,
                paragraph_index=item.paragraph_index,
                quote=item.quote,
                claim_text=item.claim_text,
                claim_type=None,
                source_flag=None,
            )
            session.add(claim)
            active_claims.append(claim)

    # On a cache miss (e.g., new model or prompt version), remove obsolete unreviewed rows
    # that are no longer produced by the new extraction while keeping matching rows intact.
    if not cache_hit:
        for identity, existing in existing_by_identity.items():
            if identity not in desired_identities:
                session.delete(existing)

    session.commit()

    for claim in active_claims:
        session.refresh(claim)
    active_claims.sort(key=lambda c: (c.paragraph_index, c.id))

    run_id: int | None = None
    if run is not None:
        session.refresh(run)
        run_id = run.id

    return ClaimExtractionOutcome(
        article_id=article.id,
        accepted_claims=active_claims,
        rejected_claims=grounding.rejected,
        prompt_version=prompt_version,
        run_id=run_id,
        cache_hit=cache_hit,
        attempts=attempts_made,
    )


def delete_claim_for_article(
    session: Session,
    *,
    article_id: int,
    claim_id: int,
) -> bool:
    """Remove a single claim during human review and record a tombstone so it is not restored."""
    claim = session.scalar(
        select(Claim).where(Claim.id == claim_id, Claim.article_id == article_id)
    )
    if claim is None:
        return False

    existing_tombstone = session.scalar(
        select(RemovedClaim).where(
            RemovedClaim.article_id == article_id,
            RemovedClaim.paragraph_index == claim.paragraph_index,
            RemovedClaim.quote == claim.quote,
            RemovedClaim.claim_text == claim.claim_text,
        )
    )
    if existing_tombstone is None:
        session.add(
            RemovedClaim(
                article_id=article_id,
                paragraph_index=claim.paragraph_index,
                quote=claim.quote,
                claim_text=claim.claim_text,
            )
        )

    session.delete(claim)
    session.commit()
    return True
