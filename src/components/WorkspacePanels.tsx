import { useMemo, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  BadgeCheck,
  BookOpenCheck,
  Gauge,
  FileDown,
  FilePlus2,
  Network,
  RefreshCw,
  Sparkles,
  TriangleAlert,
} from "lucide-react";
import { api, type Article, type DeduplicationStatus, type EventClustersResponse, type Health, type IngestionFailure, type Report } from "../api";
import { ArticleList } from "./ArticleList";
import type { WorkspaceSection } from "./Sidebar";

type OverviewProps = {
  articles: Article[];
  failures: IngestionFailure[];
  dedupe: DeduplicationStatus | null;
  health: Health | null;
  onSelectArticle: (article: Article) => void;
  onNavigate: (section: WorkspaceSection) => void;
  onAddArticles: () => void;
};

export function OverviewPanel({ articles, failures, dedupe, health, onSelectArticle, onNavigate, onAddArticles }: OverviewProps) {
  const claims = articles.reduce((sum, article) => sum + article.claims.length, 0);
  const canonical = articles.filter((article) => !article.is_duplicate).length;
  const outletCount = new Set(articles.map((article) => article.outlet_name || article.outlet_domain).filter(Boolean)).size;

  return (
    <div className="page-stack">
      <section className="welcome-banner">
        <div className="welcome-copy"><div className="eyebrow">NEWS ANALYSIS WORKSPACE</div><h1>Read the story<br /><em>between the stories.</em></h1><p>Compare coverage, review sourced claims, and build a cited report.</p><button className="button button-primary" onClick={onAddArticles}>Start an analysis <ArrowRight size={16} /></button></div>
        <div className="welcome-artwork" aria-hidden="true"><img className="welcome-artwork-photo" src="/images/fieldnotes-overview-newspaper.png" alt="" /><img className="welcome-artwork-mark" src="/images/fieldnotes-feather-logo.png" alt="" /></div>
      </section>

      <div className="stats-grid stats-grid-three">
        <div className="stat-card"><div className="stat-label"><span>ARTICLES IN WORKSPACE</span><span className="stat-icon"><BookOpenCheck size={16} /></span></div><strong>{articles.length}</strong><small>{canonical} canonical · {outletCount} outlets</small></div>
        <div className="stat-card"><div className="stat-label"><span>CLAIMS TO REVIEW</span><span className="stat-icon stat-icon-blue"><BadgeCheck size={16} /></span></div><strong>{claims}</strong><small>Every saved claim is paragraph-grounded</small></div>
        <div className="stat-card"><div className="stat-label"><span>INGESTION ISSUES</span><span className="stat-icon stat-icon-amber"><TriangleAlert size={16} /></span></div><strong>{failures.length}</strong><small>{failures.length ? "Visible failures retained for review" : "No retained ingestion failures"}</small></div>
      </div>

      <div className="overview-grid">
        <section className="overview-main"><div className="section-heading"><div><p className="eyebrow">RECENT COVERAGE</p><h2>In the workspace</h2></div><button className="text-button" onClick={() => onNavigate("sources")}>View all <ArrowRight size={14} /></button></div><ArticleList articles={articles.slice(0, 5)} onSelect={onSelectArticle} compact />
          {failures.length > 0 && <div className="panel-card failure-card"><div className="failure-heading"><div><p className="eyebrow">RECENT FAILURES</p><h3>Ingestion activity</h3></div><button className="text-button" onClick={() => onNavigate("sources")}>Review <ArrowRight size={14} /></button></div>{failures.slice(0, 3).map((failure) => <div className="failure-row" key={failure.id}><span className="failure-stage">{failure.stage}</span><span className="failure-url">{failure.url}</span><span className="failure-attempts">{failure.attempts} attempts</span></div>)}</div>}
        </section>

        <aside className="overview-side">
          <section className="panel-card readiness-card"><div className="side-card-heading"><div className="card-icon gate-icon"><BookOpenCheck size={17} /></div><div><p className="eyebrow">SOURCE CHECK</p><h3>Grounded claims</h3></div></div><p className="gate-explainer">Saved claims keep an exact quote and paragraph reference. Review them in the claim ledger before using them in a report.</p><button className="outline-full-button" onClick={() => onNavigate("claims")}>Review claim ledger <ArrowRight size={14} /></button></section>
          <section className="panel-card model-card"><div className="side-card-heading"><div className="card-icon model-icon"><Gauge size={16} /></div><div><p className="eyebrow">MODEL ROUTING</p><h3>Configured model</h3></div></div><div className="model-name">{health?.model || "Configuration unavailable"}</div><div className="model-meta"><span>{health?.provider || "No API connection"}</span><span className="model-dot" /> <span>{health?.model_available ? "Model ready" : "Model unavailable"}</span></div><p className="model-note">{health?.model_available ? "Model-backed actions are ready." : "Model-backed actions are disabled until a provider adapter and credentials are configured."}</p></section>
          <section className="mini-dedupe-card"><div className="mini-dedupe-icon"><Network size={17} /></div><div><strong>{dedupe?.exact_duplicates.length ?? 0} exact copies</strong><span>Deduplication status</span></div><button className="icon-button" onClick={() => onNavigate("dedupe")} aria-label="View duplicate status"><ArrowUpRight size={17} /></button></section>
        </aside>
      </div>
    </div>
  );
}

