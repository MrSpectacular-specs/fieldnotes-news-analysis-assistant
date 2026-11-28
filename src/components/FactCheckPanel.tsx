import { useState } from "react";
import { BadgeAlert, ExternalLink, RefreshCw, ShieldCheck } from "lucide-react";
import type { FactCheckDashboard } from "../api";

type Props = {
  data: FactCheckDashboard | null;
  onCheck: (articleId: number) => Promise<void>;
  onDecision: (articleId: number, claimId: number, reviewUrl: string, decision: "confirmed" | "rejected") => void;
};

export function FactCheckPanel({ data, onCheck, onDecision }: Props) {
  const [busyArticleId, setBusyArticleId] = useState<number | null>(null);
  const articles = data?.articles ?? [];
  const ready = articles.filter((item) => item.false_percentage !== null).length;
  const falseClaims = articles.reduce((sum, item) => sum + item.false_claim_count, 0);
  const ratedClaims = articles.reduce((sum, item) => sum + item.rated_claim_count, 0);

  const check = async (articleId: number) => {
    setBusyArticleId(articleId);
    await onCheck(articleId);
    setBusyArticleId(null);
  };

  return <div className="page-stack factcheck-page">
    <div className="page-intro"><div><p className="eyebrow">EXTERNAL FACT-CHECK EVIDENCE</p><h1>Fact-check alerts</h1><p>Search published fact checks for grounded article claims. Review each match before it affects the percentage.</p></div><div className="large-count"><strong>{ready}</strong><span>articles with rated claims</span></div></div>
    <p className="factcheck-scope-note">Percentages reflect confirmed fact-check ratings on claims only. Mixed ratings are excluded.</p>
    {!data && <div className="loading-state"><span className="spinner dark-spinner" /><p>Loading fact-check records…</p></div>}
    {data && !data.configured && <div className="panel-card factcheck-setup"><strong>Fact-check search is not configured</strong><p>Add <code>GOOGLE_FACTCHECK_API_KEY</code> to the backend <code>.env</code> file and restart the API. Article citations and claim review still work without it.</p></div>}
    {data && <div className="stats-grid stats-grid-three factcheck-stats">
      <div className="stat-card"><div className="stat-label"><span>FALSE-RATED CLAIMS</span><span className="stat-icon stat-icon-amber"><BadgeAlert size={16} /></span></div><strong>{falseClaims}</strong><small>Only confirmed, clearly rated matches</small></div>
      <div className="stat-card"><div className="stat-label"><span>CLAIMS IN PERCENTAGE BASE</span><span className="stat-icon stat-icon-green"><ShieldCheck size={16} /></span></div><strong>{ratedClaims}</strong><small>Confirmed true or false ratings</small></div>
      <div className="stat-card"><div className="stat-label"><span>ARTICLES CHECKED</span><span className="stat-icon"><RefreshCw size={16} /></span></div><strong>{articles.filter((item) => item.checked_at).length}</strong><small>Fact-check API queries saved</small></div>
    </div>}
    {data && articles.length === 0 && <section className="panel-card factcheck-empty"><strong>No grounded claims to check yet</strong><p>Import an article, extract or add claims, then come back here to search existing fact checks.</p></section>}
    {articles.map((article) => <section className="panel-card factcheck-article" key={article.article_id}>
      <div className="factcheck-article-head"><div><p className="eyebrow">{article.outlet_name || "ARTICLE"} · #{article.article_id}</p><h2>{article.title}</h2><small>{article.checked_at ? `Last checked ${new Date(article.checked_at).toLocaleString()}` : "Not checked yet"}</small></div><div className="factcheck-score"><strong>{article.false_percentage === null ? "—" : `${article.false_percentage}%`}</strong><span>false-rated share</span></div></div>
      <div className="factcheck-meter"><span style={{ width: `${article.false_percentage ?? 0}%` }} /></div>
      <div className="factcheck-metric-note">{article.rated_claim_count ? `${article.false_claim_count} false / ${article.rated_claim_count} clearly rated claim${article.rated_claim_count === 1 ? "" : "s"}; ${article.true_claim_count} rated true · ${article.mixed_claim_count} mixed or conflicting excluded` : "No confirmed true/false fact-check matches yet; percentage is unavailable, not 0%."}</div>
      <button className="button button-primary factcheck-run" onClick={() => void check(article.article_id)} disabled={!data?.configured || busyArticleId !== null}>
        {busyArticleId === article.article_id ? <span className="spinner" /> : <RefreshCw size={15} />}{article.checked_at ? "Check again" : "Check claims"}
      </button>
      {article.claims.length === 0 ? <p className="factcheck-empty-note">No claims are stored for this article.</p> : <div className="factcheck-claims">{article.claims.map((claim) => <article className="factcheck-claim" key={claim.claim_id}>
        <div className="factcheck-claim-source"><strong>{claim.claim_text}</strong><blockquote>“{claim.quote}”<small>Paragraph {claim.paragraph_index + 1}</small></blockquote></div>
        {claim.error && <p className="factcheck-query-error">Search failed: {claim.error}</p>}
        {article.checked_at && !claim.error && claim.reviews.length === 0 && <p className="factcheck-empty-note">No published fact-check match was returned for this claim. That does not establish whether it is true or false.</p>}
        {claim.reviews.map((review) => <div className="factcheck-review" key={`${claim.claim_id}-${review.review_url}`}>
          <div><span className={`source-badge ${review.match_status === "confirmed" ? "source-sourced" : review.match_status === "rejected" ? "source-unsourced" : "source-unclassified"}`}>{review.match_status === "pending" ? "review match" : review.match_status}</span><strong>{review.rating}</strong><small>{review.publisher}{review.review_date ? ` · ${review.review_date}` : ""}</small></div>
          <a href={review.review_url} target="_blank" rel="noreferrer">{review.review_title} <ExternalLink size={13} /></a>
          <p>Fact-check claim: {review.review_claim_text}</p>
          {review.match_status === "pending" && <div className="factcheck-review-actions"><button className="button button-small button-secondary" onClick={() => onDecision(article.article_id, claim.claim_id, review.review_url, "confirmed")}>Same claim</button><button className="button button-small button-light" onClick={() => onDecision(article.article_id, claim.claim_id, review.review_url, "rejected")}>Different claim</button></div>}
        </div>)}
      </article>)}</div>}
    </section>)}
  </div>;
}
