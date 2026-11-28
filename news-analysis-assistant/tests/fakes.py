"""Deterministic fakes for unit testing without network calls or credentials."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from news_analysis.core.config import EmbeddingConfig, ModelConfig
from news_analysis.core.embedding_client import EmbeddingResponse
from news_analysis.core.model_client import ModelResponse


@dataclass
class RecordedCall:
    prompt: str
    system_prompt: str | None
    temperature: float


class FakeModelClient:
    """In-memory ModelClient test double reading provider/model from ModelConfig."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        response_text: str | None = None,
        bullets: list[str] | None = None,
        tokens: int | None = 180,
        cost: float | None = 0.0004,
        latency_ms: float = 12.5,
    ) -> None:
        self.config = config
        if response_text is not None:
            self._response_text = response_text
        else:
            default_bullets = bullets or [
                "Metro Transit Authority board voted 7-2 to approve a $420 million rail modernization package.",
                "Board Chair Elena Alvarez said automated train control will cut peak-hour delays by 35 percent.",
                "Regional Taxpayers Coalition warned revenue bonds will add $18 million in annual debt service.",
            ]
            self._response_text = json.dumps({"bullets": default_bullets})
        self._tokens = tokens
        self._cost = cost
        self._latency_ms = latency_ms
        self.calls: list[RecordedCall] = []

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        self.calls.append(
            RecordedCall(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
            )
        )
        return ModelResponse(
            text=self._response_text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=self._tokens,
            cost=self._cost,
            latency_ms=self._latency_ms,
        )


class FakeEmbeddingClient:
    """In-memory EmbeddingClient test double reading provider/model from EmbeddingConfig."""

    def __init__(
        self,
        config: EmbeddingConfig,
        *,
        vector_resolver: Callable[[str], Sequence[Any]],
        tokens: int | None = None,
        cost: float | None = None,
        latency_ms: float = 4.2,
    ) -> None:
        self.config = config
        self._vector_resolver = vector_resolver
        self._tokens = tokens
        self._cost = cost
        self._latency_ms = latency_ms
        self.calls: list[str] = []

    def embed(self, text: str) -> EmbeddingResponse:
        self.calls.append(text)
        vector = self._vector_resolver(text)
        return EmbeddingResponse(
            vector=vector,
            provider=self.config.provider,
            model=self.config.model,
            tokens=self._tokens,
            cost=self._cost,
            latency_ms=self._latency_ms,
        )