type ClaimsPanelProps = { articles: Article[]; onSelectArticle: (article: Article) => void };

export function ClaimsPanel({ articles, onSelectArticle }: ClaimsPanelProps) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const claims = useMemo(() => articles.flatMap((article) => article.claims.map((claim) => ({ article, claim })))
    .filter(({ article, claim }) => {
      const matchesFilter = filter === "all" || (filter === "unclassified" ? !claim.source_flag : claim.source_flag === filter);
      const searchText = `${claim.claim_text} ${claim.quote} ${article.title ?? ""} ${article.outlet_name ?? ""}`.toLowerCase();
      return matchesFilter && (!query.trim() || searchText.includes(query.trim().toLowerCase()));
    }), [articles, filter, query]);

  return <div className="page-stack"><div className="page-intro"><div><p className="eyebrow">HUMAN REVIEW</p><h1>Claim ledger</h1><p>Inspect the exact quote and paragraph for every extracted claim. Remove claims that don’t belong in your analysis.</p></div><div className="large-count"><strong>{claims.length}</strong><span>grounded claims</span></div></div>
    <section className="panel-card claims-table-card"><div className="claims-toolbar"><div className="search-box"><span className="sr-only">Search claim text</span><input aria-label="Search claims" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search claims, quotes, outlets…" /></div><select aria-label="Filter claims by sourcing" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All labels</option><option value="sourced">Sourced</option><option value="partially sourced">Partially sourced</option><option value="unsourced">Unsourced</option><option value="unclassified">Unclassified</option></select></div>
      {claims.length === 0 ? <div className="empty-state"><div className="empty-glyph">✓</div><strong>No claims match this view</strong><p>Extract grounded claims from an article to start your review.</p></div> : <div className="claims-table-wrap"><table className="claims-table"><thead><tr><th>CLAIM</th><th>SOURCE QUOTE</th><th>ARTICLE</th><th>LABEL</th></tr></thead><tbody>{claims.map(({ article, claim }) => <tr key={`${article.id}-${claim.id}`}><td><button className="claim-link" onClick={() => onSelectArticle(article)}>{claim.claim_text}</button></td><td><blockquote>“{claim.quote}”<small>Paragraph {claim.paragraph_index + 1}</small></blockquote></td><td><button className="outlet-link" onClick={() => onSelectArticle(article)}>{article.outlet_name || article.ingest_mode.toUpperCase()}<small>{article.title || `Article ${article.id}`}</small></button></td><td><span className={`source-badge ${claim.source_flag ? `source-${claim.source_flag.replaceAll(" ", "-")}` : "source-unclassified"}`}>{claim.source_flag || "unclassified"}</span></td></tr>)}</tbody></table></div>}
    </section></div>;
}

type DedupProps = { articles: Article[]; status: DeduplicationStatus | null; busy: boolean; onRun: () => void };

