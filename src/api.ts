export type Paragraph = { index: number; text: string };

export type Claim = {
  id: number;
  article_id: number;
  paragraph_index: number;
  quote: string;
  claim_text: string;
  claim_type: string | null;
  source_flag: "sourced" | "partially sourced" | "unsourced" | null;
  created_at: string;
};

export type ModelRun = {
  id: number;
  provider: string;
  model: string;
  tokens: number | null;
  cost: number | null;
  latency: number;
  prompt_version: string;
  status: string;
  error_message: string | null;
  created_at: string;
};

export type Article = {
  id: number;
  url: string | null;
  outlet_name: string | null;
  outlet_domain: string | null;
  title: string | null;
  author: string | null;
  published_at: string | null;
  raw_text: string;
  content_hash: string;
  raw_html_hash: string | null;
  source_filename: string | null;
  raw_file_hash: string | null;
  page_count: number | null;
  feed_url: string | null;
  feed_title: string | null;
  is_partial_excerpt: boolean;
  rss_fetch_error: string | null;
  language: string | null;
  ingest_mode: "manual" | "url" | "pdf" | "rss" | string;
  status: string;
  summary_bullets: string[] | null;
  summary_prompt_version: string | null;
  error_message: string | null;
  is_duplicate: boolean;
  duplicate_type: string | null;
  canonical_article_id: number | null;
  duplicate_similarity: number | null;
  near_dedup_status: string;
  near_dedup_error: string | null;
  created_at: string;
  paragraphs: Paragraph[];
  claims: Claim[];
  runs: ModelRun[];
};

export type IngestionFailure = {
  id: number;
  url: string;
  outlet_name: string | null;
  ingest_mode: string;
  stage: string;
  status: string;
  attempts: number;
  error_message: string;
  created_at: string;
};

export type RssItemOutcome = {
  item_index: number;
  title: string | null;
  url: string | null;
  outcome: string;
  is_partial_excerpt: boolean;
  attempts: number;
  article_id: number | null;
  article: Article | null;
  error: string | null;
  summary_status: string | null;
  summary_error: string | null;
};

export type RssResponse = {
  feed_url: string;
  feed_title: string | null;
  total_items: number;
  ingested_count: number;
  partial_excerpt_count: number;
  failed_count: number;
  summary_unavailable_count: number;
  summary_error_count: number;
  model_error: string | null;
  items: RssItemOutcome[];
};

export type DuplicateMatch = {
  article_id: number;
  canonical_article_id: number;
  duplicate_type: "exact" | "near";
  similarity: number;
};

export type DuplicateStatus = {
  article_id: number;
  title: string | null;
  content_hash: string;
  is_duplicate: boolean;
  duplicate_type: string | null;
  canonical_article_id: number;
  duplicate_similarity: number | null;
  near_dedup_status: string;
  near_dedup_error: string | null;
};

export type DeduplicationStatus = {
  exact_duplicates: DuplicateMatch[];
  near_duplicates: DuplicateMatch[];
  canonical_article_ids: number[];
  near_dedup_status: string;
  near_dedup_error: string | null;
  run_ids: number[];
  articles: DuplicateStatus[];
};

export type EventArticle = { id: number; title: string | null; outlet_name: string | null; published_at: string | null; is_duplicate: boolean };
export type EventCluster = { id: number; label: string; created_at: string; updated_at: string; articles: EventArticle[] };
export type EventClustersResponse = { clusters: EventCluster[]; unclustered_articles: EventArticle[]; article_count: number; clustered_article_count: number };
export type EventSuggestion = { article_ids: number[]; suggested_label: string; similarity: number; shared_terms: string[] };
export type ComparisonCitation = {
  article_id: number; canonical_article_id: number; title: string | null; outlet_name: string | null;
  published_at: string | null; paragraph_index: number; quote: string; claim_text: string;
};
export type EventComparison = {
  cluster_id: number; event_label: string; provider: string; model: string; prompt_version: string;
  attempts: number; run_ids: number[];
  agreements: Array<{ statement: string; citations: ComparisonCitation[] }>;
  differences: Array<{ statement: string; citations: ComparisonCitation[] }>;
  open_questions: Array<{ question: string; citations: ComparisonCitation[] }>;
  coverage_gaps: Array<{ topic: string; citations: ComparisonCitation[]; unmentioned_article_ids: number[]; note: string }>;
  rejected_item_count: number; coverage_gap_disclaimer: string;
};
export type ReportContent = {
  header: { topic: string; date: string; source_count: number };
  situation: Array<{ text: string; citation: ComparisonCitation }>;
  what_happened: Array<{ text: string; citation: ComparisonCitation }>;
  claim_ledger: Array<{ claim_text: string; source_flag: string | null; citation: ComparisonCitation }>;
  differences: EventComparison["differences"];
  open_questions: EventComparison["open_questions"];
  coverage_gaps: Array<{ topic: string; citations: ComparisonCitation[]; unmentioned_article_ids: number[]; note: string }>;
  coverage_gap_disclaimer: string;
  cost_control: {
    budget_usd: number; article_count: number; known_cost_usd: number | null; known_cost_complete: boolean;
    truncated: boolean; truncation_reason: string | null; elapsed_seconds: number; target_seconds: number;
    runtime_target_met: boolean; model_run_ids: number[];
  };
  sources: Array<{ article_id: number; canonical_article_id: number; title: string | null; outlet_name: string | null; outlet_domain: string | null; url: string | null; published_at: string | null; is_duplicate: boolean }>;
};
export type Report = { id: number; event_cluster_id: number | null; template: string; created_at: string; claim_ids: number[]; content: ReportContent };

