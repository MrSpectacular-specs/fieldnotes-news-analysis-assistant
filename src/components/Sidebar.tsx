import {
  BadgeCheck,
  BadgeAlert,
  FileText,
  LayoutDashboard,
  LibraryBig,
  Layers3,
  Network,
  Plus,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export type WorkspaceSection = "overview" | "sources" | "claims" | "dedupe" | "events" | "factcheck" | "report";

type SidebarProps = {
  active: WorkspaceSection;
  articleCount: number;
  claimCount: number;
  apiOnline: boolean;
  onNavigate: (section: WorkspaceSection) => void;
  onAddArticles: () => void;
};

const navigation: { id: WorkspaceSection; label: string; icon: LucideIcon; count?: "articles" | "claims"; locked?: boolean }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "sources", label: "Articles", icon: LibraryBig, count: "articles" },
  { id: "claims", label: "Claims", icon: BadgeCheck, count: "claims" },
  { id: "dedupe", label: "Duplicates", icon: Network },
  { id: "events", label: "Events", icon: Layers3 },
  { id: "factcheck", label: "Fact checks", icon: BadgeAlert },
  { id: "report", label: "Reports", icon: FileText },
];

export function Sidebar({
  active,
  articleCount,
  claimCount,
  apiOnline,
  onNavigate,
  onAddArticles,
}: SidebarProps) {
  return (
    <aside className="sidebar">
      <div className="brand-lockup">
        <div className="brand-mark" aria-hidden="true"><img src="/fieldnotes-mark.svg" alt="" /></div>
        <div>
          <div className="brand-name">Fieldnotes</div>
          <div className="brand-caption">NEWS ANALYSIS</div>
        </div>
      </div>

      <button className="new-analysis-button" onClick={onAddArticles} aria-label="Start an analysis" title="Start an analysis">
        <Plus size={17} strokeWidth={2.5} />
        <span>Start an analysis</span>
      </button>

      <nav className="main-navigation" aria-label="Main navigation">
        <p className="nav-heading">WORKSPACE</p>
        {navigation.map(({ id, label, icon: Icon, count, locked }) => {
          const value = count === "articles" ? articleCount : count === "claims" ? claimCount : null;
          return (
            <button
              key={id}
              className={`nav-item ${active === id ? "active" : ""} ${locked ? "nav-item-locked" : ""}`}
              onClick={() => onNavigate(id)}
              aria-current={active === id ? "page" : undefined}
              aria-label={label}
              title={label}
            >
              <Icon size={18} strokeWidth={1.8} />
              <span>{label}</span>
              {locked ? <span className="nav-lock" aria-label="Locked">LOCKED</span> : value !== null && value > 0 ? <span className="nav-count">{value}</span> : null}
            </button>
          );
        })}
      </nav>

      <div className="sidebar-bottom">
        <div className={`connection-card ${apiOnline ? "online" : "offline"}`}>
          <span className="connection-dot" />
          <div>
            <strong>{apiOnline ? "Workspace connected" : "API not connected"}</strong>
            <small>{apiOnline ? "Local analysis service" : "Start the FastAPI service"}</small>
          </div>
        </div>
        <div className="sidebar-footer">
          <span className="footer-mark">F</span>
          <span>Grounded in source text</span>
        </div>
      </div>
    </aside>
  );
}
