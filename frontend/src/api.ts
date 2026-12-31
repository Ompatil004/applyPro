import type {
  AppSettingsPayload,
  AppSettingsPublic,
  AuthStatus,
  JobRecord,
  MasterProfile,
  NetworkInfoResponse,
  QAEntry,
  StorageStatus,
  TailoredResumeData,
} from "./types";

export class AuthLockedError extends Error {
  constructor() {
    super("PIN unlock required");
    this.name = "AuthLockedError";
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (resp.status === 401 && url !== "/api/auth/unlock") {
    throw new AuthLockedError();
  }
  if (!resp.ok) {
    const text = await resp.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      if (parsed.detail) msg = parsed.detail;
    } catch {
      // ignore
    }
    throw new Error(msg || `HTTP ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  getAuthStatus: () => request<AuthStatus>("/api/auth/status"),
  unlockWithPin: (pin: string) =>
    request<{ unlocked: boolean }>("/api/auth/unlock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin }),
    }),
  logout: () => request<{ logged_out: boolean }>("/api/auth/logout", { method: "POST" }),
  getNetworkInfo: () => request<NetworkInfoResponse>("/api/network-info"),
  getStorageStatus: () => request<StorageStatus>("/api/storage-status"),

  getProfile: () => request<MasterProfile>("/api/profile"),
  saveProfile: (profile: MasterProfile) =>
    request<MasterProfile>("/api/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(profile),
    }),
  exportBackup: () => request<{ version: number; profile: MasterProfile; qa_bank: QAEntry[] }>("/api/backup"),
  restoreBackup: (backup: unknown) =>
    request<{ restored: boolean; qa_restored: number; profile: MasterProfile }>("/api/backup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(backup),
    }),
  uploadResume: async (file: File): Promise<MasterProfile> => {
    const form = new FormData();
    form.append("file", file);
    return request<MasterProfile>("/api/profile/upload-resume", {
      method: "POST",
      body: form,
    });
  },
  uploadLatex: async (file: File): Promise<MasterProfile> => {
    const form = new FormData();
    form.append("file", file);
    return request<MasterProfile>("/api/profile/upload-latex", {
      method: "POST",
      body: form,
    });
  },
  testCompileLatex: (latex: string) =>
    request<{ ok: boolean; compiler: string; compiler_available: boolean; error: string; pdf_base64: string }>(
      "/api/profile/test-latex",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ latex }),
      }
    ),

  listQA: () => request<QAEntry[]>("/api/qa"),
  upsertQA: (payload: { question_pattern: string; answer: string; category: string }) =>
    request<QAEntry>("/api/qa", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteQA: (id: string) =>
    request<{ deleted: boolean }>(`/api/qa/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  getSettings: () => request<AppSettingsPublic>("/api/settings"),
  saveSettings: (payload: AppSettingsPayload) =>
    request<AppSettingsPublic>("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  testLLM: () =>
    request<{ ok: boolean; provider?: string; model?: string; message?: string }>(
      "/api/settings/test-llm",
      { method: "POST" }
    ),

  previewTailor: (payload: { job_title: string; company: string; job_description: string }) =>
    request<{
      tailored: TailoredResumeData;
      html: string;
      latex_mode?: boolean;
      tailored_latex?: string;
      compiler_available?: boolean;
      compile_ok?: boolean;
      compile_error?: string;
      pdf_base64?: string;
    }>("/api/resumes/preview-tailor", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listJobs: () => request<JobRecord[]>("/api/jobs"),
  createJobs: (payload: {
    urls: string[];
    auto_submit?: boolean;
    tailor_resume?: boolean;
    run_immediately?: boolean;
  }) =>
    request<JobRecord[]>("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  rerunJob: (id: string) =>
    request<JobRecord>(`/api/jobs/${encodeURIComponent(id)}/run`, { method: "POST" }),
  resumeJob: (
    id: string,
    payload: {
      answers: Record<string, string>;
      save_to_qa_bank: boolean;
      auto_submit_after_resume?: boolean;
    }
  ) =>
    request<JobRecord>(`/api/jobs/${encodeURIComponent(id)}/resume`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  cancelJob: (id: string) =>
    request<JobRecord>(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  deleteJob: (id: string) =>
    request<{ deleted: boolean }>(`/api/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),

  getPausedBrowserStatus: (id: string) =>
    request<{
      has_live_session: boolean;
      current_url: string;
      title: string;
      is_login_wall?: boolean;
      auth_mode?: "login" | "register" | "email_verify" | "none";
      has_captcha?: boolean;
    }>(
      `/api/jobs/${encodeURIComponent(id)}/browser/status`
    ),
  signInPausedBrowser: (
    id: string,
    payload: { email: string; password: string; create_account?: boolean; auto_resume?: boolean }
  ) =>
    request<{
      ok: boolean;
      signed_in: boolean;
      resumed: boolean;
      verification_needed: boolean;
      error_message: string;
      current_url: string;
    }>(`/api/jobs/${encodeURIComponent(id)}/browser/signin`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  interactPausedBrowser: (
    id: string,
    payload: { action: "click" | "type" | "key" | "scroll"; x?: number; y?: number; text?: string; key?: string; delta_y?: number }
  ) =>
    request<{ ok: boolean; current_url: string }>(
      `/api/jobs/${encodeURIComponent(id)}/browser/interact`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),
};
