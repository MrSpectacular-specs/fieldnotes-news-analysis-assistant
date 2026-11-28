"""Three-bullet article summary generation, parsing, and strict validation."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence

from sqlalchemy.orm import Session

from news_analysis.core.exceptions import ModelUnavailableError, SummaryValidationError
from news_analysis.core.model_client import ModelClient, ModelResponse
from news_analysis.core.retry import (
    RetryPolicy,
    execute_with_retry,
    format_attempt_error,
    get_retry_attempts,
    is_retryable_failure,
)
from news_analysis.db.models import Article, Run
from news_analysis.pipeline.cache import (
    CACHE_OP_SUMMARY,
    CacheKey,
    get_cached_payload,
    set_cached_payload,
)
from news_analysis.pipeline.prompts import SUMMARY_PROMPT_VERSION, build_summary_prompt

REQUIRED_BULLET_COUNT = 3
MAX_BULLET_WORDS = 25

_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_WORD_RE = re.compile(r"\S+")


def count_words(text: str) -> int:
    """Count words deterministically in code (never delegated to an LLM)."""
    return len(_WORD_RE.findall(text.strip()))


def _strip_code_fences(raw_output: str) -> str:
    text = raw_output.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def parse_summary_bullets(raw_output: str) -> list[str]:
    """Parse model output into a raw list of summary bullets.

    Accepts JSON `{"bullets": [...]}`, a JSON list `[...]`, or newline-delimited
    bullet lines.
    """
    cleaned = _strip_code_fences(raw_output)
    if not cleaned:
        raise SummaryValidationError("Model returned an empty summary output.")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, dict):
        bullets = parsed.get("bullets")
        if not isinstance(bullets, list) or not all(isinstance(item, str) for item in bullets):
            raise SummaryValidationError(
                'Summary JSON object must contain a "bullets" list of strings.'
            )
        return [item.strip() for item in bullets]

    if isinstance(parsed, list):
        if not all(isinstance(item, str) for item in parsed):
            raise SummaryValidationError("Summary JSON list must contain only strings.")
        return [item.strip() for item in parsed]

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    bullets = [_BULLET_PREFIX_RE.sub("", line).strip() for line in lines]
    return bullets


def validate_summary_bullets(
    bullets: Sequence[str],
    *,
    required_count: int = REQUIRED_BULLET_COUNT,
    max_words: int = MAX_BULLET_WORDS,
) -> list[str]:
    """Validate that a summary has exactly 3 non-empty bullets, each <= 25 words."""
    normalized = [re.sub(r"\s+", " ", item).strip() for item in bullets]

    if len(normalized) != required_count:
        raise SummaryValidationError(
            f"Summary must contain exactly {required_count} bullets, got {len(normalized)}."
        )

    for idx, bullet in enumerate(normalized, start=1):
        if not bullet:
            raise SummaryValidationError(f"Summary bullet {idx} is empty.")
        word_count = count_words(bullet)
        if word_count > max_words:
            raise SummaryValidationError(
                f"Summary bullet {idx} exceeds the {max_words}-word limit "
                f"({word_count} words)."
            )

    return normalized


def decode_article_summary(article: Article) -> list[str] | None:
    """Decode persisted JSON summary bullets from an Article row."""
    if not article.summary_json:
        return None
    data = json.loads(article.summary_json)
    if isinstance(data, list):
        return [str(item) for item in data]
    return None


def summarize_article(
    session: Session,
    article: Article,
    model_client: ModelClient,
    *,
    prompt_version: str = SUMMARY_PROMPT_VERSION,
    retry_policy: RetryPolicy | None = None,
) -> list[str]:
    """Generate and persist a validated three-bullet summary for an article.

    Checks the persistent cache keyed by `(summary, content_hash, provider, model,
    prompt_version)`. Cache hits re-validate the cached bullets, avoid invoking the
    model or retry policy, and do not create a `runs` row. Actual model attempts are
    retried up to twice after the initial attempt (max 3 attempts total) for retryable
    failures, recording every actual attempt in `runs` with unavailable tokens/cost
    left NULL. Failed or invalid outputs are never cached.
    """
    provider = model_client.config.provider
    model = model_client.config.model
    cache_key = CacheKey(
        operation=CACHE_OP_SUMMARY,
        content_hash=article.content_hash,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
    )

    cached_payload = get_cached_payload(session, cache_key)
    if cached_payload is not None:
        bullets = validate_summary_bullets(parse_summary_bullets(cached_payload))
        article.summary_json = json.dumps(bullets, ensure_ascii=False)
        article.summary_prompt_version = prompt_version
        article.status = "summarized"
        article.error_message = None
        session.commit()
        session.refresh(article)
        return bullets

    system_prompt, user_prompt = build_summary_prompt(
        article.raw_text,
        title=article.title,
    )

    def _attempt(_attempt_num: int) -> tuple[ModelResponse, list[str], float]:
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
            parsed_bullets = validate_summary_bullets(parse_summary_bullets(response.text))
            return response, parsed_bullets, latency_ms
        except (ModelUnavailableError, SummaryValidationError, Exception) as exc:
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
    except (ModelUnavailableError, SummaryValidationError, Exception) as exc:
        attempts = get_retry_attempts(exc)
        article.status = "partial"
        article.error_message = format_attempt_error("Summary generation", exc, attempts)
        session.commit()
        session.refresh(article)
        raise

    response, bullets, latency_ms = retry_outcome.value

    set_cached_payload(
        session,
        cache_key,
        json.dumps({"bullets": bullets}, ensure_ascii=False),
    )
    session.add(
        Run(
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
    )
    article.summary_json = json.dumps(bullets, ensure_ascii=False)
    article.summary_prompt_version = prompt_version
    article.status = "summarized"
    article.error_message = None
    session.commit()
    session.refresh(article)
    return bullets
