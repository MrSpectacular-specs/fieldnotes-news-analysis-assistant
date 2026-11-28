"""Embedding client interface and default unavailable-provider adapter."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from news_analysis.core.config import EmbeddingConfig
from news_analysis.core.exceptions import ModelUnavailableError


@dataclass(frozen=True)
class EmbeddingResponse:
    """Normalized response returned by any EmbeddingClient implementation."""

    vector: Sequence[Any]
    provider: str
    model: str
    tokens: int | None = None
    cost: float | None = None
    latency_ms: float = 0.0


class EmbeddingClient(Protocol):
    """Abstract interface for text embedding generation."""

    config: EmbeddingConfig

    def embed(self, text: str) -> EmbeddingResponse:
        """Compute an embedding vector for the supplied article text."""
        ...


class UnavailableEmbeddingClient:
    """Fail-explicit adapter when no live embedding provider/client is configured.

    Never invents an embedding API or substitutes another model.
    """

    def __init__(self, config: EmbeddingConfig, reason: str | None = None) -> None:
        self.config = config
        if reason is not None:
            self._reason = reason
        elif not config.configured:
            self._reason = (
                f"Near-duplicate detection is unavailable: no embedding provider/client "
                f"is configured for provider '{config.provider}' / model '{config.model}' "
                f"in {config.config_path}. Exact content-hash deduplication remains operational."
            )
        else:
            self._reason = (
                f"Near-duplicate detection is unavailable: no usable embedding client or "
                f"credentials exist in this environment for configured provider "
                f"'{config.provider}' and model '{config.model}' (loaded from {config.config_path}). "
                f"Exact content-hash deduplication remains operational."
            )

    def embed(self, text: str) -> EmbeddingResponse:
        raise ModelUnavailableError(self._reason)


def build_embedding_client(config: EmbeddingConfig) -> EmbeddingClient:
    """Create an EmbeddingClient for the configured provider/model.

    No live embedding provider SDK or credentials are available in this environment,
    so this returns UnavailableEmbeddingClient which raises ModelUnavailableError cleanly.
    """
    return UnavailableEmbeddingClient(config)
