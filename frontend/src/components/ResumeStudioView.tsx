import { useEffect, useState } from "react";
import { Code2, Download, FileText, Sparkles } from "lucide-react";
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
  const [latexMode, setLatexMode] = useState(false);
  const [tailoredLatex, setTailoredLatex] = useState("");
  const [compileError, setCompileError] = useState("");
  const [pdfPreviewUrl, setPdfPreviewUrl] = useState("");
  const [previewTab, setPreviewTab] = useState<"pdf" | "latex" | "html">("pdf");

  useEffect(() => {
    return () => {
      if (pdfPreviewUrl) URL.revokeObjectURL(pdfPreviewUrl);
    };
  }, [pdfPreviewUrl]);

  async function handlePreview(e: React.FormEvent) {
    e.preventDefault();
    if (!jobDescription.trim()) {
      setError("Paste a job description to preview resume tailoring.");
      return;
    }
    setError("");
    setCompileError("");
    setLoading(true);
    try {
      const res = await api.previewTailor({
        job_title: jobTitle,
        company,
        job_description: jobDescription,
      });
      setTailored(res.tailored);
      setHtmlPreview(res.html);
      setLatexMode(Boolean(res.latex_mode));
      setTailoredLatex(res.tailored_latex || "");
      setCompileError(res.compile_error || "");

      if (res.latex_mode && res.pdf_base64) {
        const bin = atob(res.pdf_base64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const blob = new Blob([bytes], { type: "application/pdf" });
        const url = URL.createObjectURL(blob);
        setPdfPreviewUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return url;
        });
        setPreviewTab("pdf");
      } else if (res.latex_mode) {
        setPdfPreviewUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return "";
        });
        setPreviewTab("latex");
      } else {
        setPdfPreviewUrl("");
        setPreviewTab("html");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate preview.");
    } finally {
      setLoading(false);
    }
  }

  function handleDownloadTex() {
    if (!tailoredLatex) return;
    const blob = new Blob([tailoredLatex], { type: "application/x-tex;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "tailored_resume.tex";
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h1 className="page-title">Resume Tailoring Studio</h1>
          <p className="page-subtitle">
            Test how AutoApply updates your Master LaTeX code (or Master Profile) for any job description.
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
              placeholder="Paste the job description here to inspect keyword match score and tailored LaTeX/PDF output..."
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
          <div style={{ padding: "10px 16px", borderBottom: "1px solid var(--border)", background: "var(--surface-muted)", display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <strong style={{ fontSize: "0.9rem" }}>Live Tailored Preview</strong>
              {latexMode && (
                <>
                  {pdfPreviewUrl && (
                    <button type="button" className={`tab-btn ${previewTab === "pdf" ? "active" : ""}`} onClick={() => setPreviewTab("pdf")}>
                      <FileText size={13} /> Compiled PDF
                    </button>
                  )}
                  <button type="button" className={`tab-btn ${previewTab === "latex" ? "active" : ""}`} onClick={() => setPreviewTab("latex")}>
                    <Code2 size={13} /> Tailored LaTeX (.tex)
                  </button>
                </>
              )}
              {htmlPreview && !latexMode && (
                <button type="button" className={`tab-btn ${previewTab === "html" ? "active" : ""}`} onClick={() => setPreviewTab("html")}>
                  ATS Template
                </button>
              )}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              {pdfPreviewUrl && (
                <a className="btn btn-secondary btn-sm" href={pdfPreviewUrl} download="tailored_resume.pdf">
                  <Download size={13} /> Download PDF
                </a>
              )}
              {tailoredLatex && (
                <button type="button" className="btn btn-secondary btn-sm" onClick={handleDownloadTex}>
                  <Download size={13} /> Download .tex
                </button>
              )}
            </div>
          </div>

          {compileError && (
            <div className="alert alert-warning" style={{ margin: 12 }}>
              LaTeX compiler notice: {compileError}. Tailored LaTeX code is ready below (and compiles automatically on Render cloud deploy).
            </div>
          )}

          {latexMode && previewTab === "pdf" && pdfPreviewUrl ? (
            <iframe title="Tailored LaTeX PDF" src={pdfPreviewUrl} style={{ width: "100%", flex: 1, border: "none", minHeight: "68vh" }} />
          ) : latexMode && previewTab === "latex" && tailoredLatex ? (
            <pre style={{ margin: 0, padding: 16, overflow: "auto", flex: 1, fontSize: "0.78rem", lineHeight: 1.45, fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}>
              {tailoredLatex}
            </pre>
          ) : htmlPreview ? (
            <iframe title="Tailored Preview" srcDoc={htmlPreview} style={{ width: "100%", flex: 1, border: "none", minHeight: "68vh" }} />
          ) : (
            <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>
              Paste a job description on the left and click <strong>Preview Tailored Resume</strong> to see the tailored output.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