export type Health = { status: string; provider: string; model: string; model_available: boolean };
export type FactCheckReview = {
  review_claim_text: string; publisher: string; review_url: string; review_title: string;
  review_date: string | null; rating: string; match_status: "pending" | "confirmed" | "rejected";
};
export type FactCheckClaim = {
  claim_id: number; claim_text: string; paragraph_index: number; quote: string;
  reviews: FactCheckReview[]; error: string | null;
};
export type FactCheckArticle = {
  article_id: number; title: string; outlet_name: string | null; checked_at: string | null; status: string;
  claims: FactCheckClaim[]; false_percentage: number | null; false_claim_count: number; true_claim_count: number;
  mixed_claim_count: number; rated_claim_count: number; confirmed_claim_count: number; pending_review_count: number;
};
export type FactCheckDashboard = { configured: boolean; articles: FactCheckArticle[] };

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly payload: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: init?.body instanceof FormData
        ? init.headers
        : { "Content-Type": "application/json", ...init?.headers },
    });
  } catch (error) {
    throw new ApiError(
      error instanceof Error ? error.message : "The API could not be reached.",
      0,
      null,
    );
  }

  const raw = await response.text();
  let payload: unknown = null;
  if (raw) {
    try {
      payload = JSON.parse(raw);
    } catch {
      payload = raw;
    }
  }
  if (!response.ok) {
    const body = payload as { detail?: string; error?: string; message?: string } | null;
    const message = body?.detail ?? body?.message ?? body?.error ?? `Request failed (${response.status}).`;
    throw new ApiError(message, response.status, payload);
  }
  return payload as T;
}

export const api = {
  health: () => request<Health>("/health"),
  factChecks: () => request<FactCheckDashboard>("/api/fact-checks"),
  runFactChecks: (articleId: number) => request<FactCheckArticle>(`/api/articles/${articleId}/fact-checks/run`, { method: "POST" }),
  decideFactCheckMatch: (articleId: number, claimId: number, reviewUrl: string, match_status: "confirmed" | "rejected") =>
    request<FactCheckArticle>(`/api/articles/${articleId}/fact-checks/decision`, { method: "POST", body: JSON.stringify({ claim_id: claimId, review_url: reviewUrl, match_status }) }),
  articles: () => request<Article[]>("/api/articles"),
  article: (id: number) => request<Article>(`/api/articles/${id}`),
  failures: () => request<IngestionFailure[]>("/api/ingestion-failures"),
  deduplication: () => request<DeduplicationStatus>("/api/deduplication"),
  runDeduplication: () => request<DeduplicationStatus>("/api/deduplication/run", { method: "POST" }),
  eventClusters: () => request<EventClustersResponse>("/api/clusters"),
  suggestEventClusters: () => request<EventSuggestion[]>("/api/clusters/suggest", { method: "POST", body: JSON.stringify({}) }),
  createEventCluster: (label: string, article_ids: number[]) => request<EventCluster>("/api/clusters", { method: "POST", body: JSON.stringify({ label, article_ids }) }),
  updateEventCluster: (id: number, label: string, article_ids: number[]) => request<EventCluster>(`/api/clusters/${id}`, { method: "PUT", body: JSON.stringify({ label, article_ids }) }),
  deleteEventCluster: (id: number) => request<void>(`/api/clusters/${id}`, { method: "DELETE" }),
  compareEvent: (id: number) => request<EventComparison>(`/api/clusters/${id}/compare`, { method: "POST" }),
  reports: () => request<Report[]>("/api/reports"),
  report: (id: number) => request<Report>(`/api/reports/${id}`),
  reportPdfUrl: (id: number) => `${apiBase}/api/reports/${id}/export.pdf`,
  reportDocxUrl: (id: number) => `${apiBase}/api/reports/${id}/export.docx`,
  createReport: (event_cluster_id: number, claim_ids: number[]) =>
    request<Report>("/api/reports", { method: "POST", body: JSON.stringify({ event_cluster_id, claim_ids }) }),
  addManualClaim: (articleId: number, payload: {
    paragraph_index: number;
    quote: string;
    claim_text: string;
    source_flag: Claim["source_flag"];
  }) => request<Claim>(`/api/articles/${articleId}/claims/manual`, { method: "POST", body: JSON.stringify(payload) }),
  ingestManual: (payload: { raw_text: string; title?: string; outlet_name?: string; author?: string }) =>
    request<Article>("/api/articles/manual", { method: "POST", body: JSON.stringify(payload) }),
  ingestUrl: (payload: { url: string; outlet_name?: string }) =>
    request<Article>("/api/articles/url", { method: "POST", body: JSON.stringify(payload) }),
  ingestPdf: (formData: FormData) =>
    request<Article>("/api/articles/pdf", { method: "POST", body: formData }),
  ingestRss: (payload: { feed_url: string; outlet_name?: string }) =>
    request<RssResponse>("/api/articles/rss", { method: "POST", body: JSON.stringify(payload) }),
  summarize: (id: number) => request<Article>(`/api/articles/${id}/summarize`, { method: "POST" }),
  extractClaims: (id: number) => request<{
    article_id: number; attempts: number; cache_hit: boolean; accepted_claims: Claim[];
    rejected_claims: Array<{ item_index: number; paragraph_index: number | null; quote: string | null; claim_text: string | null; reason: string }>;
  }>(`/api/articles/${id}/claims/extract`, { method: "POST" }),
  classifyClaims: (id: number) => request<{ article_id: number; attempts: number; claims: Claim[] }>(
    `/api/articles/${id}/claims/classify`, { method: "POST" },
  ),
  deleteClaim: (articleId: number, claimId: number) =>
    request<void>(`/api/articles/${articleId}/claims/${claimId}`, { method: "DELETE" }),
};
