import { useEffect, useState } from "react";
import { Code2, Database, Download, Eye, FileText, Plus, Save, Trash2, Upload } from "lucide-react";
import { api } from "../api";
import type { MasterProfile, StorageStatus } from "../types";

interface Props {
  profile: MasterProfile | null;
  onSaved: (updated: MasterProfile) => void;
}

function CommaListInput({
  values,
  onChange,
  placeholder,
}: {
  values: string[];
  onChange: (items: string[]) => void;
  placeholder?: string;
}) {
  const [text, setText] = useState(() => values.join(", "));
  const joined = values.join(", ");

  useEffect(() => {
    const localNorm = text
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .join(", ");
    if (localNorm !== joined) {
      setText(joined);
    }
  }, [joined]);

  return (
    <input
      className="input"
      placeholder={placeholder}
      value={text}
      onChange={(e) => {
        const nextText = e.target.value;
        setText(nextText);
        onChange(
          nextText
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
        );
      }}
    />
  );
}

function LineListTextarea({
  values,
  onChange,
  rows = 3,
  placeholder,
}: {
  values: string[];
  onChange: (items: string[]) => void;
  rows?: number;
  placeholder?: string;
}) {
  const [text, setText] = useState(() => values.join("\n"));
  const joined = values.join("\n");

  useEffect(() => {
    const localNorm = text
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean)
      .join("\n");
    if (localNorm !== joined) {
      setText(joined);
    }
  }, [joined]);

  return (
    <textarea
      className="textarea"
      rows={rows}
      placeholder={placeholder}
      value={text}
      onChange={(e) => {
        const nextText = e.target.value;
        setText(nextText);
        onChange(
          nextText
            .split("\n")
            .map((b) => b.trim())
            .filter(Boolean)
        );
      }}
    />
  );
}

