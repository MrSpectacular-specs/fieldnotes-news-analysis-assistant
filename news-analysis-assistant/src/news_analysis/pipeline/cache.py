"""Persistent cache store for validated summary and claim-extraction outputs."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_analysis.db.models import ModelCacheEntry

CACHE_OP_SUMMARY = "summary"
CACHE_OP_CLAIM_EXTRACTION = "claim_extraction"

ALLOWED_CACHE_OPERATIONS: frozenset[str] = frozenset(
    {
        CACHE_OP_SUMMARY,
        CACHE_OP_CLAIM_EXTRACTION,
    }
)


@dataclass(frozen=True)
class CacheKey:
    """Composite cache key covering operation, content hash, provider, model, and prompt version."""

    operation: str
    content_hash: str
    provider: str
    model: str
    prompt_version: str

    def __post_init__(self) -> None:
        if self.operation not in ALLOWED_CACHE_OPERATIONS:
            raise ValueError(
                f"Unsupported cache operation {self.operation!r}; "
                f"expected one of {sorted(ALLOWED_CACHE_OPERATIONS)}."
            )


def get_cached_payload(session: Session, key: CacheKey) -> str | None:
    """Return cached JSON payload for the exact key, or None on cache miss."""
    entry = session.scalar(
        select(ModelCacheEntry).where(
            ModelCacheEntry.operation == key.operation,
            ModelCacheEntry.content_hash == key.content_hash,
            ModelCacheEntry.provider == key.provider,
            ModelCacheEntry.model == key.model,
            ModelCacheEntry.prompt_version == key.prompt_version,
        )
    )
    return entry.payload_json if entry is not None else None


def set_cached_payload(
    session: Session,
    key: CacheKey,
    payload_json: str,
) -> ModelCacheEntry:
    """Persist a validated JSON payload under the composite cache key."""
    existing = session.scalar(
        select(ModelCacheEntry).where(
            ModelCacheEntry.operation == key.operation,
            ModelCacheEntry.content_hash == key.content_hash,
            ModelCacheEntry.provider == key.provider,
            ModelCacheEntry.model == key.model,
            ModelCacheEntry.prompt_version == key.prompt_version,
        )
    )
    if existing is not None:
        existing.payload_json = payload_json
        return existing

    entry = ModelCacheEntry(
        operation=key.operation,
        content_hash=key.content_hash,
        provider=key.provider,
        model=key.model,
        prompt_version=key.prompt_version,
        payload_json=payload_json,
    )
    session.add(entry)
    return entry
