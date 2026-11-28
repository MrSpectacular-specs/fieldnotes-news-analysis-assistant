import { useState } from "react";
import { AlertCircle, Check, Layers3, Plus, RefreshCw, Scale, Trash2 } from "lucide-react";
import type { ComparisonCitation, EventClustersResponse, EventComparison, EventSuggestion } from "../api";

type Props = {
  data: EventClustersResponse;
  suggestions: EventSuggestion[];
  busy: boolean;
  onSuggest: () => void;
  onCreate: (label: string, articleIds: number[]) => void;
  onUpdate: (id: number, label: string, articleIds: number[]) => void;
  onDelete: (id: number) => void;
  comparison: EventComparison | null;
  comparingClusterId: number | null;
  onCompare: (id: number) => void;
  onOpenArticle: (id: number) => void;
};

function CitationCard({ citation, onOpenArticle }: { citation: ComparisonCitation; onOpenArticle: (id: number) => void }) {
  return <div className="comparison-citation"><div className="comparison-citation-meta"><strong>{citation.outlet_name || "Outlet unavailable"}</strong><span>{citation.published_at || "Date not provided"}</span></div><button className="comparison-source-link" onClick={() => onOpenArticle(citation.article_id)}>Article #{citation.article_id} · {citation.title || "Untitled"} · Paragraph {citation.paragraph_index + 1}</button><blockquote>“{citation.quote}”</blockquote><p>{citation.claim_text}</p></div>;
}