export function ProfileView({ profile, onSaved }: Props) {
  const [draft, setDraft] = useState<MasterProfile | null>(profile);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadingTex, setUploadingTex] = useState(false);
  const [compilingTex, setCompilingTex] = useState(false);
  const [compiledPdfUrl, setCompiledPdfUrl] = useState<string>("");
  const [statusMsg, setStatusMsg] = useState("");
  const [storage, setStorage] = useState<StorageStatus | null>(null);

  useEffect(() => {
    setDraft(profile);
  }, [profile]);

  useEffect(() => {
    return () => {
      if (compiledPdfUrl) URL.revokeObjectURL(compiledPdfUrl);
    };
  }, [compiledPdfUrl]);

  useEffect(() => {
    void api.getStorageStatus().then(setStorage).catch(() => {});
  }, []);

  if (!draft) return <div className="card">Loading Master Profile...</div>;

  async function handleSave() {
    if (!draft) return;
    setSaving(true);
    setStatusMsg("");
    try {
      const saved = await api.saveProfile(draft);
      setDraft(saved);
      onSaved(saved);
      setStatusMsg("Master Profile saved!");
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Failed to save profile.");
    } finally {
      setSaving(false);
    }
  }

  async function handleResumeUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setStatusMsg("");
    try {
      const parsed = await api.uploadResume(file);
      setDraft(parsed);
      onSaved(parsed);
      setStatusMsg(`Imported '${file.name}' into Master Profile & stored Master Resume for applications.`);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Resume import failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  }

  async function handleLatexUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingTex(true);
    setStatusMsg("");
    try {
      const updated = await api.uploadLatex(file);
      setDraft(updated);
      onSaved(updated);
      setStatusMsg(`Saved Master LaTeX template from '${file.name}'.`);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "LaTeX upload failed.");
    } finally {
      setUploadingTex(false);
      e.target.value = "";
    }
  }

  async function handleTestCompileLatex() {
    if (!draft?.base_resume_latex?.trim()) {
      setStatusMsg("Paste or upload your LaTeX source code first.");
      return;
    }
    setCompilingTex(true);
    setStatusMsg("");
    try {
      const res = await api.testCompileLatex(draft.base_resume_latex);
      if (res.ok && res.pdf_base64) {
        const bin = atob(res.pdf_base64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const blob = new Blob([bytes], { type: "application/pdf" });
        const url = URL.createObjectURL(blob);
        setCompiledPdfUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return url;
        });
        setStatusMsg(`Compiled Master LaTeX cleanly with ${res.compiler || "LaTeX"}!`);
      } else {
        setStatusMsg(res.error || "LaTeX compilation failed.");
      }
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "LaTeX test compile failed.");
    } finally {
      setCompilingTex(false);
    }
  }

  async function handleExportBackup() {
    setStatusMsg("");
    try {
      const backup = await api.exportBackup();
      const blob = new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "autoapply-profile-backup.json";
      a.click();
      URL.revokeObjectURL(url);
      setStatusMsg("Downloaded profile & Q&A backup JSON.");
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Backup export failed.");
    }
  }

  async function handleRestoreBackup(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setStatusMsg("");
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await api.restoreBackup(parsed);
      setDraft(res.profile);
      onSaved(res.profile);
      setStatusMsg(`Restored Master Profile and ${res.qa_restored} Q&A answer(s).`);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Invalid backup JSON file.");
    } finally {
      e.target.value = "";
    }
  }

  const updatePersonal = (key: keyof MasterProfile["personal"], val: string) => {
    setDraft({ ...draft, personal: { ...draft.personal, [key]: val } });
  };

  const updateDefaults = <K extends keyof MasterProfile["defaults"]>(
    key: K,
    val: MasterProfile["defaults"][K]
  ) => {
    setDraft({ ...draft, defaults: { ...draft.defaults, [key]: val } });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">Master Profile & Base Resume</h1>
          <p className="page-subtitle">
            Source of truth for all applications. Tailored resumes only reframe verified experience from this profile.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn btn-secondary btn-sm" type="button" onClick={() => void handleExportBackup()}>
            <Download size={14} /> Export Backup
          </button>
          <label className="btn btn-secondary btn-sm" style={{ cursor: "pointer" }}>
            <Upload size={14} /> Restore Backup
            <input
              type="file"
              accept=".json"
              style={{ display: "none" }}
              onChange={(e) => void handleRestoreBackup(e)}
            />
          </label>
          <button className="btn btn-primary" onClick={() => void handleSave()} disabled={saving}>
            <Save size={16} />
            {saving ? "Saving..." : "Save Profile"}
          </button>
        </div>
      </div>

      {statusMsg && <div className="alert alert-info">{statusMsg}</div>}

      {storage && !storage.persistent && (
        <div className="alert alert-warning" style={{ alignItems: "center" }}>
          <Database size={18} style={{ flexShrink: 0 }} />
          <span>
            <strong>Temporary Storage Active ({storage.label}):</strong> To save your profile, Q&amp;As, and jobs permanently across Render restarts for free, add a <code>MONGODB_URI</code> (MongoDB Atlas) or <code>DATABASE_URL</code> (Supabase Session Pooler) environment variable in Render.
          </span>
        </div>
      )}

      {/* Resume Import Card */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 14 }}>
          <div>
            <strong style={{ fontSize: "0.96rem" }}>Master Resume PDF (Used Directly When Tailoring Is Off)</strong>
            <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: 3 }}>
              {draft.has_master_pdf
                ? `Stored exact PDF: ${draft.base_resume_filename || "master_resume.pdf"} — ready to upload as-is.`
                : draft.base_resume_filename
                ? `Current base file: ${draft.base_resume_filename}`
                : "Upload your Master Resume PDF (or DOCX/TEX) to save it permanently for applications."}
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {draft.has_master_pdf && (
              <a
                className="btn btn-secondary btn-sm"
                href="/api/profile/master-pdf"
                target="_blank"
                rel="noreferrer"
              >
                <Eye size={14} /> View Master PDF
              </a>
            )}
            <label className="btn btn-secondary" style={{ cursor: "pointer" }}>
              <Upload size={16} />
              {uploading ? "Uploading..." : "Upload Master PDF / Resume"}
              <input
                type="file"
                accept=".pdf,.docx,.txt,.md,.tex"
                style={{ display: "none" }}
                onChange={(e) => void handleResumeUpload(e)}
                disabled={uploading}
              />
            </label>
          </div>
        </div>

        <div style={{ borderTop: "1px solid var(--border)", paddingTop: 14, display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
            <div>
              <strong style={{ fontSize: "0.94rem", display: "flex", alignItems: "center", gap: 6 }}>
                <Code2 size={16} color="#4f46e5" /> Master LaTeX Source (.tex — Tailored When Auto-Tailor Is Selected)
              </strong>
              <div style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginTop: 2 }}>
                When <em>Auto-update &amp; tailor resume</em> is selected, AutoApply updates this LaTeX code for the job and compiles a fresh PDF.
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <label className="btn btn-secondary btn-sm" style={{ cursor: "pointer" }}>
                <Upload size={14} /> {uploadingTex ? "Uploading..." : "Upload .tex"}
                <input
                  type="file"
                  accept=".tex,.txt"
                  style={{ display: "none" }}
                  onChange={(e) => void handleLatexUpload(e)}
                  disabled={uploadingTex}
                />
              </label>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void handleTestCompileLatex()}
                disabled={compilingTex || !draft.base_resume_latex?.trim()}
              >
                <FileText size={14} /> {compilingTex ? "Compiling..." : "Compile Test PDF"}
              </button>
            </div>
          </div>

          <textarea
            className="textarea"
            rows={9}
            style={{ fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", fontSize: "0.8rem", lineHeight: 1.45 }}
            placeholder="Paste your Master Resume LaTeX code (\\documentclass{...} ... \\end{document}) here and click Save Profile..."
            value={draft.base_resume_latex || ""}
            onChange={(e) => setDraft({ ...draft, base_resume_latex: e.target.value })}
          />

          {compiledPdfUrl && (
            <div style={{ border: "1px solid var(--border)", borderRadius: 10, overflow: "hidden" }}>
              <div style={{ padding: "8px 12px", background: "var(--surface-muted)", borderBottom: "1px solid var(--border)", display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "0.82rem" }}>
                <strong>Compiled Master LaTeX PDF Preview</strong>
                <div style={{ display: "flex", gap: 8 }}>
                  <a className="btn btn-secondary btn-sm" href={compiledPdfUrl} download="master_latex_compiled.pdf">
                    <Download size={13} /> Download PDF
                  </a>
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => setCompiledPdfUrl("")}>
                    Hide
                  </button>
                </div>
              </div>
              <iframe title="Compiled Master LaTeX PDF" src={compiledPdfUrl} style={{ width: "100%", height: 420, border: "none" }} />
            </div>
          )}
        </div>
      </div>

      {/* Personal Information */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <strong style={{ fontSize: "1rem" }}>Personal & Contact Information</strong>
        <div className="grid-3">
          <div className="field-group">
            <label className="field-label">First Name</label>
            <input className="input" value={draft.personal.first_name} onChange={(e) => updatePersonal("first_name", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Last Name</label>
            <input className="input" value={draft.personal.last_name} onChange={(e) => updatePersonal("last_name", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Email</label>
            <input className="input" type="email" value={draft.personal.email} onChange={(e) => updatePersonal("email", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Phone</label>
            <input className="input" value={draft.personal.phone} onChange={(e) => updatePersonal("phone", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Phone Country Code</label>
            <input className="input" value={draft.personal.phone_country_code} onChange={(e) => updatePersonal("phone_country_code", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Country</label>
            <input className="input" value={draft.personal.country} onChange={(e) => updatePersonal("country", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Street Address</label>
            <input className="input" value={draft.personal.address_line1} onChange={(e) => updatePersonal("address_line1", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">City</label>
            <input className="input" value={draft.personal.city} onChange={(e) => updatePersonal("city", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">State / Province & Postal Code</label>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <input className="input" placeholder="State" value={draft.personal.state} onChange={(e) => updatePersonal("state", e.target.value)} />
              <input className="input" placeholder="Postal" value={draft.personal.postal_code} onChange={(e) => updatePersonal("postal_code", e.target.value)} />
            </div>
          </div>
          <div className="field-group">
            <label className="field-label">LinkedIn URL</label>
            <input className="input" value={draft.personal.linkedin_url} onChange={(e) => updatePersonal("linkedin_url", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">GitHub URL</label>
            <input className="input" value={draft.personal.github_url} onChange={(e) => updatePersonal("github_url", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Portfolio / Website</label>
            <input className="input" value={draft.personal.portfolio_url} onChange={(e) => updatePersonal("portfolio_url", e.target.value)} />
          </div>
        </div>

        <div className="field-group">
          <label className="field-label">Default Resume Headline</label>
          <input className="input" placeholder="e.g., Full-Stack Software Engineer | Python, React, Cloud" value={draft.personal.headline} onChange={(e) => updatePersonal("headline", e.target.value)} />
        </div>
        <div className="field-group">
          <label className="field-label">Professional Summary</label>
          <textarea className="textarea" rows={3} value={draft.personal.summary} onChange={(e) => updatePersonal("summary", e.target.value)} />
        </div>
      </div>

      {/* Application & Workday Defaults */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <strong style={{ fontSize: "1rem" }}>Workday & Screening Form Defaults</strong>
        <div className="grid-3">
          <label className="toggle-row">
            <input type="checkbox" checked={draft.defaults.work_authorized} onChange={(e) => updateDefaults("work_authorized", e.target.checked)} />
            <span>Legally authorized to work</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" checked={draft.defaults.requires_sponsorship} onChange={(e) => updateDefaults("requires_sponsorship", e.target.checked)} />
            <span>Requires visa sponsorship</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" checked={draft.defaults.willing_to_relocate} onChange={(e) => updateDefaults("willing_to_relocate", e.target.checked)} />
            <span>Willing to relocate</span>
          </label>
          <div className="field-group">
            <label className="field-label">Notice Period</label>
            <input className="input" value={draft.defaults.notice_period} onChange={(e) => updateDefaults("notice_period", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Desired Salary / Compensation</label>
            <input className="input" placeholder="e.g., 95000" value={draft.defaults.desired_salary} onChange={(e) => updateDefaults("desired_salary", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Years of Experience</label>
            <input className="input" placeholder="e.g., 2" value={draft.defaults.years_of_experience} onChange={(e) => updateDefaults("years_of_experience", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">How Did You Hear About Us?</label>
            <input className="input" value={draft.defaults.how_did_you_hear} onChange={(e) => updateDefaults("how_did_you_hear", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">Highest Education</label>
            <input className="input" value={draft.defaults.highest_education} onChange={(e) => updateDefaults("highest_education", e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">EEO Gender / Veteran / Disability</label>
            <input className="input" value={draft.defaults.gender} onChange={(e) => updateDefaults("gender", e.target.value)} />
          </div>
        </div>
      </div>

      {/* Skills */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong style={{ fontSize: "1rem" }}>Technical Skills</strong>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() =>
              setDraft({
                ...draft,
                skills: [...draft.skills, { category: "New Category", items: [] }],
              })
            }
          >
            <Plus size={14} /> Add Skill Group
          </button>
        </div>

        {draft.skills.map((grp, idx) => (
          <div key={idx} className="grid-2" style={{ alignItems: "end", border: "1px solid var(--border)", borderRadius: 10, padding: 12 }}>
            <div className="field-group">
              <label className="field-label">Category</label>
              <input
                className="input"
                value={grp.category}
                onChange={(e) => {
                  const next = [...draft.skills];
                  next[idx] = { ...grp, category: e.target.value };
                  setDraft({ ...draft, skills: next });
                }}
              />
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "end" }}>
              <div className="field-group" style={{ flex: 1 }}>
                <label className="field-label">Skills (comma-separated)</label>
                <CommaListInput
                  values={grp.items}
                  placeholder="e.g., Python, FastAPI, React, SQL"
                  onChange={(items) => {
                    const next = [...draft.skills];
                    next[idx] = { ...grp, items };
                    setDraft({ ...draft, skills: next });
                  }}
                />
              </div>
              <button
                className="btn btn-danger btn-sm"
                onClick={() => setDraft({ ...draft, skills: draft.skills.filter((_, i) => i !== idx) })}
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        ))}
      </div>

      {/* Experience */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong style={{ fontSize: "1rem" }}>Work Experience</strong>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() =>
              setDraft({
                ...draft,
                experience: [
                  ...draft.experience,
                  {
                    id: Math.random().toString(36).slice(2, 10),
                    company: "",
                    title: "",
                    location: "",
                    start_date: "",
                    end_date: "",
                    current: false,
                    bullets: [],
                  },
                ],
              })
            }
          >
            <Plus size={14} /> Add Role
          </button>
        </div>

        {draft.experience.map((exp, idx) => (
          <div key={exp.id} style={{ border: "1px solid var(--border)", borderRadius: 10, padding: 14, display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>Role #{idx + 1}</strong>
              <button
                className="btn btn-danger btn-sm"
                onClick={() => setDraft({ ...draft, experience: draft.experience.filter((_, i) => i !== idx) })}
              >
                <Trash2 size={14} /> Remove
              </button>
            </div>
            <div className="grid-3">
              <input
                className="input"
                placeholder="Job Title"
                value={exp.title}
                onChange={(e) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, title: e.target.value };
                  setDraft({ ...draft, experience: next });
                }}
              />
              <input
                className="input"
                placeholder="Company"
                value={exp.company}
                onChange={(e) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, company: e.target.value };
                  setDraft({ ...draft, experience: next });
                }}
              />
              <input
                className="input"
                placeholder="Location"
                value={exp.location}
                onChange={(e) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, location: e.target.value };
                  setDraft({ ...draft, experience: next });
                }}
              />
              <input
                className="input"
                placeholder="Start Date (e.g., May 2024)"
                value={exp.start_date}
                onChange={(e) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, start_date: e.target.value };
                  setDraft({ ...draft, experience: next });
                }}
              />
              <input
                className="input"
                placeholder="End Date (e.g., Aug 2024)"
                value={exp.end_date}
                disabled={exp.current}
                onChange={(e) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, end_date: e.target.value };
                  setDraft({ ...draft, experience: next });
                }}
              />
              <label className="toggle-row">
                <input
                  type="checkbox"
                  checked={exp.current}
                  onChange={(e) => {
                    const next = [...draft.experience];
                    next[idx] = { ...exp, current: e.target.checked };
                    setDraft({ ...draft, experience: next });
                  }}
                />
                <span>Currently working here</span>
              </label>
            </div>
            <div className="field-group">
              <label className="field-label">Impact Bullets (one per line)</label>
              <LineListTextarea
                rows={3}
                values={exp.bullets}
                onChange={(bullets) => {
                  const next = [...draft.experience];
                  next[idx] = { ...exp, bullets };
                  setDraft({ ...draft, experience: next });
                }}
              />
            </div>
          </div>
        ))}
      </div>

      {/* Projects & Education */}
      <div className="grid-2">
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: "1rem" }}>Projects</strong>
            <button
              className="btn btn-secondary btn-sm"
              onClick={() =>
                setDraft({
                  ...draft,
                  projects: [
                    ...draft.projects,
                    {
                      id: Math.random().toString(36).slice(2, 10),
                      name: "",
                      role: "",
                      url: "",
                      tech_stack: [],
                      start_date: "",
                      end_date: "",
                      bullets: [],
                    },
                  ],
                })
              }
            >
              <Plus size={14} /> Add Project
            </button>
          </div>
          {draft.projects.map((proj, idx) => (
            <div key={proj.id} style={{ border: "1px solid var(--border)", borderRadius: 10, padding: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  className="input"
                  placeholder="Project Name"
                  value={proj.name}
                  onChange={(e) => {
                    const next = [...draft.projects];
                    next[idx] = { ...proj, name: e.target.value };
                    setDraft({ ...draft, projects: next });
                  }}
                />
                <button
                  className="btn btn-danger btn-sm"
                  onClick={() => setDraft({ ...draft, projects: draft.projects.filter((_, i) => i !== idx) })}
                >
                  <Trash2 size={14} />
                </button>
              </div>
              <CommaListInput
                values={proj.tech_stack}
                placeholder="Tech Stack (comma-separated)"
                onChange={(tech_stack) => {
                  const next = [...draft.projects];
                  next[idx] = { ...proj, tech_stack };
                  setDraft({ ...draft, projects: next });
                }}
              />
              <LineListTextarea
                rows={2}
                placeholder="Project bullet points (one per line)"
                values={proj.bullets}
                onChange={(bullets) => {
                  const next = [...draft.projects];
                  next[idx] = { ...proj, bullets };
                  setDraft({ ...draft, projects: next });
                }}
              />
            </div>
          ))}
        </div>

        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: "1rem" }}>Education</strong>
            <button
              className="btn btn-secondary btn-sm"
              onClick={() =>
                setDraft({
                  ...draft,
                  education: [
                    ...draft.education,
                    {
                      id: Math.random().toString(36).slice(2, 10),
                      school: "",
                      degree: "",
                      field_of_study: "",
                      start_date: "",
                      end_date: "",
                      gpa: "",
                      location: "",
                      highlights: [],
                    },
                  ],
                })
              }
            >
              <Plus size={14} /> Add Education
            </button>
          </div>
          {draft.education.map((edu, idx) => (
            <div key={edu.id} style={{ border: "1px solid var(--border)", borderRadius: 10, padding: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  className="input"
                  placeholder="University / School"
                  value={edu.school}
                  onChange={(e) => {
                    const next = [...draft.education];
                    next[idx] = { ...edu, school: e.target.value };
                    setDraft({ ...draft, education: next });
                  }}
                />
                <button
                  className="btn btn-danger btn-sm"
                  onClick={() => setDraft({ ...draft, education: draft.education.filter((_, i) => i !== idx) })}
                >
                  <Trash2 size={14} />
                </button>
              </div>
              <div className="grid-2">
                <input
                  className="input"
                  placeholder="Degree (e.g., B.Tech / B.S.)"
                  value={edu.degree}
                  onChange={(e) => {
                    const next = [...draft.education];
                    next[idx] = { ...edu, degree: e.target.value };
                    setDraft({ ...draft, education: next });
                  }}
                />
                <input
                  className="input"
                  placeholder="Field of Study"
                  value={edu.field_of_study}
                  onChange={(e) => {
                    const next = [...draft.education];
                    next[idx] = { ...edu, field_of_study: e.target.value };
                    setDraft({ ...draft, education: next });
                  }}
                />
                <input
                  className="input"
                  placeholder="Start Year"
                  value={edu.start_date}
                  onChange={(e) => {
                    const next = [...draft.education];
                    next[idx] = { ...edu, start_date: e.target.value };
                    setDraft({ ...draft, education: next });
                  }}
                />
                <input
                  className="input"
                  placeholder="Graduation Year & GPA"
                  value={edu.end_date}
                  onChange={(e) => {
                    const next = [...draft.education];
                    next[idx] = { ...edu, end_date: e.target.value };
                    setDraft({ ...draft, education: next });
                  }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