export function DeduplicationPanel({ articles, status, busy, onRun }: DedupProps) {
  const byId = useMemo(() => new Map(articles.map((article) => [article.id, article])), [articles]);
  const relationRows = [...(status?.exact_duplicates ?? []), ...(status?.near_duplicates ?? [])];
  return <div className="page-stack"><div className="page-intro"><div><p className="eyebrow">SOURCE HYGIENE</p><h1>Duplicate coverage</h1><p>Syndicated copies stay visible but aren’t counted as independent sources.</p></div><button className="button button-primary" onClick={onRun} disabled={busy || articles.length < 2}>{busy ? <span className="spinner" /> : <RefreshCw size={15} />} Check for duplicates</button></div>
    <div className="stats-grid stats-grid-three"><div className="stat-card"><div className="stat-label"><span>EXACT COPIES</span><span className="stat-icon"><CopyIcon /></span></div><strong>{status?.exact_duplicates.length ?? 0}</strong><small>Matched by content hash</small></div><div className="stat-card"><div className="stat-label"><span>NEAR COPIES</span><span className="stat-icon stat-icon-blue"><Network size={16} /></span></div><strong>{status?.near_duplicates.length ?? 0}</strong><small>Embedding similarity above 0.95</small></div><div className="stat-card"><div className="stat-label"><span>EMBEDDING CHECK</span><span className="stat-icon stat-icon-amber"><TriangleAlert size={16} /></span></div><strong className="status-word">{status?.near_dedup_status || "not checked"}</strong><small>{status?.near_dedup_error || "Exact matching remains available without embeddings."}</small></div></div>
    <section className="panel-card dedupe-list-card"><div className="section-heading"><div><p className="eyebrow">CANONICAL SOURCES</p><h2>Coverage relationships</h2></div><span className="count-pill">{relationRows.length} matches</span></div>{relationRows.length === 0 ? <div className="empty-state"><div className="empty-glyph"><Network size={22} /></div><strong>No duplicate relationships recorded</strong><p>Run a check to refresh exact and near-duplicate status across your articles.</p></div> : <div className="relation-list">{relationRows.map((match) => { const duplicate = byId.get(match.article_id); const canonical = byId.get(match.canonical_article_id); return <div className="relation-row" key={`${match.article_id}-${match.canonical_article_id}`}><div className={`relation-kind ${match.duplicate_type}`}>{match.duplicate_type === "exact" ? "EXACT" : "NEAR"}</div><div className="relation-source"><span className="relation-role">DUPLICATE COPY</span><strong>{duplicate?.title || `Article ${match.article_id}`}</strong><small>{duplicate?.outlet_name || duplicate?.url || "Source unavailable"}</small></div><ArrowRight size={18} className="relation-arrow" /><div className="relation-source canonical"><span className="relation-role">CANONICAL SOURCE</span><strong>{canonical?.title || `Article ${match.canonical_article_id}`}</strong><small>{canonical?.outlet_name || canonical?.url || "Source unavailable"}</small></div><span className="similarity-score">{(match.similarity * 100).toFixed(1)}%</span></div>; })}</div>}</section>
  </div>;
}

function CopyIcon() { return <span className="copy-icon">↗</span>; }

type ReportPanelProps = {
  articles: Article[];
  events: EventClustersResponse | null;
  reports: Report[];
  selectedReport: Report | null;
  busy: boolean;
  onCreate: (eventId: number, claimIds: number[]) => void;
  onSelectReport: (report: Report) => void;
  onOpenArticle: (id: number) => void;
};

