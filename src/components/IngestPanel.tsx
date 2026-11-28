import { useState, type FormEvent } from "react";
import { FileText, Link2, Plus, Rss, Type } from "lucide-react";

export type IngestRequest =
  | { kind: "manual"; payload: { raw_text: string; title?: string; outlet_name?: string; author?: string } }
  | { kind: "url"; payload: { url: string; outlet_name?: string } }
  | { kind: "pdf"; payload: FormData }
  | { kind: "rss"; payload: { feed_url: string; outlet_name?: string } };

type IngestPanelProps = {
  busy: boolean;
  onSubmit: (request: IngestRequest) => Promise<void>;
};

type IngestMode = IngestRequest["kind"];

const modes: { id: IngestMode; label: string; icon: typeof Link2 }[] = [
  { id: "url", label: "Article URL", icon: Link2 },
  { id: "manual", label: "Paste text", icon: Type },
  { id: "pdf", label: "Upload PDF", icon: FileText },
  { id: "rss", label: "RSS feed", icon: Rss },
];

export function IngestPanel({ busy, onSubmit }: IngestPanelProps) {
  const [mode, setMode] = useState<IngestMode>("url");

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const value = (name: string) => String(data.get(name) ?? "").trim();

    if (mode === "url") {
      await onSubmit({ kind: mode, payload: { url: value("url"), outlet_name: value("outlet") || undefined } });
    } else if (mode === "manual") {
      await onSubmit({
        kind: mode,
        payload: {
          raw_text: value("raw_text"),
          title: value("title") || undefined,
          outlet_name: value("outlet") || undefined,
          author: value("author") || undefined,
        },
      });
    } else if (mode === "rss") {
      await onSubmit({ kind: mode, payload: { feed_url: value("feed_url"), outlet_name: value("outlet") || undefined } });
    } else {
      const file = data.get("file");
      if (!(file instanceof File) || !file.size) return;
      const payload = new FormData();
      payload.append("file", file);
      for (const field of ["title", "outlet_name", "author", "published_at", "language"]) {
        const fieldValue = value(field);
        if (fieldValue) payload.append(field, fieldValue);
      }
      await onSubmit({ kind: mode, payload });
    }
    form.reset();
  };

  return (
    <section className="ingest-panel panel-card">
      <div className="panel-heading-row">
        <div>
          <p className="eyebrow">SOURCE TYPE</p>
          <h2>Choose how to add an article</h2>
          <p className="muted-copy">Use a link, paste text, upload a PDF, or import an RSS feed.</p>
        </div>
      </div>

      <div className="ingest-tabs" role="tablist" aria-label="Ingestion method">
        {modes.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={mode === id}
            className={`ingest-tab ${mode === id ? "selected" : ""}`}
            onClick={() => setMode(id)}
          >
            <Icon size={16} /> {label}
          </button>
        ))}
      </div>

      <form className="ingest-form" onSubmit={submit}>
        {mode === "url" && (
          <>
            <label className="field-label" htmlFor="article-url">Article URL</label>
            <div className="input-with-icon"><Link2 size={17} /><input id="article-url" name="url" type="url" placeholder="https://news.example.com/story" required /></div>
            <label className="field-label" htmlFor="url-outlet">Outlet <span>Optional</span></label>
            <input id="url-outlet" name="outlet" type="text" placeholder="Outlet name" />
            <p className="field-hint">Paywalled and blocked pages may need the paste-text option.</p>
          </>
        )}
        {mode === "manual" && (
          <>
            <div className="field-grid">
              <div><label className="field-label" htmlFor="manual-title">Article title</label><input id="manual-title" name="title" placeholder="What happened?" /></div>
              <div><label className="field-label" htmlFor="manual-outlet">Outlet</label><input id="manual-outlet" name="outlet" placeholder="Publication name" /></div>
            </div>
            <label className="field-label" htmlFor="manual-author">Author <span>Optional</span></label>
            <input id="manual-author" name="author" placeholder="Byline" />
            <label className="field-label" htmlFor="manual-text">Article text</label>
            <textarea id="manual-text" name="raw_text" rows={7} placeholder="Paste article text here…" required />
            <p className="field-hint">Text is used for analysis and paragraph-level claim citations.</p>
          </>
        )}
        {mode === "pdf" && (
          <>
            <label className="file-drop" htmlFor="article-file">
              <span className="file-icon"><FileText size={20} /></span>
              <strong>Choose a PDF file</strong>
              <small>Text-based PDF, up to the server’s upload limit</small>
              <input id="article-file" name="file" type="file" accept="application/pdf,.pdf" required />
            </label>
            <div className="field-grid">
              <div><label className="field-label" htmlFor="pdf-title">Article title <span>Optional</span></label><input id="pdf-title" name="title" placeholder="Title" /></div>
              <div><label className="field-label" htmlFor="pdf-outlet">Outlet <span>Optional</span></label><input id="pdf-outlet" name="outlet_name" placeholder="Publication name" /></div>
            </div>
            <p className="field-hint">Scanned or encrypted PDFs are not supported. No OCR is performed.</p>
          </>
        )}
        {mode === "rss" && (
          <>
            <label className="field-label" htmlFor="feed-url">RSS feed URL</label>
            <div className="input-with-icon"><Rss size={17} /><input id="feed-url" name="feed_url" type="url" placeholder="https://news.example.com/feed.xml" required /></div>
            <label className="field-label" htmlFor="rss-outlet">Outlet <span>Optional</span></label>
            <input id="rss-outlet" name="outlet" placeholder="Publication name" />
            <p className="field-hint">Unfetchable stories appear as partial excerpts when the feed contains usable text.</p>
          </>
        )}
        <div className="form-footer">
          <span className="privacy-note">Analysis only · article bodies aren’t exported</span>
          <button className="button button-primary" type="submit" disabled={busy}>
            {busy ? <span className="spinner" /> : <Plus size={16} />}
            {busy ? "Adding source…" : mode === "rss" ? "Import feed" : "Add source"}
          </button>
        </div>
      </form>
    </section>
  );
}
