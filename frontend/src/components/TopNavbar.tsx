"use client";

import Link from "next/link";
import {
  FileStack,
  LogIn,
  Moon,
  ShieldCheck,
  Sun,
} from "lucide-react";
import { useExtractorAuth } from "@/components/AuthProvider";
import { AppLauncher } from "@/components/AppLauncher";
import { UserAvatarMenu } from "@/components/UserAvatarMenu";
import { useThemeMode } from "@/components/ThemeProvider";

export function TopNavbar() {
  const { mode, toggleMode } = useThemeMode();
  const { user, quota, loading } = useExtractorAuth();

  return (
    <header className="sse-nav sticky top-0 z-40">
      <div className="mx-auto flex h-15 max-w-6xl items-center justify-between gap-2 px-3.5 sm:px-6 lg:px-8">
        <Link
          href="/"
          className="inline-flex shrink-0 items-center gap-2.5 no-underline"
        >
          <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-cyan-600 text-white shadow-lg shadow-emerald-500/25">
            <FileStack className="h-4.5 w-4.5" />
          </span>
          <div className="min-w-0 leading-tight">
            <div className="sse-text-primary text-sm font-black tracking-tight">
              SSE Doc Extractor
            </div>
            <div className="sse-text-muted hidden text-[10px] font-semibold sm:block">
              Markdown · LaTeX · 300 DPI Figures
            </div>
          </div>
        </Link>

        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
          {quota && (
            <span className="sse-inset sse-text-secondary hidden items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-bold sm:inline-flex">
              {quota.is_unlimited ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                  <span>Unlimited ({user?.role})</span>
                </>
              ) : (
                <span>
                  {quota.remaining_today} / {quota.daily_limit} pages left today
                </span>
              )}
            </span>
          )}

          <AppLauncher />

          <button
            type="button"
            onClick={toggleMode}
            aria-label={`Switch to ${mode === "dark" ? "light" : "dark"} mode`}
            title="Toggle theme"
            className="sse-icon-btn inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-xl"
          >
            {mode === "dark" ? (
              <Sun className="h-4 w-4 text-amber-400" />
            ) : (
              <Moon className="h-4 w-4 text-indigo-500" />
            )}
          </button>

          {loading ? (
            <div className="h-9 w-9 animate-pulse rounded-full bg-slate-700/40" />
          ) : user ? (
            <UserAvatarMenu />
          ) : (
            <Link
              href="/sign-in"
              className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 text-xs font-extrabold text-white shadow-md shadow-emerald-600/20 transition hover:bg-emerald-500"
            >
              <LogIn className="h-3.5 w-3.5" />
              <span>Sign In</span>
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
