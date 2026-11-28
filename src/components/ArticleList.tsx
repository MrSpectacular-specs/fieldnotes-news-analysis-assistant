import { useMemo, useState } from "react";
import { ArrowUpRight, Search } from "lucide-react";
import type { Article } from "../api";

type ArticleListProps = {
  articles: Article[];
  onSelect: (article: Article) => void;
  compact?: boolean;
};

function articleTitle(article: Article) {
  return article.title?.trim() || article.url || article.source_filename || `Article ${article.id}`;
}

function formatDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export function ArticleList({ articles, onSelect, compact = false }: ArticleListProps) {
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return articles.filter((article) => {
      const matchesText = !normalized || [articleTitle(article), article.outlet_name, article.author, article.url]
        .some((value) => value?.toLowerCase().includes(normalized));
      const matchesStatus = statusFilter === "all"
        || (statusFilter === "partial" ? article.status === "partial" : article.status === statusFilter);
      return matchesText && matchesStatus;
    });
  }, [articles, query, statusFilter]);

  return (
    <section className="article-list panel-card">
      <div className="list-toolbar">
        <div className="search-box"><Search size={16} /><input aria-label="Search articles" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search coverage…" /></div>
        {!compact && <select aria-label="Filter by article status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
          <option value="all">All statuses</option><option value="summarized">Summarized</option><option value="partial">Partial</option><option value="ingested">Ingested</option>
        </select>}
      </div>
      {filtered.length === 0 ? (
        <div className="empty-state small-empty"><div className="empty-glyph">N</div><strong>{articles.length ? "No matching coverage" : "Your library is empty"}</strong><p>{articles.length ? "Try another title, outlet, or status." : "Add an article or feed to start comparing coverage."}</p></div>
      ) : (
        <div className="article-rows">
          {filtered.map((article) => (
            <button className="article-row" key={article.id} onClick={() => onSelect(article)}>
              <span className={`source-monogram tone-${article.id % 5}`}>{(article.outlet_name || article.source_filename || "N").slice(0, 1).toUpperCase()}</span>
              <span className="article-row-main">
                <strong className="article-row-title">{articleTitle(article)}</strong>
                <span className="article-row-meta">{article.outlet_name || article.ingest_mode.toUpperCase()} <span>·</span> {formatDate(article.created_at)}</span>
              </span>
              <span className="article-row-badges">
                <span className={`status-badge status-${article.status}`}>{article.status}</span>
                {article.is_duplicate && <span className="status-badge status-duplicate">{article.duplicate_type} copy</span>}
              </span>
              {!compact && <ArrowUpRight size={16} className="row-arrow" />}
            </button>
          ))}
        </div>
      )}
      {!compact && filtered.length > 0 && <div className="list-footer">Showing {filtered.length} of {articles.length} articles</div>}
    </section>
  );
}
