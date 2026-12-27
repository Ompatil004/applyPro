import { useEffect, useState } from "react";
import { Check, Copy, Lock, ShieldAlert, Smartphone, X } from "lucide-react";
import { api } from "../api";
import type { AppSettingsPublic, NetworkInfoResponse } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  settings: AppSettingsPublic | null;
  onGoToSettings: () => void;
}

export function ConnectModal({ open, onClose, settings, onGoToSettings }: Props) {
  const [info, setInfo] = useState<NetworkInfoResponse | null>(null);
  const [copiedUrl, setCopiedUrl] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setError("");
    void api
      .getNetworkInfo()
      .then(setInfo)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load network info."));
  }, [open]);

  if (!open) return null;

  async function handleCopy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedUrl(url);
      setTimeout(() => setCopiedUrl(""), 1800);
    } catch {
      // ignore clipboard errors on non-HTTPS origins
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card modal-connect" onClick={(e) => e.stopPropagation()}>
        <div
          style={{
            padding: "14px 18px",
            borderBottom: "1px solid var(--border)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Smartphone size={18} color="#4f46e5" />
            <strong>Open on Phone, Tablet, or Another Laptop</strong>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={onClose} aria-label="Close">
            <X size={15} />
          </button>
        </div>

        <div style={{ padding: 18, overflowY: "auto", display: "flex", flexDirection: "column", gap: 14 }}>
          {!settings?.pin_enabled ? (
            <div className="alert alert-warning" style={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <ShieldAlert size={18} />
                <span>
                  <strong>PIN Lock is off.</strong> Enable a PIN in Settings before using shared Wi-Fi.
                </span>
              </div>
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  onClose();
                  onGoToSettings();
                }}
              >
                Set PIN
              </button>
            </div>
          ) : (
            <div className="alert alert-info">
              <Lock size={17} />
              <span>PIN Lock is active — phones and remote devices will prompt for your PIN before accessing your profile or jobs.</span>
            </div>
          )}

          {error && <div className="alert alert-danger">{error}</div>}

          {info && info.endpoints.length === 0 && (
            <div className="alert alert-warning">
              No Wi-Fi / LAN IPv4 address detected. Connect this PC to Wi-Fi or Tailscale and reopen this window.
            </div>
          )}

          {info?.endpoints.map((ep) => (
            <div
              key={ep.ip}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 12,
                padding: 14,
                display: "flex",
                gap: 16,
                alignItems: "center",
                flexWrap: "wrap",
              }}
            >
              <div
                className="qr-box"
                dangerouslySetInnerHTML={{ __html: ep.qr_svg }}
              />
              <div style={{ flex: 1, minWidth: 200, display: "flex", flexDirection: "column", gap: 8 }}>
                <span className="chip chip-neutral" style={{ alignSelf: "flex-start" }}>
                  {ep.label}
                </span>
                <div style={{ fontWeight: 700, fontSize: "1rem", wordBreak: "break-all" }}>{ep.url}</div>
                <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Scan with your phone camera on the same Wi-Fi (or Tailscale), then tap <strong>Add to Home Screen</strong> to install AutoApply like a mobile app.
                </div>
                <div>
                  <button className="btn btn-secondary btn-sm" onClick={() => void handleCopy(ep.url)}>
                    {copiedUrl === ep.url ? <Check size={14} /> : <Copy size={14} />}
                    {copiedUrl === ep.url ? "Copied!" : "Copy URL"}
                  </button>
                </div>
              </div>
            </div>
          ))}

          <div style={{ fontSize: "0.82rem", color: "var(--text-muted)", borderTop: "1px solid var(--border)", paddingTop: 12 }}>
            <strong>Access Options (Cloud Link &amp; Home Wi-Fi):</strong>
            <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
              {info?.public_origin ? (
                <li><strong>Deployed Public Link active:</strong> Scan the first QR code or open <code>{info.public_origin}</code> on any laptop or mobile browser anywhere.</li>
              ) : (
                <li><strong>Deploy to get a permanent HTTPS link:</strong> Deploy with <code>render.yaml</code>, <code>railway.toml</code>, or <code>docker compose up -d</code> (see <code>README.md</code>) so the same URL works from anywhere on laptop and mobile.</li>
              )}
              <li><strong>Local Wi-Fi / Tailscale:</strong> Start with <code>.\start.ps1</code> (binds <code>0.0.0.0:8000</code>). On your phone, tap <strong>Add to Home Screen</strong> to install AutoApply like a mobile app.</li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
