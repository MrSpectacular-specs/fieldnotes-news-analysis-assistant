"""Step 1 SQLAlchemy ORM schema: sources, articles, paragraphs, and runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from news_analysis.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Source(Base):
    """News outlet / publication source."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    domain: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True)
    quality_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    articles: Mapped[list["Article"]] = relationship(
        "Article",
        back_populates="outlet",
    )


class Article(Base):
    """Ingested news article with raw text, hashes, and Step 1 summary fields."""

    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    outlet_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    author: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    published_at: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_html_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    ingest_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ingested")
    summary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary_prompt_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fact_check_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fact_check_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    outlet: Mapped[Optional[Source]] = relationship("Source", back_populates="articles")
    paragraphs: Mapped[list["Paragraph"]] = relationship(
        "Paragraph",
        back_populates="article",
        cascade="all, delete-orphan",
        order_by="Paragraph.index",
    )
    claims: Mapped[list["Claim"]] = relationship(
        "Claim",
        back_populates="article",
        cascade="all, delete-orphan",
        order_by="(Claim.paragraph_index, Claim.id)",
    )
    runs: Mapped[list["Run"]] = relationship(
        "Run",
        back_populates="article",
        cascade="all, delete-orphan",
        order_by="Run.id",
    )
    duplicate_record: Mapped[Optional["ArticleDuplicate"]] = relationship(
        "ArticleDuplicate",
        foreign_keys="ArticleDuplicate.article_id",
        back_populates="article",
        uselist=False,
        cascade="all, delete-orphan",
    )
    upload_provenance: Mapped[Optional["ArticleUploadProvenance"]] = relationship(
        "ArticleUploadProvenance",
        back_populates="article",
        uselist=False,
        cascade="all, delete-orphan",
    )
    feed_provenance: Mapped[Optional["ArticleFeedProvenance"]] = relationship(
        "ArticleFeedProvenance",
        back_populates="article",
        uselist=False,
        cascade="all, delete-orphan",
    )
    event_membership: Mapped[Optional["ArticleEventMembership"]] = relationship(
        "ArticleEventMembership",
        back_populates="article",
        uselist=False,
        cascade="all, delete-orphan",
    )


class EventCluster(Base):
    """A user-labeled event grouping of related articles."""

    __tablename__ = "event_clusters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    memberships: Mapped[list["ArticleEventMembership"]] = relationship(
        "ArticleEventMembership",
        back_populates="cluster",
        cascade="all, delete-orphan",
        order_by="ArticleEventMembership.article_id",
    )


class ArticleEventMembership(Base):
    """Persisted article-to-event membership, with one event per article."""

    __tablename__ = "article_event_memberships"
    __table_args__ = (
        UniqueConstraint("article_id", name="uq_article_event_memberships_article"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cluster_id: Mapped[int] = mapped_column(
        ForeignKey("event_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    similarity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    cluster: Mapped[EventCluster] = relationship("EventCluster", back_populates="memberships")
    article: Mapped[Article] = relationship("Article", back_populates="event_membership")


class Report(Base):
    """Immutable assembled report snapshot for one event."""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_cluster_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("event_clusters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    template: Mapped[str] = mapped_column(String(64), nullable=False)
    params_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    items: Mapped[list["ReportItem"]] = relationship(
        "ReportItem", back_populates="report", cascade="all, delete-orphan", order_by="ReportItem.ordinal"
    )


class ReportItem(Base):
    """Claim references selected by the analyst for an assembled report."""

    __tablename__ = "report_items"
    __table_args__ = (UniqueConstraint("report_id", "ordinal", name="uq_report_items_report_ordinal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_id: Mapped[Optional[int]] = mapped_column(ForeignKey("claims.id", ondelete="SET NULL"), nullable=True, index=True)
    article_id: Mapped[Optional[int]] = mapped_column(ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True)
    paragraph_index: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)

    report: Mapped[Report] = relationship("Report", back_populates="items")


class Paragraph(Base):
    """Paragraph-level storage with stable 0-based index (mandatory for grounding)."""

    __tablename__ = "paragraphs"
    __table_args__ = (
        UniqueConstraint("article_id", "index", name="uq_paragraphs_article_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    article: Mapped[Article] = relationship("Article", back_populates="paragraphs")


class Run(Base):
    """Model execution telemetry (tracked from day one per PRD §8)."""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=None)
    latency: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    article: Mapped[Optional[Article]] = relationship("Article", back_populates="runs")


class Claim(Base):
    """Grounded factual claim tied to an article and paragraph index."""

    __tablename__ = "claims"
    __table_args__ = (
        ForeignKeyConstraint(
            ["article_id", "paragraph_index"],
            ["paragraphs.article_id", "paragraphs.index"],
            name="fk_claims_article_paragraph",
            ondelete="CASCADE",
        ),
        Index("ix_claims_article_paragraph", "article_id", "paragraph_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paragraph_index: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    source_flag: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    article: Mapped[Article] = relationship("Article", back_populates="claims")


class ModelCacheEntry(Base):
    """Persistent cache for validated summary and claim-extraction model outputs."""

    __tablename__ = "model_cache"
    __table_args__ = (
        UniqueConstraint(
            "operation",
            "content_hash",
            "provider",
            "model",
            "prompt_version",
            name="uq_model_cache_key",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )


class RemovedClaim(Base):
    """User-removed claim tombstones so repeated extraction never restores deleted claims."""

    __tablename__ = "removed_claims"
    __table_args__ = (
        UniqueConstraint(
            "article_id",
            "paragraph_index",
            "quote",
            "claim_text",
            name="uq_removed_claims_identity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paragraph_index: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    removed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )


class ArticleDuplicate(Base):
    """Duplicate detection status and canonical article reference for an article."""

    __tablename__ = "article_duplicates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    canonical_article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    duplicate_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    similarity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    near_dedup_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_checked",
    )
    near_dedup_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
    )

    article: Mapped[Article] = relationship(
        "Article",
        foreign_keys=[article_id],
        back_populates="duplicate_record",
    )
    canonical_article: Mapped[Article] = relationship(
        "Article",
        foreign_keys=[canonical_article_id],
    )


class ArticleUploadProvenance(Base):
    """Uploaded-file provenance for non-URL articles (e.g., PDF uploads) without fabricating URLs."""

    __tablename__ = "article_upload_provenance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    source_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    raw_file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    article: Mapped[Article] = relationship(
        "Article",
        back_populates="upload_provenance",
    )


class ArticleFeedProvenance(Base):
    """RSS/Atom feed provenance and partial-excerpt flag for feed-ingested articles."""

    __tablename__ = "article_feed_provenance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    feed_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    feed_title: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    entry_guid: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    is_partial_excerpt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fetch_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    article: Mapped[Article] = relationship(
        "Article",
        back_populates="feed_provenance",
    )


class IngestionFailure(Base):
    """Visible partial/failure record retained when initial URL or RSS article ingestion exhausts retries."""

    __tablename__ = "ingestion_failures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    outlet_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ingest_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="url")
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="url_fetch")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="partial")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )
