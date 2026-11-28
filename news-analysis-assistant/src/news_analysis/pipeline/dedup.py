"""Step 5 duplicate detection: exact content_hash matching and cosine-similarity near deduplication.

All hash comparisons, vector validation, cosine similarity arithmetic, and threshold checks
(> 0.95 strictly) are executed deterministically in code without using an LLM.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_analysis.core.embedding_client import (
    EmbeddingClient,
    EmbeddingResponse,
    UnavailableEmbeddingClient,
)
from news_analysis.core.exceptions import InvalidEmbeddingError, ModelUnavailableError
from news_analysis.core.retry import (
    RetryPolicy,
    execute_with_retry,
    format_attempt_error,
    get_retry_attempts,
    is_retryable_failure,
)
from news_analysis.db.models import Article, ArticleDuplicate, Run

NEAR_DUPLICATE_SIMILARITY_THRESHOLD = 0.95
EMBEDDING_PROMPT_VERSION = "embedding-v1"

DUPLICATE_TYPE_EXACT = "exact"
DUPLICATE_TYPE_NEAR = "near"


@dataclass(frozen=True)
class DuplicateMatch:
    """Recorded exact or near duplicate relationship pointing to a canonical article."""

    article_id: int
    canonical_article_id: int
    duplicate_type: str
    similarity: float


@dataclass(frozen=True)
class InvalidEmbeddingRecord:
    """Explicit failure record when an article's embedding vector is invalid or failed."""

    article_id: int
    reason: str
    attempts: int = 1


@dataclass(frozen=True)
class DeduplicationOutcome:
    """Structured result of running exact and near duplicate detection."""

    exact_duplicates: list[DuplicateMatch]
    near_duplicates: list[DuplicateMatch]
    canonical_article_ids: list[int]
    near_dedup_status: str
    near_dedup_error: str | None
    invalid_articles: list[InvalidEmbeddingRecord]
    run_ids: list[int]


def validate_embedding_vector(vector: Any) -> tuple[float, ...]:
    """Validate that a vector is a non-empty sequence of finite real numbers with non-zero norm."""
    if isinstance(vector, (str, bytes, bytearray)) or not isinstance(vector, Sequence):
        raise InvalidEmbeddingError(
            f"Embedding vector must be a sequence of numbers, got {type(vector).__name__}."
        )
    if len(vector) == 0:
        raise InvalidEmbeddingError("Embedding vector cannot be empty.")

    values: list[float] = []
    for idx, item in enumerate(vector):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise InvalidEmbeddingError(
                f"Embedding vector element at index {idx} must be a real number, "
                f"got {type(item).__name__}."
            )
        val = float(item)
        if not math.isfinite(val):
            raise InvalidEmbeddingError(
                f"Embedding vector element at index {idx} is not finite ({val})."
            )
        values.append(val)

    norm_sq = math.fsum(v * v for v in values)
    if not math.isfinite(norm_sq) or norm_sq <= 0.0:
        raise InvalidEmbeddingError(
            "Embedding vector has zero norm and cannot be used for cosine similarity."
        )

    return tuple(values)


def cosine_similarity(vec_a: Sequence[Any], vec_b: Sequence[Any]) -> float:
    """Compute exact cosine similarity in code after validating both embedding vectors."""
    a = validate_embedding_vector(vec_a)
    b = validate_embedding_vector(vec_b)
    if len(a) != len(b):
        raise InvalidEmbeddingError(
            f"Embedding dimension mismatch: expected {len(a)} dimensions, got {len(b)}."
        )

    dot = math.fsum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(math.fsum(x * x for x in a))
    norm_b = math.sqrt(math.fsum(y * y for y in b))
    denom = norm_a * norm_b
    if not math.isfinite(denom) or denom <= 0.0:
        raise InvalidEmbeddingError(
            "Cosine similarity denominator is zero or non-finite."
        )

    raw_sim = dot / denom
    if not math.isfinite(raw_sim):
        raise InvalidEmbeddingError("Computed cosine similarity is not finite.")

    # Guard against tiny IEEE-754 overshoot outside [-1.0, 1.0].
    if raw_sim > 1.0:
        return 1.0
    if raw_sim < -1.0:
        return -1.0
    return raw_sim


def is_near_duplicate(
    vec_a: Sequence[Any],
    vec_b: Sequence[Any],
    *,
    threshold: float = NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
) -> tuple[bool, float]:
    """Return `(True, similarity)` strictly when `cosine_similarity(vec_a, vec_b) > threshold`."""
    sim = cosine_similarity(vec_a, vec_b)
    return (sim > threshold, sim)


