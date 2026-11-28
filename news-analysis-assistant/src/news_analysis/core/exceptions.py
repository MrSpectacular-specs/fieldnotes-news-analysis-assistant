"""Application domain exceptions with explicit retryable vs permanent-input typing."""


class NewsAnalysisError(Exception):
    """Base exception for News Analysis Assistant."""


class NonRetryableError(NewsAnalysisError):
    """Marker base class for failures that cannot succeed on retry."""


class PermanentInputError(NonRetryableError):
    """Raised for malformed user input or precondition failures that must not be retried."""


class ModelUnavailableError(NonRetryableError):
    """Raised when the configured model provider/model has no usable client."""


class ProviderRateLimitError(NonRetryableError):
    """Raised when a provider rate limit requires waiting rather than immediate retries."""


class ProviderTransientError(NewsAnalysisError):
    """Raised for provider/network failures that may succeed through fallback routing."""


class IngestionError(NewsAnalysisError):
    """Base exception for article ingestion failures."""


class FetchError(IngestionError):
    """Raised when fetching an article or feed URL fails."""


class InvalidUrlError(FetchError, PermanentInputError):
    """Raised when a submitted URL fails syntactic validation (not retryable)."""


class ExtractionError(IngestionError):
    """Raised when readable article text cannot be extracted from HTML, PDF, or RSS."""


class InvalidFeedError(ExtractionError, PermanentInputError):
    """Raised when an RSS/Atom feed is empty or malformed XML (not retryable)."""


class SummaryValidationError(NewsAnalysisError):
    """Raised when a generated summary violates Step 1 constraints."""


class ClaimExtractionError(NewsAnalysisError):
    """Raised when claim extraction output is invalid or cannot be processed."""


class ClaimExtractionPreconditionError(ClaimExtractionError, PermanentInputError):
    """Raised when an article lacks prerequisites for claim extraction (not retryable)."""


class ClaimClassificationError(NewsAnalysisError):
    """Raised when claim classification fails validation, grounding re-check, or execution."""


class ClaimClassificationPreconditionError(ClaimClassificationError, PermanentInputError):
    """Raised when claims are missing or fail pre-classification grounding (not retryable)."""


class EventComparisonError(NewsAnalysisError):
    """Raised when event comparison output cannot be validated or processed."""


class EventComparisonPreconditionError(EventComparisonError, PermanentInputError):
    """Raised when an event has too few grounded claims to compare."""


class DeduplicationError(NewsAnalysisError):
    """Base exception for duplicate-detection errors."""


class InvalidEmbeddingError(DeduplicationError):
    """Raised when an embedding vector is empty, non-numeric, zero-norm, or mismatched in dimension."""
