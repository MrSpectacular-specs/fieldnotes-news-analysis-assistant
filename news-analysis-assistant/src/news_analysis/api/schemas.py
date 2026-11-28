"""Pydantic request and response schemas for Step 1 API endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ManualIngestRequest(BaseModel):
    """Payload for manual article text ingestion."""

    raw_text: str = Field(..., min_length=1)
    title: Optional[str] = None
    outlet_name: Optional[str] = None
    url: Optional[str] = None
    author: Optional[str] = None
    published_at: Optional[str] = None
    language: Optional[str] = None


class UrlIngestRequest(BaseModel):
    """Payload for URL article ingestion."""

    url: str = Field(..., min_length=1)
    outlet_name: Optional[str] = None


class RssIngestRequest(BaseModel):
    """Payload for RSS feed ingestion."""

    feed_url: str = Field(..., min_length=1)
    outlet_name: Optional[str] = None


class ManualClaimRequest(BaseModel):
    paragraph_index: int = Field(..., ge=0)
    quote: str = Field(..., min_length=1)
    claim_text: str = Field(..., min_length=1)
    source_flag: Literal["sourced", "partially sourced", "unsourced"] | None = None


class ParagraphOut(BaseModel):
    """Serialized paragraph with stable 0-based index."""

    index: int
    text: str


class ClaimOut(BaseModel):
    """Serialized accepted grounded claim."""

    id: int
    article_id: int
    paragraph_index: int
    quote: str
    claim_text: str
    claim_type: Optional[str] = None
    source_flag: Optional[str] = None
    created_at: datetime


class RejectedClaimOut(BaseModel):
    """Candidate claim rejected by the code-only grounding gate."""

    item_index: int
    paragraph_index: Any = None
    quote: Any = None
    claim_text: Any = None
    reason: str


class ClaimExtractionResponse(BaseModel):
    """Response returned after running claim extraction and grounding."""

    article_id: int
    prompt_version: str
    run_id: Optional[int] = None
    cache_hit: bool = False
    attempts: int = 0
    accepted_claims: list[ClaimOut]
    rejected_claims: list[RejectedClaimOut]


class ClaimClassificationResponse(BaseModel):
    """Response returned after classifying grounded claims."""

    article_id: int
    prompt_version: str
    run_id: int
    attempts: int = 1
    claims: list[ClaimOut]


class RunOut(BaseModel):
    """Serialized model run metadata."""

    id: int
    provider: str
    model: str
    tokens: Optional[int] = None
    cost: Optional[float] = None
    latency: float
    prompt_version: str
    status: str
    error_message: Optional[str] = None
    created_at: datetime


class DuplicateMatchOut(BaseModel):
    """Serialized exact or near duplicate relationship."""

    article_id: int
    canonical_article_id: int
    duplicate_type: str
    similarity: float


class InvalidEmbeddingOut(BaseModel):
    """Serialized invalid-embedding failure surfaced during near deduplication."""

    article_id: int
    reason: str
    attempts: int = 1


class ArticleDuplicateStatusOut(BaseModel):
    """Per-article duplicate status summary."""

    article_id: int
    title: Optional[str] = None
    content_hash: str
    is_duplicate: bool = False
    duplicate_type: Optional[str] = None
    canonical_article_id: int
    duplicate_similarity: Optional[float] = None
    near_dedup_status: str = "not_checked"
    near_dedup_error: Optional[str] = None


class DeduplicationResponse(BaseModel):
    """Response returned by deduplication run/status API endpoints."""

    exact_duplicates: list[DuplicateMatchOut]
    near_duplicates: list[DuplicateMatchOut]
    canonical_article_ids: list[int]
    near_dedup_status: str
    near_dedup_error: Optional[str] = None
    invalid_articles: list[InvalidEmbeddingOut] = Field(default_factory=list)
    run_ids: list[int] = Field(default_factory=list)
    articles: list[ArticleDuplicateStatusOut] = Field(default_factory=list)


class EventClusterCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=255)
    article_ids: list[int] = Field(..., min_length=2)


class EventClusterUpdateRequest(EventClusterCreateRequest):
    pass


class EventSuggestionRequest(BaseModel):
    threshold: float = Field(default=0.22, ge=0.05, le=0.9)


class EventArticleOut(BaseModel):
    id: int
    title: Optional[str] = None
    outlet_name: Optional[str] = None
    published_at: Optional[str] = None
    is_duplicate: bool = False


class EventClusterOut(BaseModel):
    id: int
    label: str
    created_at: datetime
    updated_at: datetime
    articles: list[EventArticleOut]


class EventClustersResponse(BaseModel):
    clusters: list[EventClusterOut]
    unclustered_articles: list[EventArticleOut]
    article_count: int
    clustered_article_count: int


class EventSuggestionOut(BaseModel):
    article_ids: list[int]
    suggested_label: str
    similarity: float
    shared_terms: list[str]


class ComparisonCitationOut(BaseModel):
    article_id: int
    canonical_article_id: int
    title: Optional[str] = None
    outlet_name: Optional[str] = None
    published_at: Optional[str] = None
    paragraph_index: int
    quote: str
    claim_text: str


class EventComparisonPointOut(BaseModel):
    statement: str
    citations: list[ComparisonCitationOut]


class EventOpenQuestionOut(BaseModel):
    question: str
    citations: list[ComparisonCitationOut]


class EventCoverageGapOut(BaseModel):
    topic: str
    citations: list[ComparisonCitationOut]
    unmentioned_article_ids: list[int]
    note: str = "No matching claim was identified in the reviewed claim ledger; check the full article before treating this as an omission."


class EventComparisonResponse(BaseModel):
    cluster_id: int
    event_label: str
    provider: str
    model: str
    prompt_version: str
    attempts: int
    run_ids: list[int]
    agreements: list[EventComparisonPointOut]
    differences: list[EventComparisonPointOut]
    open_questions: list[EventOpenQuestionOut] = Field(default_factory=list)
    coverage_gaps: list[EventCoverageGapOut]
    rejected_item_count: int = 0
    coverage_gap_disclaimer: str = "Coverage gaps refer only to the extracted grounded claim ledger, not the complete article text."


class ReportCreateRequest(BaseModel):
    event_cluster_id: int = Field(..., ge=1)
    claim_ids: list[int] = Field(..., min_length=5, max_length=500)


class ReportHeaderOut(BaseModel):
    topic: str
    date: str
    source_count: int


class ReportLineOut(BaseModel):
    text: str
    citation: ComparisonCitationOut


class ReportClaimLedgerItemOut(BaseModel):
    claim_text: str
    source_flag: Optional[str] = None
    citation: ComparisonCitationOut


class ReportSourceOut(BaseModel):
    article_id: int
    canonical_article_id: int
    title: Optional[str] = None
    outlet_name: Optional[str] = None
    outlet_domain: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[str] = None
    is_duplicate: bool = False


class ReportContentOut(BaseModel):
    header: ReportHeaderOut
    situation: list[ReportLineOut]
    what_happened: list[ReportLineOut]
    claim_ledger: list[ReportClaimLedgerItemOut]
    differences: list[EventComparisonPointOut]
    open_questions: list[EventOpenQuestionOut]
    coverage_gaps: list[EventCoverageGapOut]
    coverage_gap_disclaimer: str
    sources: list[ReportSourceOut]
    cost_control: "ReportCostControlOut" = Field(default_factory=lambda: ReportCostControlOut(
        budget_usd=0.15,
        known_cost_usd=None,
        known_cost_complete=False,
        truncated=False,
        truncation_reason="Cost details were not recorded for this saved report.",
        elapsed_seconds=0.0,
        runtime_target_met=False,
    ))


class ReportCostControlOut(BaseModel):
    article_count: int = 0
    budget_usd: float
    known_cost_usd: Optional[float] = None
    known_cost_complete: bool
    truncated: bool
    truncation_reason: Optional[str] = None
    elapsed_seconds: float
    target_seconds: float = 90.0
    runtime_target_met: bool
    model_run_ids: list[int] = Field(default_factory=list)


class ReportOut(BaseModel):
    id: int
    event_cluster_id: Optional[int] = None
    template: str
    created_at: datetime
    claim_ids: list[int]
    content: ReportContentOut


class ArticleOut(BaseModel):
    """Serialized article with metadata, hashes, summary bullets, paragraphs, claims, runs, and duplicate status."""

    id: int
    url: Optional[str] = None
    outlet_name: Optional[str] = None
    outlet_domain: Optional[str] = None
    title: Optional[str] = None
    author: Optional[str] = None
    published_at: Optional[str] = None
    raw_text: str
    content_hash: str
    raw_html_hash: Optional[str] = None
    source_filename: Optional[str] = None
    raw_file_hash: Optional[str] = None
    page_count: Optional[int] = None
    feed_url: Optional[str] = None
    feed_title: Optional[str] = None
    is_partial_excerpt: bool = False
    rss_fetch_error: Optional[str] = None
    language: Optional[str] = None
    ingest_mode: str
    status: str
    summary_bullets: Optional[list[str]] = None
    summary_prompt_version: Optional[str] = None
    error_message: Optional[str] = None
    is_duplicate: bool = False
    duplicate_type: Optional[str] = None
    canonical_article_id: Optional[int] = None
    duplicate_similarity: Optional[float] = None
    near_dedup_status: str = "not_checked"
    near_dedup_error: Optional[str] = None
    created_at: datetime
    paragraphs: list[ParagraphOut]
    claims: list[ClaimOut] = Field(default_factory=list)
    runs: list[RunOut]


class RssItemOutcomeOut(BaseModel):
    """Per-item ingestion and summarization outcome for an RSS feed entry."""

    item_index: int
    title: Optional[str] = None
    url: Optional[str] = None
    author: Optional[str] = None
    published_at: Optional[str] = None
    outcome: str  # "ingested" | "partial_excerpt" | "failed"
    is_partial_excerpt: bool = False
    attempts: int = 1
    article_id: Optional[int] = None
    article: Optional[ArticleOut] = None
    error: Optional[str] = None
    summary_status: Optional[str] = None  # "summarized" | "unavailable" | "validation_error" | "skipped"
    summary_error: Optional[str] = None


class RssIngestResponse(BaseModel):
    """Aggregated response returned after ingesting an RSS feed."""

    feed_url: str
    feed_title: Optional[str] = None
    total_items: int
    ingested_count: int
    partial_excerpt_count: int
    failed_count: int
    summary_unavailable_count: int = 0
    summary_error_count: int = 0
    model_error: Optional[str] = None
    items: list[RssItemOutcomeOut] = Field(default_factory=list)


class IngestionFailureOut(BaseModel):
    """Serialized retained partial/failure record for an initial URL or RSS fetch failure."""

    id: int
    url: str
    outlet_name: Optional[str] = None
    ingest_mode: str
    stage: str
    status: str
    attempts: int
    error_message: str
    created_at: datetime


class FactCheckReviewDecisionRequest(BaseModel):
    claim_id: int = Field(..., ge=1)
    review_url: str = Field(..., min_length=1)
    match_status: Literal["confirmed", "rejected"]


class FactCheckReviewOut(BaseModel):
    review_claim_text: str
    publisher: str
    review_url: str
    review_title: str
    review_date: Optional[str] = None
    rating: str
    match_status: Literal["pending", "confirmed", "rejected"]


class FactCheckClaimOut(BaseModel):
    claim_id: int
    claim_text: str
    paragraph_index: int
    quote: str
    reviews: list[FactCheckReviewOut] = Field(default_factory=list)
    error: Optional[str] = None


class FactCheckArticleOut(BaseModel):
    article_id: int
    title: str
    outlet_name: Optional[str] = None
    checked_at: Optional[datetime] = None
    status: str
    claims: list[FactCheckClaimOut] = Field(default_factory=list)
    false_percentage: Optional[float] = None
    false_claim_count: int = 0
    true_claim_count: int = 0
    mixed_claim_count: int = 0
    rated_claim_count: int = 0
    confirmed_claim_count: int = 0
    pending_review_count: int = 0


class FactCheckDashboardOut(BaseModel):
    configured: bool
    articles: list[FactCheckArticleOut] = Field(default_factory=list)
