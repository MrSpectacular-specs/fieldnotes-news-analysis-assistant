import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, Check, CircleHelp, LoaderCircle, RefreshCw, Search, X } from "lucide-react";
import {
  api,
  ApiError,
  type Article,
  type DeduplicationStatus,
  type EventClustersResponse,
  type EventComparison,
  type EventSuggestion,
  type FactCheckDashboard,
  type Health,
  type IngestionFailure,
  type Report,
} from "./api";
import { ArticleList } from "./components/ArticleList";
import { ArticleWorkspace } from "./components/ArticleWorkspace";
import { IngestPanel, type IngestRequest } from "./components/IngestPanel";
import {
  ClaimsPanel,
  DeduplicationPanel,
  OverviewPanel,
  ReportPanel,
} from "./components/WorkspacePanels";
import { Sidebar, type WorkspaceSection } from "./components/Sidebar";
import { EventsPanel } from "./components/EventsPanel";
import { FactCheckPanel } from "./components/FactCheckPanel";
import { LandingPage } from "./components/LandingPage";

type View = WorkspaceSection | "add";
type Toast = { kind: "success" | "error" | "info"; message: string };

const sectionTitles: Record<WorkspaceSection, { eyebrow: string; title: string }> = {
  overview: { eyebrow: "RESEARCH WORKSPACE", title: "Overview" },
  sources: { eyebrow: "RESEARCH WORKSPACE", title: "Articles" },
  claims: { eyebrow: "RESEARCH WORKSPACE", title: "Claims" },
  dedupe: { eyebrow: "RESEARCH WORKSPACE", title: "Duplicate coverage" },
  events: { eyebrow: "RESEARCH WORKSPACE", title: "Events" },
  factcheck: { eyebrow: "EVIDENCE REVIEW", title: "Fact checks" },
  report: { eyebrow: "RESEARCH WORKSPACE", title: "Reports" },
};