export function ReportPanel({ articles, events, reports, selectedReport, busy, onCreate, onSelectReport, onOpenArticle }: ReportPanelProps) {
  const [eventId, setEventId] = useState<number | null>(null);
  const [selectedByEvent, setSelectedByEvent] = useState<Record<number, number[]>>({});
  const currentEventId = eventId ?? events?.clusters[0]?.id ?? null;
  const event = events?.clusters.find((item) => item.id === currentEventId) ?? null;
  const eventArticles = event ? articles.filter((article) => event.articles.some((member) => member.id === article.id)) : [];
  const claims = eventArticles.flatMap((article) => article.claims.map((claim) => ({ article, claim })));
  const selectedClaimIds = currentEventId === null ? [] : (selectedByEvent[currentEventId] ?? []);
  const canonicalSources = new Set(claims.filter(({ claim }) => selectedClaimIds.includes(claim.id)).map(({ article }) => article.canonical_article_id ?? article.id));
  const canBuild = selectedClaimIds.length >= 5 && canonicalSources.size >= 2 && !busy;
  const toggleClaim = (claimId: number) => {
    if (currentEventId === null) return;
    setSelectedByEvent((state) => {
      const current = state[currentEventId] ?? [];
      return { ...state, [currentEventId]: current.includes(claimId) ? current.filter((id) => id !== claimId) : [...current, claimId] };
    });
  };

  return <div className="page-stack"><div className="page-intro"><div><p className="eyebrow">CITED BRIEFING</p><h1>Briefing report</h1><p>Select at least five grounded claims from two distinct sources. Your selection is the final human review before the fixed-template report is saved.</p></div></div>
    <section className="panel-card report-builder-card"><div className="section-heading"><div><p className="eyebrow">REPORT INPUTS</p><h2>Choose an event and reviewed claims</h2></div><span className="count-pill">{selectedClaimIds.length} selected</span></div>
      {!events || events.clusters.length === 0 ? <div className="empty-state"><div className="empty-glyph"><FilePlus2 size={22} /></div><strong>No saved events</strong><p>Create an event group in the Events workspace, then return here to assemble its report.</p></div> : <><label className="report-event-select"><span>Event</span><select value={currentEventId ?? ""} onChange={(e) => setEventId(Number(e.target.value))}>{events.clusters.map((item) => <option key={item.id} value={item.id}>{item.label} · {item.articles.length} articles</option>)}</select></label>
        {claims.length === 0 ? <div className="inline-empty"><strong>No grounded claims yet</strong><p>Extract and review claims from this event’s articles to build a report.</p></div> : <div className="report-claim-select-list">{claims.map(({ article, claim }) => <label className="report-claim-select" key={claim.id}><input type="checkbox" checked={selectedClaimIds.includes(claim.id)} onChange={() => toggleClaim(claim.id)} /><span className="report-claim-main"><strong>{claim.claim_text}</strong><small>{article.outlet_name || "Outlet unavailable"} · {article.title || `Article ${article.id}`} · Paragraph {claim.paragraph_index + 1} · {claim.source_flag || "unclassified"}</small><blockquote>“{claim.quote}”</blockquote></span></label>)}</div>}
        <div className="report-build-footer"><span>{selectedClaimIds.length < 5 ? "Select at least 5 claims." : canonicalSources.size < 2 ? "Select claims from at least 2 distinct sources." : "Each selected claim will be checked against its stored paragraph."}</span><button className="button button-primary" disabled={!canBuild} onClick={() => currentEventId !== null && onCreate(currentEventId, selectedClaimIds)}>{busy ? <span className="spinner" /> : <FilePlus2 size={15} />} Assemble cited report</button></div></>}
    </section>
    {selectedReport && <ReportPreview report={selectedReport} onOpenArticle={onOpenArticle} />}
    {reports.length > 0 && <section className="panel-card report-archive"><div className="section-heading"><div><p className="eyebrow">SAVED SNAPSHOTS</p><h2>Reports</h2></div><span className="count-pill">{reports.length}</span></div><div className="report-archive-list">{reports.map((report) => <button className={`report-archive-row ${selectedReport?.id === report.id ? "active" : ""}`} key={report.id} onClick={() => onSelectReport(report)}><FileDown size={16} /><span><strong>{report.content.header.topic}</strong><small>Created {new Date(report.created_at).toLocaleString()} · {report.content.header.source_count} sources · {report.claim_ids.length} claims</small></span></button>)}</div></section>}
  </div>;
}

