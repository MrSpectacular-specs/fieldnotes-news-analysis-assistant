import { useState, type FormEvent } from "react";
import {
  ArrowLeft,
  ArrowUpRight,
  BadgeCheck,
  BookOpenText,
  Clock3,
  CopyCheck,
  FileSearch,
  RotateCw,
  Sparkles,
  Trash2,
} from "lucide-react";
import type { Article, Claim } from "../api";

type ArticleAction = "summarize" | "extract" | "classify";

type RejectedClaim = {
  item_index: number;
  paragraph_index: number | null;
  quote: string | null;
  claim_text: string | null;
  reason: string;
};

type ArticleWorkspaceProps = {
  article: Article;
  modelAvailable: boolean;
  busyAction: ArticleAction | null;
  rejectedClaims: RejectedClaim[];
  onBack: () => void;
  onAction: (action: ArticleAction) => void;
  onDeleteClaim: (claim: Claim) => void;
  onAddClaim: (payload: { paragraph_index: number; quote: string; claim_text: string; source_flag: Claim["source_flag"] }) => Promise<boolean>;
};

function titleFor(article: Article) {
  return article.title?.trim() || article.url || article.source_filename || `Article ${article.id}`;
}

function sourceLabel(article: Article) {
  if (article.outlet_name) return article.outlet_name;
  if (article.outlet_domain) return article.outlet_domain;
  if (article.ingest_mode === "pdf") return article.source_filename || "PDF upload";
  if (article.ingest_mode === "rss") return article.feed_title || "RSS feed item";
  return article.ingest_mode === "manual" ? "Pasted article" : "Web article";
}

function ClaimBadge({ value }: { value: Claim["source_flag"] }) {
  const label = value || "unclassified";
  return <span className={`source-badge ${value ? `source-${value.replaceAll(" ", "-")}` : "source-unclassified"}`}>{label}</span>;
}