function getErrorMessage(error: unknown) {
  if (error instanceof ApiError) {
    return error.status === 0
      ? "Could not reach the analysis service. Start the FastAPI server and try again."
      : error.message;
  }
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

function articleFromError(error: unknown): Article | null {
  if (!(error instanceof ApiError) || !error.payload || typeof error.payload !== "object") return null;
  const payload = error.payload as { article?: Article };
  return payload.article && typeof payload.article.id === "number" ? payload.article : null;
}

function ClockLabel() {
  const now = new Date();
  return <span className="topbar-date">{now.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}</span>;
}

export default function App() {
  const [view, setView] = useState<View>("overview");
  const [showLanding, setShowLanding] = useState(true);
  const [articles, setArticles] = useState<Article[]>([]);
  const [failures, setFailures] = useState<IngestionFailure[]>([]);
  const [deduplication, setDeduplication] = useState<DeduplicationStatus | null>(null);
  const [eventData, setEventData] = useState<EventClustersResponse | null>(null);
  const [eventSuggestions, setEventSuggestions] = useState<EventSuggestion[]>([]);
  const [eventComparison, setEventComparison] = useState<EventComparison | null>(null);
  const [comparingClusterId, setComparingClusterId] = useState<number | null>(null);
  const [reports, setReports] = useState<Report[]>([]);
  const [factChecks, setFactChecks] = useState<FactCheckDashboard | null>(null);
  const [selectedReport, setSelectedReport] = useState<Report | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [selectedArticleId, setSelectedArticleId] = useState<number | null>(null);
  const [rejectedByArticle, setRejectedByArticle] = useState<Record<number, Array<{ item_index: number; paragraph_index: number | null; quote: string | null; claim_text: string | null; reason: string }>>>({});
  const [apiOnline, setApiOnline] = useState(false);
  const [initialLoading, setInitialLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [ingesting, setIngesting] = useState(false);
  const [dedupeRunning, setDedupeRunning] = useState(false);
  const [eventBusy, setEventBusy] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [busyAction, setBusyAction] = useState<"summarize" | "extract" | "classify" | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);

  const refreshData = useCallback(async (showSpinner = false) => {
    if (showSpinner) setRefreshing(true);
    const results = await Promise.allSettled([
      api.health(),
      api.articles(),
      api.failures(),
      api.deduplication(),
      api.eventClusters(),
      api.reports(),
      api.factChecks(),
    ]);
    const [healthResult, articlesResult, failuresResult, dedupeResult, eventResult, reportsResult, factChecksResult] = results;
    setApiOnline(healthResult.status === "fulfilled");
    if (healthResult.status === "fulfilled") setHealth(healthResult.value);
    if (articlesResult.status === "fulfilled") setArticles(articlesResult.value);
    if (failuresResult.status === "fulfilled") setFailures(failuresResult.value);
    if (dedupeResult.status === "fulfilled") setDeduplication(dedupeResult.value);
    if (eventResult.status === "fulfilled") setEventData(eventResult.value);
    if (reportsResult.status === "fulfilled") {
      setReports(reportsResult.value);
      setSelectedReport((current) => current ? reportsResult.value.find((report) => report.id === current.id) ?? current : null);
    }
    if (factChecksResult.status === "fulfilled") setFactChecks(factChecksResult.value);
    setInitialLoading(false);
    setRefreshing(false);
  }, []);

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), 5200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const selectedArticle = useMemo(
    () => articles.find((article) => article.id === selectedArticleId) ?? null,
    [articles, selectedArticleId],
  );
  const totalClaims = useMemo(() => articles.reduce((sum, article) => sum + article.claims.length, 0), [articles]);

  const mergeArticle = useCallback((article: Article) => {
    setArticles((existing) => {
      const found = existing.some((item) => item.id === article.id);
      const next = found ? existing.map((item) => item.id === article.id ? article : item) : [article, ...existing];
      return next.sort((a, b) => b.id - a.id);
    });
  }, []);

  const navigate = (section: WorkspaceSection) => {
    setShowLanding(false);
    setView(section);
    setSelectedArticleId(null);
  };

  const openArticle = (article: Article) => {
    setShowLanding(false);
    setSelectedArticleId(article.id);
    setView("sources");
  };

  const handleIngest = async (request: IngestRequest) => {
    setShowLanding(false);
    setIngesting(true);
    setToast(null);
    try {
      if (request.kind === "manual") {
        const article = await api.ingestManual(request.payload);
        mergeArticle(article);
        setSelectedArticleId(article.id);
        setView("sources");
        setToast({ kind: "success", message: "Article added. Review its summary and grounded claims." });
      } else if (request.kind === "url") {
        const article = await api.ingestUrl(request.payload);
        mergeArticle(article);
        setSelectedArticleId(article.id);
        setView("sources");
        setToast({ kind: "success", message: "Article fetched and stored." });
      } else if (request.kind === "pdf") {
        const article = await api.ingestPdf(request.payload);
        mergeArticle(article);
        setSelectedArticleId(article.id);
        setView("sources");
        setToast({ kind: "success", message: "PDF text extracted and stored for analysis." });
      } else {
        const result = await api.ingestRss(request.payload);
        const availableArticles = result.items.flatMap((item) => item.article ? [item.article] : []);
        availableArticles.forEach(mergeArticle);
        setView("sources");
        if (availableArticles[0]) setSelectedArticleId(availableArticles[0].id);
        setToast({
          kind: result.failed_count > 0 || result.summary_unavailable_count > 0 ? "info" : "success",
          message: `Feed checked: ${result.ingested_count} ingested, ${result.partial_excerpt_count} partial, ${result.failed_count} failed${result.summary_unavailable_count ? ` · ${result.summary_unavailable_count} summaries unavailable` : ""}.`,
        });
      }
      await refreshData();
    } catch (error) {
      const storedArticle = articleFromError(error);
      if (storedArticle) {
        mergeArticle(storedArticle);
        setSelectedArticleId(storedArticle.id);
        setView("sources");
      }
      setToast({ kind: "error", message: getErrorMessage(error) });
      await refreshData();
    } finally {
      setIngesting(false);
    }
  };

  const handleArticleAction = async (action: "summarize" | "extract" | "classify") => {
    if (!selectedArticle) return;
    setBusyAction(action);
    setToast(null);
    try {
      if (action === "summarize") {
        const article = await api.summarize(selectedArticle.id);
        mergeArticle(article);
        setToast({ kind: "success", message: "Summary refreshed." });
      } else if (action === "extract") {
        const result = await api.extractClaims(selectedArticle.id);
        setRejectedByArticle((state) => ({ ...state, [selectedArticle.id]: result.rejected_claims }));
        setToast({ kind: "success", message: `Claim extraction finished: ${result.accepted_claims.length} accepted, ${result.rejected_claims.length} rejected by grounding${result.cache_hit ? " · cached result" : ""}.` });
      } else {
        const result = await api.classifyClaims(selectedArticle.id);
        setToast({ kind: "success", message: `${result.claims.length} claims classified. Review each label before using it.` });
      }
      await refreshData();
    } catch (error) {
      const storedArticle = articleFromError(error);
      if (storedArticle) mergeArticle(storedArticle);
      setToast({ kind: "error", message: getErrorMessage(error) });
      await refreshData();
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteClaim = async (claim: Article["claims"][number]) => {
    if (!selectedArticle) return;
    const confirmed = window.confirm("Remove this claim from the review ledger? The article and source paragraph will be kept.");
    if (!confirmed) return;
    try {
      await api.deleteClaim(selectedArticle.id, claim.id);
      setToast({ kind: "success", message: "Claim removed from the ledger." });
      await refreshData();
    } catch (error) {
      setToast({ kind: "error", message: getErrorMessage(error) });
    }
  };

  const handleManualClaim = async (articleId: number, payload: {
    paragraph_index: number;
    quote: string;
    claim_text: string;
    source_flag: Article["claims"][number]["source_flag"];
  }) => {
    try {
      await api.addManualClaim(articleId, payload);
      setToast({ kind: "success", message: "Human-reviewed claim saved after exact quote verification." });
      await refreshData();
      return true;
    } catch (error) {
      setToast({ kind: "error", message: getErrorMessage(error) });
      return false;
    }
  };

  const runDeduplication = async () => {
    setDedupeRunning(true);
    try {
      const result = await api.runDeduplication();
      setDeduplication(result);
      setToast({ kind: result.near_dedup_status === "unavailable" ? "info" : "success", message: `${result.exact_duplicates.length} exact and ${result.near_duplicates.length} near duplicate relationships recorded.${result.near_dedup_status === "unavailable" ? " Near matching is unavailable; exact matching still ran." : ""}` });
      await refreshData();
    } catch (error) {
      setToast({ kind: "error", message: getErrorMessage(error) });
    } finally {
      setDedupeRunning(false);
    }
  };

  const suggestEvents = async () => {
    setEventBusy(true);
    try {
      setEventSuggestions(await api.suggestEventClusters());
      setToast({ kind: "success", message: "Local similarity suggestions are ready for review." });
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setEventBusy(false); }
  };

  const createEvent = async (label: string, articleIds: number[]) => {
    setEventBusy(true);
    try {
      await api.createEventCluster(label, articleIds);
      setEventComparison(null);
      setEventSuggestions((items) => items.filter((item) => !item.article_ids.some((id) => articleIds.includes(id))));
      setToast({ kind: "success", message: `Created event “${label.trim()}”.` });
      await refreshData();
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setEventBusy(false); }
  };

  const updateEvent = async (id: number, label: string, articleIds: number[]) => {
    setEventBusy(true);
    try { await api.updateEventCluster(id, label, articleIds); setEventComparison(null); setToast({ kind: "success", message: "Event label saved." }); await refreshData(); }
    catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setEventBusy(false); }
  };

  const deleteEvent = async (id: number) => {
    if (!window.confirm("Remove this event and its article assignments? The articles themselves will remain.")) return;
    setEventBusy(true);
    try { await api.deleteEventCluster(id); setEventComparison(null); setToast({ kind: "success", message: "Event removed; articles remain in the library." }); await refreshData(); }
    catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setEventBusy(false); }
  };

  const compareEvent = async (id: number) => {
    setComparingClusterId(id);
    setEventComparison(null);
    try {
      setEventComparison(await api.compareEvent(id));
      setToast({ kind: "success", message: "Cited comparison is ready. Review the source paragraphs and potential coverage gaps." });
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setComparingClusterId(null); }
  };

  const openComparisonArticle = async (id: number) => {
    try { openArticle(await api.article(id)); }
    catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
  };

  const createReport = async (eventId: number, claimIds: number[]) => {
    setReportBusy(true);
    try {
      const report = await api.createReport(eventId, claimIds);
      setSelectedReport(report);
      setReports((current) => [report, ...current.filter((item) => item.id !== report.id)]);
      setToast({ kind: "success", message: "Cited report assembled and saved." });
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
    finally { setReportBusy(false); }
  };

  const runFactChecks = async (articleId: number) => {
    try {
      await api.runFactChecks(articleId);
      await refreshData();
      setToast({ kind: "success", message: "Fact-check search finished. Confirm matching claims before they affect the percentage." });
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
  };

  const decideFactCheckMatch = async (articleId: number, claimId: number, reviewUrl: string, matchStatus: "confirmed" | "rejected") => {
    try {
      await api.decideFactCheckMatch(articleId, claimId, reviewUrl, matchStatus);
      await refreshData();
      setToast({ kind: "success", message: matchStatus === "confirmed" ? "Fact-check match confirmed; percentage updated." : "Result marked as a different claim." });
    } catch (error) { setToast({ kind: "error", message: getErrorMessage(error) }); }
  };

  const section = view === "add" ? "sources" : view;
  const header = sectionTitles[section];
  const breadcrumbTitle = selectedArticle ? "Article detail" : view === "add" ? "Start an analysis" : header.title;

  if (showLanding) {
    return <LandingPage
      onOpenWorkspace={() => { setShowLanding(false); setView("overview"); }}
      onStartAnalysis={() => { setShowLanding(false); setView("add"); setSelectedArticleId(null); }}
    />;
  }

  return (
    <div className="app-frame">
      <Sidebar
        active={section}
        articleCount={articles.length}
        claimCount={totalClaims}
        apiOnline={apiOnline}
        onNavigate={navigate}
        onAddArticles={() => { setView("add"); setSelectedArticleId(null); }}
      />

      <div className="main-column">
        <header className="topbar">
          <div className="breadcrumb"><button className="breadcrumb-home" onClick={() => setShowLanding(true)}>Fieldnotes</button><span className="breadcrumb-slash">/</span><strong>{breadcrumbTitle}</strong></div>
          <div className="topbar-actions"><ClockLabel /><span className={`api-status ${apiOnline ? "connected" : "disconnected"}`}><i />{apiOnline ? "API connected" : "API offline"}</span><button className="icon-button topbar-refresh" onClick={() => void refreshData(true)} disabled={refreshing} aria-label="Refresh workspace">{refreshing ? <LoaderCircle className="spin" size={17} /> : <RefreshCw size={16} />}</button></div>
        </header>

        <main className="main-content">
          {!apiOnline && !initialLoading && <div className="connection-banner"><AlertCircle size={17} /><div><strong>Analysis service is not reachable</strong><span>Start the FastAPI server on port 8000, then refresh this workspace.</span></div><button className="text-button" onClick={() => void refreshData(true)}>Retry <RefreshCw size={13} /></button></div>}
          {initialLoading ? <div className="loading-state"><span className="spinner dark-spinner" /><p>Connecting to your research workspace…</p></div> : (
            selectedArticle ? <ArticleWorkspace
              key={selectedArticle.id}
              article={selectedArticle}
              modelAvailable={health?.model_available ?? false}
              busyAction={busyAction}
              rejectedClaims={rejectedByArticle[selectedArticle.id] ?? []}
              onBack={() => { setSelectedArticleId(null); setView("sources"); }}
              onAction={(action) => void handleArticleAction(action)}
              onDeleteClaim={(claim) => void handleDeleteClaim(claim)}
              onAddClaim={(payload) => handleManualClaim(selectedArticle.id, payload)}
            /> : view === "overview" ? <OverviewPanel
              articles={articles}
              failures={failures}
              dedupe={deduplication}
              health={health}
              onSelectArticle={openArticle}
              onNavigate={navigate}
              onAddArticles={() => setView("add")}
            /> : view === "add" ? <div className="page-stack"><div className="page-intro"><div><p className="eyebrow">NEW COVERAGE</p><h1>Start an analysis</h1><p>Add sources from a link, a document, a feed, or text you already have.</p></div><button className="text-button" onClick={() => setView("sources")}>Back to library <X size={14} /></button></div><IngestPanel busy={ingesting} onSubmit={handleIngest} /></div> : view === "sources" ? <div className="page-stack"><div className="page-intro"><div><p className="eyebrow">RESEARCH WORKSPACE</p><h1>Article library</h1><p>Browse sources, inspect indexed paragraphs, and review each article’s analysis state.</p></div><button className="button button-primary" onClick={() => setView("add")}>Add sources <span className="button-plus">+</span></button></div><ArticleList articles={articles} onSelect={openArticle} />{failures.length > 0 && <section className="panel-card failure-list-card"><div className="section-heading"><div><p className="eyebrow">RETAINED FAILURES</p><h2>Items needing attention</h2></div><span className="count-pill">{failures.length}</span></div><div className="failure-table">{failures.map((failure) => <div className="failure-row" key={failure.id}><span className="failure-stage">{failure.ingest_mode} · {failure.stage}</span><span className="failure-url">{failure.url}</span><span className="failure-attempts">{failure.attempts} attempts</span><span className="failure-error">{failure.error_message}</span></div>)}</div></section>}</div> : view === "claims" ? <ClaimsPanel articles={articles} onSelectArticle={openArticle} /> : view === "dedupe" ? <DeduplicationPanel articles={articles} status={deduplication} busy={dedupeRunning} onRun={() => void runDeduplication()} /> : view === "events" ? (eventData ? <EventsPanel data={eventData} suggestions={eventSuggestions} busy={eventBusy} onSuggest={() => void suggestEvents()} onCreate={(label, ids) => void createEvent(label, ids)} onUpdate={(id, label, ids) => void updateEvent(id, label, ids)} onDelete={(id) => void deleteEvent(id)} comparison={eventComparison} comparingClusterId={comparingClusterId} onCompare={(id) => void compareEvent(id)} onOpenArticle={(id) => void openComparisonArticle(id)} /> : <div className="loading-state"><span className="spinner dark-spinner" /><p>Loading event groups…</p></div>) : view === "factcheck" ? <FactCheckPanel data={factChecks} onCheck={(id) => runFactChecks(id)} onDecision={(articleId, claimId, url, decision) => void decideFactCheckMatch(articleId, claimId, url, decision)} /> : <ReportPanel articles={articles} events={eventData} reports={reports} selectedReport={selectedReport} busy={reportBusy} onCreate={(eventId, claimIds) => void createReport(eventId, claimIds)} onSelectReport={setSelectedReport} onOpenArticle={(id) => void openComparisonArticle(id)} />
          )}
        </main>

        <footer className="app-footer"><span>Fieldnotes <i>·</i> News Analysis Assistant</span><span>Every accepted claim keeps its source paragraph.</span></footer>
      </div>

      {toast && <div className={`toast toast-${toast.kind}`} role="status"><span className="toast-icon">{toast.kind === "error" ? <AlertCircle size={17} /> : <Check size={17} />}</span><span>{toast.message}</span><button className="toast-close" onClick={() => setToast(null)} aria-label="Dismiss notification"><X size={15} /></button></div>}
      <button className="help-fab" title="Review grounded claims" onClick={() => navigate("claims")} aria-label="Open claim ledger"><CircleHelp size={18} /></button>
      <button className="mobile-add" onClick={() => { setView("add"); setSelectedArticleId(null); }}>+ Add sources</button>
    </div>
  );
}
