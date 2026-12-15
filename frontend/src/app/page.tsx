"use client";

import { useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  HardDrive,
  Loader2,
  Lock,
  LogIn,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useExtractorAuth } from "@/components/AuthProvider";
import ExtractorWorkspace from "@/components/ExtractorWorkspace";
import { getLoginUrl } from "@/lib/api";

export default function HomePage() {
  const {
    user,
    quota,
    drive,
    loading,
    authError,
    setQuota,
    handleDisconnectDrive,
  } = useExtractorAuth();

  const [banner, setBanner] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const driveState = params.get("drive");
    const driveErr = params.get("drive_error");

    if (driveState === "connected") {
      setBanner({
        type: "success",
        text: "Your Google Drive is now connected for temporary figure staging.",
      });
      window.history.replaceState({}, "", "/");
    } else if (driveErr) {
      setBanner({
        type: "error",
        text: `Google Drive connection failed: ${driveErr}`,
      });
      window.history.replaceState({}, "", "/");
    }
  }, []);

  async function onDisconnect() {
    await handleDisconnectDrive();
    setBanner({
      type: "success",
      text: "Google Drive disconnected and tokens removed.",
    });
  }

  return (
    <div>
      {banner && (
        <div
          className={`mb-6 flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-xs font-semibold ${
            banner.type === "success"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
              : "border-rose-500/40 bg-rose-500/10 text-rose-400"
          }`}
        >
          <div className="flex items-center gap-2">
            {banner.type === "success" ? (
              <CheckCircle2 className="h-4 w-4 shrink-0" />
            ) : (
              <AlertCircle className="h-4 w-4 shrink-0" />
            )}
            <span>{banner.text}</span>
          </div>
          <button
            type="button"
            onClick={() => setBanner(null)}
            className="cursor-pointer opacity-80 hover:opacity-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {loading ? (
        <div className="sse-text-muted flex min-h-[55vh] flex-col items-center justify-center gap-3">
          <Loader2 className="h-7 w-7 animate-spin text-emerald-400" />
          <p className="text-xs font-bold">Checking SSE Accounts session...</p>
        </div>
      ) : !user || !quota || !drive ? (
        <div className="sse-hero mx-auto mt-8 max-w-lg rounded-3xl p-8 text-center">
          <div className="mx-auto mb-4 flex h-13 w-13 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-500 to-cyan-600 text-white shadow-lg shadow-emerald-500/25">
            <Sparkles className="h-6 w-6" />
          </div>
          <h2 className="sse-text-primary text-2xl font-black tracking-tight">
            Sign in with SSE Accounts
          </h2>
          <p className="sse-text-secondary mt-2 text-xs leading-relaxed sm:text-sm">
            Extract textbooks and question papers page by page into Markdown,
            LaTeX equations, and crisp 300 DPI figures using your own Google Drive.
          </p>

          <div className="sse-inset sse-text-secondary mt-6 space-y-2.5 rounded-2xl p-4 text-left text-xs">
            <div className="flex items-center gap-2">
              <Lock className="h-4 w-4 shrink-0 text-emerald-400" />
              <span>PDFs stay in your browser and are never saved on any server.</span>
            </div>
            <div className="flex items-center gap-2">
              <HardDrive className="h-4 w-4 shrink-0 text-sky-400" />
              <span>Uses your own Google Drive (drive.file) with instant cleanup.</span>
            </div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 shrink-0 text-violet-400" />
              <span>100 pages/day per user · Unlimited for Admin &amp; Owner roles.</span>
            </div>
          </div>

          {authError && (
            <p className="mt-4 text-xs font-bold text-rose-400">{authError}</p>
          )}

          <a
            href={getLoginUrl("/")}
            className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-2xl bg-emerald-600 px-5 py-3 text-sm font-extrabold text-white shadow-lg shadow-emerald-600/25 transition hover:bg-emerald-500"
          >
            <LogIn className="h-4 w-4" />
            Continue with SSE Accounts
          </a>
        </div>
      ) : (
        <ExtractorWorkspace
          quota={quota}
          drive={drive}
          onQuotaChange={setQuota}
          onDisconnectDrive={onDisconnect}
        />
      )}
    </div>
  );
}