export function EventsPanel({ data, suggestions, busy, onSuggest, onCreate, onUpdate, onDelete, comparison, comparingClusterId, onCompare, onOpenArticle }: Props) {
  const [selected, setSelected] = useState<number[]>([]);
  const [manualLabel, setManualLabel] = useState("");
  const [suggestionLabels, setSuggestionLabels] = useState<Record<string, string>>({});
  const [clusterLabels, setClusterLabels] = useState<Record<number, string>>({});
  const [clusterMembers, setClusterMembers] = useState<Record<number, number[]>>({});
  const toggle = (id: number) => setSelected((ids) => ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id]);

  return <div className="page-stack">
    <div className="page-intro"><div><p className="eyebrow">GROUP RELATED COVERAGE</p><h1>Events</h1><p>Put articles about the same story together, then compare what each outlet reports.</p></div><button className="button button-primary" onClick={onSuggest} disabled={busy || data.unclustered_articles.length < 2}>{busy ? <span className="spinner" /> : <RefreshCw size={15} />} Suggest groups</button></div>
    <div className="stats-grid stats-grid-three"><div className="stat-card"><div className="stat-label"><span>EVENTS</span><span className="stat-icon"><Layers3 size={16} /></span></div><strong>{data.clusters.length}</strong><small>Labels you can edit at any time</small></div><div className="stat-card"><div className="stat-label"><span>ARTICLES ASSIGNED</span></div><strong>{data.clustered_article_count}</strong><small>Of {data.article_count} articles</small></div><div className="stat-card"><div className="stat-label"><span>UNASSIGNED</span></div><strong>{data.unclustered_articles.length}</strong><small>Ready to group</small></div></div>

    {suggestions.length > 0 && <section className="panel-card event-card"><div className="section-heading"><div><p className="eyebrow">REVIEW REQUIRED</p><h2>Suggested event groups</h2></div><span className="count-pill">{suggestions.length} suggestions</span></div><div className="event-list">{suggestions.map((suggestion) => {
      const key = suggestion.article_ids.join(",");
      const label = suggestionLabels[key] ?? suggestion.suggested_label;
      return <article className="event-suggestion" key={key}><div className="event-suggestion-head"><div><span className="eyebrow">LOCAL TEXT MATCH · {(suggestion.similarity * 100).toFixed(0)}%</span><h3>{suggestion.article_ids.length} related articles</h3></div><button className="button button-small button-primary" onClick={() => onCreate(label, suggestion.article_ids)}><Check size={14} /> Accept group</button></div><label className="event-label-field"><span>Event label</span><input maxLength={255} value={label} onChange={(event) => setSuggestionLabels((labels) => ({ ...labels, [key]: event.target.value }))} /></label><div className="event-terms">Shared terms: {suggestion.shared_terms.join(" · ") || "none"}</div><div className="event-members">{suggestion.article_ids.map((id) => { const article = data.unclustered_articles.find((item) => item.id === id); return <div className="event-member" key={id}><strong>{article?.title || `Article ${id}`}</strong><small>{article?.outlet_name || "Outlet not provided"}{article?.is_duplicate ? " · duplicate copy" : ""}</small></div>; })}</div></article>;
    })}</div></section>}

    <section className="panel-card event-card"><div className="section-heading"><div><p className="eyebrow">SAVED GROUPS</p><h2>Saved events</h2></div></div>{data.clusters.length === 0 ? <div className="empty-state"><div className="empty-glyph"><Layers3 size={22} /></div><strong>No events created yet</strong><p>Accept a suggestion or select articles below and create a labeled event.</p></div> : <div className="event-list">{data.clusters.map((cluster) => {
      const label = clusterLabels[cluster.id] ?? cluster.label;
      const memberIds = clusterMembers[cluster.id] ?? cluster.articles.map((article) => article.id);
      const toggleMember = (articleId: number) => setClusterMembers((state) => ({
        ...state,
        [cluster.id]: (state[cluster.id] ?? cluster.articles.map((article) => article.id)).includes(articleId)
          ? (state[cluster.id] ?? cluster.articles.map((article) => article.id)).filter((id) => id !== articleId)
          : [...(state[cluster.id] ?? cluster.articles.map((article) => article.id)), articleId],
      }));
      return <article className="event-saved" key={cluster.id}><div className="event-suggestion-head"><label className="event-label-field"><span>Event label</span><input maxLength={255} value={label} onChange={(event) => setClusterLabels((labels) => ({ ...labels, [cluster.id]: event.target.value }))} /></label><div className="event-actions"><button className="button button-small button-secondary" disabled={memberIds.length < 2} onClick={() => onUpdate(cluster.id, label, memberIds)}>Save event</button><button className="icon-button" title="Remove event grouping" aria-label={`Remove ${cluster.label}`} onClick={() => onDelete(cluster.id)}><Trash2 size={15} /></button></div></div><div className="event-toolbar"><span>{cluster.articles.length} articles · {cluster.articles.map((article) => article.outlet_name).filter(Boolean).filter((outlet, index, all) => all.indexOf(outlet) === index).length} outlets</span><button className="button button-small button-primary" disabled={comparingClusterId === cluster.id} onClick={() => onCompare(cluster.id)}>{comparingClusterId === cluster.id ? <span className="spinner" /> : <Scale size={14} />} Compare coverage</button></div><p className="event-empty-note">Select the articles that belong in this event. Keep at least two selected.</p><div className="event-unassigned">{[...cluster.articles, ...data.unclustered_articles].map((article) => <label className="event-select-row" key={article.id}><input type="checkbox" checked={memberIds.includes(article.id)} onChange={() => toggleMember(article.id)} /><span><strong>{article.title || `Article ${article.id}`}</strong><small>{article.outlet_name || "Outlet not provided"}{article.is_duplicate ? " · duplicate copy" : ""}</small></span></label>)}</div>{comparison?.cluster_id === cluster.id && <ComparisonResults comparison={comparison} articleById={new Map([...data.unclustered_articles, ...cluster.articles].map((article) => [article.id, article]))} onOpenArticle={onOpenArticle} />}</article>;
    })}</div>}</section>

    <section className="panel-card event-card"><div className="section-heading"><div><p className="eyebrow">MANUAL GROUPING</p><h2>Assign unclustered articles</h2></div><span className="count-pill">{selected.length} selected</span></div><div className="event-manual-create"><input aria-label="New event label" placeholder="Event label, e.g. Central bank rate decision" value={manualLabel} maxLength={255} onChange={(event) => setManualLabel(event.target.value)} /><button className="button button-primary" disabled={selected.length < 2 || !manualLabel.trim()} onClick={() => { onCreate(manualLabel, selected); setSelected([]); setManualLabel(""); }}><Plus size={15} /> Create event</button></div>{data.unclustered_articles.length === 0 ? <p className="event-empty-note">All articles are currently assigned to an event.</p> : <div className="event-unassigned">{data.unclustered_articles.map((article) => <label className="event-select-row" key={article.id}><input type="checkbox" checked={selected.includes(article.id)} onChange={() => toggle(article.id)} /><span><strong>{article.title || `Article ${article.id}`}</strong><small>{article.outlet_name || "Outlet not provided"}{article.is_duplicate ? " · duplicate copy" : ""}</small></span></label>)}</div>}</section>
  </div>;
}