function ReportPreview({ report, onOpenArticle }: { report: Report; onOpenArticle: (id: number) => void }) {
  const content = report.content;
  const cost = content.cost_control;
  const formatUsd = (value: number) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 }).format(value);
  const omittedText = cost.truncation_reason || "Some analysis was omitted to stay within the configured report budget.";
  return <article className="panel-card report-preview"><div className="report-preview-header"><div><p className="eyebrow">{content.header.date} · {content.header.source_count} SOURCES</p><h2>{content.header.topic}</h2></div><div className="report-export-actions"><a className="button button-small button-secondary" href={api.reportPdfUrl(report.id)}>Download PDF</a><a className="button button-small button-primary" href={api.reportDocxUrl(report.id)}>Download DOCX</a></div></div>
    <div className={`report-cost-control ${cost.truncated ? "is-truncated" : ""}`} role="status"><div><strong>{cost.truncated ? "Report analysis was gracefully shortened" : "Report cost and timing"}</strong><span>{cost.known_cost_complete && cost.known_cost_usd !== null ? `Known cost ${formatUsd(cost.known_cost_usd)}` : "Known cost unavailable"} · budget {formatUsd(cost.budget_usd)} · {cost.article_count || content.header.source_count} articles · {cost.elapsed_seconds.toFixed(2)}s</span></div><p>{cost.truncated ? omittedText : cost.article_count >= 10 ? `10-article PRD target: ${cost.runtime_target_met ? "met" : "not met"} (under ${cost.target_seconds}s).` : `Runtime recorded; the PRD timing target is measured at 10 articles (<${cost.target_seconds}s).`}</p></div>
    <section className="report-section"><h3>Situation</h3>{content.situation.map((line, index) => <ReportLine key={`situation-${index}`} text={line.text} citation={line.citation} onOpenArticle={onOpenArticle} />)}</section>
    <section className="report-section"><h3>What happened</h3><ol>{content.what_happened.map((line, index) => <li key={`happened-${index}`}><ReportLine text={line.text} citation={line.citation} onOpenArticle={onOpenArticle} /></li>)}</ol></section>
    <section className="report-section"><h3>Claim ledger</h3><div className="report-ledger">{content.claim_ledger.map((item, index) => <div className="report-ledger-row" key={`claim-${index}`}><span className={`source-badge ${item.source_flag ? `source-${item.source_flag.replaceAll(" ", "-")}` : "source-unclassified"}`}>{item.source_flag || "unclassified"}</span><div><strong>{item.claim_text}</strong><ReportCitation citation={item.citation} onOpenArticle={onOpenArticle} /></div></div>)}</div></section>
    <section className="report-section"><h3>Where outlets differ</h3>{content.differences.length === 0 ? <p className="report-empty-note">{cost.truncated ? omittedText : "No supported differences were identified in the selected grounded claims."}</p> : content.differences.map((item, index) => <div className="report-comparison-item" key={`difference-${index}`}><strong>{item.statement}</strong>{item.citations.map((citation, citeIndex) => <ReportCitation key={`diff-${index}-${citeIndex}`} citation={citation} onOpenArticle={onOpenArticle} />)}</div>)}</section>
    <section className="report-section"><h3>What is not established</h3>{content.open_questions.length === 0 ? <p className="report-empty-note">{cost.truncated ? omittedText : "No explicit open question was derived from the selected claims."}</p> : content.open_questions.map((item, index) => <div className="report-comparison-item" key={`question-${index}`}><strong>{item.question}</strong>{item.citations.map((citation, citeIndex) => <ReportCitation key={`question-${index}-${citeIndex}`} citation={citation} onOpenArticle={onOpenArticle} />)}</div>)}{content.coverage_gaps.length > 0 && <div className="report-gaps"><h4>Potential claim-ledger gaps</h4><p>{content.coverage_gap_disclaimer}</p>{content.coverage_gaps.map((gap, index) => <div key={`gap-${index}`}><strong>{gap.topic}</strong><span>{gap.note}</span></div>)}</div>}{cost.truncated && <div className="report-gaps"><h4>Coverage gaps not assessed</h4><p>{omittedText}</p></div>}</section>
    <section className="report-section"><h3>Sources</h3><ol className="report-sources">{content.sources.map((source) => <li key={source.article_id}><strong>{source.outlet_name || source.outlet_domain || "Outlet unavailable"}</strong> — {source.title || `Article ${source.article_id}`} <span>Article #{source.article_id} · {source.published_at || "date not provided"}{source.is_duplicate ? " · duplicate copy" : ""}</span>{source.url && <a href={source.url} target="_blank" rel="noreferrer">{source.url}</a>}</li>)}</ol></section>
  </article>;
}

function ReportCitation({ citation, onOpenArticle }: { citation: Report["content"]["claim_ledger"][number]["citation"]; onOpenArticle: (id: number) => void }) {
  return <div className="report-citation"><button onClick={() => onOpenArticle(citation.article_id)}>Article #{citation.article_id} · {citation.outlet_name || "Outlet unavailable"} · Paragraph {citation.paragraph_index + 1}</button><blockquote>“{citation.quote}”</blockquote></div>;
}

function ReportLine({ text, citation, onOpenArticle }: { text: string; citation: Report["content"]["situation"][number]["citation"]; onOpenArticle: (id: number) => void }) {
  return <div className="report-line"><p>{text}</p><ReportCitation citation={citation} onOpenArticle={onOpenArticle} /></div>;
}

export function PageHeading({ eyebrow, title, detail, action }: { eyebrow: string; title: string; detail: string; action?: React.ReactNode }) {
  return <div className="page-intro"><div><p className="eyebrow">{eyebrow}</p><h1>{title}</h1><p>{detail}</p></div>{action}</div>;
}
