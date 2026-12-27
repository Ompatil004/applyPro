import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Briefcase,
  FileText,
  Lock,
  QrCode,
  Settings,
  Smartphone,
  UserCheck,
} from "lucide-react";
import { AuthLockedError, api } from "./api";
import { ConnectModal } from "./components/ConnectModal";
import { DashboardView } from "./components/DashboardView";
import { PinLockScreen } from "./components/PinLockScreen";
import { ProfileView } from "./components/ProfileView";
import { ResumeStudioView } from "./components/ResumeStudioView";
import { SettingsView } from "./components/SettingsView";
import type { AppSettingsPublic, AuthStatus, JobRecord, MasterProfile } from "./types";

type NavPage = "dashboard" | "profile" | "studio" | "settings";

function extractInitialSharedUrl(): string {
  const params = new URLSearchParams(window.location.search);
  const direct = params.get("share_url") || params.get("add") || "";
  if (direct.trim()) return direct.trim();
  const txt = params.get("share_text") || "";
  const match = txt.match(/https?:\/\/[^\s]+/i);
  return match ? match[0] : "";
}

export function App() {
  const [page, setPage] = useState<NavPage>("dashboard");
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [profile, setProfile] = useState<MasterProfile | null>(null);
  const [settings, setSettings] = useState<AppSettingsPublic | null>(null);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [sseOnline, setSseOnline] = useState(false);
  const [connectOpen, setConnectOpen] = useState(false);
  const [sharedUrl, setSharedUrl] = useState(() => extractInitialSharedUrl());

  const loadAppData = useCallback(async () => {
    try {
      const auth = await api.getAuthStatus();
      setAuthStatus(auth);
      if (auth.locked) return;
      const [j, p, s] = await Promise.all([api.listJobs(), api.getProfile(), api.getSettings()]);
      setJobs(j);
      setProfile(p);
      setSettings(s);
    } catch (err) {
      if (err instanceof AuthLockedError) {
        setAuthStatus((prev) =>
          prev ? { ...prev, locked: true } : { locked: true, pin_enabled: true, has_pin: true, is_localhost: false, require_pin_on_localhost: false }
        );
      }
    }
  }, []);

  const refreshJobs = useCallback(async () => {
    try {
      const data = await api.listJobs();
      setJobs(data);
    } catch (err) {
      if (err instanceof AuthLockedError) {
        setAuthStatus((prev) => (prev ? { ...prev, locked: true } : prev));
      }
    }
  }, []);

  useEffect(() => {
    void loadAppData();
    if (sharedUrl && window.location.search) {
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, [loadAppData, sharedUrl]);

  useEffect(() => {
    if (!authStatus || authStatus.locked) {
      setSseOnline(false);
      return;
    }
    const source = new EventSource("/api/events");
    source.addEventListener("connected", () => setSseOnline(true));
    source.addEventListener("ping", () => setSseOnline(true));
    source.addEventListener("job_updated", (evt) => {
      try {
        const updated = JSON.parse((evt as MessageEvent).data) as JobRecord;
        setJobs((prev) => {
          const exists = prev.some((j) => j.id === updated.id);
          if (exists) {
            return prev.map((j) => (j.id === updated.id ? updated : j));
          }
          return [updated, ...prev];
        });
      } catch {
        // ignore malformed event
      }
    });
    source.onerror = () => setSseOnline(false);
    return () => source.close();
  }, [authStatus?.locked]);

  const stats = useMemo(() => {
    const submitted = jobs.filter((j) => j.status === "SUBMITTED").length;
    const needsAction = jobs.filter(
      (j) => j.status === "WAITING_USER" || j.status === "READY_TO_SUBMIT"
    ).length;
    const running = jobs.filter((j) =>
      ["QUEUED", "SCRAPING", "TAILORING", "FILLING"].includes(j.status)
    ).length;
    return { total: jobs.length, submitted, needsAction, running };
  }, [jobs]);

  async function handleLockNow() {
    await api.logout();
    setAuthStatus((prev) => (prev ? { ...prev, locked: true } : prev));
  }

  if (authStatus === null) {
    return (
      <div className="lock-screen">
        <div className="card" style={{ padding: "24px 32px", color: "var(--text-muted)" }}>
          Loading AutoApply...
        </div>
      </div>
    );
  }

  if (authStatus.locked) {
    return <PinLockScreen onUnlocked={loadAppData} />;
  }

  return (
    <div className="app-shell">
      {/* Mobile / Tablet Compact Top Bar */}
      <header className="mobile-header">
        <div className="brand" style={{ padding: 0 }}>
          <div className="brand-icon" style={{ width: 32, height: 32, fontSize: "0.86rem" }}>
            AA
          </div>
          <div>
            <div className="brand-title" style={{ fontSize: "0.96rem" }}>
              AutoApply
            </div>
            <div className="brand-sub" style={{ display: "flex", alignItems: "center", gap: 5 }}>
              <span className={`live-dot ${sseOnline ? "" : "offline"}`} style={{ width: 6, height: 6 }} />
              {sseOnline ? "Connected" : "Reconnecting"}
            </div>
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            className="btn btn-secondary btn-sm"
            style={{ background: "#1e293b", borderColor: "#334155", color: "#e2e8f0" }}
            onClick={() => setConnectOpen(true)}
            title="Open on Phone / QR"
          >
            <QrCode size={15} /> Phone
          </button>
          {settings?.pin_enabled && (
            <button
              className="btn btn-secondary btn-sm"
              style={{ background: "#1e293b", borderColor: "#334155", color: "#e2e8f0" }}
              onClick={() => void handleLockNow()}
              title="Lock session"
            >
              <Lock size={15} />
            </button>
          )}
        </div>
      </header>

      {/* Desktop Sidebar */}
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">AA</div>
          <div>
            <div className="brand-title">AutoApply</div>
            <div className="brand-sub">Workday & ATS Copilot</div>
          </div>
        </div>

        <nav className="nav-list">
          <button
            className={`nav-btn ${page === "dashboard" ? "active" : ""}`}
            onClick={() => setPage("dashboard")}
          >
            <span className="nav-btn-left">
              <Briefcase size={17} /> Apply & Queue
            </span>
            {stats.needsAction > 0 && <span className="nav-badge">{stats.needsAction}</span>}
          </button>

          <button
            className={`nav-btn ${page === "profile" ? "active" : ""}`}
            onClick={() => setPage("profile")}
          >
            <span className="nav-btn-left">
              <UserCheck size={17} /> Master Profile
            </span>
          </button>

          <button
            className={`nav-btn ${page === "studio" ? "active" : ""}`}
            onClick={() => setPage("studio")}
          >
            <span className="nav-btn-left">
              <FileText size={17} /> Resume Studio
            </span>
          </button>

          <button
            className={`nav-btn ${page === "settings" ? "active" : ""}`}
            onClick={() => setPage("settings")}
          >
            <span className="nav-btn-left">
              <Settings size={17} /> Q&A & Settings
            </span>
          </button>
        </nav>

        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <button
            className="nav-btn"
            style={{ background: "rgba(99, 102, 241, 0.14)", color: "#c7d2fe", border: "1px solid rgba(99, 102, 241, 0.35)" }}
            onClick={() => setConnectOpen(true)}
          >
            <span className="nav-btn-left">
              <Smartphone size={17} /> Open on Phone
            </span>
            <QrCode size={15} />
          </button>
          {settings?.pin_enabled && (
            <button className="nav-btn" onClick={() => void handleLockNow()}>
              <span className="nav-btn-left">
                <Lock size={17} /> Lock Session
              </span>
            </button>
          )}
        </div>

        <div className="sidebar-stats">
          <div className="stat-row">
            <span>Submitted</span>
            <strong>{stats.submitted}</strong>
          </div>
          <div className="stat-row">
            <span>Needs Action</span>
            <strong>{stats.needsAction}</strong>
          </div>
          <div className="stat-row">
            <span>Active / Queued</span>
            <strong>{stats.running}</strong>
          </div>
          <div className="stat-row">
            <span>Total Tracked</span>
            <strong>{stats.total}</strong>
          </div>
          <div className="live-pill">
            <span className={`live-dot ${sseOnline ? "" : "offline"}`} />
            <span>{sseOnline ? "Live Runner Connected" : "Reconnecting..."}</span>
          </div>
        </div>
      </aside>

      <main className="main-content">
        {page === "dashboard" && (
          <DashboardView
            jobs={jobs}
            profile={profile}
            settings={settings}
            initialSharedUrl={sharedUrl}
            onConsumedSharedUrl={() => setSharedUrl("")}
            onRefreshJobs={refreshJobs}
            onNavigateProfile={() => setPage("profile")}
          />
        )}
        {page === "profile" && (
          <ProfileView profile={profile} onSaved={(updated) => setProfile(updated)} />
        )}
        {page === "studio" && <ResumeStudioView />}
        {page === "settings" && (
          <SettingsView
            settings={settings}
            onSettingsUpdated={(s) => {
              setSettings(s);
              void loadAppData();
            }}
            onOpenConnect={() => setConnectOpen(true)}
          />
        )}
      </main>

      {/* Mobile Bottom Tab Bar */}
      <nav className="mobile-bottom-nav" aria-label="Mobile navigation">
        <button
          className={`mobile-tab ${page === "dashboard" ? "active" : ""}`}
          onClick={() => setPage("dashboard")}
        >
          <span className="mobile-tab-icon">
            <Briefcase size={19} />
            {stats.needsAction > 0 && <span className="mobile-tab-badge">{stats.needsAction}</span>}
          </span>
          <span>Apply</span>
        </button>
        <button
          className={`mobile-tab ${page === "profile" ? "active" : ""}`}
          onClick={() => setPage("profile")}
        >
          <UserCheck size={19} />
          <span>Profile</span>
        </button>
        <button
          className={`mobile-tab ${page === "studio" ? "active" : ""}`}
          onClick={() => setPage("studio")}
        >
          <FileText size={19} />
          <span>Studio</span>
        </button>
        <button
          className={`mobile-tab ${page === "settings" ? "active" : ""}`}
          onClick={() => setPage("settings")}
        >
          <Settings size={19} />
          <span>Settings</span>
        </button>
      </nav>

      <ConnectModal
        open={connectOpen}
        onClose={() => setConnectOpen(false)}
        settings={settings}
        onGoToSettings={() => setPage("settings")}
      />
    </div>
  );
}

export default App;
