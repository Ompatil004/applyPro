import { useState } from "react";
import { Sparkles } from "lucide-react";
import { api } from "../api";
import type { TailoredResumeData } from "../types";

export function ResumeStudioView() {
  const [jobTitle, setJobTitle] = useState("");
  const [company, setCompany] = useState("");
  const [jobDescription, setJobDescription] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tailored, setTailored] = useState<TailoredResumeData | null>(null);
  const [htmlPreview, setHtmlPreview] = useState("");

  async function handlePreview(e: React.FormEvent) {
    e.preventDefault();
    if (!jobDescription.trim()) {
      setError("Paste a job description to preview resume tailoring.");
      return;
    }
    setError("");
    setLoading(true);
    try {
      const res = await api.previewTailor({
        job_title: jobTitle,
        company,
        job_description: jobDescription,
      });
      setTailored(res.tailored);
      setHtmlPreview(res.html);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate preview.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h1 className="page-title">Resume Tailoring Studio</h1>
          <p className="page-subtitle">
            Test how AutoApply adapts your Master Profile to any job description before applying.
          </p>
        </div>
      </div>

      <div className="split-layout">
        <form className="card" onSubmit={handlePreview} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="field-group">
            <label className="field-label">Target Job Title</label>
            <input
              className="input"
              placeholder="e.g., Backend Software Engineer"
              value={jobTitle}
              onChange={(e) => setJobTitle(e.target.value)}
            />
          </div>
          <div className="field-group">
            <label className="field-label">Company (Optional)</label>
            <input
              className="input"
              placeholder="e.g., Stripe"
              value={company}
              onChange={(e) => setCompany(e.target.value)}
            />
          </div>
          <div className="field-group">
            <label className="field-label">Job Description</label>
            <textarea
              className="textarea"
              rows={11}
              placeholder="Paste the job description here to inspect keyword match score and live tailored resume output..."
              value={jobDescription}
              onChange={(e) => setJobDescription(e.target.value)}
            />
          </div>
          {error && <div className="alert alert-danger">{error}</div>}
          <button className="btn btn-primary" type="submit" disabled={loading}>
            <Sparkles size={16} />
            {loading ? "Tailoring Resume..." : "Preview Tailored Resume"}
          </button>

          {tailored && (
            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong>ATS Match Score</strong>
                <span className="chip chip-match">{tailored.match_score}%</span>
              </div>
              {tailored.matched_keywords.length > 0 && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                  {tailored.matched_keywords.map((kw) => (
                    <span key={kw} className="chip chip-match">
                      {kw}
                    </span>
                  ))}
                </div>
              )}
              {tailored.missing_keywords.length > 0 && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                  {tailored.missing_keywords.map((kw) => (
                    <span key={kw} className="chip chip-miss">
                      {kw}
                    </span>
                  ))}
                </div>
              )}
              <ul style={{ margin: "4px 0 0", paddingLeft: 18, fontSize: "0.82rem", color: "var(--text-muted)" }}>
                {tailored.tailoring_notes.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </div>
          )}
        </form>

        <div className="card" style={{ padding: 0, overflow: "hidden", minHeight: "72vh", display: "flex", flexDirection: "column" }}>
          <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--border)", background: "var(--surface-muted)", fontWeight: 600, fontSize: "0.9rem" }}>
            Live Tailored Resume Preview
          </div>
          {htmlPreview ? (
            <iframe title="Tailored Preview" srcDoc={htmlPreview} style={{ width: "100%", flex: 1, border: "none", minHeight: "68vh" }} />
          ) : (
            <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>
              Paste a job description on the left and click <strong>Preview Tailored Resume</strong> to see the ATS-formatted output.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