function ComparisonResults({ comparison, articleById, onOpenArticle }: { comparison: EventComparison; articleById: Map<number, { id: number; title: string | null; outlet_name: string | null }>; onOpenArticle: (id: number) => void }) {
  const hasResults = comparison.agreements.length + comparison.differences.length + comparison.coverage_gaps.length > 0;
  return <section className="comparison-results"><div className="comparison-header"><div><p className="eyebrow">CITED COMPARISON</p><h3>{comparison.event_label}</h3></div><span>{comparison.model} · {comparison.attempts} attempt{comparison.attempts === 1 ? "" : "s"}</span></div>{comparison.rejected_item_count > 0 && <p className="comparison-note"><AlertCircle size={14} /> {comparison.rejected_item_count} model statement(s) were dropped because their citations failed validation.</p>}{!hasResults && <div className="event-empty-note">No comparison points were returned from the current grounded claims. Extract and review claims from more articles, then compare again.</div>}
    {comparison.agreements.length > 0 && <ComparisonSection title="Where coverage agrees" points={comparison.agreements} onOpenArticle={onOpenArticle} />}
    {comparison.differences.length > 0 && <ComparisonSection title="Where coverage differs" points={comparison.differences} onOpenArticle={onOpenArticle} />}
    {comparison.open_questions.length > 0 && <div className="comparison-section"><h4>Open questions</h4>{comparison.open_questions.map((item, index) => <div className="comparison-point" key={`${item.question}-${index}`}><strong>{item.question}</strong><div className="comparison-citations">{item.citations.map((citation, citeIndex) => <CitationCard key={`${citation.article_id}-${citation.paragraph_index}-${citeIndex}`} citation={citation} onOpenArticle={onOpenArticle} />)}</div></div>)}</div>}
    {comparison.coverage_gaps.length > 0 && <div className="comparison-section"><h4>Potential coverage gaps</h4><p className="comparison-disclaimer">{comparison.coverage_gap_disclaimer}</p>{comparison.coverage_gaps.map((gap, index) => <div className="comparison-point" key={`${gap.topic}-${index}`}><strong>{gap.topic}</strong><div className="comparison-citations">{gap.citations.map((citation, citeIndex) => <CitationCard key={`${citation.article_id}-${citation.paragraph_index}-${citeIndex}`} citation={citation} onOpenArticle={onOpenArticle} />)}</div><p className="comparison-gap-note">{gap.note}</p><ul className="comparison-missing">{gap.unmentioned_article_ids.map((id) => { const article = articleById.get(id); return <li key={id}><button onClick={() => onOpenArticle(id)}>Article #{id} · {article?.outlet_name || "Outlet unavailable"}: {article?.title || `Article ${id}`}</button> — no matching claim in the extracted ledger</li>; })}</ul></div>)}</div>}
  </section>;
}

function ComparisonSection({ title, points, onOpenArticle }: { title: string; points: EventComparison["agreements"]; onOpenArticle: (id: number) => void }) {
  return <div className="comparison-section"><h4>{title}</h4>{points.map((point, index) => <div className="comparison-point" key={`${point.statement}-${index}`}><strong>{point.statement}</strong><div className="comparison-citations">{point.citations.map((citation, citeIndex) => <CitationCard key={`${citation.article_id}-${citation.paragraph_index}-${citeIndex}`} citation={citation} onOpenArticle={onOpenArticle} />)}</div></div>)}</div>;
}
