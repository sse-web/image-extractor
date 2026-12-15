"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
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
import Header from "@/components/Header";
import ExtractorWorkspace from "@/components/ExtractorWorkspace";
import {
  clearStoredToken,
  disconnectGoogleDrive,
  fetchMe,
  getLoginUrl,
  getStoredToken,
} from "@/lib/api";
import type { DriveStatus, QuotaStatus, UserProfile } from "@/lib/types";

export default function HomePage() {
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [drive, setDrive] = useState<DriveStatus | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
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

    async function loadSession() {
      const token = getStoredToken();
      if (!token) {
        setLoading(false);
        return;
      }
      try {
        const res = await fetchMe();
        setUser(res.user);
        setQuota(res.quota);
        setDrive(res.drive);
      } catch (err) {
        clearStoredToken();
        setAuthError(
          err instanceof Error ? err.message : "Session expired. Please sign in again."
        );
      } finally {
        setLoading(false);
      }
    }
    loadSession();
  }, []);

  async function handleDisconnectDrive() {
    const nextDrive = await disconnectGoogleDrive();
    setDrive(nextDrive);
    setBanner({
      type: "success",
      text: "Google Drive disconnected and tokens removed.",
    });
  }

  function handleSignOut() {
    clearStoredToken();
    setUser(null);
    setQuota(null);
    setDrive(null);
  }

  return (
    <div className="flex min-h-screen flex-col">
      <Header
        user={user}
        quota={quota}
        drive={drive}
        onDisconnectDrive={handleDisconnectDrive}
        onSignOut={handleSignOut}
      />

      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:px-6">
        {banner && (
          <div
            className={`mb-6 flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-sm ${
              banner.type === "success"
                ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-300"
                : "border-red-200 bg-red-50 text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300"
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
              className="text-xs font-semibold opacity-75 hover:opacity-100"
            >
              Dismiss
            </button>
          </div>
        )}

        {loading ? (
          <div className="flex min-h-[55vh] flex-col items-center justify-center gap-3 text-zinc-500">
            <Loader2 className="h-7 w-7 animate-spin text-blue-600" />
            <p className="text-sm font-medium">Checking SSE Accounts session...</p>
          </div>
        ) : !user || !quota || !drive ? (
          <div className="mx-auto mt-8 max-w-lg rounded-3xl border border-zinc-200 bg-white p-8 text-center shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-600 text-white">
              <Sparkles className="h-6 w-6" />
            </div>
            <h2 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
              Sign in with SSE Accounts
            </h2>
            <p className="mt-2 text-sm text-zinc-500 dark:text-zinc-400">
              Extract textbooks and question papers page by page into Markdown,
              LaTeX equations, and crisp 300 DPI figures using your own Google Drive.
            </p>

            <div className="mt-6 space-y-2.5 rounded-2xl bg-zinc-50 p-4 text-left text-xs text-zinc-600 dark:bg-zinc-950 dark:text-zinc-400">
              <div className="flex items-center gap-2">
                <Lock className="h-4 w-4 shrink-0 text-blue-600" />
                <span>PDFs stay in your browser and are never saved on any server.</span>
              </div>
              <div className="flex items-center gap-2">
                <HardDrive className="h-4 w-4 shrink-0 text-indigo-600" />
                <span>Uses your own Google Drive (drive.file) with instant cleanup.</span>
              </div>
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" />
                <span>100 pages/day per user · Unlimited for Admin &amp; Owner roles.</span>
              </div>
            </div>

            {authError && (
              <p className="mt-4 text-xs font-medium text-red-600 dark:text-red-400">
                {authError}
              </p>
            )}

            <a
              href={getLoginUrl()}
              className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-5 py-3 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700"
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
            onDisconnectDrive={handleDisconnectDrive}
          />
        )}
      </main>

      <footer className="mt-12 border-t border-zinc-200 py-6 text-center text-xs text-zinc-500 dark:border-zinc-800 dark:text-zinc-400">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-center gap-4 px-4">
          <span>SSE Doc Extractor</span>
          <span>·</span>
          <Link href="/privacy" className="hover:underline">
            Privacy Policy
          </Link>
          <span>·</span>
          <Link href="/terms" className="hover:underline">
            Terms of Service
          </Link>
        </div>
      </footer>
    </div>
  );
}