def _upsert_duplicate_record(
    session: Session,
    *,
    article_id: int,
    canonical_article_id: int,
    duplicate_type: str | None,
    similarity: float | None,
    near_dedup_status: str,
    near_dedup_error: str | None,
) -> ArticleDuplicate:
    record = session.scalar(
        select(ArticleDuplicate).where(ArticleDuplicate.article_id == article_id)
    )
    if record is None:
        record = ArticleDuplicate(
            article_id=article_id,
            canonical_article_id=canonical_article_id,
            duplicate_type=duplicate_type,
            similarity=similarity,
            near_dedup_status=near_dedup_status,
            near_dedup_error=near_dedup_error,
        )
        session.add(record)
        return record

    record.canonical_article_id = canonical_article_id
    record.duplicate_type = duplicate_type
    record.similarity = similarity
    record.near_dedup_status = near_dedup_status
    record.near_dedup_error = near_dedup_error
    return record


def _apply_exact_deduplication(
    session: Session,
    articles: list[Article],
    *,
    reset_non_exact: bool,
) -> tuple[list[Article], list[DuplicateMatch], dict[int, int]]:
    """Run exact content_hash comparison in code and persist exact duplicate links.

    Returns `(exact_group_heads, exact_matches, exact_dup_to_head_id)`.
    """
    hash_to_canonical: dict[str, Article] = {}
    exact_group_heads: list[Article] = []
    exact_matches: list[DuplicateMatch] = []
    exact_dup_to_head: dict[int, int] = {}

    for article in articles:
        canonical = hash_to_canonical.get(article.content_hash)
        if canonical is None:
            hash_to_canonical[article.content_hash] = article
            exact_group_heads.append(article)
            existing = session.scalar(
                select(ArticleDuplicate).where(ArticleDuplicate.article_id == article.id)
            )
            if existing is None or existing.duplicate_type == DUPLICATE_TYPE_EXACT or reset_non_exact:
                _upsert_duplicate_record(
                    session,
                    article_id=article.id,
                    canonical_article_id=article.id,
                    duplicate_type=None,
                    similarity=None,
                    near_dedup_status="not_checked",
                    near_dedup_error=None,
                )
        else:
            _upsert_duplicate_record(
                session,
                article_id=article.id,
                canonical_article_id=canonical.id,
                duplicate_type=DUPLICATE_TYPE_EXACT,
                similarity=1.0,
                near_dedup_status="exact_duplicate",
                near_dedup_error=None,
            )
            exact_dup_to_head[article.id] = canonical.id
            exact_matches.append(
                DuplicateMatch(
                    article_id=article.id,
                    canonical_article_id=canonical.id,
                    duplicate_type=DUPLICATE_TYPE_EXACT,
                    similarity=1.0,
                )
            )

    return exact_group_heads, exact_matches, exact_dup_to_head


def detect_exact_duplicates(session: Session) -> list[DuplicateMatch]:
    """Compare article content_hash values in code and persist exact duplicate links.

    Never discards any article. Earliest article per content_hash is the canonical article.
    """
    articles = list(session.scalars(select(Article).order_by(Article.id.asc())).all())
    _, exact_matches, _ = _apply_exact_deduplication(
        session,
        articles,
        reset_non_exact=False,
    )
    session.commit()
    return exact_matches


