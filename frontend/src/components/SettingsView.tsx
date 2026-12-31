import { useEffect, useState } from "react";
import { CheckCircle2, Database, Lock, Plus, QrCode, Save, Trash2, Zap } from "lucide-react";
import { api } from "../api";
import type { AppSettingsPublic, QAEntry, StorageStatus } from "../types";

interface Props {
  settings: AppSettingsPublic | null;
  onSettingsUpdated: (s: AppSettingsPublic) => void;
  onOpenConnect: () => void;
}

export function SettingsView({ settings, onSettingsUpdated, onOpenConnect }: Props) {
  const [provider, setProvider] = useState<AppSettingsPublic["provider"]>("none");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [headless, setHeadless] = useState(false);
  const [useChrome, setUseChrome] = useState(true);
  const [slowMo, setSlowMo] = useState(80);
  const [defaultAutoSubmit, setDefaultAutoSubmit] = useState(true);
  const [defaultTailor, setDefaultTailor] = useState(true);
  const [threshold, setThreshold] = useState(0.78);
  const [pinEnabled, setPinEnabled] = useState(false);
  const [newPin, setNewPin] = useState("");
  const [requirePinLocal, setRequirePinLocal] = useState(false);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);

  const [qaList, setQaList] = useState<QAEntry[]>([]);
  const [newQuestion, setNewQuestion] = useState("");
  const [newAnswer, setNewAnswer] = useState("");
  const [newCategory, setNewCategory] = useState("custom");
  const [storage, setStorage] = useState<StorageStatus | null>(null);

  useEffect(() => {
    if (settings) {
      setProvider(settings.provider);
      setModel(settings.model);
      setHeadless(settings.headless);
      setUseChrome(settings.use_system_chrome);
      setSlowMo(settings.slow_mo_ms);
      setDefaultAutoSubmit(settings.default_auto_submit);
      setDefaultTailor(settings.default_tailor_resume);
      setThreshold(settings.confidence_threshold);
      setPinEnabled(settings.pin_enabled);
      setRequirePinLocal(settings.require_pin_on_localhost);
    }
  }, [settings]);

  async function loadQA() {
    const items = await api.listQA();
    setQaList(items);
  }

  useEffect(() => {
    void loadQA();
    void api.getStorageStatus().then(setStorage).catch(() => {});
  }, []);

  async function handleSaveSettings(clearKey = false, clearPin = false) {
    setSaving(true);
    setMsg("");
    setErrorMsg("");
    try {
      const updated = await api.saveSettings({
        provider,
        model,
        api_key: clearKey ? "__CLEAR__" : apiKey,
        headless,
        use_system_chrome: useChrome,
        slow_mo_ms: slowMo,
        default_auto_submit: defaultAutoSubmit,
        default_tailor_resume: defaultTailor,
        confidence_threshold: threshold,
        pin_enabled: clearPin ? false : pinEnabled,
        new_pin: clearPin ? "" : newPin,
        clear_pin: clearPin,
        require_pin_on_localhost: clearPin ? false : requirePinLocal,
      });
      setApiKey("");
      setNewPin("");
      onSettingsUpdated(updated);
      setMsg(clearPin ? "PIN removed and settings saved." : "Settings saved.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  }

  async function handleTestLLM() {
    setTestResult(null);
    if (apiKey.trim()) {
      await handleSaveSettings(false);
    }
    const res = await api.testLLM();
    setTestResult({
      ok: res.ok,
      text: res.ok
        ? `Connected cleanly to ${res.provider} (${res.model}).`
        : res.message || "Connection test failed.",
    });
  }

  async function handleAddQA(e: React.FormEvent) {
    e.preventDefault();
    if (!newQuestion.trim() || !newAnswer.trim()) return;
    await api.upsertQA({
      question_pattern: newQuestion,
      answer: newAnswer,
      category: newCategory,
    });
    setNewQuestion("");
    setNewAnswer("");
    await loadQA();
  }

  async function handleDeleteQA(id: string) {
    await api.deleteQA(id);
    await loadQA();
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h1 className="page-title">AI Provider, Browser & Q&A Knowledge Base</h1>
          <p className="page-subtitle">
            Configure cloud LLM keys, Workday browser behavior, and reusable screening answers.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => void handleSaveSettings(false)} disabled={saving}>
          <Save size={16} />
          {saving ? "Saving..." : "Save Settings"}
        </button>
      </div>

      {msg && <div className="alert alert-info">{msg}</div>}
      {errorMsg && <div className="alert alert-danger">{errorMsg}</div>}

      <div className="grid-2">
        {/* AI Settings */}
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <strong style={{ fontSize: "1rem" }}>AI Model Configuration</strong>
          <div className="field-group">
            <label className="field-label">Provider</label>
            <select
              className="select"
              value={provider}
              onChange={(e) => setProvider(e.target.value as AppSettingsPublic["provider"])}
            >
              <option value="none">Rule-Based Fallback Only (No API key needed)</option>
              <option value="gemini">Google Gemini API</option>
              <option value="openai">OpenAI API</option>
              <option value="anthropic">Anthropic Claude API</option>
            </select>
          </div>

          <div className="field-group">
            <label className="field-label">Model Name (optional override)</label>
            <input
              className="input"
              placeholder={
                provider === "gemini"
                  ? "gemini-2.5-flash"
                  : provider === "openai"
                  ? "gpt-4o-mini"
                  : provider === "anthropic"
                  ? "claude-3-5-haiku-latest"
                  : "N/A"
              }
              value={model}
              onChange={(e) => setModel(e.target.value)}
            />
          </div>

          <div className="field-group">
            <label className="field-label">
              API Key {settings?.has_api_key ? `(Saved: ${settings.api_key_masked})` : ""}
            </label>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                className="input"
                type="password"
                placeholder={settings?.has_api_key ? "Enter new key to replace saved key" : "Paste API key"}
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
              />
              {settings?.has_api_key && (
                <button className="btn btn-danger btn-sm" type="button" onClick={() => void handleSaveSettings(true)}>
                  Clear
                </button>
              )}
            </div>
          </div>

          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <button className="btn btn-secondary btn-sm" type="button" onClick={() => void handleTestLLM()}>
              <Zap size={14} /> Test API Connection
            </button>
            {testResult && (
              <span style={{ fontSize: "0.84rem", color: testResult.ok ? "var(--success)" : "var(--danger)", display: "flex", alignItems: "center", gap: 5 }}>
                {testResult.ok && <CheckCircle2 size={15} />}
                {testResult.text}
              </span>
            )}
          </div>
        </div>

        {/* Browser & Auto-Submit Settings */}
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <strong style={{ fontSize: "1rem" }}>Browser & Auto-Submit Safety</strong>

          <label className="toggle-row">
            <input type="checkbox" checked={!headless} onChange={(e) => setHeadless(!e.target.checked)} />
            <span>Show visible browser window (recommended for Workday login & CAPTCHAs)</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" checked={useChrome} onChange={(e) => setUseChrome(e.target.checked)} />
            <span>Use installed Google Chrome with persistent session cookies</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" checked={defaultAutoSubmit} onChange={(e) => setDefaultAutoSubmit(e.target.checked)} />
            <span>Auto-submit by default when confidence checks pass</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" checked={defaultTailor} onChange={(e) => setDefaultTailor(e.target.checked)} />
            <span>Auto-tailor resume using LaTeX by default (leave unchecked to apply with exact Master PDF)</span>
          </label>

          <div className="grid-2">
            <div className="field-group">
              <label className="field-label">Action Delay (ms)</label>
              <input
                className="input"
                type="number"
                min={0}
                max={1000}
                value={slowMo}
                onChange={(e) => setSlowMo(Number(e.target.value) || 0)}
              />
            </div>
            <div className="field-group">
              <label className="field-label">Confidence Threshold ({Math.round(threshold * 100)}%)</label>
              <input
                type="range"
                min={0.5}
                max={0.95}
                step={0.01}
                value={threshold}
                onChange={(e) => setThreshold(Number(e.target.value))}
              />
            </div>
          </div>
        </div>
      </div>

      {/* Multi-Device Access & PIN Protection */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Lock size={17} color="#4f46e5" />
            <strong style={{ fontSize: "1rem" }}>Mobile & Remote Device Access (PIN Protection)</strong>
          </div>
          <button className="btn btn-secondary btn-sm" type="button" onClick={onOpenConnect}>
            <QrCode size={14} /> Show Phone QR Link
          </button>
        </div>

        <div className="grid-2" style={{ alignItems: "end" }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <label className="toggle-row">
              <input
                type="checkbox"
                checked={pinEnabled}
                onChange={(e) => setPinEnabled(e.target.checked)}
              />
              <span>Require PIN lock when opened from phones or other laptops</span>
            </label>
            <label className="toggle-row">
              <input
                type="checkbox"
                checked={requirePinLocal}
                onChange={(e) => setRequirePinLocal(e.target.checked)}
              />
              <span>Also require PIN on this host PC (localhost)</span>
            </label>
          </div>

          <div className="field-group">
            <label className="field-label">
              {settings?.has_pin ? "Change PIN (configured — leave blank to keep current)" : "Set Access PIN (4–24 characters)"}
            </label>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                className="input"
                type="password"
                inputMode="numeric"
                placeholder={settings?.has_pin ? "Enter new PIN to change" : "e.g., 4829"}
                value={newPin}
                onChange={(e) => setNewPin(e.target.value)}
              />
              {settings?.has_pin && (
                <button className="btn btn-danger btn-sm" type="button" onClick={() => void handleSaveSettings(false, true)}>
                  Clear PIN
                </button>
              )}
            </div>
          </div>
        </div>

        {storage && (
          <div
            className={`alert ${storage.persistent ? "alert-info" : "alert-warning"}`}
            style={{ marginTop: 4, alignItems: "center" }}
          >
            <Database size={17} style={{ flexShrink: 0 }} />
            <span>
              <strong>Database Storage:</strong> {storage.label}
              {!storage.persistent && (
                <> — Add <code>MONGODB_URI</code> (MongoDB Atlas) or <code>DATABASE_URL</code> (Supabase) in Render Environment Variables so your profile &amp; jobs never reset.</>
              )}
            </span>
          </div>
        )}
      </div>

      {/* Q&A Knowledge Base */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div>
          <strong style={{ fontSize: "1rem" }}>Reusable Q&A Knowledge Base</strong>
          <div style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
            Questions answered here (or during a paused run) auto-fill on future Workday and career portal forms.
          </div>
        </div>

        <form onSubmit={handleAddQA} className="grid-3" style={{ alignItems: "end" }}>
          <div className="field-group">
            <label className="field-label">Question Text / Pattern</label>
            <input
              className="input"
              placeholder="e.g., Are you available for an in-person internship?"
              value={newQuestion}
              onChange={(e) => setNewQuestion(e.target.value)}
            />
          </div>
          <div className="field-group">
            <label className="field-label">Saved Answer</label>
            <input
              className="input"
              placeholder="e.g., Yes"
              value={newAnswer}
              onChange={(e) => setNewAnswer(e.target.value)}
            />
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "end" }}>
            <div className="field-group" style={{ flex: 1 }}>
              <label className="field-label">Category</label>
              <select className="select" value={newCategory} onChange={(e) => setNewCategory(e.target.value)}>
                <option value="custom">Custom</option>
                <option value="work_auth">Work Auth</option>
                <option value="compensation">Compensation</option>
                <option value="behavioral">Behavioral</option>
              </select>
            </div>
            <button className="btn btn-primary" type="submit">
              <Plus size={16} /> Add
            </button>
          </div>
        </form>

        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {qaList.length === 0 ? (
            <div style={{ color: "var(--text-muted)", fontSize: "0.86rem", padding: "10px 0" }}>
              No saved Q&A pairs yet. Whenever you answer an unknown question during a run, it will appear here automatically.
            </div>
          ) : (
            qaList.map((item) => (
              <div
                key={item.id}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 10,
                  padding: "10px 14px",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 12,
                }}
              >
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>{item.question_pattern}</div>
                  <div style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginTop: 2 }}>
                    Answer: <strong style={{ color: "var(--text)" }}>{item.answer}</strong> ·{" "}
                    <span className="chip chip-neutral">{item.category}</span>
                  </div>
                </div>
                <button className="btn btn-danger btn-sm" onClick={() => void handleDeleteQA(item.id)}>
                  <Trash2 size={14} />
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
