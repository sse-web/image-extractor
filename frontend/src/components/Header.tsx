"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  FileStack,
  HardDrive,
  Link2,
  LogOut,
  Moon,
  ShieldCheck,
  Sun,
  Unlink,
} from "lucide-react";
import { getDriveConnectUrl } from "@/lib/api";
import type { DriveStatus, QuotaStatus, UserProfile } from "@/lib/types";

interface HeaderProps {
  user: UserProfile | null;
  quota: QuotaStatus | null;
  drive: DriveStatus | null;
  onDisconnectDrive: () => Promise<void>;
  onSignOut: () => void;
}

export default function Header({
  user,
  quota,
  drive,
  onDisconnectDrive,
  onSignOut,
}: HeaderProps) {
  const [dark, setDark] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const saved = window.localStorage.getItem("sse_theme");
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const isDark = saved ? saved === "dark" : prefersDark;
    setDark(isDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, []);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

  function toggleTheme() {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
    window.localStorage.setItem("sse_theme", next ? "dark" : "light");
  }

  const initials = (user?.name || "U")
    .split(" ")
    .map((p) => p[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();

  return (
    <header className="sticky top-0 z-30 border-b border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950">
      <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3 sm:px-6">
        <Link href="/" className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm">
            <FileStack className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-bold leading-tight text-zinc-900 dark:text-zinc-100">
              SSE Doc Extractor
            </h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              Markdown · LaTeX · 300 DPI Figures
            </p>
          </div>
        </Link>

        <div className="flex items-center gap-2.5">
          {quota && (
            <div className="hidden items-center gap-1.5 rounded-full border border-zinc-200 bg-zinc-100 px-3 py-1 text-xs font-medium text-zinc-700 sm:flex dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300">
              {quota.is_unlimited ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-500" />
                  <span>Unlimited ({user?.role})</span>
                </>
              ) : (
                <span>
                  {quota.remaining_today} / {quota.daily_limit} pages left today
                </span>
              )}
            </div>
          )}

          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle theme"
            className="flex h-9 w-9 items-center justify-center rounded-full border border-zinc-200 bg-white text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>

          {user && (
            <div className="relative" ref={menuRef}>
              <button
                type="button"
                onClick={() => setMenuOpen((prev) => !prev)}
                aria-label="Account menu"
                className="flex h-9 w-9 items-center justify-center overflow-hidden rounded-full border-2 border-blue-500/70 bg-blue-600 text-xs font-bold text-white shadow-sm transition hover:opacity-90"
              >
                {user.avatar ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={user.avatar}
                    alt={user.name}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  initials
                )}
              </button>

              {menuOpen && (
                <div className="absolute right-0 z-50 mt-2 w-72 rounded-2xl border border-zinc-200 bg-white p-3.5 shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
                  <div className="border-b border-zinc-100 pb-2.5 dark:border-zinc-800">
                    <div className="flex items-center justify-between gap-2">
                      <p className="truncate text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                        {user.name}
                      </p>
                      <span className="rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-bold uppercase text-blue-700 dark:bg-blue-950 dark:text-blue-300">
                        {user.role}
                      </span>
                    </div>
                    {user.email && (
                      <p className="mt-0.5 truncate text-xs text-zinc-500 dark:text-zinc-400">
                        {user.email}
                      </p>
                    )}
                  </div>

                  {quota && (
                    <div className="mt-2.5 rounded-xl bg-zinc-50 p-2.5 text-xs dark:bg-zinc-950">
                      <div className="font-semibold text-zinc-700 dark:text-zinc-300">
                        Daily Page Quota
                      </div>
                      <div className="mt-1 text-zinc-500 dark:text-zinc-400">
                        {quota.is_unlimited
                          ? "Unlimited pages (Admin / Owner)"
                          : `${quota.used_today} used · ${quota.remaining_today} remaining of ${quota.daily_limit}`}
                      </div>
                    </div>
                  )}

                  {drive && (
                    <div className="mt-2.5 rounded-xl bg-zinc-50 p-2.5 text-xs dark:bg-zinc-950">
                      <div className="flex items-center gap-1.5 font-semibold text-zinc-700 dark:text-zinc-300">
                        <HardDrive className="h-3.5 w-3.5 text-blue-500" />
                        <span>Google Drive Staging</span>
                      </div>
                      {drive.connected ? (
                        <>
                          <p className="mt-1 truncate text-emerald-600 dark:text-emerald-400">
                            Connected{drive.email ? `: ${drive.email}` : ""}
                          </p>
                          <button
                            type="button"
                            disabled={disconnecting}
                            onClick={async () => {
                              setDisconnecting(true);
                              try {
                                await onDisconnectDrive();
                              } finally {
                                setDisconnecting(false);
                                setMenuOpen(false);
                              }
                            }}
                            className="mt-2 inline-flex items-center gap-1.5 text-xs font-medium text-amber-600 hover:underline disabled:opacity-60 dark:text-amber-400"
                          >
                            <Unlink className="h-3 w-3" />
                            {disconnecting ? "Disconnecting..." : "Disconnect Google Drive"}
                          </button>
                        </>
                      ) : (
                        <>
                          <p className="mt-1 text-zinc-500 dark:text-zinc-400">
                            Not connected
                          </p>
                          <a
                            href={getDriveConnectUrl()}
                            className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-blue-600 hover:underline dark:text-blue-400"
                          >
                            <Link2 className="h-3 w-3" />
                            Connect Google Drive
                          </a>
                        </>
                      )}
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onSignOut();
                    }}
                    className="mt-2.5 flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium text-red-600 transition hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40"
                  >
                    <LogOut className="h-4 w-4" />
                    Sign out
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
