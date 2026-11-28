"""FastAPI application factory and Step 1 routes."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import asynccontextmanager
import json
from time import perf_counter

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse as StaticFileResponse
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response as FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from news_analysis.api.html import render_article_page, render_home_page
from news_analysis.api.schemas import (
    ArticleDuplicateStatusOut,
    ArticleOut,
    ClaimClassificationResponse,
    ClaimExtractionResponse,
    ClaimOut,
    DeduplicationResponse,
    DuplicateMatchOut,
    EventArticleOut,
    ComparisonCitationOut,
    EventClusterCreateRequest,
    EventClusterOut,
    EventClusterUpdateRequest,
    EventClustersResponse,
    EventComparisonPointOut,
    EventComparisonResponse,
    EventCoverageGapOut,
    EventOpenQuestionOut,
    EventSuggestionOut,
    EventSuggestionRequest,
    FactCheckArticleOut,
    FactCheckDashboardOut,
    FactCheckReviewDecisionRequest,
    IngestionFailureOut,
    InvalidEmbeddingOut,
    ManualClaimRequest,
    ManualIngestRequest,
    ParagraphOut,
    RejectedClaimOut,
    RssIngestRequest,
    RssIngestResponse,
    RssItemOutcomeOut,
    RunOut,
    ReportCreateRequest,
    ReportOut,
    UrlIngestRequest,
)
from news_analysis.core.config import (
    EmbeddingConfig,
    ModelConfig,
    Settings,
    load_embedding_config,
    load_model_config,
)
from news_analysis.core.embedding_client import EmbeddingClient, build_embedding_client
from news_analysis.core.exceptions import (
    ClaimClassificationError,
    ClaimExtractionError,
    EventComparisonError,
    EventComparisonPreconditionError,
    ExtractionError,
    FetchError,
    IngestionError,
    InvalidUrlError,
    ModelUnavailableError,
    PermanentInputError,
    SummaryValidationError,
)
from news_analysis.core.model_client import ModelClient, UnavailableModelClient, build_model_client
from news_analysis.core.retry import (
    DEFAULT_RETRY_POLICY,
    RetryPolicy,
    format_attempt_error,
    get_retry_attempts,
)
from news_analysis.db.base import Base
from news_analysis.db.models import Article, ArticleEventMembership, Claim, EventCluster, IngestionFailure, Report, ReportItem
from news_analysis.db.session import create_engine_for_url, create_session_factory, run_migrations
from news_analysis.ingest.service import (
    RssFeedIngestionOutcome,
    ingest_manual_article,
    ingest_pdf_article,
    ingest_rss_feed,
    ingest_url_article,
)
from news_analysis.pipeline.claims import delete_claim_for_article, extract_claims_for_article
from news_analysis.pipeline.classification import classify_claims_for_article
from news_analysis.pipeline.dedup import detect_exact_duplicates, run_deduplication
from news_analysis.pipeline.event_clustering import suggest_event_clusters
from news_analysis.pipeline.event_comparison import compare_event_coverage
from news_analysis.pipeline.fact_check import scan_article_claims, serialize_article_fact_checks
from news_analysis.pipeline.grounding import ground_claims
from news_analysis.pipeline.summary import decode_article_summary, summarize_article
from news_analysis.reports.assembler import REPORT_TEMPLATE_VERSION, assemble_report_content, validate_report_content
from news_analysis.reports.exporters import render_report_docx, render_report_pdf


def _serialize_claim(claim: Claim) -> ClaimOut:
    return ClaimOut(
        id=claim.id,
        article_id=claim.article_id,
        paragraph_index=claim.paragraph_index,
        quote=claim.quote,
        claim_text=claim.claim_text,
        claim_type=claim.claim_type,
        source_flag=claim.source_flag,
        created_at=claim.created_at,
    )


def _serialize_article_duplicate_status(article: Article) -> ArticleDuplicateStatusOut:
    rec = article.duplicate_record
    return ArticleDuplicateStatusOut(
        article_id=article.id,
        title=article.title,
        content_hash=article.content_hash,
        is_duplicate=bool(rec is not None and rec.duplicate_type is not None),
        duplicate_type=rec.duplicate_type if rec is not None else None,
        canonical_article_id=rec.canonical_article_id if rec is not None else article.id,
        duplicate_similarity=rec.similarity if rec is not None else None,
        near_dedup_status=rec.near_dedup_status if rec is not None else "not_checked",
        near_dedup_error=rec.near_dedup_error if rec is not None else None,
    )


def _serialize_article(article: Article) -> ArticleOut:
    rec = article.duplicate_record
    prov = article.upload_provenance
    feed_prov = article.feed_provenance
    return ArticleOut(
        id=article.id,
        url=article.url,
        outlet_name=article.outlet.name if article.outlet else None,
        outlet_domain=article.outlet.domain if article.outlet else None,
        title=article.title,
        author=article.author,
        published_at=article.published_at,
        raw_text=article.raw_text,
        content_hash=article.content_hash,
        raw_html_hash=article.raw_html_hash,
        source_filename=prov.source_filename if prov is not None else None,
        raw_file_hash=prov.raw_file_hash if prov is not None else None,
        page_count=prov.page_count if prov is not None else None,
        feed_url=feed_prov.feed_url if feed_prov is not None else None,
        feed_title=feed_prov.feed_title if feed_prov is not None else None,
        is_partial_excerpt=bool(feed_prov is not None and feed_prov.is_partial_excerpt),
        rss_fetch_error=feed_prov.fetch_error if feed_prov is not None else None,
        language=article.language,
        ingest_mode=article.ingest_mode,
        status=article.status,
        summary_bullets=decode_article_summary(article),
        summary_prompt_version=article.summary_prompt_version,
        error_message=article.error_message,
        is_duplicate=bool(rec is not None and rec.duplicate_type is not None),
        duplicate_type=rec.duplicate_type if rec is not None else None,
        canonical_article_id=rec.canonical_article_id if rec is not None else article.id,
        duplicate_similarity=rec.similarity if rec is not None else None,
        near_dedup_status=rec.near_dedup_status if rec is not None else "not_checked",
        near_dedup_error=rec.near_dedup_error if rec is not None else None,
        created_at=article.created_at,
        paragraphs=[
            ParagraphOut(index=p.index, text=p.text)
            for p in sorted(article.paragraphs, key=lambda item: item.index)
        ],
        claims=[
            _serialize_claim(c)
            for c in sorted(article.claims, key=lambda item: (item.paragraph_index, item.id))
        ],
        runs=[
            RunOut(
                id=r.id,
                provider=r.provider,
                model=r.model,
                tokens=r.tokens,
                cost=r.cost,
                latency=r.latency,
                prompt_version=r.prompt_version,
                status=r.status,
                error_message=r.error_message,
                created_at=r.created_at,
            )
            for r in sorted(article.runs, key=lambda item: item.id)
        ],
    )


def _serialize_report(report: Report) -> ReportOut:
    params = json.loads(report.params_json)
    return ReportOut(
        id=report.id,
        event_cluster_id=report.event_cluster_id,
        template=report.template,
        created_at=report.created_at,
        claim_ids=params.get("claim_ids", []),
        content=json.loads(report.content_json),
    )


def _load_article(session: Session, article_id: int) -> Article | None:
    stmt = (
        select(Article)
        .options(
            selectinload(Article.outlet),
            selectinload(Article.paragraphs),
            selectinload(Article.claims),
            selectinload(Article.runs),
            selectinload(Article.duplicate_record),
            selectinload(Article.upload_provenance),
            selectinload(Article.feed_provenance),
        )
        .where(Article.id == article_id)
    )
    return session.scalar(stmt)


def _list_recent_articles(session: Session, limit: int = 50) -> list[Article]:
    stmt = (
        select(Article)
        .options(
            selectinload(Article.outlet),
            selectinload(Article.paragraphs),
            selectinload(Article.claims),
            selectinload(Article.runs),
            selectinload(Article.duplicate_record),
            selectinload(Article.upload_provenance),
            selectinload(Article.feed_provenance),
        )
        .order_by(Article.id.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def _list_recent_ingestion_failures(session: Session, limit: int = 25) -> list[IngestionFailure]:
    stmt = select(IngestionFailure).order_by(IngestionFailure.id.desc()).limit(limit)
    return list(session.scalars(stmt).all())


def _serialize_ingestion_failure(rec: IngestionFailure) -> IngestionFailureOut:
    return IngestionFailureOut(
        id=rec.id,
        url=rec.url,
        outlet_name=rec.outlet_name,
        ingest_mode=rec.ingest_mode,
        stage=rec.stage,
        status=rec.status,
        attempts=rec.attempts,
        error_message=rec.error_message,
        created_at=rec.created_at,
    )


def _summarize_article_preserving_partial(
    session: Session,
    article: Article,
    model_client: ModelClient,
    *,
    retry_policy: RetryPolicy | None = None,
) -> None:
    """Run summarization while ensuring partial RSS excerpts stay clearly marked as partial."""
    feed_prov = article.feed_provenance
    is_partial_rss = bool(feed_prov is not None and feed_prov.is_partial_excerpt)
    partial_notice = (
        f"Partial RSS excerpt only — full article fetch/extraction failed: {feed_prov.fetch_error}"
        if is_partial_rss and feed_prov is not None
        else None
    )
    try:
        summarize_article(
            session,
            article,
            model_client,
            retry_policy=retry_policy,
        )
    except (ModelUnavailableError, SummaryValidationError, Exception) as exc:
        if is_partial_rss and partial_notice:
            attempts = get_retry_attempts(exc)
            article.status = "partial"
            article.error_message = (
                f"{partial_notice} | {format_attempt_error('Summary generation', exc, attempts)}"
            )
            session.commit()
            session.refresh(article)
        raise

    if is_partial_rss and partial_notice:
        article.status = "partial"
        article.error_message = partial_notice
        session.commit()
        session.refresh(article)


def _finalize_rss_feed_ingestion(
    session: Session,
    outcome: RssFeedIngestionOutcome,
    model_client: ModelClient,
    *,
    retry_policy: RetryPolicy | None = None,
) -> RssIngestResponse:
    """Run exact deduplication and per-item summarization after RSS feed ingestion."""
    detect_exact_duplicates(session)

    item_results: list[RssItemOutcomeOut] = []
    summary_unavailable_count = 0
    summary_error_count = 0
    first_model_error: str | None = None

    for item in outcome.items:
        if item.article is None:
            item_results.append(
                RssItemOutcomeOut(
                    item_index=item.item_index,
                    title=item.title,
                    url=item.url,
                    author=item.author,
                    published_at=item.published_at,
                    outcome=item.outcome,
                    is_partial_excerpt=item.is_partial_excerpt,
                    attempts=item.attempts,
                    article_id=None,
                    article=None,
                    error=item.error,
                    summary_status="skipped",
                    summary_error=None,
                )
            )
            continue

        summary_status = "summarized"
        summary_error: str | None = None
        try:
            _summarize_article_preserving_partial(
                session,
                item.article,
                model_client,
                retry_policy=retry_policy,
            )
        except ModelUnavailableError as exc:
            summary_status = "unavailable"
            summary_error = str(exc)
            summary_unavailable_count += 1
            if first_model_error is None:
                first_model_error = str(exc)
        except SummaryValidationError as exc:
            attempts = get_retry_attempts(exc)
            summary_status = "validation_error"
            summary_error = format_attempt_error("Summary generation", exc, attempts)
            summary_error_count += 1
        except Exception as exc:
            attempts = get_retry_attempts(exc)
            summary_status = "error"
            summary_error = format_attempt_error("Summary generation", exc, attempts)
            summary_error_count += 1

        loaded = _load_article(session, item.article.id)
        assert loaded is not None
        item_results.append(
            RssItemOutcomeOut(
                item_index=item.item_index,
                title=loaded.title or item.title,
                url=loaded.url or item.url,
                author=loaded.author or item.author,
                published_at=loaded.published_at or item.published_at,
                outcome=item.outcome,
                is_partial_excerpt=item.is_partial_excerpt,
                attempts=item.attempts,
                article_id=loaded.id,
                article=_serialize_article(loaded),
                error=item.error,
                summary_status=summary_status,
                summary_error=summary_error,
            )
        )

    return RssIngestResponse(
        feed_url=outcome.feed_url,
        feed_title=outcome.feed_title,
        total_items=len(outcome.items),
        ingested_count=outcome.ingested_count,
        partial_excerpt_count=outcome.partial_excerpt_count,
        failed_count=outcome.failed_count,
        summary_unavailable_count=summary_unavailable_count,
        summary_error_count=summary_error_count,
        model_error=first_model_error,
        items=item_results,
    )


def _list_all_articles_asc(session: Session) -> list[Article]:
    stmt = (
        select(Article)
        .options(selectinload(Article.duplicate_record))
        .order_by(Article.id.asc())
    )
    return list(session.scalars(stmt).all())


def create_app(
    *,
    settings: Settings | None = None,
    model_client: ModelClient | None = None,
    claim_model_client: ModelClient | None = None,
    classification_model_client: ModelClient | None = None,
    embedding_client: EmbeddingClient | None = None,
    http_client: httpx.Client | None = None,
    retry_policy: RetryPolicy | None = None,
    apply_migrations: bool = True,
) -> FastAPI:
    """Create and configure the News Analysis Assistant FastAPI application."""
    app_settings = settings or Settings()
    active_retry_policy: RetryPolicy = retry_policy or DEFAULT_RETRY_POLICY
    model_config: ModelConfig = (
        model_client.config
        if model_client is not None
        else load_model_config(app_settings.models_config_path)
    )
    embedding_config: EmbeddingConfig = (
        embedding_client.config
        if embedding_client is not None
        else load_embedding_config(app_settings.models_config_path)
    )
    active_model_client: ModelClient = model_client or build_model_client(
        model_config,
        api_key=(
            app_settings.groq_api_key.get_secret_value()
            if model_config.provider == "groq" and app_settings.groq_api_key is not None
            else app_settings.zai_api_key.get_secret_value()
            if model_config.provider == "zai" and app_settings.zai_api_key is not None
            else app_settings.gemini_api_key.get_secret_value()
            if model_config.provider == "google" and app_settings.gemini_api_key is not None
            else None
        ),
        fallback_api_key=(
            app_settings.groq_fallback_api_key.get_secret_value()
            if model_config.fallback_provider == "groq" and app_settings.groq_fallback_api_key is not None
            else app_settings.groq_api_key.get_secret_value()
            if model_config.fallback_provider == "groq" and app_settings.groq_api_key is not None
            else None
        ),
    )
    active_claim_client: ModelClient = claim_model_client or active_model_client
    active_classification_client: ModelClient = (
        classification_model_client or active_model_client
    )
    active_embedding_client: EmbeddingClient = (
        embedding_client or build_embedding_client(embedding_config)
    )

    engine = create_engine_for_url(app_settings.database_url)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if apply_migrations and ":memory:" not in app_settings.database_url:
            run_migrations(app_settings.database_url)
        else:
            Base.metadata.create_all(bind=engine)
        yield
        engine.dispose()

    app = FastAPI(title="News Analysis Assistant", version="0.1.0", lifespan=lifespan)
    allowed_origins = [
        origin.strip().rstrip("/")
        for origin in app_settings.cors_allowed_origins.split(",")
        if origin.strip()
    ]
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "Accept"],
        )
    app.state.settings = app_settings
    app.state.model_config = model_config
    app.state.embedding_config = embedding_config
    app.state.model_client = active_model_client
    app.state.embedding_client = active_embedding_client
    app.state.http_client = http_client
    app.state.retry_policy = active_retry_policy
    app.state.engine = engine
    app.state.session_factory = session_factory

    def get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    @app.get("/health")
    def health() -> dict[str, str | bool]:
        return {
            "status": "ok",
            "provider": model_config.provider,
            "model": model_config.model,
            "model_available": not isinstance(active_model_client, UnavailableModelClient),
        }

    # --- Server-rendered HTML routes ---

    @app.get("/", response_class=HTMLResponse)
    def home_page(db: Session = Depends(get_db)) -> Response:
        frontend_index = (
            app_settings.frontend_dist_dir / "index.html"
            if app_settings.frontend_dist_dir is not None
            else None
        )
        if frontend_index is not None and frontend_index.is_file():
            return StaticFileResponse(frontend_index)
        articles = _list_recent_articles(db)
        failures = _list_recent_ingestion_failures(db)
        return HTMLResponse(
            render_home_page(
                articles=articles,
                model_config=model_config,
                ingestion_failures=failures,
            )
        )

    @app.post("/ingest/manual", response_model=None)
    def ingest_manual_form(
        raw_text: str = Form(...),
        title: str | None = Form(default=None),
        outlet_name: str | None = Form(default=None),
        author: str | None = Form(default=None),
        published_at: str | None = Form(default=None),
        url: str | None = Form(default=None),
        db: Session = Depends(get_db),
    ) -> Response:
        try:
            article = ingest_manual_article(
                db,
                raw_text=raw_text,
                title=title,
                outlet_name=outlet_name,
                url=url,
                author=author,
                published_at=published_at,
            )
        except IngestionError as exc:
            articles = _list_recent_articles(db)
            failures = _list_recent_ingestion_failures(db)
            return HTMLResponse(
                render_home_page(
                    articles=articles,
                    model_config=model_config,
                    error_message=str(exc),
                    ingestion_failures=failures,
                ),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except (ModelUnavailableError, SummaryValidationError, Exception):
            # Article is preserved with status='partial' and error_message surfaced on detail page.
            pass

        return RedirectResponse(
            url=f"/articles/{article.id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.post("/ingest/url", response_model=None)
    def ingest_url_form(
        url: str = Form(...),
        outlet_name: str | None = Form(default=None),
        db: Session = Depends(get_db),
    ) -> Response:
        try:
            article = ingest_url_article(
                db,
                url=url,
                outlet_name=outlet_name,
                http_client=http_client,
                timeout=app_settings.http_timeout_seconds,
                retry_policy=active_retry_policy,
            )
        except (FetchError, ExtractionError, IngestionError) as exc:
            attempts = get_retry_attempts(exc)
            message = (
                str(exc)
                if isinstance(exc, PermanentInputError)
                else format_attempt_error("URL ingestion", exc, attempts)
            )
            articles = _list_recent_articles(db)
            failures = _list_recent_ingestion_failures(db)
            return HTMLResponse(
                render_home_page(
                    articles=articles,
                    model_config=model_config,
                    error_message=message,
                    ingestion_failures=failures,
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except (ModelUnavailableError, SummaryValidationError, Exception):
            pass

        return RedirectResponse(
            url=f"/articles/{article.id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.post("/ingest/pdf", response_model=None)
    async def ingest_pdf_form(
        file: UploadFile = File(...),
        title: str | None = Form(default=None),
        outlet_name: str | None = Form(default=None),
        author: str | None = Form(default=None),
        published_at: str | None = Form(default=None),
        db: Session = Depends(get_db),
    ) -> Response:
        pdf_bytes = await file.read()
        try:
            article = ingest_pdf_article(
                db,
                pdf_bytes=pdf_bytes,
                filename=file.filename,
                title=title,
                outlet_name=outlet_name,
                author=author,
                published_at=published_at,
            )
        except (ExtractionError, IngestionError) as exc:
            articles = _list_recent_articles(db)
            failures = _list_recent_ingestion_failures(db)
            return HTMLResponse(
                render_home_page(
                    articles=articles,
                    model_config=model_config,
                    error_message=str(exc),
                    ingestion_failures=failures,
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except (ModelUnavailableError, SummaryValidationError, Exception):
            pass

        return RedirectResponse(
            url=f"/articles/{article.id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.post("/ingest/rss", response_class=HTMLResponse)
    def ingest_rss_form(
        feed_url: str = Form(...),
        outlet_name: str | None = Form(default=None),
        db: Session = Depends(get_db),
    ) -> HTMLResponse:
        try:
            outcome = ingest_rss_feed(
                db,
                feed_url=feed_url,
                outlet_name=outlet_name,
                http_client=http_client,
                timeout=app_settings.http_timeout_seconds,
                retry_policy=active_retry_policy,
            )
        except (FetchError, ExtractionError, IngestionError) as exc:
            attempts = get_retry_attempts(exc)
            message = (
                str(exc)
                if isinstance(exc, PermanentInputError)
                else format_attempt_error("RSS feed fetch", exc, attempts)
            )
            articles = _list_recent_articles(db)
            failures = _list_recent_ingestion_failures(db)
            return HTMLResponse(
                render_home_page(
                    articles=articles,
                    model_config=model_config,
                    error_message=message,
                    ingestion_failures=failures,
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

        rss_report = _finalize_rss_feed_ingestion(
            db,
            outcome,
            active_model_client,
            retry_policy=active_retry_policy,
        )
        articles = _list_recent_articles(db)
        failures = _list_recent_ingestion_failures(db)
        return HTMLResponse(
            render_home_page(
                articles=articles,
                model_config=model_config,
                rss_report=rss_report,
                ingestion_failures=failures,
            )
        )

    @app.post("/articles/{article_id}/summarize", response_model=None)
    def retry_summary_form(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> RedirectResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        try:
            _summarize_article_preserving_partial(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except (ModelUnavailableError, SummaryValidationError, Exception):
            pass
        return RedirectResponse(
            url=f"/articles/{article.id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.get("/articles/{article_id}", response_class=HTMLResponse)
    def article_detail_page(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> HTMLResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        return HTMLResponse(
            render_article_page(article=article, model_config=model_config)
        )

    @app.post("/articles/{article_id}/claims/extract", response_model=None)
    def extract_claims_form(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> Response:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")

        try:
            outcome = extract_claims_for_article(
                db,
                article,
                active_claim_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    claim_error=str(exc),
                ),
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except ClaimExtractionError as exc:
            attempts = get_retry_attempts(exc)
            message = (
                str(exc)
                if isinstance(exc, PermanentInputError)
                else format_attempt_error("Claim extraction", exc, attempts)
            )
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    claim_error=message,
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        except Exception as exc:
            attempts = get_retry_attempts(exc)
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    claim_error=format_attempt_error("Claim extraction", exc, attempts),
                ),
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        reloaded = _load_article(db, article_id)
        assert reloaded is not None
        return HTMLResponse(
            render_article_page(
                article=reloaded,
                model_config=model_config,
                rejected_claims=outcome.rejected_claims,
            )
        )

    @app.post("/articles/{article_id}/claims/classify", response_model=None)
    def classify_claims_form(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> Response:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")

        try:
            classify_claims_for_article(
                db,
                article,
                active_classification_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    classification_error=str(exc),
                ),
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except ClaimClassificationError as exc:
            attempts = get_retry_attempts(exc)
            message = (
                str(exc)
                if isinstance(exc, PermanentInputError)
                else format_attempt_error("Claim classification", exc, attempts)
            )
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    classification_error=message,
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        except Exception as exc:
            attempts = get_retry_attempts(exc)
            reloaded = _load_article(db, article_id)
            assert reloaded is not None
            return HTMLResponse(
                render_article_page(
                    article=reloaded,
                    model_config=model_config,
                    classification_error=format_attempt_error(
                        "Claim classification", exc, attempts
                    ),
                ),
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return RedirectResponse(
            url=f"/articles/{article_id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.post("/articles/{article_id}/claims/{claim_id}/delete", response_model=None)
    def delete_claim_form(
        article_id: int,
        claim_id: int,
        db: Session = Depends(get_db),
    ) -> RedirectResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        delete_claim_for_article(db, article_id=article_id, claim_id=claim_id)
        return RedirectResponse(
            url=f"/articles/{article_id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @app.post("/deduplication/run", response_class=HTMLResponse)
    def run_deduplication_form(db: Session = Depends(get_db)) -> HTMLResponse:
        outcome = run_deduplication(
            db,
            embedding_client=active_embedding_client,
            retry_policy=active_retry_policy,
        )
        articles = _list_recent_articles(db)
        failures = _list_recent_ingestion_failures(db)
        notice = (
            f"Exact duplicates found: {len(outcome.exact_duplicates)} · "
            f"Near duplicates found: {len(outcome.near_duplicates)} · "
            f"Near-dedup status: {outcome.near_dedup_status}"
        )
        return HTMLResponse(
            render_home_page(
                articles=articles,
                model_config=model_config,
                dedup_notice=notice,
                dedup_error=outcome.near_dedup_error,
                ingestion_failures=failures,
            )
        )

    # --- JSON API routes ---

    @app.get("/api/ingestion-failures", response_model=list[IngestionFailureOut])
    def list_ingestion_failures_api(
        db: Session = Depends(get_db),
    ) -> list[IngestionFailureOut]:
        return [_serialize_ingestion_failure(f) for f in _list_recent_ingestion_failures(db)]

    @app.get("/api/articles", response_model=list[ArticleOut])
    def list_articles_api(db: Session = Depends(get_db)) -> list[ArticleOut]:
        return [_serialize_article(a) for a in _list_recent_articles(db, limit=500)]

    @app.get("/api/fact-checks", response_model=FactCheckDashboardOut)
    def list_fact_checks_api(db: Session = Depends(get_db)) -> FactCheckDashboardOut:
        key = app_settings.google_factcheck_api_key
        articles = db.scalars(
            select(Article)
            .options(selectinload(Article.claims), selectinload(Article.outlet))
            .order_by(Article.id.desc())
            .limit(500)
        ).all()
        with_claims = [article for article in articles if article.claims]
        return FactCheckDashboardOut(
            configured=bool(key and key.get_secret_value().strip()),
            articles=[serialize_article_fact_checks(article) for article in with_claims],
        )

    @app.post("/api/articles/{article_id}/fact-checks/run", response_model=FactCheckArticleOut)
    def run_article_fact_checks_api(article_id: int, db: Session = Depends(get_db)) -> FactCheckArticleOut:
        article = db.scalar(
            select(Article)
            .where(Article.id == article_id)
            .options(selectinload(Article.claims), selectinload(Article.outlet))
        )
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        if not article.claims:
            raise HTTPException(status_code=409, detail="Extract or add grounded claims before checking this article.")
        key = app_settings.google_factcheck_api_key
        api_key = key.get_secret_value().strip() if key else ""
        if not api_key:
            raise HTTPException(
                status_code=503,
                detail="Fact-check lookup is not configured. Add GOOGLE_FACTCHECK_API_KEY to the backend .env file and restart the API.",
            )
        return scan_article_claims(db, article, api_key, http_client=http_client)

    @app.post("/api/articles/{article_id}/fact-checks/decision", response_model=FactCheckArticleOut)
    def decide_fact_check_match_api(
        article_id: int,
        payload: FactCheckReviewDecisionRequest,
        db: Session = Depends(get_db),
    ) -> FactCheckArticleOut:
        article = db.scalar(
            select(Article)
            .where(Article.id == article_id)
            .options(selectinload(Article.claims), selectinload(Article.outlet))
        )
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        checked_claims = json.loads(article.fact_check_json or "[]")
        target = next((item for item in checked_claims if item.get("claim_id") == payload.claim_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Fact-check claim was not found in the latest scan.")
        review = next((item for item in target.get("reviews", []) if item.get("review_url") == payload.review_url), None)
        if review is None:
            raise HTTPException(status_code=404, detail="Fact-check review was not found in the latest scan.")
        review["match_status"] = payload.match_status
        article.fact_check_json = json.dumps(checked_claims, ensure_ascii=False)
        db.add(article)
        db.commit()
        return serialize_article_fact_checks(article)

    @app.get("/api/articles/{article_id}", response_model=ArticleOut)
    def get_article_api(article_id: int, db: Session = Depends(get_db)) -> ArticleOut:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        return _serialize_article(article)

    @app.post("/api/articles/{article_id}/summarize", response_model=ArticleOut)
    def summarize_article_api(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> ArticleOut | JSONResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        try:
            _summarize_article_preserving_partial(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except SummaryValidationError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "SummaryValidationError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except Exception as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        loaded = _load_article(db, article.id)
        assert loaded is not None
        return _serialize_article(loaded)

    @app.post("/api/articles/manual", response_model=ArticleOut, status_code=status.HTTP_201_CREATED)
    def ingest_manual_api(
        payload: ManualIngestRequest,
        db: Session = Depends(get_db),
    ) -> ArticleOut | JSONResponse:
        try:
            article = ingest_manual_article(
                db,
                raw_text=payload.raw_text,
                title=payload.title,
                outlet_name=payload.outlet_name,
                url=payload.url,
                author=payload.author,
                published_at=payload.published_at,
                language=payload.language,
            )
        except IngestionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except SummaryValidationError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "SummaryValidationError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except Exception as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )

        loaded = _load_article(db, article.id)
        assert loaded is not None
        return _serialize_article(loaded)

    @app.post("/api/articles/url", response_model=ArticleOut, status_code=status.HTTP_201_CREATED)
    def ingest_url_api(
        payload: UrlIngestRequest,
        db: Session = Depends(get_db),
    ) -> ArticleOut | JSONResponse:
        try:
            article = ingest_url_article(
                db,
                url=payload.url,
                outlet_name=payload.outlet_name,
                http_client=http_client,
                timeout=app_settings.http_timeout_seconds,
                retry_policy=active_retry_policy,
            )
        except InvalidUrlError as exc:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "InvalidUrlError",
                    "detail": str(exc),
                    "attempts": 1,
                    "failure_record": None,
                },
            )
        except FetchError as exc:
            attempts = get_retry_attempts(exc)
            failure_rec = getattr(exc, "failure_record", None)
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={
                    "error": "FetchError",
                    "detail": format_attempt_error("URL ingestion", exc, attempts),
                    "attempts": attempts,
                    "failure_record": (
                        _serialize_ingestion_failure(failure_rec).model_dump(mode="json")
                        if failure_rec is not None
                        else None
                    ),
                },
            )
        except (ExtractionError, IngestionError) as exc:
            attempts = get_retry_attempts(exc)
            failure_rec = getattr(exc, "failure_record", None)
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": type(exc).__name__,
                    "detail": format_attempt_error("URL ingestion", exc, attempts),
                    "attempts": attempts,
                    "failure_record": (
                        _serialize_ingestion_failure(failure_rec).model_dump(mode="json")
                        if failure_rec is not None
                        else None
                    ),
                },
            )

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except SummaryValidationError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "SummaryValidationError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except Exception as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )

        loaded = _load_article(db, article.id)
        assert loaded is not None
        return _serialize_article(loaded)

    @app.post("/api/articles/pdf", response_model=ArticleOut, status_code=status.HTTP_201_CREATED)
    async def ingest_pdf_api(
        file: UploadFile = File(...),
        title: str | None = Form(default=None),
        outlet_name: str | None = Form(default=None),
        author: str | None = Form(default=None),
        published_at: str | None = Form(default=None),
        language: str | None = Form(default=None),
        db: Session = Depends(get_db),
    ) -> ArticleOut | JSONResponse:
        pdf_bytes = await file.read()
        try:
            article = ingest_pdf_article(
                db,
                pdf_bytes=pdf_bytes,
                filename=file.filename,
                title=title,
                outlet_name=outlet_name,
                author=author,
                published_at=published_at,
                language=language,
            )
        except (ExtractionError, IngestionError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        detect_exact_duplicates(db)

        try:
            summarize_article(
                db,
                article,
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except SummaryValidationError as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "SummaryValidationError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )
        except Exception as exc:
            loaded = _load_article(db, article.id)
            assert loaded is not None
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article": _serialize_article(loaded).model_dump(mode="json"),
                },
            )

        loaded = _load_article(db, article.id)
        assert loaded is not None
        return _serialize_article(loaded)

    @app.post("/api/articles/rss", response_model=RssIngestResponse)
    def ingest_rss_api(
        payload: RssIngestRequest,
        db: Session = Depends(get_db),
    ) -> RssIngestResponse | JSONResponse:
        try:
            outcome = ingest_rss_feed(
                db,
                feed_url=payload.feed_url,
                outlet_name=payload.outlet_name,
                http_client=http_client,
                timeout=app_settings.http_timeout_seconds,
                retry_policy=active_retry_policy,
            )
        except InvalidUrlError as exc:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": "InvalidUrlError",
                    "detail": str(exc),
                    "attempts": 1,
                },
            )
        except FetchError as exc:
            attempts = get_retry_attempts(exc)
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content={
                    "error": "FetchError",
                    "detail": format_attempt_error("RSS feed fetch", exc, attempts),
                    "attempts": attempts,
                },
            )
        except (ExtractionError, IngestionError) as exc:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": type(exc).__name__,
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                },
            )

        return _finalize_rss_feed_ingestion(
            db,
            outcome,
            active_model_client,
            retry_policy=active_retry_policy,
        )

    @app.get("/api/articles/{article_id}/claims", response_model=list[ClaimOut])
    def list_article_claims_api(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> list[ClaimOut]:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        return [
            _serialize_claim(c)
            for c in sorted(article.claims, key=lambda item: (item.paragraph_index, item.id))
        ]

    @app.post("/api/articles/{article_id}/claims/manual", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
    def add_manual_claim_api(
        article_id: int,
        payload: ManualClaimRequest,
        db: Session = Depends(get_db),
    ) -> ClaimOut:
        """Persist a human-authored claim only when its quote matches the selected paragraph exactly."""
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        paragraphs = {paragraph.index: paragraph.text for paragraph in article.paragraphs}
        validated = ground_claims(
            [{"paragraph_index": payload.paragraph_index, "quote": payload.quote, "claim_text": payload.claim_text}],
            paragraphs,
        )
        if validated.rejected or not validated.accepted:
            reason = validated.rejected[0].reason if validated.rejected else "Claim failed grounding."
            raise HTTPException(status_code=422, detail=reason)
        accepted = validated.accepted[0]
        existing = db.scalar(
            select(Claim).where(
                Claim.article_id == article_id,
                Claim.paragraph_index == accepted.paragraph_index,
                Claim.quote == accepted.quote,
                Claim.claim_text == accepted.claim_text,
            )
        )
        if existing is not None:
            raise HTTPException(status_code=409, detail="This claim is already in the article ledger.")
        claim = Claim(
            article_id=article_id,
            paragraph_index=accepted.paragraph_index,
            quote=accepted.quote,
            claim_text=accepted.claim_text,
            source_flag=payload.source_flag,
        )
        db.add(claim)
        db.commit()
        db.refresh(claim)
        return _serialize_claim(claim)

    @app.post(
        "/api/articles/{article_id}/claims/extract",
        response_model=ClaimExtractionResponse,
    )
    def extract_article_claims_api(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> ClaimExtractionResponse | JSONResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")

        try:
            outcome = extract_claims_for_article(
                db,
                article,
                active_claim_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )
        except ClaimExtractionError as exc:
            attempts = get_retry_attempts(exc)
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": type(exc).__name__,
                    "detail": (
                        str(exc)
                        if isinstance(exc, PermanentInputError)
                        else format_attempt_error("Claim extraction", exc, attempts)
                    ),
                    "attempts": attempts,
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )
        except Exception as exc:
            attempts = get_retry_attempts(exc)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": format_attempt_error("Claim extraction", exc, attempts),
                    "attempts": attempts,
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )

        return ClaimExtractionResponse(
            article_id=outcome.article_id,
            prompt_version=outcome.prompt_version,
            run_id=outcome.run_id,
            cache_hit=outcome.cache_hit,
            attempts=outcome.attempts,
            accepted_claims=[_serialize_claim(c) for c in outcome.accepted_claims],
            rejected_claims=[
                RejectedClaimOut(
                    item_index=r.item_index,
                    paragraph_index=r.paragraph_index,
                    quote=r.quote,
                    claim_text=r.claim_text,
                    reason=r.reason,
                )
                for r in outcome.rejected_claims
            ],
        )

    @app.post(
        "/api/articles/{article_id}/claims/classify",
        response_model=ClaimClassificationResponse,
    )
    def classify_article_claims_api(
        article_id: int,
        db: Session = Depends(get_db),
    ) -> ClaimClassificationResponse | JSONResponse:
        article = _load_article(db, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found.")

        try:
            outcome = classify_claims_for_article(
                db,
                article,
                active_classification_client,
                retry_policy=active_retry_policy,
            )
        except ModelUnavailableError as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )
        except ClaimClassificationError as exc:
            attempts = get_retry_attempts(exc)
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={
                    "error": type(exc).__name__,
                    "detail": (
                        str(exc)
                        if isinstance(exc, PermanentInputError)
                        else format_attempt_error("Claim classification", exc, attempts)
                    ),
                    "attempts": attempts,
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )
        except Exception as exc:
            attempts = get_retry_attempts(exc)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": format_attempt_error("Claim classification", exc, attempts),
                    "attempts": attempts,
                    "article_id": article.id,
                    "article_status": article.status,
                },
            )

        return ClaimClassificationResponse(
            article_id=outcome.article_id,
            prompt_version=outcome.prompt_version,
            run_id=outcome.run_id,
            attempts=outcome.attempts,
            claims=[_serialize_claim(c) for c in outcome.claims],
        )

    @app.delete(
        "/api/articles/{article_id}/claims/{claim_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def delete_article_claim_api(
        article_id: int,
        claim_id: int,
        db: Session = Depends(get_db),
    ) -> Response:
        deleted = delete_claim_for_article(db, article_id=article_id, claim_id=claim_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Claim not found.")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    def serialize_event_article(article: Article) -> EventArticleOut:
        duplicate = article.duplicate_record
        return EventArticleOut(
            id=article.id, title=article.title,
            outlet_name=article.outlet.name if article.outlet else None,
            published_at=article.published_at,
            is_duplicate=bool(duplicate is not None and duplicate.duplicate_type),
        )

    def load_event_cluster(db: Session, cluster_id: int) -> EventCluster | None:
        return db.execute(
            select(EventCluster).where(EventCluster.id == cluster_id).options(
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.outlet),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.duplicate_record),
            )
        ).scalar_one_or_none()

    @app.get("/api/clusters", response_model=EventClustersResponse)
    def list_event_clusters_api(db: Session = Depends(get_db)) -> EventClustersResponse:
        clusters = db.execute(
            select(EventCluster).order_by(EventCluster.updated_at.desc(), EventCluster.id.desc()).options(
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.outlet),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.duplicate_record),
            )
        ).scalars().all()
        all_articles = _list_all_articles_asc(db)
        clustered_ids = {m.article_id for cluster in clusters for m in cluster.memberships}
        return EventClustersResponse(
            clusters=[EventClusterOut(
                id=c.id, label=c.label, created_at=c.created_at, updated_at=c.updated_at,
                articles=[serialize_event_article(m.article) for m in c.memberships],
            ) for c in clusters],
            unclustered_articles=[serialize_event_article(a) for a in all_articles if a.id not in clustered_ids],
            article_count=len(all_articles), clustered_article_count=len(clustered_ids),
        )

    @app.post("/api/clusters/suggest", response_model=list[EventSuggestionOut])
    def suggest_event_clusters_api(
        payload: EventSuggestionRequest = EventSuggestionRequest(),
        db: Session = Depends(get_db),
    ) -> list[EventSuggestionOut]:
        clustered_ids = select(ArticleEventMembership.article_id)
        articles = db.execute(
            select(Article).where(~Article.id.in_(clustered_ids)).order_by(Article.id)
        ).scalars().all()
        suggestions = suggest_event_clusters(articles, threshold=payload.threshold)
        return [EventSuggestionOut(
            article_ids=item.article_ids, suggested_label=item.suggested_label,
            similarity=item.similarity, shared_terms=item.shared_terms,
        ) for item in suggestions]

    def validate_event_article_ids(db: Session, article_ids: list[int], cluster_id: int | None = None) -> list[Article]:
        if len(set(article_ids)) != len(article_ids):
            raise HTTPException(status_code=422, detail="An article may appear only once in an event.")
        articles = db.execute(select(Article).where(Article.id.in_(article_ids)).options(
            selectinload(Article.outlet), selectinload(Article.duplicate_record),
        )).scalars().all()
        if len(articles) != len(article_ids):
            raise HTTPException(status_code=404, detail="One or more selected articles were not found.")
        conflict_query = select(ArticleEventMembership.article_id).where(
            ArticleEventMembership.article_id.in_(article_ids)
        )
        if cluster_id is not None:
            conflict_query = conflict_query.where(ArticleEventMembership.cluster_id != cluster_id)
        conflicts = db.execute(conflict_query).scalars().all()
        if conflicts:
            raise HTTPException(status_code=409, detail=f"Article {conflicts[0]} already belongs to another event.")
        return articles

    @app.post("/api/clusters", response_model=EventClusterOut, status_code=status.HTTP_201_CREATED)
    def create_event_cluster_api(payload: EventClusterCreateRequest, db: Session = Depends(get_db)) -> EventClusterOut:
        label = payload.label.strip()
        if not label:
            raise HTTPException(status_code=422, detail="Event label cannot be blank.")
        articles = validate_event_article_ids(db, payload.article_ids)
        cluster = EventCluster(label=label)
        db.add(cluster)
        db.flush()
        for article in articles:
            db.add(ArticleEventMembership(cluster_id=cluster.id, article_id=article.id))
        db.commit()
        cluster = load_event_cluster(db, cluster.id)
        assert cluster is not None
        return EventClusterOut(
            id=cluster.id, label=cluster.label, created_at=cluster.created_at,
            updated_at=cluster.updated_at,
            articles=[serialize_event_article(m.article) for m in cluster.memberships],
        )

    @app.put("/api/clusters/{cluster_id}", response_model=EventClusterOut)
    def update_event_cluster_api(
        cluster_id: int, payload: EventClusterUpdateRequest, db: Session = Depends(get_db),
    ) -> EventClusterOut:
        cluster = load_event_cluster(db, cluster_id)
        if cluster is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        label = payload.label.strip()
        if not label:
            raise HTTPException(status_code=422, detail="Event label cannot be blank.")
        articles = validate_event_article_ids(db, payload.article_ids, cluster_id)
        cluster.label = label
        cluster.memberships.clear()
        db.flush()
        for article in articles:
            cluster.memberships.append(ArticleEventMembership(article_id=article.id))
        db.commit()
        cluster = load_event_cluster(db, cluster_id)
        assert cluster is not None
        return EventClusterOut(
            id=cluster.id, label=cluster.label, created_at=cluster.created_at,
            updated_at=cluster.updated_at,
            articles=[serialize_event_article(m.article) for m in cluster.memberships],
        )

    @app.delete("/api/clusters/{cluster_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_event_cluster_api(cluster_id: int, db: Session = Depends(get_db)) -> Response:
        cluster = db.get(EventCluster, cluster_id)
        if cluster is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        db.delete(cluster)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post("/api/clusters/{cluster_id}/compare", response_model=EventComparisonResponse)
    def compare_event_cluster_api(cluster_id: int, db: Session = Depends(get_db)) -> EventComparisonResponse | JSONResponse:
        cluster = db.execute(
            select(EventCluster).where(EventCluster.id == cluster_id).options(
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.outlet),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.claims),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.paragraphs),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.duplicate_record),
            )
        ).scalar_one_or_none()
        if cluster is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        try:
            outcome = compare_event_coverage(
                db,
                cluster,
                [membership.article for membership in cluster.memberships],
                active_model_client,
                retry_policy=active_retry_policy,
            )
        except EventComparisonPreconditionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ModelUnavailableError as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "ModelUnavailableError",
                    "detail": str(exc),
                    "attempts": get_retry_attempts(exc),
                },
            )
        except EventComparisonError as exc:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={"error": type(exc).__name__, "detail": str(exc)},
            )
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": f"Event comparison failed after {get_retry_attempts(exc)} attempt(s): {exc}",
                    "attempts": get_retry_attempts(exc),
                },
            )

        def citation_out(citation) -> ComparisonCitationOut:
            return ComparisonCitationOut(
                article_id=citation.article_id,
                canonical_article_id=citation.canonical_article_id,
                title=citation.title,
                outlet_name=citation.outlet_name,
                published_at=citation.published_at,
                paragraph_index=citation.paragraph_index,
                quote=citation.quote,
                claim_text=citation.claim_text,
            )

        return EventComparisonResponse(
            cluster_id=outcome.cluster_id,
            event_label=outcome.event_label,
            provider=outcome.provider,
            model=outcome.model,
            prompt_version=outcome.prompt_version,
            attempts=outcome.attempts,
            run_ids=outcome.run_ids,
            agreements=[EventComparisonPointOut(
                statement=point.statement,
                citations=[citation_out(citation) for citation in point.citations],
            ) for point in outcome.agreements],
            differences=[EventComparisonPointOut(
                statement=point.statement,
                citations=[citation_out(citation) for citation in point.citations],
            ) for point in outcome.differences],
            open_questions=[EventOpenQuestionOut(
                question=item.question,
                citations=[citation_out(citation) for citation in item.citations],
            ) for item in outcome.open_questions],
            coverage_gaps=[EventCoverageGapOut(
                topic=gap.topic,
                citations=[citation_out(citation) for citation in gap.citations],
                unmentioned_article_ids=gap.unmentioned_article_ids,
            ) for gap in outcome.coverage_gaps],
            rejected_item_count=outcome.rejected_item_count,
        )

    @app.post("/api/reports", response_model=ReportOut, status_code=status.HTTP_201_CREATED)
    def create_report_api(payload: ReportCreateRequest, db: Session = Depends(get_db)) -> ReportOut | JSONResponse:
        report_started = perf_counter()
        if len(set(payload.claim_ids)) != len(payload.claim_ids):
            raise HTTPException(status_code=422, detail="Select each claim only once.")
        cluster = db.execute(
            select(EventCluster).where(EventCluster.id == payload.event_cluster_id).options(
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.outlet),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.claims),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.paragraphs),
                selectinload(EventCluster.memberships)
                .selectinload(ArticleEventMembership.article).selectinload(Article.duplicate_record),
            )
        ).scalar_one_or_none()
        if cluster is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        articles = [membership.article for membership in cluster.memberships]
        claims_by_id = {
            claim.id: (article, claim)
            for article in articles
            for claim in article.claims
        }
        missing_claims = [claim_id for claim_id in payload.claim_ids if claim_id not in claims_by_id]
        if missing_claims:
            raise HTTPException(status_code=422, detail=f"Selected claims are not part of this event: {missing_claims}.")
        selected_claims = [claims_by_id[claim_id] for claim_id in payload.claim_ids]
        try:
            # This provider configuration does not include a verified price schedule,
            # and its adapter currently returns NULL cost metadata. Do not make an
            # unbounded paid call inside the report flow. Preserve the deterministic,
            # fully cited report sections and visibly truncate model-only comparison.
            comparison = None
            truncation_reason = (
                "Outlet comparison, open questions, and coverage-gap synthesis were omitted to protect the per-report "
                "cost cap: no verified per-token price schedule is configured for the active model. "
                "The separately available event comparison action can still be run manually."
            )
            elapsed_seconds = perf_counter() - report_started
            cost_control = {
                "budget_usd": app_settings.report_cost_cap_usd,
                "article_count": len(articles),
                "known_cost_usd": 0.0,
                "known_cost_complete": True,
                "truncated": True,
                "truncation_reason": truncation_reason,
                "elapsed_seconds": elapsed_seconds,
                "target_seconds": 90.0,
                "runtime_target_met": elapsed_seconds < 90.0,
                "model_run_ids": [],
            }
            content = assemble_report_content(
                cluster, articles, selected_claims, comparison, cost_control=cost_control
            )
        except EventComparisonPreconditionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ModelUnavailableError as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"error": "ModelUnavailableError", "detail": str(exc), "attempts": get_retry_attempts(exc)},
            )
        except EventComparisonError as exc:
            return JSONResponse(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                content={"error": type(exc).__name__, "detail": str(exc)},
            )
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": type(exc).__name__,
                    "detail": f"Report assembly failed after {get_retry_attempts(exc)} attempt(s): {exc}",
                    "attempts": get_retry_attempts(exc),
                },
            )

        cost_control["elapsed_seconds"] = perf_counter() - report_started
        cost_control["runtime_target_met"] = cost_control["elapsed_seconds"] < cost_control["target_seconds"]
        content["cost_control"] = cost_control
        report = Report(
            event_cluster_id=cluster.id,
            template=REPORT_TEMPLATE_VERSION,
            params_json=json.dumps(
                {"event_cluster_id": cluster.id, "claim_ids": payload.claim_ids},
                ensure_ascii=False,
            ),
            content_json=json.dumps(content, ensure_ascii=False),
        )
        db.add(report)
        db.flush()
        for ordinal, (article, claim) in enumerate(selected_claims):
            db.add(ReportItem(
                report_id=report.id,
                claim_id=claim.id,
                article_id=article.id,
                paragraph_index=claim.paragraph_index,
                ordinal=ordinal,
            ))
        db.commit()
        db.refresh(report)
        return _serialize_report(report)

    @app.get("/api/reports", response_model=list[ReportOut])
    def list_reports_api(db: Session = Depends(get_db)) -> list[ReportOut]:
        reports = db.scalars(select(Report).order_by(Report.id.desc()).limit(50)).all()
        return [_serialize_report(report) for report in reports]

    @app.get("/api/reports/{report_id}", response_model=ReportOut)
    def get_report_api(report_id: int, db: Session = Depends(get_db)) -> ReportOut:
        report = db.get(Report, report_id)
        if report is None:
            raise HTTPException(status_code=404, detail="Report not found.")
        return _serialize_report(report)

    def load_and_validate_report_content(db: Session, report: Report) -> dict:
        content = json.loads(report.content_json)
        try:
            validate_report_content(content)
        except EventComparisonPreconditionError as exc:
            raise HTTPException(status_code=409, detail=f"Saved report is not exportable: {exc}") from exc
        citations: list[dict] = []
        for section in ("situation", "what_happened"):
            citations.extend(item["citation"] for item in content[section])
        citations.extend(item["citation"] for item in content["claim_ledger"])
        for section in ("differences", "open_questions", "coverage_gaps"):
            for item in content[section]:
                citations.extend(item.get("citations", []))
        article_ids = {citation["article_id"] for citation in citations}
        articles_by_id = {
            article.id: article
            for article in db.scalars(
                select(Article).where(Article.id.in_(article_ids)).options(selectinload(Article.paragraphs))
            ).all()
        } if article_ids else {}
        for citation in citations:
            article = articles_by_id.get(citation["article_id"])
            paragraph = next(
                (item for item in article.paragraphs if item.index == citation["paragraph_index"]),
                None,
            ) if article is not None else None
            if paragraph is None or citation["quote"] not in paragraph.text:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Report citation failed verification for Article #{citation['article_id']}, "
                        f"paragraph {citation['paragraph_index'] + 1}. Reassemble the report from current claims."
                    ),
                )
        return content

    @app.get("/api/reports/{report_id}/export.pdf")
    def export_report_pdf_api(report_id: int, db: Session = Depends(get_db)) -> FileResponse:
        report = db.get(Report, report_id)
        if report is None:
            raise HTTPException(status_code=404, detail="Report not found.")
        content = load_and_validate_report_content(db, report)
        filename = f"news-brief-{report.id}.pdf"
        return FileResponse(
            content=render_report_pdf(content),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/reports/{report_id}/export.docx")
    def export_report_docx_api(report_id: int, db: Session = Depends(get_db)) -> FileResponse:
        report = db.get(Report, report_id)
        if report is None:
            raise HTTPException(status_code=404, detail="Report not found.")
        content = load_and_validate_report_content(db, report)
        filename = f"news-brief-{report.id}.docx"
        return FileResponse(
            content=render_report_docx(content),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/deduplication", response_model=DeduplicationResponse)
    def get_deduplication_status_api(db: Session = Depends(get_db)) -> DeduplicationResponse:
        all_articles = _list_all_articles_asc(db)
        exact_matches: list[DuplicateMatchOut] = []
        near_matches: list[DuplicateMatchOut] = []
        canonical_ids: list[int] = []
        invalid_articles: list[InvalidEmbeddingOut] = []
        statuses: set[str] = set()
        errors: list[str] = []

        for article in all_articles:
            rec = article.duplicate_record
            if rec is None:
                canonical_ids.append(article.id)
                statuses.add("not_checked")
                continue
            statuses.add(rec.near_dedup_status)
            if rec.duplicate_type == "exact":
                exact_matches.append(
                    DuplicateMatchOut(
                        article_id=article.id,
                        canonical_article_id=rec.canonical_article_id,
                        duplicate_type="exact",
                        similarity=rec.similarity if rec.similarity is not None else 1.0,
                    )
                )
            elif rec.duplicate_type == "near":
                near_matches.append(
                    DuplicateMatchOut(
                        article_id=article.id,
                        canonical_article_id=rec.canonical_article_id,
                        duplicate_type="near",
                        similarity=rec.similarity if rec.similarity is not None else 0.0,
                    )
                )
            elif rec.near_dedup_status == "error":
                invalid_articles.append(
                    InvalidEmbeddingOut(
                        article_id=article.id,
                        reason=rec.near_dedup_error or "Invalid embedding vector.",
                    )
                )
                if rec.near_dedup_error:
                    errors.append(rec.near_dedup_error)
            else:
                canonical_ids.append(article.id)
                if rec.near_dedup_error:
                    errors.append(rec.near_dedup_error)

        if "error" in statuses:
            overall_status = "error"
        elif "unavailable" in statuses:
            overall_status = "unavailable"
        elif "checked" in statuses:
            overall_status = "completed"
        else:
            overall_status = "not_checked"

        return DeduplicationResponse(
            exact_duplicates=exact_matches,
            near_duplicates=near_matches,
            canonical_article_ids=sorted(canonical_ids),
            near_dedup_status=overall_status,
            near_dedup_error=errors[0] if errors else None,
            invalid_articles=invalid_articles,
            run_ids=[],
            articles=[_serialize_article_duplicate_status(a) for a in all_articles],
        )

    @app.post("/api/deduplication/run", response_model=DeduplicationResponse)
    def run_deduplication_api(db: Session = Depends(get_db)) -> DeduplicationResponse:
        outcome = run_deduplication(
            db,
            embedding_client=active_embedding_client,
            retry_policy=active_retry_policy,
        )
        all_articles = _list_all_articles_asc(db)
        return DeduplicationResponse(
            exact_duplicates=[
                DuplicateMatchOut(
                    article_id=m.article_id,
                    canonical_article_id=m.canonical_article_id,
                    duplicate_type=m.duplicate_type,
                    similarity=m.similarity,
                )
                for m in outcome.exact_duplicates
            ],
            near_duplicates=[
                DuplicateMatchOut(
                    article_id=m.article_id,
                    canonical_article_id=m.canonical_article_id,
                    duplicate_type=m.duplicate_type,
                    similarity=m.similarity,
                )
                for m in outcome.near_duplicates
            ],
            canonical_article_ids=outcome.canonical_article_ids,
            near_dedup_status=outcome.near_dedup_status,
            near_dedup_error=outcome.near_dedup_error,
            invalid_articles=[
                InvalidEmbeddingOut(
                    article_id=rec.article_id,
                    reason=rec.reason,
                    attempts=rec.attempts,
                )
                for rec in outcome.invalid_articles
            ],
            run_ids=outcome.run_ids,
            articles=[_serialize_article_duplicate_status(a) for a in all_articles],
        )

    frontend_dir = app_settings.frontend_dist_dir
    if frontend_dir is not None and (frontend_dir / "index.html").is_file():
        resolved_frontend_dir = frontend_dir.resolve()
        frontend_index = resolved_frontend_dir / "index.html"

        @app.get("/{asset_path:path}", include_in_schema=False)
        def serve_frontend_asset(asset_path: str) -> Response:
            if asset_path == "api" or asset_path.startswith("api/") or asset_path == "health":
                raise HTTPException(status_code=404, detail="Not found.")
            requested_path = (resolved_frontend_dir / asset_path).resolve()
            if not requested_path.is_relative_to(resolved_frontend_dir):
                raise HTTPException(status_code=404, detail="Not found.")
            if requested_path.is_file():
                return StaticFileResponse(requested_path)
            return StaticFileResponse(frontend_index)

    @app.exception_handler(ModelUnavailableError)
    def _handle_model_unavailable(_request: Request, exc: ModelUnavailableError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"error": "ModelUnavailableError", "detail": str(exc)},
        )

    return app


app = create_app()
