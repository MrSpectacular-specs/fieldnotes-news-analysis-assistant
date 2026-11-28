"""Shared, bounded retry policy for Step 9 pipeline operations.

PRD failure rule: retry a failed pipeline operation twice after its initial attempt
(maximum 3 attempts total), with short bounded delays and injectable waiting so
offline unit tests can assert retry attempts without sleeping.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from news_analysis.core.exceptions import NonRetryableError

T = TypeVar("T")

DEFAULT_MAX_RETRIES = 2
DEFAULT_BASE_DELAY_SECONDS = 0.05
DEFAULT_MAX_DELAY_SECONDS = 0.25


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded retry configuration with injectable wait function."""

    max_retries: int = DEFAULT_MAX_RETRIES
    base_delay_seconds: float = DEFAULT_BASE_DELAY_SECONDS
    max_delay_seconds: float = DEFAULT_MAX_DELAY_SECONDS
    sleep_fn: Callable[[float], None] = time.sleep

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        if self.base_delay_seconds < 0.0:
            raise ValueError("base_delay_seconds must be >= 0.0.")
        if self.max_delay_seconds < 0.0:
            raise ValueError("max_delay_seconds must be >= 0.0.")

    @property
    def max_attempts(self) -> int:
        """Total allowed attempts including the initial try (default: 3)."""
        return 1 + self.max_retries

    def delay_for_retry(self, retry_number: int) -> float:
        """Compute a short bounded exponential backoff delay for a 1-based retry index."""
        if self.base_delay_seconds <= 0.0 or self.max_delay_seconds <= 0.0:
            return 0.0
        raw = self.base_delay_seconds * (2 ** max(0, retry_number - 1))
        return min(raw, self.max_delay_seconds)


DEFAULT_RETRY_POLICY = RetryPolicy()


@dataclass(frozen=True)
class RetryOutcome(Generic[T]):
    """Successful result returned by execute_with_retry with attempt telemetry."""

    value: T
    attempts: int
    delays_seconds: tuple[float, ...]


def is_retryable_failure(exc: Exception) -> bool:
    """Default classifier: retry processing failures, never retry NonRetryableError."""
    return not isinstance(exc, NonRetryableError)


def get_retry_attempts(exc: BaseException, default: int = 1) -> int:
    """Return the attempt count recorded on an exception raised by execute_with_retry."""
    value = getattr(exc, "attempts_made", default)
    return int(value) if isinstance(value, int) and value >= 1 else default


def format_attempt_error(operation_label: str, exc: BaseException, attempts: int) -> str:
    """Format a user-visible error message that includes the operation and attempt count."""
    suffix = f"after {attempts} attempt" if attempts == 1 else f"after {attempts} attempts"
    return f"{operation_label} failed {suffix}: {exc}"


def execute_with_retry(
    operation: Callable[[int], T],
    *,
    is_retryable: Callable[[Exception], bool] = is_retryable_failure,
    policy: RetryPolicy | None = None,
    on_attempt_failed: Callable[[int, Exception, bool], None] | None = None,
) -> RetryOutcome[T]:
    """Execute `operation(attempt_number)` with up to `policy.max_retries` retries.

    - Calls `operation(1)`, then retries on retryable failures up to `policy.max_attempts`.
    - Stops immediately upon success or upon any exception for which `is_retryable(exc)` is False.
    - Attaches `attempts_made` and `max_attempts` onto raised exceptions so callers and
      API/UI layers can surface exact attempt counts.
    """
    active_policy = policy or DEFAULT_RETRY_POLICY
    delays: list[float] = []

    for attempt in range(1, active_policy.max_attempts + 1):
        try:
            value = operation(attempt)
            return RetryOutcome(
                value=value,
                attempts=attempt,
                delays_seconds=tuple(delays),
            )
        except Exception as exc:
            will_retry = attempt < active_policy.max_attempts and is_retryable(exc)
            setattr(exc, "attempts_made", attempt)
            setattr(exc, "max_attempts", active_policy.max_attempts)

            if on_attempt_failed is not None:
                on_attempt_failed(attempt, exc, will_retry)

            if not will_retry:
                raise

            delay = active_policy.delay_for_retry(attempt)
            if delay > 0.0:
                active_policy.sleep_fn(delay)
            delays.append(delay)

    raise AssertionError("Unreachable retry loop termination.")  # pragma: no cover
