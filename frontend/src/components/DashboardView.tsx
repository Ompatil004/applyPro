import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  CheckCircle2,
  Clock,
  CornerDownLeft,
  ExternalLink,
  Eye,
  FileDown,
  FileText,
  Monitor,
  Play,
  RefreshCw,
  Send,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { AppSettingsPublic, JobRecord, JobStatus, MasterProfile } from "../types";

interface Props {
  jobs: JobRecord[];
  profile: MasterProfile | null;
  settings: AppSettingsPublic | null;
  initialSharedUrl?: string;
  onConsumedSharedUrl?: () => void;
  onRefreshJobs: () => Promise<void>;
  onNavigateProfile: () => void;
}

type FilterTab = "all" | "action" | "active" | "submitted" | "failed";

const ACTIVE_STATUSES = new Set<JobStatus>(["QUEUED", "SCRAPING", "TAILORING", "FILLING"]);
const ACTION_STATUSES = new Set<JobStatus>(["WAITING_USER", "READY_TO_SUBMIT"]);

export function DashboardView({
  jobs,
  profile,
  settings,
  initialSharedUrl,
  onConsumedSharedUrl,
  onRefreshJobs,
  onNavigateProfile,
}: Props) {
  const [urlsText, setUrlsText] = useState("");
  const [autoSubmit, setAutoSubmit] = useState(true);
  const [tailorResume, setTailorResume] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [filter, setFilter] = useState<FilterTab>("all");
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [mobileShowDetail, setMobileShowDetail] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [saveToQa, setSaveToQa] = useState(true);
  const [resumeModalJobId, setResumeModalJobId] = useState<string | null>(null);
  const [zoomedShotUrl, setZoomedShotUrl] = useState<string | null>(null);
  const [proofModalOpen, setProofModalOpen] = useState(false);
  const [proofTab, setProofTab] = useState<"data" | "pre_submit" | "confirmation">("data");
  const [remoteOpen, setRemoteOpen] = useState(false);
  const [remoteHasSession, setRemoteHasSession] = useState(false);
  const [remoteUrl, setRemoteUrl] = useState("");
  const [remoteTick, setRemoteTick] = useState(0);
  const [remoteTypeText, setRemoteTypeText] = useState("");
  const [remoteBusy, setRemoteBusy] = useState(false);
  const [remoteAutoRefresh, setRemoteAutoRefresh] = useState(false);
  const [tapMarker, setTapMarker] = useState<{ x: number; y: number } | null>(null);
  const [browserIsLogin, setBrowserIsLogin] = useState(false);
  const [browserAuthMode, setBrowserAuthMode] = useState<"login" | "register" | "email_verify" | "none">("none");
  const [browserHasCaptcha, setBrowserHasCaptcha] = useState(false);
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [loginCreateAccount, setLoginCreateAccount] = useState(false);
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginNotice, setLoginNotice] = useState("");

  useEffect(() => {
    if (initialSharedUrl) {
      setUrlsText((prev) => (prev.trim() ? `${prev.trim()}\n${initialSharedUrl}` : initialSharedUrl));
      onConsumedSharedUrl?.();
    }
  }, [initialSharedUrl, onConsumedSharedUrl]);

  useEffect(() => {
    if (settings) {
      setAutoSubmit(settings.default_auto_submit);
      setTailorResume(settings.default_tailor_resume);
    }
  }, [settings]);

  const filteredJobs = useMemo(() => {
    return jobs.filter((job) => {
      if (filter === "action") return ACTION_STATUSES.has(job.status);
      if (filter === "active") return ACTIVE_STATUSES.has(job.status);
      if (filter === "submitted") return job.status === "SUBMITTED";
      if (filter === "failed") return job.status === "FAILED" || job.status === "CANCELLED";
      return true;
    });
  }, [jobs, filter]);

  useEffect(() => {
    if (!selectedJobId && filteredJobs.length > 0) {
      setSelectedJobId(filteredJobs[0].id);
    } else if (selectedJobId && !jobs.some((j) => j.id === selectedJobId)) {
      setSelectedJobId(filteredJobs[0]?.id ?? null);
    }
  }, [jobs, filteredJobs, selectedJobId]);

  const selectedJob = useMemo(
    () => jobs.find((j) => j.id === selectedJobId) ?? null,
    [jobs, selectedJobId]
  );

  useEffect(() => {
    setLoginPassword("");
    setLoginNotice("");
    setLoginCreateAccount(false);
    if (profile?.personal.email && !loginEmail) {
      setLoginEmail(profile.personal.email);
    }
  }, [selectedJob?.id, profile?.personal.email]);

  useEffect(() => {
    if (!selectedJob) return;
    const initial: Record<string, string> = {};
    for (const pq of selectedJob.pending_questions) {
      initial[pq.field_id] = pq.user_answer ?? pq.suggested_answer ?? "";
    }
    setAnswers(initial);

    if (ACTION_STATUSES.has(selectedJob.status)) {
      void api
        .getPausedBrowserStatus(selectedJob.id)
        .then((st) => {
          setRemoteHasSession(st.has_live_session);
          setRemoteUrl(st.current_url);
          const mode = st.auth_mode ?? "none";
          setBrowserAuthMode(mode);
          setBrowserIsLogin(Boolean(st.is_login_wall || mode === "login" || mode === "register"));
          if (mode === "register") {
            setLoginCreateAccount(true);
          }
          const hasCap =
            Boolean(st.has_captcha) ||
            /captcha|human|robot|verification|security check/i.test(selectedJob.pause_reason);
          setBrowserHasCaptcha(hasCap);
          setRemoteAutoRefresh(hasCap);
          if (st.has_live_session && (hasCap || selectedJob.pending_questions.length === 0)) {
            setRemoteOpen(true);
            setRemoteTick((t) => t + 1);
          }
        })
        .catch(() => {
          setRemoteHasSession(false);
          setBrowserIsLogin(false);
          setBrowserAuthMode("none");
          setBrowserHasCaptcha(false);
          setRemoteAutoRefresh(false);
        });
    } else {
      setRemoteHasSession(false);
      setBrowserIsLogin(false);
      setBrowserAuthMode("none");
      setBrowserHasCaptcha(false);
      setRemoteAutoRefresh(false);
      setRemoteOpen(false);
    }
  }, [selectedJob?.id, selectedJob?.updated_at, selectedJob?.status]);

  useEffect(() => {
    if (!remoteOpen || !remoteHasSession || !remoteAutoRefresh || !selectedJob || !ACTION_STATUSES.has(selectedJob.status)) {
      return;
    }
    const timer = window.setInterval(() => {
      setRemoteTick((t) => t + 1);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [remoteOpen, remoteHasSession, remoteAutoRefresh, selectedJob?.id, selectedJob?.status]);

  async function handleQuickSignIn() {
    if (!selectedJob || loginBusy) return;
    if (!loginEmail.trim() || !loginPassword) {
      setLoginNotice("Enter both your email and password.");
      return;
    }
    setLoginBusy(true);
    setLoginNotice("");
    const pw = loginPassword;
    setLoginPassword("");
    try {
      const res = await api.signInPausedBrowser(selectedJob.id, {
        email: loginEmail.trim(),
        password: pw,
        create_account: loginCreateAccount,
        auto_resume: true,
      });
      setRemoteUrl(res.current_url);
      setRemoteTick((t) => t + 1);
      if (res.resumed) {
        setLoginNotice("Signed in cleanly! Resuming application automatically...");
        await onRefreshJobs();
      } else if (res.error_message) {
        setLoginNotice(res.error_message);
      }
    } catch (err) {
      setLoginNotice(err instanceof Error ? err.message : "Portal sign-in failed.");
    } finally {
      setLoginBusy(false);
    }
  }

  async function handleRemoteAction(
    payload: { action: "click" | "type" | "key" | "scroll"; x?: number; y?: number; text?: string; key?: string; delta_y?: number }
  ) {
    if (!selectedJob) return;
    setRemoteBusy(true);
    try {
      const res = await api.interactPausedBrowser(selectedJob.id, payload);
      setRemoteUrl(res.current_url);
      setRemoteTick((t) => t + 1);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Remote browser action failed.");
    } finally {
      setRemoteBusy(false);
    }
  }

  const actionJobs = useMemo(() => jobs.filter((j) => ACTION_STATUSES.has(j.status)), [jobs]);
  const failedJobs = useMemo(() => jobs.filter((j) => j.status === "FAILED"), [jobs]);
  const profileIncomplete = !profile?.personal.email || !profile?.personal.first_name;

  async function handleSubmitLinks(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg("");
    const urls = urlsText
      .split(/\r?\n/)
      .map((u) => u.trim())
      .filter(Boolean);
    if (urls.length === 0) {
      setErrorMsg("Paste at least one Workday or career portal job URL.");
      return;
    }
    setSubmitting(true);
    try {
      const created = await api.createJobs({
        urls,
        auto_submit: autoSubmit,
        tailor_resume: tailorResume,
        run_immediately: true,
      });
      setUrlsText("");
      if (created.length > 0) {
        setSelectedJobId(created[0].id);
        setMobileShowDetail(true);
      }
      await onRefreshJobs();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to queue job links.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleResumeSelected(autoSubmitAfter?: boolean) {
    if (!selectedJob || resuming) return;
    setErrorMsg("");
    setResuming(true);
    try {
      await api.resumeJob(selectedJob.id, {
        answers,
        save_to_qa_bank: saveToQa,
        auto_submit_after_resume: autoSubmitAfter,
      });
      await onRefreshJobs();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to resume job.");
    } finally {
      setResuming(false);
    }
  }

  async function handleRerun(id: string) {
    await api.rerunJob(id);
    await onRefreshJobs();
  }

  async function handleCancel(id: string) {
    await api.cancelJob(id);
    await onRefreshJobs();
  }

  async function handleDelete(id: string) {
    await api.deleteJob(id);
    await onRefreshJobs();
  }

  async function handleRetryAllFailed() {
    for (const j of failedJobs) {
      await api.rerunJob(j.id);
    }
    await onRefreshJobs();
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h1 className="page-title">Auto-Apply Queue</h1>
          <p className="page-subtitle">
            Paste Workday or company career links to tailor your resume, fill applications, and auto-submit cleanly.
          </p>
        </div>
      </div>

      {profileIncomplete && (
        <div className="alert alert-warning" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <AlertTriangle size={19} />
            <span>
              <strong>Master Profile incomplete:</strong> Upload your base resume or enter your name & email so forms can auto-fill.
            </span>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={onNavigateProfile}>
            Set Up Profile
          </button>
        </div>
      )}

      {actionJobs.length > 0 && (
        <div className="alert alert-warning" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <Clock size={18} />
            <span>
              <strong>{actionJobs.length} application(s)</strong> paused for login, CAPTCHA, or quick question input.
            </span>
          </div>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => {
              setFilter("action");
              setSelectedJobId(actionJobs[0].id);
              setMobileShowDetail(true);
            }}
          >
            Jump to Action Needed
          </button>
        </div>
      )}

      <form className="card" onSubmit={handleSubmitLinks} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="field-group">
          <label className="field-label" htmlFor="job-links-input">
            Job Application Link(s) — paste one URL or multiple URLs (one per line)
          </label>
          <textarea
            id="job-links-input"
            className="textarea"
            rows={3}
            placeholder={"https://company.wd5.myworkdayjobs.com/en-US/Careers/job/Software-Engineer_JR10234\nhttps://boards.greenhouse.io/acme/jobs/412345"}
            value={urlsText}
            onChange={(e) => setUrlsText(e.target.value)}
          />
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 18 }}>
            <label className="toggle-row">
              <input
                type="checkbox"
                checked={tailorResume}
                onChange={(e) => setTailorResume(e.target.checked)}
              />
              <Sparkles size={15} color="#4f46e5" />
              <span>
                {profile?.base_resume_latex?.trim()
                  ? "Auto-update & tailor resume using LaTeX (off = exact Master PDF)"
                  : "Auto-update & tailor resume to JD (off = exact Master PDF)"}
              </span>
            </label>
            <label className="toggle-row">
              <input
                type="checkbox"
                checked={autoSubmit}
                onChange={(e) => setAutoSubmit(e.target.checked)}
              />
              <Send size={15} color="#059669" />
              <span>Auto-submit when confident (pauses on CAPTCHA/login/unknown fields)</span>
            </label>
          </div>

          <button className="btn btn-primary" type="submit" disabled={submitting}>
            <Play size={16} />
            {submitting ? "Queuing..." : "Add & Auto-Apply"}
          </button>
        </div>

        {errorMsg && <div className="alert alert-danger">{errorMsg}</div>}
      </form>

      <div className={`split-layout ${mobileShowDetail && selectedJob ? "mobile-detail-active" : "mobile-list-active"}`}>
        {/* Left List */}
        <div className="card split-list-pane" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <strong style={{ fontSize: "0.95rem" }}>Applications ({filteredJobs.length})</strong>
            <div style={{ display: "flex", gap: 6 }}>
              {failedJobs.length > 0 && (
                <button
                  className="btn btn-secondary btn-sm"
                  onClick={() => void handleRetryAllFailed()}
                  title="Re-run all failed jobs"
                >
                  <RefreshCw size={13} /> Retry Failed ({failedJobs.length})
                </button>
              )}
              <button className="btn btn-secondary btn-sm" onClick={() => void onRefreshJobs()} title="Refresh">
                <RefreshCw size={14} />
              </button>
            </div>
          </div>

          <div className="tabs">
            {(
              [
                ["all", "All"],
                ["action", `Needs Action (${actionJobs.length})`],
                ["active", "Running"],
                ["submitted", "Submitted"],
                ["failed", "Failed"],
              ] as [FilterTab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                className={`tab-btn ${filter === key ? "active" : ""}`}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 9, maxHeight: "62vh", overflowY: "auto" }}>
            {filteredJobs.length === 0 ? (
              <div style={{ padding: "24px 8px", textAlign: "center", color: "var(--text-muted)", fontSize: "0.88rem" }}>
                No applications in this view yet. Paste a job link above to start!
              </div>
            ) : (
              filteredJobs.map((job) => (
                <div
                  key={job.id}
                  className={`job-item ${selectedJobId === job.id ? "selected" : ""}`}
                  onClick={() => {
                    setSelectedJobId(job.id);
                    setMobileShowDetail(true);
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                    <div style={{ fontWeight: 700, fontSize: "0.92rem" }}>
                      {job.title || "Queued Job Link"}
                    </div>
                    <span className={`badge badge-${job.status}`}>{job.status.replace(/_/g, " ")}</span>
                  </div>
                  <div style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginTop: 3 }}>
                    {job.company || new URL(job.url).hostname} · <span style={{ fontWeight: 600 }}>{job.platform}</span>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 8, fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    <span>{job.match_score > 0 ? `ATS Match: ${job.match_score}%` : "Pending analysis"}</span>
                    <span>{new Date(job.updated_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Right Detail Inspector */}
        <div className="card split-detail-pane" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          {selectedJob && (
            <button
              type="button"
              className="btn btn-secondary btn-sm mobile-back-btn"
              onClick={() => setMobileShowDetail(false)}
            >
              <ArrowLeft size={15} /> Back to Applications
            </button>
          )}
          {!selectedJob ? (
            <div style={{ padding: "40px 16px", textAlign: "center", color: "var(--text-muted)" }}>
              Select an application on the left to inspect its tailored resume, form progress, screenshots, and live logs.
            </div>
          ) : (
            <>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap" }}>
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <h2 style={{ margin: 0, fontSize: "1.2rem" }}>{selectedJob.title || "Job Application"}</h2>
                    <span className={`badge badge-${selectedJob.status}`}>{selectedJob.status.replace(/_/g, " ")}</span>
                    <span className="chip chip-neutral">{selectedJob.platform}</span>
                  </div>
                  <div style={{ color: "var(--text-muted)", fontSize: "0.86rem", marginTop: 4 }}>
                    {selectedJob.company ? `${selectedJob.company}` : ""}
                    {selectedJob.location ? ` · ${selectedJob.location}` : ""}
                  </div>
                  <a
                    href={selectedJob.url}
                    target="_blank"
                    rel="noreferrer"
                    style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: "0.8rem", color: "var(--primary)", marginTop: 4 }}
                  >
                    Open Original Link <ExternalLink size={12} />
                  </a>
                </div>

                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {(selectedJob.pre_submit_screenshot_path ||
                    selectedJob.screenshot_path ||
                    Object.keys(selectedJob.filled_summary).length > 0) && (
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setProofTab(
                          selectedJob.pre_submit_screenshot_path
                            ? "pre_submit"
                            : Object.keys(selectedJob.filled_summary).length > 0
                            ? "data"
                            : "confirmation"
                        );
                        setProofModalOpen(true);
                      }}
                    >
                      <Eye size={14} />{" "}
                      {selectedJob.status === "SUBMITTED"
                        ? "View Submitted Form & Data"
                        : "View Form Snapshot & Data"}
                    </button>
                  )}
                  <button className="btn btn-secondary btn-sm" onClick={() => void handleRerun(selectedJob.id)}>
                    <RefreshCw size={14} /> Re-run
                  </button>
                  {ACTIVE_STATUSES.has(selectedJob.status) || ACTION_STATUSES.has(selectedJob.status) ? (
                    <button className="btn btn-secondary btn-sm" onClick={() => void handleCancel(selectedJob.id)}>
                      <XCircle size={14} /> Cancel
                    </button>
                  ) : null}
                  <button className="btn btn-danger btn-sm" onClick={() => void handleDelete(selectedJob.id)}>
                    <Trash2 size={14} /> Delete
                  </button>
                </div>
              </div>

              {selectedJob.error_message && (
                <div className="alert alert-danger">
                  <XCircle size={18} />
                  <span>{selectedJob.error_message}</span>
                </div>
              )}

              {/* Pause / Interactive Resolution Panel */}
              {ACTION_STATUSES.has(selectedJob.status) && (
                <div
                  style={{
                    border: "1px solid #fcd34d",
                    background: "#fffbeb",
                    borderRadius: 12,
                    padding: 16,
                    display: "flex",
                    flexDirection: "column",
                    gap: 12,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
                    <AlertTriangle size={19} color="#b45309" style={{ flexShrink: 0, marginTop: 2 }} />
                    <div>
                      <strong style={{ color: "#92400e" }}>Action Required</strong>
                      <div style={{ fontSize: "0.88rem", color: "#78350f", marginTop: 2 }}>
                        {selectedJob.pause_reason || "Complete the step in the browser window, then click Resume."}
                      </div>
                    </div>
                  </div>

                  {remoteHasSession && (browserIsLogin || /sign[- ]?in|login|register|account/i.test(selectedJob.pause_reason)) && (
                    <div
                      style={{
                        background: "white",
                        border: "1px solid #c7d2fe",
                        borderRadius: 10,
                        padding: 14,
                        display: "flex",
                        flexDirection: "column",
                        gap: 10,
                      }}
                    >
                      <div>
                        <strong style={{ fontSize: "0.92rem", color: "#312e81" }}>
                          {browserAuthMode === "register"
                            ? "Quick Portal Account Creation (Recommended)"
                            : "Quick Portal Sign-In (Recommended)"}
                        </strong>
                        <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginTop: 2 }}>
                          {browserAuthMode === "register"
                            ? "This portal asks you to register before applying. Enter your email & desired password — AutoApply fills your profile details, passwords, and continues automatically."
                            : "Enter your portal credentials below — AutoApply fills the email/username and password directly and resumes automatically (never saved)."}
                        </div>
                      </div>

                      <div className="grid-2">
                        <div className="field-group">
                          <label className="field-label">Portal Email</label>
                          <input
                            className="input"
                            type="email"
                            placeholder="your.email@example.com"
                            value={loginEmail}
                            onChange={(e) => setLoginEmail(e.target.value)}
                          />
                        </div>
                        <div className="field-group">
                          <label className="field-label">Portal Password</label>
                          <input
                            className="input"
                            type="password"
                            placeholder="Enter password (never saved)"
                            value={loginPassword}
                            onChange={(e) => setLoginPassword(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                e.preventDefault();
                                void handleQuickSignIn();
                              }
                            }}
                          />
                        </div>
                      </div>

                      <label className="toggle-row" style={{ fontSize: "0.82rem" }}>
                        <input
                          type="checkbox"
                          checked={loginCreateAccount}
                          onChange={(e) => setLoginCreateAccount(e.target.checked)}
                        />
                        <span>First time on this company portal? Create a new account instead of Sign In</span>
                      </label>

                      {loginNotice && (
                        <div className="alert alert-info" style={{ padding: "8px 10px", fontSize: "0.83rem" }}>
                          {loginNotice}
                        </div>
                      )}

                      <div>
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={loginBusy || !loginEmail.trim() || !loginPassword}
                          onClick={() => void handleQuickSignIn()}
                        >
                          <Play size={15} />
                          {loginBusy
                            ? loginCreateAccount
                              ? "Creating Account & Signing In..."
                              : "Signing In & Resuming..."
                            : loginCreateAccount
                            ? "Create Account & Continue"
                            : "Sign In & Continue Automation"}
                        </button>
                      </div>
                    </div>
                  )}

                  {selectedJob.pending_questions.length > 0 && (
                    <div style={{ display: "flex", flexDirection: "column", gap: 10, background: "white", padding: 12, borderRadius: 10, border: "1px solid #fde68a" }}>
                      {selectedJob.pending_questions.map((pq) => (
                        <div className="field-group" key={pq.field_id}>
                          <label className="field-label">
                            {pq.label} {pq.required ? "*" : ""}
                          </label>
                          {pq.options.length > 0 ? (
                            <select
                              className="select"
                              value={answers[pq.field_id] ?? ""}
                              onChange={(e) => setAnswers({ ...answers, [pq.field_id]: e.target.value })}
                            >
                              <option value="">-- Select an answer --</option>
                              {pq.options.map((opt) => (
                                <option key={opt} value={opt}>
                                  {opt}
                                </option>
                              ))}
                            </select>
                          ) : pq.field_type === "textarea" ? (
                            <textarea
                              className="textarea"
                              rows={2}
                              value={answers[pq.field_id] ?? ""}
                              onChange={(e) => setAnswers({ ...answers, [pq.field_id]: e.target.value })}
                            />
                          ) : (
                            <input
                              className="input"
                              value={answers[pq.field_id] ?? ""}
                              onChange={(e) => setAnswers({ ...answers, [pq.field_id]: e.target.value })}
                            />
                          )}
                        </div>
                      ))}

                      <label className="toggle-row" style={{ fontSize: "0.82rem" }}>
                        <input
                          type="checkbox"
                          checked={saveToQa}
                          onChange={(e) => setSaveToQa(e.target.checked)}
                        />
                        <span>Save these answers to Q&A Knowledge Base for future jobs</span>
                      </label>
                    </div>
                  )}

                  <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                    {selectedJob.status === "READY_TO_SUBMIT" ? (
                      <button className="btn btn-success" disabled={resuming} onClick={() => void handleResumeSelected(true)}>
                        <CheckCircle2 size={16} /> {resuming ? "Submitting..." : "Confirm & Submit Now"}
                      </button>
                    ) : (
                      <button className="btn btn-primary" disabled={resuming} onClick={() => void handleResumeSelected()}>
                        <Play size={16} /> {resuming ? "Resuming..." : "Resume Automation"}
                      </button>
                    )}
                    {remoteHasSession && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => {
                          setRemoteOpen((o) => !o);
                          setRemoteTick((t) => t + 1);
                        }}
                      >
                        <Monitor size={16} /> {remoteOpen ? "Hide Live Browser" : "Live Browser View"}
                      </button>
                    )}
                  </div>

                  {remoteOpen && remoteHasSession && (
                    <div
                      style={{
                        background: "white",
                        border: "1px solid #fde68a",
                        borderRadius: 10,
                        padding: 12,
                        display: "flex",
                        flexDirection: "column",
                        gap: 10,
                      }}
                    >
                      {browserHasCaptcha && (
                        <div className="alert alert-info" style={{ padding: "8px 10px", fontSize: "0.82rem" }}>
                          Tap directly on the CAPTCHA / verification challenge below right from your phone or laptop, wait for it to verify, then tap <strong>Resume Automation</strong>.
                        </div>
                      )}
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span style={{ fontSize: "0.78rem", color: "var(--text-muted)", wordBreak: "break-all" }}>
                          <strong>Live Browser:</strong> {remoteUrl || selectedJob.url} — tap screen below to click
                        </span>
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => setRemoteTick((t) => t + 1)}
                          >
                            <RefreshCw size={13} /> Refresh
                          </button>
                          <label className="toggle-row" style={{ fontSize: "0.78rem", padding: "0 6px" }}>
                            <input
                              type="checkbox"
                              checked={remoteAutoRefresh}
                              onChange={(e) => setRemoteAutoRefresh(e.target.checked)}
                            />
                            <span>Live 2s</span>
                          </label>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => void handleRemoteAction({ action: "scroll", delta_y: -450 })}
                          >
                            <ArrowUp size={13} /> Up
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => void handleRemoteAction({ action: "scroll", delta_y: 450 })}
                          >
                            <ArrowDown size={13} /> Scroll
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => void handleRemoteAction({ action: "key", key: "Tab" })}
                          >
                            Tab
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => void handleRemoteAction({ action: "key", key: "Backspace" })}
                          >
                            Backspace
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={remoteBusy}
                            onClick={() => void handleRemoteAction({ action: "key", key: "Enter" })}
                          >
                            <CornerDownLeft size={13} /> Enter
                          </button>
                        </div>
                      </div>

                      <div style={{ position: "relative", width: "100%" }}>
                        <img
                          src={`/api/jobs/${encodeURIComponent(selectedJob.id)}/browser/live.png?t=${remoteTick}`}
                          alt="Live paused browser"
                          style={{
                            width: "100%",
                            display: "block",
                            borderRadius: 8,
                            border: "1px solid var(--border)",
                            cursor: remoteBusy ? "wait" : "crosshair",
                            touchAction: "manipulation",
                            userSelect: "none",
                          }}
                          onClick={(e) => {
                            if (remoteBusy) return;
                            const rect = e.currentTarget.getBoundingClientRect();
                            const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
                            const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
                            setTapMarker({ x, y });
                            window.setTimeout(() => setTapMarker(null), 900);
                            void handleRemoteAction({ action: "click", x, y });
                          }}
                        />
                        {tapMarker && (
                          <div
                            style={{
                              position: "absolute",
                              left: `${tapMarker.x * 100}%`,
                              top: `${tapMarker.y * 100}%`,
                              width: 18,
                              height: 18,
                              marginLeft: -9,
                              marginTop: -9,
                              borderRadius: "50%",
                              border: "2px solid #4f46e5",
                              background: "rgba(99, 102, 241, 0.25)",
                              pointerEvents: "none",
                            }}
                          />
                        )}
                      </div>

                      <div style={{ display: "flex", gap: 8 }}>
                        <input
                          className="input"
                          placeholder="Type into focused field (email, password, answer)..."
                          value={remoteTypeText}
                          onChange={(e) => setRemoteTypeText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && !remoteBusy && remoteTypeText) {
                              e.preventDefault();
                              const txt = remoteTypeText;
                              setRemoteTypeText("");
                              void handleRemoteAction({ action: "type", text: txt });
                            }
                          }}
                        />
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={remoteBusy || !remoteTypeText}
                          onClick={async () => {
                            const txt = remoteTypeText;
                            setRemoteTypeText("");
                            await handleRemoteAction({ action: "type", text: txt });
                          }}
                        >
                          Send
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* Tailored / Attached Resume Summary */}
              {selectedJob.tailored_resume_pdf_path && (
                <div style={{ border: "1px solid var(--border)", borderRadius: 10, padding: 14, background: "var(--surface-muted)", display: "flex", flexDirection: "column", gap: 10 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <FileText size={18} color="#4f46e5" />
                      <strong>
                        {selectedJob.resume_source_mode === "master_pdf"
                          ? "Master Resume PDF"
                          : selectedJob.resume_source_mode === "latex_tailored"
                          ? "LaTeX Tailored Resume"
                          : "Tailored Resume"}
                      </strong>
                      <span className="chip chip-match">ATS Match: {selectedJob.match_score}%</span>
                    </div>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button className="btn btn-secondary btn-sm" onClick={() => setResumeModalJobId(selectedJob.id)}>
                        <Eye size={14} /> Preview PDF
                      </button>
                      <a
                        className="btn btn-secondary btn-sm"
                        href={`/api/jobs/${encodeURIComponent(selectedJob.id)}/resume-pdf?download=1`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <FileDown size={14} /> PDF
                      </a>
                      {selectedJob.tailored_resume_tex_path && (
                        <a
                          className="btn btn-secondary btn-sm"
                          href={`/api/jobs/${encodeURIComponent(selectedJob.id)}/resume-tex?download=1`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <FileDown size={14} /> .tex
                        </a>
                      )}
                      <a
                        className="btn btn-secondary btn-sm"
                        href={`/api/jobs/${encodeURIComponent(selectedJob.id)}/resume-docx`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <FileDown size={14} /> DOCX
                      </a>
                    </div>
                  </div>

                  {selectedJob.matched_keywords.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                      <span style={{ fontSize: "0.76rem", fontWeight: 600, color: "#065f46" }}>Matched:</span>
                      {selectedJob.matched_keywords.slice(0, 12).map((kw) => (
                        <span key={kw} className="chip chip-match">
                          {kw}
                        </span>
                      ))}
                    </div>
                  )}

                  {selectedJob.missing_keywords.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                      <span style={{ fontSize: "0.76rem", fontWeight: 600, color: "#92400e" }}>Missing from Profile:</span>
                      {selectedJob.missing_keywords.slice(0, 8).map((kw) => (
                        <span key={kw} className="chip chip-miss">
                          {kw}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Screenshot + Logs */}
              <div className="grid-2">
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <strong style={{ fontSize: "0.88rem" }}>Live Activity Log</strong>
                  <div className="log-box">
                    {selectedJob.logs.map((entry, idx) => (
                      <div key={idx} className={`log-${entry.level}`}>
                        [{new Date(entry.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}]{" "}
                        {entry.message}
                      </div>
                    ))}
                  </div>
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <strong style={{ fontSize: "0.88rem" }}>
                    {selectedJob.status === "SUBMITTED" ? "Confirmation & Filled Form Snapshots" : "Latest Browser Snapshot"}
                  </strong>
                  {selectedJob.screenshot_path || selectedJob.pre_submit_screenshot_path ? (
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      {selectedJob.screenshot_path && (
                        <div>
                          {selectedJob.pre_submit_screenshot_path && (
                            <div style={{ fontSize: "0.76rem", fontWeight: 600, color: "var(--text-muted)", marginBottom: 4 }}>
                              Last Page / Confirmation Snapshot
                            </div>
                          )}
                          <img
                            className="screenshot-img"
                            src={`/api/screenshots/${encodeURIComponent(selectedJob.screenshot_path)}?t=${encodeURIComponent(selectedJob.updated_at)}`}
                            alt="Browser step snapshot"
                            onClick={() =>
                              setZoomedShotUrl(
                                `/api/screenshots/${encodeURIComponent(selectedJob.screenshot_path!)}?t=${encodeURIComponent(selectedJob.updated_at)}`
                              )
                            }
                          />
                        </div>
                      )}
                      {selectedJob.pre_submit_screenshot_path &&
                        selectedJob.pre_submit_screenshot_path !== selectedJob.screenshot_path && (
                          <div>
                            <div style={{ fontSize: "0.76rem", fontWeight: 600, color: "var(--text-muted)", marginBottom: 4 }}>
                              Pre-Submit Filled Form (Full Page)
                            </div>
                            <img
                              className="screenshot-img"
                              src={`/api/screenshots/${encodeURIComponent(selectedJob.pre_submit_screenshot_path)}?t=${encodeURIComponent(selectedJob.updated_at)}`}
                              alt="Pre-submit filled form snapshot"
                              onClick={() =>
                                setZoomedShotUrl(
                                  `/api/screenshots/${encodeURIComponent(selectedJob.pre_submit_screenshot_path!)}?t=${encodeURIComponent(selectedJob.updated_at)}`
                                )
                              }
                            />
                          </div>
                        )}
                    </div>
                  ) : (
                    <div style={{ border: "1px dashed var(--border)", borderRadius: 10, padding: 28, textAlign: "center", color: "var(--text-muted)", fontSize: "0.84rem" }}>
                      Screenshot appears once browser navigation starts or pauses.
                    </div>
                  )}
                </div>
              </div>

              {Object.keys(selectedJob.filled_summary).length > 0 && (
                <div>
                  <strong style={{ fontSize: "0.88rem", display: "block", marginBottom: 8 }}>
                    Auto-Filled Fields ({Object.keys(selectedJob.filled_summary).length})
                  </strong>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 8 }}>
                    {Object.entries(selectedJob.filled_summary).map(([label, value]) => (
                      <div
                        key={label}
                        style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "7px 10px", fontSize: "0.8rem", background: "var(--surface-muted)" }}
                      >
                        <div style={{ color: "var(--text-muted)", fontWeight: 600 }}>{label}</div>
                        <div style={{ color: "var(--text)", wordBreak: "break-word" }}>{value}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* Submitted Form & Filled Data Modal */}
      {proofModalOpen && selectedJob && (
        <div className="modal-backdrop" onClick={() => setProofModalOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div style={{ padding: "12px 18px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <div>
                <strong>Submitted Form &amp; Filled Data</strong>
                <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                  {selectedJob.title || "Application"} {selectedJob.company ? `· ${selectedJob.company}` : ""} ({selectedJob.status.replace(/_/g, " ")})
                </div>
              </div>
              <button className="btn btn-secondary btn-sm" onClick={() => setProofModalOpen(false)}>
                Close
              </button>
            </div>

            <div style={{ padding: "10px 18px", borderBottom: "1px solid var(--border)", display: "flex", gap: 8, flexWrap: "wrap", background: "var(--surface-muted)" }}>
              <button
                className={`tab-btn ${proofTab === "pre_submit" ? "active" : ""}`}
                onClick={() => setProofTab("pre_submit")}
              >
                Pre-Submit Filled Form
              </button>
              <button
                className={`tab-btn ${proofTab === "confirmation" ? "active" : ""}`}
                onClick={() => setProofTab("confirmation")}
              >
                Last Page / Confirmation
              </button>
              <button
                className={`tab-btn ${proofTab === "data" ? "active" : ""}`}
                onClick={() => setProofTab("data")}
              >
                All Filled Data ({Object.keys(selectedJob.filled_summary).length})
              </button>
            </div>

            <div style={{ padding: 18, overflowY: "auto", flex: 1 }}>
              {proofTab === "data" && (
                <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                  <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", wordBreak: "break-all" }}>
                    <div><strong>Application URL:</strong> {selectedJob.url}</div>
                    {selectedJob.submitted_url && (
                      <div><strong>Final URL After Submit:</strong> {selectedJob.submitted_url}</div>
                    )}
                  </div>
                  {selectedJob.tailored_resume_pdf_path && (
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          setProofModalOpen(false);
                          setResumeModalJobId(selectedJob.id);
                        }}
                      >
                        <Eye size={14} /> Preview Submitted Resume
                      </button>
                      <a
                        className="btn btn-secondary btn-sm"
                        href={`/api/jobs/${encodeURIComponent(selectedJob.id)}/resume-pdf?download=1`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <FileDown size={14} /> Download PDF
                      </a>
                    </div>
                  )}
                  {Object.keys(selectedJob.filled_summary).length === 0 ? (
                    <div style={{ color: "var(--text-muted)", fontSize: "0.88rem" }}>
                      No auto-filled fields recorded for this run yet.
                    </div>
                  ) : (
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: 10 }}>
                      {Object.entries(selectedJob.filled_summary).map(([label, val]) => (
                        <div key={label} style={{ border: "1px solid var(--border)", borderRadius: 9, padding: "9px 12px", background: "var(--surface-muted)" }}>
                          <div style={{ fontSize: "0.78rem", fontWeight: 600, color: "var(--text-muted)" }}>{label}</div>
                          <div style={{ fontSize: "0.9rem", color: "var(--text)", wordBreak: "break-word", marginTop: 2 }}>{val}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {proofTab === "pre_submit" && (
                selectedJob.pre_submit_screenshot_path ? (
                  <img
                    src={`/api/screenshots/${encodeURIComponent(selectedJob.pre_submit_screenshot_path)}?t=${encodeURIComponent(selectedJob.updated_at)}`}
                    alt="Full-page pre-submit filled form"
                    style={{ width: "100%", borderRadius: 10, border: "1px solid var(--border)" }}
                  />
                ) : (
                  <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)" }}>
                    Pre-submit full-page snapshot is captured automatically right before clicking Submit on new runs.
                  </div>
                )
              )}

              {proofTab === "confirmation" && (
                selectedJob.screenshot_path ? (
                  <img
                    src={`/api/screenshots/${encodeURIComponent(selectedJob.screenshot_path)}?t=${encodeURIComponent(selectedJob.updated_at)}`}
                    alt="Last page confirmation snapshot"
                    style={{ width: "100%", borderRadius: 10, border: "1px solid var(--border)" }}
                  />
                ) : (
                  <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)" }}>
                    No confirmation / last page snapshot recorded yet.
                  </div>
                )
              )}
            </div>
          </div>
        </div>
      )}

      {/* Resume Preview Modal */}
      {resumeModalJobId && (() => {
        const modalJob = jobs.find((j) => j.id === resumeModalJobId);
        const usePdfFrame = modalJob?.resume_source_mode === "master_pdf" || modalJob?.resume_source_mode === "latex_tailored";
        return (
          <div className="modal-backdrop" onClick={() => setResumeModalJobId(null)}>
            <div className="modal-card" onClick={(e) => e.stopPropagation()}>
              <div style={{ padding: "12px 18px", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <strong>
                  {modalJob?.resume_source_mode === "master_pdf"
                    ? "Master Resume PDF Preview"
                    : modalJob?.resume_source_mode === "latex_tailored"
                    ? "LaTeX Tailored Resume Preview"
                    : "Tailored Resume Preview"}
                </strong>
                <div style={{ display: "flex", gap: 8 }}>
                  {modalJob?.tailored_resume_tex_path && (
                    <a
                      className="btn btn-secondary btn-sm"
                      href={`/api/jobs/${encodeURIComponent(resumeModalJobId)}/resume-tex?download=1`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <FileDown size={14} /> Download .tex
                    </a>
                  )}
                  <a
                    className="btn btn-primary btn-sm"
                    href={`/api/jobs/${encodeURIComponent(resumeModalJobId)}/resume-pdf?download=1`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <FileDown size={14} /> Download PDF
                  </a>
                  <button className="btn btn-secondary btn-sm" onClick={() => setResumeModalJobId(null)}>
                    Close
                  </button>
                </div>
              </div>
              <iframe
                title="Resume Preview"
                src={
                  usePdfFrame
                    ? `/api/jobs/${encodeURIComponent(resumeModalJobId)}/resume-pdf`
                    : `/api/jobs/${encodeURIComponent(resumeModalJobId)}/resume-html`
                }
                style={{ width: "100%", flex: 1, border: "none" }}
              />
            </div>
          </div>
        );
      })()}

      {/* Zoomed Screenshot Modal */}
      {zoomedShotUrl && (
        <div className="modal-backdrop" onClick={() => setZoomedShotUrl(null)}>
          <div style={{ maxWidth: "92vw", maxHeight: "90vh" }} onClick={(e) => e.stopPropagation()}>
            <img src={zoomedShotUrl} alt="Zoomed screenshot" style={{ maxWidth: "100%", maxHeight: "86vh", borderRadius: 12 }} />
          </div>
        </div>
      )}
    </div>
  );
}
