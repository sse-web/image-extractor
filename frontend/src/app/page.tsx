"use client";

import { useEffect, useState } from "react";
import { Loader2, LogIn, ShieldCheck, Sparkles, Lock } from "lucide-react";
import Header from "@/components/Header";
import ExtractorWorkspace from "@/components/ExtractorWorkspace";
import {
  clearStoredToken,
  fetchMe,
  getLoginUrl,
  getStoredToken,
} from "@/lib/api";
import type { QuotaStatus, UserProfile } from "@/lib/types";

export default function HomePage() {
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  useEffect(() => {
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

  function handleSignOut() {
    clearStoredToken();
    setUser(null);
    setQuota(null);
  }

  return (
    <div className="min-h-screen">
      <Header user={user} quota={quota} onSignOut={handleSignOut} />

      <main className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        {loading ? (
          <div className="flex min-h-[55vh] flex-col items-center justify-center gap-3 text-zinc-500">
            <Loader2 className="h-7 w-7 animate-spin text-blue-600" />
            <p className="text-sm font-medium">Checking SSE Accounts session...</p>
          </div>
        ) : !user || !quota ? (
          <div className="mx-auto mt-10 max-w-lg rounded-3xl border border-zinc-200 bg-white p-8 text-center shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-600 text-white">
              <Sparkles className="h-6 w-6" />
            </div>
            <h2 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
              Sign in with SSE Accounts
            </h2>
            <p className="mt-2 text-sm text-zinc-500 dark:text-zinc-400">
              Extract textbooks and question papers page by page into Markdown,
              LaTeX equations, and crisp 300 DPI figures with automatic cleanup.
            </p>

            <div className="mt-6 space-y-2.5 rounded-2xl bg-zinc-50 p-4 text-left text-xs text-zinc-600 dark:bg-zinc-950 dark:text-zinc-400">
              <div className="flex items-center gap-2">
                <Lock className="h-4 w-4 shrink-0 text-blue-600" />
                <span>PDFs stay in your browser and are never saved on any server.</span>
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
          <ExtractorWorkspace quota={quota} onQuotaChange={setQuota} />
        )}
      </main>
    </div>
  );
}
