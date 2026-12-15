import type {
  DriveStatus,
  ExtractedPageResult,
  EngineOption,
  LauncherAppItem,
  MeResponse,
  QuotaStatus,
} from "./types";

const TOKEN_KEY = "sse_extractor_token";

export function getApiBaseUrl(): string {
  const raw = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:5000";
  return raw.replace(/\/+$/, "");
}

export function getDefaultAccountsUrl(): string {
  const raw =
    process.env.NEXT_PUBLIC_SSE_ACCOUNTS_URL || "https://sse-account.vercel.app";
  return raw.replace(/\/+$/, "");
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearStoredToken(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(TOKEN_KEY);
}

export function getLoginUrl(nextPath = "/"): string {
  const origin =
    typeof window !== "undefined" ? encodeURIComponent(window.location.origin) : "";
  const next = encodeURIComponent(nextPath || "/");
  return `${getApiBaseUrl()}/auth/login?origin=${origin}&next=${next}`;
}

export function getDriveConnectUrl(): string {
  const token = getStoredToken() || "";
  const nextOrigin =
    typeof window !== "undefined" ? encodeURIComponent(window.location.origin) : "";
  return `${getApiBaseUrl()}/auth/google-drive/connect?token=${encodeURIComponent(
    token
  )}&next=${nextOrigin}`;
}

async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getStoredToken();
  const headers = new Headers(init.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(`${getApiBaseUrl()}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
}

export async function fetchMe(): Promise<MeResponse> {
  const res = await authFetch("/api/me");
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || "Failed to verify session.");
  }
  return data as MeResponse;
}

export async function fetchLauncherApps(): Promise<{
  apps: LauncherAppItem[];
  accountsUrl: string;
}> {
  const res = await fetch(`${getApiBaseUrl()}/api/launcher-apps`, {
    cache: "no-store",
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error("Could not load SSE launcher apps.");
  }
  return {
    apps: Array.isArray(data.apps) ? (data.apps as LauncherAppItem[]) : [],
    accountsUrl: String(data.accountsUrl || getDefaultAccountsUrl()),
  };
}

export async function disconnectGoogleDrive(): Promise<DriveStatus> {
  const res = await authFetch("/api/drive/disconnect", {
    method: "DELETE",
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || "Failed to disconnect Google Drive.");
  }
  return data.drive as DriveStatus;
}

export async function startExtractionJob(totalPages: number): Promise<{
  job_id: string;
  drive_folder_name: string;
  quota: QuotaStatus;
}> {
  const res = await authFetch("/api/jobs/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ total_pages: totalPages }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || "Could not start extraction job.");
  }
  return data;
}

export async function extractSinglePage(params: {
  jobId: string;
  pageNumber: number;
  pageBlob: Blob;
  enhance: boolean;
  engine: EngineOption;
  embeddedText?: string;
  signal?: AbortSignal;
}): Promise<ExtractedPageResult> {
  const fd = new FormData();
  fd.append("job_id", params.jobId);
  fd.append("page_number", String(params.pageNumber));
  fd.append("enhance", params.enhance ? "1" : "0");
  fd.append("engine", params.engine);
  if (params.embeddedText) {
    fd.append("embedded_text", params.embeddedText);
  }
  fd.append("file", params.pageBlob, `page_${params.pageNumber}.jpg`);

  const res = await authFetch("/api/extract-page", {
    method: "POST",
    body: fd,
    signal: params.signal,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `Failed to extract page ${params.pageNumber}.`);
  }
  return data as ExtractedPageResult;
}

export async function fetchDriveFigureBlob(
  jobId: string,
  driveFileId: string,
  signal?: AbortSignal
): Promise<Blob> {
  const res = await authFetch(`/api/jobs/${jobId}/file/${driveFileId}`, {
    method: "GET",
    signal,
  });
  if (!res.ok) {
    let msg = "Failed to fetch figure from Google Drive.";
    try {
      const err = await res.json();
      if (err.error) msg = err.error;
    } catch {
      // ignore json parse error
    }
    throw new Error(msg);
  }
  return res.blob();
}

export async function cleanupJobDrive(jobId: string): Promise<void> {
  const res = await authFetch(`/api/jobs/${jobId}/cleanup`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.error || "Failed to clean up temporary Google Drive folder.");
  }
}