export function ArticleWorkspace({ article, modelAvailable, busyAction, rejectedClaims, onBack, onAction, onDeleteClaim, onAddClaim }: ArticleWorkspaceProps) {
  const [tab, setTab] = useState<"analysis" | "source" | "activity">("analysis");
  const [manualParagraphIndex, setManualParagraphIndex] = useState(article.paragraphs[0]?.index ?? 0);
  const [manualQuote, setManualQuote] = useState("");
  const [manualClaimText, setManualClaimText] = useState("");
  const [manualSourceFlag, setManualSourceFlag] = useState<Claim["source_flag"]>(null);
  const [savingManualClaim, setSavingManualClaim] = useState(false);
  const unclassifiedCount = article.claims.filter((claim) => !claim.source_flag).length;
  const created = new Date(article.created_at);

  const saveManualClaim = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSavingManualClaim(true);
    const saved = await onAddClaim({ paragraph_index: manualParagraphIndex, quote: manualQuote, claim_text: manualClaimText, source_flag: manualSourceFlag });
    if (saved) {
      setManualQuote("");
      setManualClaimText("");
      setManualSourceFlag(null);
    }
    setSavingManualClaim(false);
  };

  return (
    <div className="article-workspace">
      <button className="back-link" onClick={onBack}><ArrowLeft size={16} /> Back to article library</button>
      <div className="article-detail-header">
        <div className="article-title-block">
          <div className="article-kicker"><span className="source-type-label">{article.ingest_mode}</span><span>·</span><span>{sourceLabel(article)}</span><span>·</span><span>{Number.isNaN(created.getTime()) ? "Date unavailable" : created.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}</span></div>
          <h1>{titleFor(article)}</h1>
          <div className="article-submeta">
            {article.author && <span>By {article.author}</span>}
            {article.url && <a href={article.url} target="_blank" rel="noreferrer">Open original <ArrowUpRight size={13} /></a>}
            <span className={`status-badge status-${article.status}`}>{article.status}</span>
            {article.is_duplicate && <span className="status-badge status-duplicate">{article.duplicate_type} duplicate of #{article.canonical_article_id}</span>}
          </div>
        </div>
        <div className="article-actions">
          <button className="button button-light" onClick={() => onAction("summarize")} disabled={busyAction !== null || !modelAvailable} title={!modelAvailable ? "The configured model client is unavailable." : undefined}>
            {busyAction === "summarize" ? <span className="spinner dark-spinner" /> : <RotateCw size={15} />} Refresh summary
          </button>
          <button className="button button-primary" onClick={() => onAction("extract")} disabled={busyAction !== null || !modelAvailable} title={!modelAvailable ? "The configured model client is unavailable." : undefined}>
            {busyAction === "extract" ? <span className="spinner" /> : <FileSearch size={15} />} Extract claims
          </button>
        </div>
      </div>

      {(article.error_message || !modelAvailable || article.is_partial_excerpt) && <div className="article-status-notes">
        {article.error_message && <p><strong>Partial article</strong> · {article.error_message}</p>}
        {!modelAvailable && <p><strong>AI unavailable</strong> · Summary, extraction, and classification are disabled. Human-reviewed claims can still be added.</p>}
        {article.is_partial_excerpt && <p><strong>RSS excerpt</strong> · Claims and summaries reflect only the text available in the feed.</p>}
      </div>}

      <div className="article-facts">
        <div><span>PARAGRAPHS</span><strong>{article.paragraphs.length}</strong></div>
        <div><span>GROUNDED CLAIMS</span><strong>{article.claims.length}</strong></div>
        <div><span>CONTENT HASH</span><strong className="hash-value" title={article.content_hash}>{article.content_hash.slice(0, 12)}…</strong></div>
      </div>

      <div className="detail-tabs" role="tablist" aria-label="Article details">
        <button role="tab" aria-selected={tab === "analysis"} className={tab === "analysis" ? "selected" : ""} onClick={() => setTab("analysis")}><Sparkles size={15} /> Analysis</button>
        <button role="tab" aria-selected={tab === "source"} className={tab === "source" ? "selected" : ""} onClick={() => setTab("source")}><BookOpenText size={15} /> Source text <span>{article.paragraphs.length}</span></button>
        <button role="tab" aria-selected={tab === "activity"} className={tab === "activity" ? "selected" : ""} onClick={() => setTab("activity")}><Clock3 size={15} /> Model activity <span>{article.runs.length}</span></button>
      </div>

      {tab === "analysis" && (
        <div className="detail-content-grid">
          <section className="panel-card summary-card">
            <div className="card-title-row"><div className="card-icon summary-icon"><Sparkles size={17} /></div><div><p className="eyebrow">ARTICLE SUMMARY</p><h2>Three-line brief</h2></div></div>
            {article.summary_bullets?.length ? <ol className="summary-list">{article.summary_bullets.map((bullet, index) => <li key={`${index}-${bullet}`}><span>{String(index + 1).padStart(2, "0")}</span><p>{bullet}</p></li>)}</ol> : <div className="inline-empty"><strong>Summary not available</strong><p>{article.error_message || "Try generating the summary again. Model availability depends on the configured provider."}</p><button className="text-button" onClick={() => onAction("summarize")} disabled={busyAction !== null}>Generate summary <ArrowUpRight size={14} /></button></div>}
            {article.summary_prompt_version && <div className="card-footnote">Prompt {article.summary_prompt_version} · max 25 words per line</div>}
          </section>

          <section className="panel-card claim-card">
            <div className="card-title-row"><div className="card-icon claim-icon"><BadgeCheck size={17} /></div><div><p className="eyebrow">CLAIM LEDGER</p><h2>Source-backed statements</h2></div><span className="count-pill">{article.claims.length}</span></div>
            <details className="manual-claim-editor"><summary>Add a human-reviewed claim</summary><p>Copy a quote exactly from the selected paragraph and write the claim it supports. Code checks the exact quote before saving.</p><form onSubmit={(event) => void saveManualClaim(event)}><label>Source paragraph<select value={manualParagraphIndex} onChange={(event) => setManualParagraphIndex(Number(event.target.value))}>{article.paragraphs.map((paragraph) => <option key={paragraph.index} value={paragraph.index}>Paragraph {paragraph.index + 1}</option>)}</select></label><label>Exact quote<textarea required value={manualQuote} onChange={(event) => setManualQuote(event.target.value)} rows={3} placeholder="Paste an exact span from the selected paragraph" /></label><label>Human-checked claim<textarea required value={manualClaimText} onChange={(event) => setManualClaimText(event.target.value)} rows={2} placeholder="What does the quote support?" /></label><label>Sourcing label<select value={manualSourceFlag ?? ""} onChange={(event) => setManualSourceFlag((event.target.value || null) as Claim["source_flag"])}><option value="">Leave unclassified</option><option value="sourced">Sourced</option><option value="partially sourced">Partially sourced</option><option value="unsourced">Unsourced</option></select></label><button className="button button-light" type="submit" disabled={savingManualClaim || !manualQuote.trim() || !manualClaimText.trim()}>{savingManualClaim ? "Checking quote…" : "Save human-reviewed claim"}</button></form></details>
            {article.claims.length === 0 ? <div className="inline-empty"><strong>No claims extracted</strong><p>Extract claims to review each statement against its source paragraph.</p><button className="text-button" onClick={() => onAction("extract")} disabled={busyAction !== null}>Extract from article <ArrowUpRight size={14} /></button></div> : <div className="claim-list">
              {article.claims.map((claim) => <div className="claim-item" key={claim.id}>
                <div className="claim-item-top"><ClaimBadge value={claim.source_flag} /><span className="paragraph-ref">P{claim.paragraph_index + 1}</span><button className="icon-button delete-claim" title="Remove claim from review" aria-label={`Remove claim: ${claim.claim_text}`} onClick={() => onDeleteClaim(claim)}><Trash2 size={15} /></button></div>
                <p className="claim-text">{claim.claim_text}</p>
                <blockquote>“{claim.quote}”</blockquote>
              </div>)}
            <div className="claim-actions"><span>{unclassifiedCount ? `${unclassifiedCount} need sourcing review` : "All claims classified"}</span><button className="button button-light" onClick={() => onAction("classify")} disabled={busyAction !== null || unclassifiedCount === 0 || !modelAvailable} title={!modelAvailable ? "The configured model client is unavailable." : undefined}>{busyAction === "classify" ? <span className="spinner dark-spinner" /> : <BadgeCheck size={15} />} Classify sourcing</button></div>
            </div>}
            {rejectedClaims.length > 0 && <div className="rejected-box"><strong>{rejectedClaims.length} claims rejected by grounding</strong><p>Quotes must match the cited paragraph exactly. Rejected items were not saved.</p>{rejectedClaims.slice(0, 3).map((item) => <div className="rejected-item" key={`${item.item_index}-${item.reason}`}><span>Item {item.item_index + 1}</span><p>{item.reason}</p></div>)}</div>}
          </section>
        </div>
      )}

      {tab === "source" && <section className="panel-card source-text-card"><div className="card-title-row"><div className="card-icon source-icon"><BookOpenText size={17} /></div><div><p className="eyebrow">ORIGINAL TEXT</p><h2>Indexed paragraphs</h2></div></div><p className="source-instruction">Citations use these stable paragraph indexes. Quotes are checked in code against the exact paragraph text.</p><div className="paragraph-list">{article.paragraphs.map((paragraph) => <article className="source-paragraph" key={paragraph.index} id={`paragraph-${paragraph.index}`}><span className="paragraph-index">{String(paragraph.index + 1).padStart(2, "0")}</span><p>{paragraph.text}</p></article>)}</div></section>}

      {tab === "activity" && <section className="panel-card activity-card"><div className="card-title-row"><div className="card-icon activity-icon"><Clock3 size={17} /></div><div><p className="eyebrow">RUN LOG</p><h2>Model activity</h2></div></div>{article.runs.length === 0 ? <div className="inline-empty"><strong>No model calls recorded</strong><p>Successful and failed model attempts appear here with prompt versions and available usage metadata.</p></div> : <div className="run-table-wrap"><table className="run-table"><thead><tr><th>Operation</th><th>Provider / model</th><th>Result</th><th>Latency</th><th>Tokens</th><th>Known cost</th><th>When</th></tr></thead><tbody>{article.runs.slice().reverse().map((run) => <tr key={run.id}><td><span className="run-prompt">{run.prompt_version}</span></td><td>{run.provider} / {run.model}</td><td><span className={`status-badge status-${run.status}`}>{run.status}</span></td><td>{run.latency.toFixed(0)} ms</td><td>{run.tokens ?? "—"}</td><td>{run.cost === null ? "Unknown" : `$${run.cost.toFixed(4)}`}</td><td>{new Date(run.created_at).toLocaleString()}</td></tr>)}</tbody></table><small className="report-cost-footnote">Unknown means the provider did not return a price; the app does not estimate or invent one.</small></div>}</section>}
    </div>
  );
}
