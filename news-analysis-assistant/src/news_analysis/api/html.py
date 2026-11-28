"""Server-rendered HTML views for Step 1 article ingestion and summaries."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from news_analysis.api.schemas import RssIngestResponse
from news_analysis.core.config import ModelConfig
from news_analysis.db.models import Article, IngestionFailure
from news_analysis.pipeline.grounding import RejectedClaim
from news_analysis.pipeline.summary import decode_article_summary

_STYLES = """
:root {
  --bg: #f8f6f2;
  --surface: #ffffff;
  --ink: #18181b;
  --muted: #52525b;
  --border: #e4dfd5;
  --accent: #1d4ed8;
  --accent-hover: #1e40af;
  --ok-bg: #ecfdf5;
  --ok-ink: #065f46;
  --warn-bg: #fef2f2;
  --warn-border: #fecaca;
  --warn-ink: #991b1b;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--ink);
  line-height: 1.55;
}
header {
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 1rem 1.5rem;
}
.header-inner {
  max-width: 1040px;
  margin: 0 auto;
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 1rem;
  flex-wrap: wrap;
}
.brand {
  font-family: Georgia, "Times New Roman", serif;
  font-size: 1.35rem;
  font-weight: 700;
  color: var(--ink);
  text-decoration: none;
}
.meta-note {
  font-size: 0.85rem;
  color: var(--muted);
}
main {
  max-width: 1040px;
  margin: 1.75rem auto 3rem;
  padding: 0 1.5rem;
}
h1, h2, h3 {
  font-family: Georgia, "Times New Roman", serif;
  margin-top: 0;
  line-height: 1.25;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 1.25rem;
  margin-bottom: 2rem;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 1.25rem 1.5rem;
}
.alert-error {
  background: var(--warn-bg);
  border: 1px solid var(--warn-border);
  color: var(--warn-ink);
  border-radius: 6px;
  padding: 0.9rem 1.1rem;
  margin-bottom: 1.25rem;
}
.alert-error strong { display: block; margin-bottom: 0.25rem; }
label {
  display: block;
  font-size: 0.85rem;
  font-weight: 600;
  margin-bottom: 0.25rem;
  color: var(--ink);
}
input[type="text"], input[type="url"], input[type="file"], textarea {
  width: 100%;
  padding: 0.55rem 0.7rem;
  border: 1px solid #d4cfc4;
  border-radius: 4px;
  font: inherit;
  background: #fff;
  margin-bottom: 0.85rem;
}
textarea { min-height: 150px; resize: vertical; }
button {
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: 4px;
  padding: 0.6rem 1.05rem;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
}
button:hover { background: var(--accent-hover); }
.field-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.75rem;
}
.status {
  display: inline-block;
  font-size: 0.78rem;
  font-weight: 600;
  padding: 0.15rem 0.5rem;
  border-radius: 4px;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.status-summarized { background: var(--ok-bg); color: var(--ok-ink); }
.status-partial { background: var(--warn-bg); color: var(--warn-ink); }
.status-ingested { background: #f4f4f5; color: #3f3f46; }
.article-list { list-style: none; padding: 0; margin: 0; }
.article-list li {
  border-top: 1px solid var(--border);
  padding: 0.9rem 0;
}
.article-list li:first-child { border-top: none; padding-top: 0; }
.article-link {
  font-weight: 600;
  color: var(--accent);
  text-decoration: none;
}
.article-link:hover { text-decoration: underline; }
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.82rem;
  word-break: break-all;
}
.summary-list { padding-left: 1.25rem; margin: 0.5rem 0 0; }
.summary-list li { margin-bottom: 0.45rem; }
.paragraph-item {
  display: grid;
  grid-template-columns: 3.2rem 1fr;
  gap: 0.75rem;
  padding: 0.65rem 0;
  border-top: 1px solid var(--border);
}
.paragraph-item:first-child { border-top: none; }
.para-index {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.8rem;
  color: var(--muted);
  padding-top: 0.15rem;
}
.meta-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}
.meta-table th {
  text-align: left;
  width: 150px;
  color: var(--muted);
  font-weight: 600;
  padding: 0.35rem 0.5rem 0.35rem 0;
  vertical-align: top;
}
.meta-table td {
  padding: 0.35rem 0;
  vertical-align: top;
}
.claims-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
  margin-top: 0.75rem;
}
.claims-table th, .claims-table td {
  text-align: left;
  border-top: 1px solid var(--border);
  padding: 0.6rem 0.5rem;
  vertical-align: top;
}
.claims-table th {
  color: var(--muted);
  font-size: 0.8rem;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  border-top: none;
}
.btn-secondary {
  background: #fff;
  color: var(--warn-ink);
  border: 1px solid var(--warn-border);
  padding: 0.3rem 0.65rem;
  font-size: 0.82rem;
}
.btn-secondary:hover {
  background: var(--warn-bg);
}
.quote-block {
  font-family: Georgia, "Times New Roman", serif;
  color: #27272a;
}
.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  flex-wrap: wrap;
}
.header-actions {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.source-badge {
  display: inline-block;
  font-size: 0.76rem;
  font-weight: 600;
  padding: 0.16rem 0.5rem;
  border-radius: 4px;
  white-space: nowrap;
}
.source-sourced { background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; }
.source-partial { background: #fffbeb; color: #92400e; border: 1px solid #fde68a; }
.source-unsourced { background: #fef2f2; color: #991b1b; border: 1px solid #fecaca; }
.source-unclassified { background: #f4f4f5; color: #52525b; border: 1px solid #e4e4e7; }
"""


def _layout(title: str, model_config: ModelConfig, body_html: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escape(title)} — News Analysis Assistant</title>
  <style>{_STYLES}</style>
</head>
<body>
  <header>
    <div class="header-inner">
      <a class="brand" href="/">News Analysis Assistant</a>
      <span class="meta-note">
        Configured model: <span class="mono">{escape(model_config.provider)} / {escape(model_config.model)}</span>
      </span>
    </div>
  </header>
  <main>
    {body_html}
  </main>
</body>
</html>
"""


def _status_badge(status: str) -> str:
    safe_status = escape(status)
    css_class = {
        "summarized": "status-summarized",
        "partial": "status-partial",
    }.get(status, "status-ingested")
    return f'<span class="status {css_class}">{safe_status}</span>'


def _source_flag_badge(source_flag: str | None) -> str:
    if source_flag == "sourced":
        return '<span class="source-badge source-sourced">sourced</span>'
    if source_flag == "partially sourced":
        return '<span class="source-badge source-partial">partially sourced</span>'
    if source_flag == "unsourced":
        return '<span class="source-badge source-unsourced">unsourced</span>'
    if source_flag:
        return f'<span class="source-badge source-unclassified">{escape(source_flag)}</span>'
    return '<span class="source-badge source-unclassified">unclassified</span>'


def _duplicate_badge(article: Article) -> str:
    record = article.duplicate_record
    if record is None:
        return '<span class="source-badge source-unclassified">Canonical</span>'
    if record.duplicate_type == "exact":
        return (
            f'<span class="source-badge source-partial">'
            f"Exact duplicate of #{record.canonical_article_id}</span>"
        )
    if record.duplicate_type == "near":
        sim_str = f" ({record.similarity:.4f})" if record.similarity is not None else ""
        return (
            f'<span class="source-badge source-partial">'
            f"Near duplicate of #{record.canonical_article_id}{sim_str}</span>"
        )
    if record.near_dedup_status == "error":
        return '<span class="source-badge source-unsourced">Near-dedup error</span>'
    if record.near_dedup_status == "unavailable":
        return '<span class="source-badge source-unclassified">Canonical (near-dedup unavailable)</span>'
    if record.near_dedup_status == "incomplete":
        return '<span class="source-badge source-partial">Canonical (near-dedup incomplete)</span>'
    if record.near_dedup_status == "checked":
        return '<span class="source-badge source-sourced">Canonical</span>'
    return '<span class="source-badge source-unclassified">Canonical</span>'


def _rss_excerpt_badge(article: Article) -> str:
    prov = article.feed_provenance
    if prov is not None and prov.is_partial_excerpt:
        return '<span class="source-badge source-unsourced">Partial RSS Excerpt</span>'
    return ""


def _render_rss_report(rss_report: RssIngestResponse | None) -> str:
    if rss_report is None:
        return ""

    model_alert = ""
    if rss_report.model_error:
        model_alert = (
            '<div class="alert-error" role="alert" style="margin-top: 0.75rem;">'
            "<strong>Summary Model Unavailable</strong>"
            f"<div>{escape(rss_report.model_error)}</div>"
            '<div style="margin-top: 0.35rem;">'
            "All successfully ingested articles and paragraphs were preserved."
            "</div>"
            "</div>"
        )

    rows = []
    for item in rss_report.items:
        display_label = item.title or item.url or f"Feed item #{item.item_index}"
        if item.article_id is not None:
            title_cell = (
                f'<a class="article-link" href="/articles/{item.article_id}">'
                f"{escape(display_label)}</a>"
            )
        else:
            title_cell = escape(display_label)

        if item.outcome == "ingested":
            outcome_badge = '<span class="source-badge source-sourced">Ingested</span>'
        elif item.outcome == "partial_excerpt":
            outcome_badge = '<span class="source-badge source-partial">Partial RSS Excerpt</span>'
        else:
            outcome_badge = '<span class="source-badge source-unsourced">Failed</span>'

        meta_parts = []
        if item.author:
            meta_parts.append(f"By {item.author}")
        if item.published_at:
            meta_parts.append(item.published_at)
        meta_cell = escape(" · ".join(meta_parts)) if meta_parts else "—"

        detail_parts = []
        if item.error:
            detail_parts.append(f"Fetch/extract: {item.error}")
        if item.summary_error:
            detail_parts.append(f"Summary ({item.summary_status or 'error'}): {item.summary_error}")
        elif item.summary_status == "summarized":
            detail_parts.append("Summarized")
        detail_cell = escape(" | ".join(detail_parts)) if detail_parts else "—"

        rows.append(
            "<tr>"
            f'<td class="mono">[{item.item_index}]</td>'
            f"<td>{title_cell}</td>"
            f"<td>{outcome_badge}</td>"
            f'<td class="mono">{item.attempts}</td>'
            f"<td>{meta_cell}</td>"
            f"<td>{detail_cell}</td>"
            "</tr>"
        )

    feed_heading = escape(rss_report.feed_title or rss_report.feed_url)
    return (
        '<section class="card" style="margin-bottom: 1.25rem;" aria-labelledby="rss-report-heading">'
        '<h2 id="rss-report-heading">RSS Feed Ingestion Report</h2>'
        f'<div class="meta-note">Feed: <strong>{feed_heading}</strong> '
        f'(<span class="mono">{escape(rss_report.feed_url)}</span>)</div>'
        f'<div class="meta-note" style="margin-top: 0.35rem;">'
        f"{rss_report.total_items} item(s) processed: "
        f"{rss_report.ingested_count} full article(s) ingested · "
        f"{rss_report.partial_excerpt_count} partial RSS excerpt(s) · "
        f"{rss_report.failed_count} failed</div>"
        f"{model_alert}"
        '<table class="claims-table">'
        "<thead><tr><th>#</th><th>Item</th><th>Outcome</th><th>Attempts</th><th>Metadata</th><th>Details</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody>'
        "</table>"
        "</section>"
    )


def _render_ingestion_failures(failures: Sequence[IngestionFailure]) -> str:
    if not failures:
        return ""

    rows = []
    for rec in failures:
        rows.append(
            "<tr>"
            f'<td class="mono">#{rec.id}</td>'
            f'<td><span class="mono">{escape(rec.url)}</span></td>'
            f"<td>{_status_badge(rec.status)}</td>"
            f'<td class="mono">{escape(rec.ingest_mode)} / {escape(rec.stage)}</td>'
            f'<td class="mono">{rec.attempts}</td>'
            f'<td style="color: var(--warn-ink);">{escape(rec.error_message)}</td>'
            "</tr>"
        )
    return (
        '<section class="card" style="margin-top: 1.25rem;" aria-labelledby="failures-heading">'
        f'<h2 id="failures-heading">Failed / Partial URL Fetches ({len(failures)})</h2>'
        '<table class="claims-table">'
        "<thead><tr><th>ID</th><th>Submitted URL</th><th>Status</th><th>Stage</th><th>Attempts</th><th>Error</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody>'
        "</table>"
        "</section>"
    )


def render_home_page(
    *,
    articles: Sequence[Article],
    model_config: ModelConfig,
    error_message: str | None = None,
    dedup_notice: str | None = None,
    dedup_error: str | None = None,
    rss_report: RssIngestResponse | None = None,
    ingestion_failures: Sequence[IngestionFailure] = (),
) -> str:
    """Render the home page with URL, RSS feed, PDF upload, and manual paste ingestion forms."""
    error_block = ""
    if error_message:
        error_block = (
            '<div class="alert-error" role="alert">'
            "<strong>Ingestion Error</strong>"
            f"{escape(error_message)}"
            "</div>"
        )

    dedup_block = ""
    if dedup_error:
        dedup_block += (
            '<div class="alert-error" role="alert">'
            "<strong>Near-Duplicate Detection Unavailable / Error</strong>"
            f"{escape(dedup_error)}"
            "</div>"
        )
    if dedup_notice:
        dedup_block += (
            '<div class="card" role="status" style="margin-bottom: 1.25rem; background: var(--ok-bg); color: var(--ok-ink); border-color: #a7f3d0;">'
            f"<strong>Duplicate Detection</strong><div>{escape(dedup_notice)}</div>"
            "</div>"
        )

    if articles:
        items = []
        for article in articles:
            display_title = article.title or article.url or f"Article #{article.id}"
            outlet = article.outlet.name if article.outlet else "Unspecified outlet"
            para_count = len(article.paragraphs)
            rec = article.duplicate_record
            err_line = ""
            if article.error_message:
                err_line = (
                    f'<div class="meta-note" style="color: var(--warn-ink); margin-top: 0.25rem;">'
                    f"Failure surfaced: {escape(article.error_message)}</div>"
                )
            dup_err_line = ""
            if rec is not None and rec.near_dedup_error:
                dup_err_line = (
                    f'<div class="meta-note" style="color: var(--warn-ink); margin-top: 0.25rem;">'
                    f"Near-dedup status ({escape(rec.near_dedup_status)}): {escape(rec.near_dedup_error)}</div>"
                )
            canonical_note = ""
            if rec is not None and rec.duplicate_type in {"exact", "near"}:
                canonical_note = (
                    f' · canonical <a class="article-link" href="/articles/{rec.canonical_article_id}">'
                    f"#{rec.canonical_article_id}</a>"
                )
            file_note = ""
            if article.upload_provenance is not None:
                file_note = f' · file <span class="mono">{escape(article.upload_provenance.source_filename)}</span>'
            feed_note = ""
            if article.feed_provenance is not None:
                feed_note = f' · feed <span class="mono">{escape(article.feed_provenance.feed_url)}</span>'
            excerpt_badge = _rss_excerpt_badge(article)
            excerpt_suffix = f" {excerpt_badge}" if excerpt_badge else ""
            items.append(
                "<li>"
                f'<div><a class="article-link" href="/articles/{article.id}">{escape(display_title)}</a> '
                f"{_status_badge(article.status)} {_duplicate_badge(article)}{excerpt_suffix}</div>"
                f'<div class="meta-note">{escape(outlet)} · {escape(article.ingest_mode)} · '
                f"{para_count} paragraph(s) · hash <span class=\"mono\">{escape(article.content_hash[:12])}</span>"
                f"{file_note}{feed_note}{canonical_note}</div>"
                f"{err_line}"
                f"{dup_err_line}"
                "</li>"
            )
        articles_html = f'<ul class="article-list">{"".join(items)}</ul>'
    else:
        articles_html = '<p class="meta-note">No articles ingested yet. Fetch a URL, ingest an RSS feed, upload a PDF, or paste article text above.</p>'

    rss_report_block = _render_rss_report(rss_report)

    failures_html = _render_ingestion_failures(ingestion_failures)

    body = f"""
    {error_block}
    {dedup_block}
    {rss_report_block}
    <div class="grid">
      <section class="card" aria-labelledby="url-ingest-heading">
        <h2 id="url-ingest-heading">Ingest from Article URL</h2>
        <form method="post" action="/ingest/url">
          <label for="url-input">Article URL</label>
          <input id="url-input" name="url" type="url" required placeholder="https://example.com/news/story" />
          <label for="url-outlet">Outlet Name (optional)</label>
          <input id="url-outlet" name="outlet_name" type="text" placeholder="Example News" />
          <button type="submit">Fetch &amp; Summarize</button>
        </form>
      </section>

      <section class="card" aria-labelledby="rss-ingest-heading">
        <h2 id="rss-ingest-heading">Ingest from RSS Feed</h2>
        <form method="post" action="/ingest/rss">
          <label for="rss-feed-url">RSS / Atom Feed URL</label>
          <input id="rss-feed-url" name="feed_url" type="url" required placeholder="https://example.com/rss.xml" />
          <label for="rss-outlet">Outlet Name (optional)</label>
          <input id="rss-outlet" name="outlet_name" type="text" placeholder="Defaults to feed title if present" />
          <button type="submit">Fetch RSS Feed</button>
        </form>
      </section>

      <section class="card" aria-labelledby="pdf-ingest-heading">
        <h2 id="pdf-ingest-heading">Upload Text-Based PDF</h2>
        <form method="post" action="/ingest/pdf" enctype="multipart/form-data">
          <label for="pdf-file">PDF Document (text-based; OCR not enabled)</label>
          <input id="pdf-file" name="file" type="file" accept=".pdf,application/pdf" required />
          <label for="pdf-title">Headline / Title (optional)</label>
          <input id="pdf-title" name="title" type="text" placeholder="Defaults to PDF metadata if present" />
          <div class="field-row">
            <div>
              <label for="pdf-outlet">Outlet (optional)</label>
              <input id="pdf-outlet" name="outlet_name" type="text" placeholder="Outlet name" />
            </div>
            <div>
              <label for="pdf-author">Author (optional)</label>
              <input id="pdf-author" name="author" type="text" placeholder="Reporter name" />
            </div>
          </div>
          <label for="pdf-published">Published Date (optional)</label>
          <input id="pdf-published" name="published_at" type="text" placeholder="2026-11-24" />
          <button type="submit">Upload PDF &amp; Summarize</button>
        </form>
      </section>

      <section class="card" aria-labelledby="manual-ingest-heading">
        <h2 id="manual-ingest-heading">Paste Article Text</h2>
        <form method="post" action="/ingest/manual">
          <label for="manual-title">Headline / Title (optional)</label>
          <input id="manual-title" name="title" type="text" placeholder="Article headline" />
          <div class="field-row">
            <div>
              <label for="manual-outlet">Outlet (optional)</label>
              <input id="manual-outlet" name="outlet_name" type="text" placeholder="Outlet name" />
            </div>
            <div>
              <label for="manual-author">Author (optional)</label>
              <input id="manual-author" name="author" type="text" placeholder="Reporter name" />
            </div>
          </div>
          <div class="field-row">
            <div>
              <label for="manual-published">Published Date (optional)</label>
              <input id="manual-published" name="published_at" type="text" placeholder="2026-11-24" />
            </div>
            <div>
              <label for="manual-url">Source URL (optional)</label>
              <input id="manual-url" name="url" type="url" placeholder="https://..." />
            </div>
          </div>
          <label for="manual-text">Article Body</label>
          <textarea id="manual-text" name="raw_text" required placeholder="Paste the full article text here..."></textarea>
          <button type="submit">Ingest &amp; Summarize</button>
        </form>
      </section>
    </div>

    <section class="card" aria-labelledby="recent-articles-heading">
      <div class="section-header" style="margin-bottom: 0.9rem;">
        <h2 id="recent-articles-heading" style="margin-bottom: 0;">Ingested Articles</h2>
        <form method="post" action="/deduplication/run" style="margin: 0;">
          <button type="submit">Run Duplicate Detection</button>
        </form>
      </div>
      {articles_html}
    </section>
    {failures_html}
    """
    return _layout("Home", model_config, body)


def render_article_page(
    *,
    article: Article,
    model_config: ModelConfig,
    claim_error: str | None = None,
    classification_error: str | None = None,
    rejected_claims: Sequence[RejectedClaim] | None = None,
) -> str:
    """Render an ingested article's metadata, summary, claims review, and indexed paragraphs."""
    display_title = article.title or article.url or f"Article #{article.id}"
    bullets = decode_article_summary(article)

    error_block = ""
    if article.error_message:
        error_block = (
            '<div class="alert-error" role="alert">'
            "<strong>Summary Unavailable / Partial Article</strong>"
            f"<div>{escape(article.error_message)}</div>"
            '<div style="margin-top: 0.65rem;">'
            "The article text and indexed paragraphs were saved below without data loss."
            "</div>"
            f'<form method="post" action="/articles/{article.id}/summarize" style="margin-top: 0.75rem;">'
            '<button type="submit">Retry Summary</button>'
            "</form>"
            "</div>"
        )

    if bullets:
        bullet_items = "".join(f"<li>{escape(b)}</li>" for b in bullets)
        prompt_ver = escape(article.summary_prompt_version or "")
        summary_html = (
            '<section class="card" style="margin-bottom: 1.25rem;" aria-labelledby="summary-heading">'
            '<h2 id="summary-heading">Three-Bullet Summary</h2>'
            f'<ul class="summary-list">{bullet_items}</ul>'
            f'<p class="meta-note" style="margin-bottom: 0;">Prompt version: <span class="mono">{prompt_ver}</span></p>'
            "</section>"
        )
    else:
        summary_html = ""

    claim_error_block = ""
    if claim_error:
        claim_error_block = (
            '<div class="alert-error" role="alert" style="margin-top: 0.9rem;">'
            "<strong>Claim Extraction Error</strong>"
            f"<div>{escape(claim_error)}</div>"
            '<div style="margin-top: 0.45rem;">'
            "Stored article text, paragraphs, and previously accepted claims were preserved."
            "</div>"
            "</div>"
        )

    classification_error_block = ""
    if classification_error:
        classification_error_block = (
            '<div class="alert-error" role="alert" style="margin-top: 0.9rem;">'
            "<strong>Claim Classification Error</strong>"
            f"<div>{escape(classification_error)}</div>"
            '<div style="margin-top: 0.45rem;">'
            "No claims were partially updated; stored claims, quotes, and paragraphs were preserved."
            "</div>"
            "</div>"
        )

    sorted_claims = sorted(article.claims, key=lambda c: (c.paragraph_index, c.id))
    if sorted_claims:
        claim_rows = "".join(
            "<tr>"
            f'<td class="mono">[{c.paragraph_index}]</td>'
            f'<td class="quote-block">&ldquo;{escape(c.quote)}&rdquo;</td>'
            f"<td>{escape(c.claim_text)}</td>"
            f"<td>{_source_flag_badge(c.source_flag)}</td>"
            "<td>"
            f'<form method="post" action="/articles/{article.id}/claims/{c.id}/delete">'
            f'<button type="submit" class="btn-secondary" aria-label="Remove claim {c.id}">Remove</button>'
            "</form>"
            "</td>"
            "</tr>"
            for c in sorted_claims
        )
        accepted_claims_html = (
            '<table class="claims-table">'
            "<thead><tr><th>Paragraph</th><th>Verbatim Quote</th><th>Claim</th><th>Sourcing</th><th>Review</th></tr></thead>"
            f"<tbody>{claim_rows}</tbody>"
            "</table>"
        )
    else:
        accepted_claims_html = (
            '<p class="meta-note" style="margin-top: 0.75rem;">'
            "No accepted grounded claims stored yet. Run claim extraction to populate the ledger."
            "</p>"
        )

    rejected_html = ""
    if rejected_claims:
        rejected_rows = "".join(
            "<tr>"
            f'<td class="mono">{escape(str(r.paragraph_index))}</td>'
            f'<td class="mono">{escape(repr(r.quote))}</td>'
            f"<td>{escape(str(r.claim_text))}</td>"
            f'<td style="color: var(--warn-ink);">{escape(r.reason)}</td>'
            "</tr>"
            for r in rejected_claims
        )
        rejected_html = (
            '<div class="alert-error" role="status" style="margin-top: 1rem; margin-bottom: 0;">'
            f"<strong>Rejected by Grounding Gate ({len(rejected_claims)}) — Not Persisted</strong>"
            '<table class="claims-table" style="margin-top: 0.5rem;">'
            "<thead><tr><th>Paragraph</th><th>Supplied Quote</th><th>Claim</th><th>Rejection Reason</th></tr></thead>"
            f"<tbody>{rejected_rows}</tbody>"
            "</table>"
            "</div>"
        )

    claims_section_html = (
        '<section class="card" style="margin-bottom: 1.25rem;" aria-labelledby="claims-heading">'
        '<div class="section-header">'
        f'<h2 id="claims-heading" style="margin-bottom: 0;">Grounded Claims ({len(sorted_claims)})</h2>'
        '<div class="header-actions">'
        f'<form method="post" action="/articles/{article.id}/claims/extract" style="margin: 0;">'
        '<button type="submit">Extract Claims</button>'
        "</form>"
        f'<form method="post" action="/articles/{article.id}/claims/classify" style="margin: 0;">'
        '<button type="submit">Classify Claims</button>'
        "</form>"
        "</div>"
        "</div>"
        f"{claim_error_block}"
        f"{classification_error_block}"
        f"{accepted_claims_html}"
        f"{rejected_html}"
        "</section>"
    )

    outlet_name = article.outlet.name if article.outlet else "—"
    url_cell = (
        f'<a href="{escape(article.url)}" rel="noopener noreferrer">{escape(article.url)}</a>'
        if article.url and article.url.startswith(("http://", "https://"))
        else escape(article.url or "—")
    )

    paragraphs_html = "".join(
        '<div class="paragraph-item">'
        f'<div class="para-index">[{p.index}]</div>'
        f"<div>{escape(p.text)}</div>"
        "</div>"
        for p in article.paragraphs
    )

    rec = article.duplicate_record
    canonical_id = rec.canonical_article_id if rec is not None else article.id
    dup_type_label = (
        f"{rec.duplicate_type} duplicate"
        if rec is not None and rec.duplicate_type
        else "canonical (non-duplicate)"
    )
    near_status_label = rec.near_dedup_status if rec is not None else "not_checked"
    similarity_label = (
        f"{rec.similarity:.4f}" if rec is not None and rec.similarity is not None else "—"
    )
    canonical_cell = (
        f'<a class="article-link" href="/articles/{canonical_id}">Article #{canonical_id}</a>'
        if canonical_id != article.id
        else f"Article #{article.id} (self)"
    )
    dedup_alert_html = ""
    if rec is not None and rec.near_dedup_error:
        dedup_alert_html = (
            '<div class="alert-error" role="alert">'
            f"<strong>Near-Duplicate Detection Status: {escape(rec.near_dedup_status)}</strong>"
            f"<div>{escape(rec.near_dedup_error)}</div>"
            "</div>"
        )

    feed_prov = article.feed_provenance
    partial_rss_banner = ""
    if feed_prov is not None and feed_prov.is_partial_excerpt:
        fetch_err_html = (
            f"<div>Fetch/extraction failure: {escape(feed_prov.fetch_error)}</div>"
            if feed_prov.fetch_error
            else ""
        )
        partial_rss_banner = (
            '<div class="alert-error" role="alert">'
            "<strong>Partial RSS Excerpt — Not the Full Article</strong>"
            "<div>Full article fetch or extraction failed; only the excerpt supplied by the RSS feed is stored below.</div>"
            f"{fetch_err_html}"
            "</div>"
        )

    feed_url_cell = (
        f'<a href="{escape(feed_prov.feed_url)}" rel="noopener noreferrer">{escape(feed_prov.feed_url)}</a>'
        if feed_prov is not None and feed_prov.feed_url.startswith(("http://", "https://"))
        else escape(feed_prov.feed_url if feed_prov is not None else "—")
    )
    feed_title_cell = escape(feed_prov.feed_title or "—") if feed_prov is not None else "—"
    rss_excerpt_cell = (
        "Yes (partial RSS excerpt)"
        if feed_prov is not None and feed_prov.is_partial_excerpt
        else ("No" if feed_prov is not None else "—")
    )
    excerpt_badge = _rss_excerpt_badge(article)
    excerpt_suffix = f" {excerpt_badge}" if excerpt_badge else ""

    sorted_runs = sorted(article.runs, key=lambda r: r.id)
    runs_section_html = ""
    if sorted_runs:
        run_rows = "".join(
            "<tr>"
            f'<td class="mono">#{r.id}</td>'
            f'<td class="mono">{escape(r.prompt_version)}</td>'
            f'<td class="mono">{escape(r.provider)} / {escape(r.model)}</td>'
            f"<td>{_status_badge('summarized' if r.status == 'succeeded' else 'partial')}</td>"
            f'<td class="mono">{escape(str(r.tokens) if r.tokens is not None else "—")}</td>'
            f"<td>{escape(r.error_message or '—')}</td>"
            "</tr>"
            for r in sorted_runs
        )
        runs_section_html = (
            '<section class="card" style="margin-bottom: 1.25rem;" aria-labelledby="runs-heading">'
            f'<h2 id="runs-heading">Model Run Attempts ({len(sorted_runs)})</h2>'
            '<table class="claims-table">'
            "<thead><tr><th>Run</th><th>Operation</th><th>Provider / Model</th><th>Status</th><th>Tokens</th><th>Error</th></tr></thead>"
            f"<tbody>{run_rows}</tbody>"
            "</table>"
            "</section>"
        )

    body = f"""
    <p><a class="article-link" href="/">&larr; Back to Ingestion</a></p>
    <h1>{escape(display_title)} {_status_badge(article.status)} {_duplicate_badge(article)}{excerpt_suffix}</h1>
    {partial_rss_banner}
    {error_block}
    {dedup_alert_html}
    {summary_html}
    {claims_section_html}
    <section class="card" style="margin-bottom: 1.25rem;" aria-labelledby="metadata-heading">
      <h2 id="metadata-heading">Article Metadata &amp; Duplicate Status</h2>
      <table class="meta-table">
        <tr><th>Outlet</th><td>{escape(outlet_name)}</td></tr>
        <tr><th>Ingest Mode</th><td>{escape(article.ingest_mode)}</td></tr>
        <tr><th>URL</th><td>{url_cell}</td></tr>
        <tr><th>RSS Feed URL</th><td>{feed_url_cell}</td></tr>
        <tr><th>RSS Feed Title</th><td>{feed_title_cell}</td></tr>
        <tr><th>RSS Excerpt Only</th><td>{rss_excerpt_cell}</td></tr>
        <tr><th>Source File</th><td class="mono">{escape(article.upload_provenance.source_filename if article.upload_provenance else "—")}</td></tr>
        <tr><th>PDF Pages</th><td class="mono">{escape(str(article.upload_provenance.page_count) if article.upload_provenance and article.upload_provenance.page_count is not None else "—")}</td></tr>
        <tr><th>Author</th><td>{escape(article.author or "—")}</td></tr>
        <tr><th>Published</th><td>{escape(article.published_at or "—")}</td></tr>
        <tr><th>Language</th><td>{escape(article.language or "—")}</td></tr>
        <tr><th>Content Hash</th><td class="mono">{escape(article.content_hash)}</td></tr>
        <tr><th>Raw HTML Hash</th><td class="mono">{escape(article.raw_html_hash or "—")}</td></tr>
        <tr><th>Raw File Hash</th><td class="mono">{escape(article.upload_provenance.raw_file_hash if article.upload_provenance else "—")}</td></tr>
        <tr><th>Duplicate Status</th><td>{escape(dup_type_label)}</td></tr>
        <tr><th>Canonical Article</th><td>{canonical_cell}</td></tr>
        <tr><th>Similarity</th><td class="mono">{escape(similarity_label)}</td></tr>
        <tr><th>Near-Dedup Check</th><td class="mono">{escape(near_status_label)}</td></tr>
      </table>
    </section>

    {runs_section_html}

    <section class="card" aria-labelledby="paragraphs-heading">
      <h2 id="paragraphs-heading">Stored Paragraphs ({len(article.paragraphs)})</h2>
      {paragraphs_html}
    </section>
    """
    return _layout(display_title, model_config, body)