def run_deduplication(
    session: Session,
    *,
    embedding_client: EmbeddingClient | None = None,
    retry_policy: RetryPolicy | None = None,
) -> DeduplicationOutcome:
    """Run exact content_hash deduplication followed by embedding cosine-similarity near deduplication.

    - Exact duplicates are always detected and persisted even when embeddings are unavailable
      or return invalid vectors.
    - Near duplicates require strictly `cosine_similarity > 0.95`.
    - Retryable embedding failures are retried up to twice after the initial attempt
      (max 3 attempts total), recording every actual attempt in `runs` with unavailable
      tokens/cost left NULL. `ModelUnavailableError` is surfaced immediately without retry.
    - When retries are exhausted for an article, the article is marked `partial` with
      the failure and attempt count surfaced, while preserving all stored data.
    """
    articles = list(session.scalars(select(Article).order_by(Article.id.asc())).all())
    exact_group_heads, exact_matches, exact_dup_to_head = _apply_exact_deduplication(
        session,
        articles,
        reset_non_exact=True,
    )
    session.commit()

    run_ids: list[int] = []
    near_matches: list[DuplicateMatch] = []
    invalid_articles: list[InvalidEmbeddingRecord] = []

    if not exact_group_heads:
        return DeduplicationOutcome(
            exact_duplicates=exact_matches,
            near_duplicates=[],
            canonical_article_ids=[],
            near_dedup_status="skipped",
            near_dedup_error=None,
            invalid_articles=[],
            run_ids=[],
        )

    if embedding_client is None:
        reason = (
            "Near-duplicate detection is unavailable: no embedding provider client is "
            "configured. Exact content-hash deduplication remains operational."
        )
        for head in exact_group_heads:
            _upsert_duplicate_record(
                session,
                article_id=head.id,
                canonical_article_id=head.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="unavailable",
                near_dedup_error=reason,
            )
        session.commit()
        return DeduplicationOutcome(
            exact_duplicates=exact_matches,
            near_duplicates=[],
            canonical_article_ids=[a.id for a in exact_group_heads],
            near_dedup_status="unavailable",
            near_dedup_error=reason,
            invalid_articles=[],
            run_ids=[],
        )

    if len(exact_group_heads) == 1:
        sole = exact_group_heads[0]
        if isinstance(embedding_client, UnavailableEmbeddingClient):
            try:
                embedding_client.embed(sole.raw_text)
            except ModelUnavailableError as exc:
                reason = str(exc)
            _upsert_duplicate_record(
                session,
                article_id=sole.id,
                canonical_article_id=sole.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="unavailable",
                near_dedup_error=reason,
            )
            session.commit()
            return DeduplicationOutcome(
                exact_duplicates=exact_matches,
                near_duplicates=[],
                canonical_article_ids=[sole.id],
                near_dedup_status="unavailable",
                near_dedup_error=reason,
                invalid_articles=[],
                run_ids=[],
            )
        _upsert_duplicate_record(
            session,
            article_id=sole.id,
            canonical_article_id=sole.id,
            duplicate_type=None,
            similarity=None,
            near_dedup_status="checked",
            near_dedup_error=None,
        )
        session.commit()
        return DeduplicationOutcome(
            exact_duplicates=exact_matches,
            near_duplicates=[],
            canonical_article_ids=[sole.id],
            near_dedup_status="completed",
            near_dedup_error=None,
            invalid_articles=[],
            run_ids=[],
        )

    # Fetch and validate embeddings for every non-exact-duplicate candidate article.
    provider = embedding_client.config.provider
    model = embedding_client.config.model
    valid_embeddings: list[tuple[Article, tuple[float, ...]]] = []

    for candidate in exact_group_heads:
        def _attempt_embed(
            _attempt_num: int,
            *,
            _candidate: Article = candidate,
        ) -> tuple[EmbeddingResponse, tuple[float, ...], float]:
            started = time.perf_counter()
            response: EmbeddingResponse | None = None
            try:
                response = embedding_client.embed(_candidate.raw_text)
                latency_ms = (
                    response.latency_ms
                    if response.latency_ms > 0
                    else (time.perf_counter() - started) * 1000.0
                )
                validated_vec = validate_embedding_vector(response.vector)
                return response, validated_vec, latency_ms
            except (ModelUnavailableError, InvalidEmbeddingError, Exception) as exc:
                elapsed_ms = (
                    response.latency_ms
                    if response is not None and response.latency_ms > 0
                    else (time.perf_counter() - started) * 1000.0
                )
                failed_run = Run(
                    article_id=_candidate.id,
                    provider=(response.provider if response and response.provider else provider),
                    model=(response.model if response and response.model else model),
                    tokens=response.tokens if response is not None else None,
                    cost=response.cost if response is not None else None,
                    latency=elapsed_ms,
                    prompt_version=EMBEDDING_PROMPT_VERSION,
                    status="failed",
                    error_message=str(exc),
                )
                session.add(failed_run)
                session.flush()
                run_ids.append(failed_run.id)
                raise

        try:
            retry_outcome = execute_with_retry(
                _attempt_embed,
                is_retryable=is_retryable_failure,
                policy=retry_policy,
            )
        except ModelUnavailableError as exc:
            reason = str(exc)
            for head in exact_group_heads:
                _upsert_duplicate_record(
                    session,
                    article_id=head.id,
                    canonical_article_id=head.id,
                    duplicate_type=None,
                    similarity=None,
                    near_dedup_status="unavailable",
                    near_dedup_error=reason,
                )
            session.commit()
            return DeduplicationOutcome(
                exact_duplicates=exact_matches,
                near_duplicates=[],
                canonical_article_ids=[a.id for a in exact_group_heads],
                near_dedup_status="unavailable",
                near_dedup_error=reason,
                invalid_articles=[],
                run_ids=run_ids,
            )
        except (InvalidEmbeddingError, Exception) as exc:
            attempts_made = get_retry_attempts(exc)
            reason = format_attempt_error("Embedding generation", exc, attempts_made)
            _upsert_duplicate_record(
                session,
                article_id=candidate.id,
                canonical_article_id=candidate.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="error",
                near_dedup_error=reason,
            )
            candidate.status = "partial"
            candidate.error_message = reason
            invalid_articles.append(
                InvalidEmbeddingRecord(
                    article_id=candidate.id,
                    reason=reason,
                    attempts=attempts_made,
                )
            )
            continue

        response, validated_vec, latency_ms = retry_outcome.value
        ok_run = Run(
            article_id=candidate.id,
            provider=response.provider or provider,
            model=response.model or model,
            tokens=response.tokens,
            cost=response.cost,
            latency=latency_ms,
            prompt_version=EMBEDDING_PROMPT_VERSION,
            status="succeeded",
            error_message=None,
        )
        session.add(ok_run)
        session.flush()
        run_ids.append(ok_run.id)
        valid_embeddings.append((candidate, validated_vec))

    # Compare valid embeddings in deterministic Article.id order using cosine similarity > 0.95.
    canonical_entries: list[tuple[Article, tuple[float, ...]]] = []
    head_to_root_canonical: dict[int, int] = {}

    for article, vector in valid_embeddings:
        best_canon: Article | None = None
        best_sim: float = -1.0
        comparison_error: str | None = None

        for canon_article, canon_vector in canonical_entries:
            try:
                matched, sim = is_near_duplicate(
                    vector,
                    canon_vector,
                    threshold=NEAR_DUPLICATE_SIMILARITY_THRESHOLD,
                )
            except InvalidEmbeddingError as exc:
                comparison_error = (
                    f"Comparison with canonical article #{canon_article.id} failed: {exc}"
                )
                break

            if matched and sim > best_sim:
                best_canon = canon_article
                best_sim = sim

        if comparison_error is not None:
            _upsert_duplicate_record(
                session,
                article_id=article.id,
                canonical_article_id=article.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="error",
                near_dedup_error=comparison_error,
            )
            article.status = "partial"
            article.error_message = comparison_error
            invalid_articles.append(
                InvalidEmbeddingRecord(
                    article_id=article.id,
                    reason=comparison_error,
                    attempts=1,
                )
            )
            continue

        if best_canon is not None:
            head_to_root_canonical[article.id] = best_canon.id
            _upsert_duplicate_record(
                session,
                article_id=article.id,
                canonical_article_id=best_canon.id,
                duplicate_type=DUPLICATE_TYPE_NEAR,
                similarity=best_sim,
                near_dedup_status="checked",
                near_dedup_error=None,
            )
            near_matches.append(
                DuplicateMatch(
                    article_id=article.id,
                    canonical_article_id=best_canon.id,
                    duplicate_type=DUPLICATE_TYPE_NEAR,
                    similarity=best_sim,
                )
            )
        else:
            canonical_entries.append((article, vector))
            head_to_root_canonical[article.id] = article.id
            _upsert_duplicate_record(
                session,
                article_id=article.id,
                canonical_article_id=article.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="checked",
                near_dedup_error=None,
            )

    # If any article had an invalid embedding vector, do not silently mark unverified
    # non-duplicate articles as fully checked against the invalid article(s).
    if invalid_articles:
        invalid_ids = ", ".join(f"#{rec.article_id}" for rec in invalid_articles)
        incomplete_reason = (
            f"Near-duplicate comparison incomplete because invalid embedding vector(s) "
            f"were returned for article(s): {invalid_ids}."
        )
        for canon_article, _ in canonical_entries:
            _upsert_duplicate_record(
                session,
                article_id=canon_article.id,
                canonical_article_id=canon_article.id,
                duplicate_type=None,
                similarity=None,
                near_dedup_status="incomplete",
                near_dedup_error=incomplete_reason,
            )

    # If an exact duplicate's hash-group head became a near duplicate of an earlier
    # canonical article, resolve its canonical_article_id to the root canonical article.
    resolved_exact_matches: list[DuplicateMatch] = []
    for match in exact_matches:
        head_id = exact_dup_to_head[match.article_id]
        root_canonical_id = head_to_root_canonical.get(head_id, head_id)
        if root_canonical_id != match.canonical_article_id:
            _upsert_duplicate_record(
                session,
                article_id=match.article_id,
                canonical_article_id=root_canonical_id,
                duplicate_type=DUPLICATE_TYPE_EXACT,
                similarity=1.0,
                near_dedup_status="exact_duplicate",
                near_dedup_error=None,
            )
        resolved_exact_matches.append(
            DuplicateMatch(
                article_id=match.article_id,
                canonical_article_id=root_canonical_id,
                duplicate_type=DUPLICATE_TYPE_EXACT,
                similarity=1.0,
            )
        )

    session.commit()

    canonical_ids = sorted(article.id for article, _ in canonical_entries)

    if invalid_articles:
        overall_status = "error"
        overall_error = "; ".join(
            f"Article #{rec.article_id}: {rec.reason}" for rec in invalid_articles
        )
    else:
        overall_status = "completed"
        overall_error = None

    return DeduplicationOutcome(
        exact_duplicates=resolved_exact_matches,
        near_duplicates=near_matches,
        canonical_article_ids=canonical_ids,
        near_dedup_status=overall_status,
        near_dedup_error=overall_error,
        invalid_articles=invalid_articles,
        run_ids=run_ids,
    )
