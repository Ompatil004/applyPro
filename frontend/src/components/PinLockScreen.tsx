import { useState } from "react";
import { Lock, ShieldCheck } from "lucide-react";
import { api } from "../api";

interface Props {
  onUnlocked: () => Promise<void>;
}

export function PinLockScreen({ onUnlocked }: Props) {
  const [pin, setPin] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!pin.trim()) {
      setError("Enter your access PIN.");
      return;
    }
    setError("");
    setLoading(true);
    try {
      await api.unlockWithPin(pin.trim());
      setPin("");
      await onUnlocked();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Incorrect PIN.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="lock-screen">
      <form className="card lock-card" onSubmit={handleSubmit}>
        <div className="brand" style={{ justifyContent: "center", padding: 0 }}>
          <div className="brand-icon">AA</div>
          <div style={{ textAlign: "left" }}>
            <div className="brand-title" style={{ color: "var(--text)" }}>
              AutoApply
            </div>
            <div className="brand-sub">Remote Access Protected</div>
          </div>
        </div>

        <div style={{ textAlign: "center", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          <Lock size={22} color="#4f46e5" style={{ display: "block", margin: "0 auto 6px" }} />
          Enter your PIN to unlock job applications and resumes from this device.
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="unlock-pin-input">
            Access PIN
          </label>
          <input
            id="unlock-pin-input"
            className="input"
            type="password"
            inputMode="numeric"
            autoFocus
            placeholder="Enter PIN"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
          />
        </div>

        {error && <div className="alert alert-danger">{error}</div>}

        <button className="btn btn-primary" type="submit" disabled={loading} style={{ width: "100%" }}>
          <ShieldCheck size={17} />
          {loading ? "Unlocking..." : "Unlock AutoApply"}
        </button>
      </form>
    </div>
  );
}
