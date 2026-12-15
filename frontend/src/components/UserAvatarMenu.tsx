"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ExternalLink,
  HardDrive,
  Link2,
  LogOut,
  ShieldCheck,
  Unlink,
} from "lucide-react";
import { useExtractorAuth } from "@/components/AuthProvider";
import { getDriveConnectUrl } from "@/lib/api";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return name.slice(0, 2).toUpperCase() || "U";
}

export function UserAvatarMenu() {
  const { user, quota, drive, accountsUrl, handleDisconnectDrive, signOut } =
    useExtractorAuth();
  const [open, setOpen] = useState(false);
  const [imgFailed, setImgFailed] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [coords, setCoords] = useState<{
    top: number;
    left: number;
    width: number;
  } | null>(null);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const updatePosition = useCallback(() => {
    const btn = triggerRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const width = Math.min(284, window.innerWidth - 24);
    const left = Math.max(
      12,
      Math.min(rect.right - width, window.innerWidth - width - 12)
    );
    setCoords({ top: rect.bottom + 8, left, width });
  }, []);

  useEffect(() => {
    if (!open) return;
    updatePosition();
    function onDown(e: MouseEvent) {
      const t = e.target as Node;
      if (triggerRef.current?.contains(t) || panelRef.current?.contains(t)) {
        return;
      }
      setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [open, updatePosition]);

  if (!user) return null;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={`Account menu for ${user.name}`}
        aria-expanded={open}
        title={user.name}
        className={`relative inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center overflow-hidden rounded-full border-2 transition ${
          open
            ? "border-emerald-500 ring-2 ring-emerald-500/25"
            : "border-slate-500/40 hover:border-emerald-500/70"
        }`}
      >
        {user.avatar && !imgFailed ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={user.avatar}
            alt={user.name}
            onError={() => setImgFailed(true)}
            className="h-full w-full rounded-full object-cover"
          />
        ) : (
          <span className="inline-flex h-full w-full items-center justify-center rounded-full bg-gradient-to-br from-emerald-500 to-teal-700 text-xs font-extrabold text-white">
            {initials(user.name)}
          </span>
        )}
      </button>

      {open &&
        coords &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={panelRef}
            style={{
              position: "fixed",
              top: coords.top,
              left: coords.left,
              width: coords.width,
            }}
            className="sse-menu sse-pop-in z-[1200] overflow-hidden rounded-2xl"
          >
            <div className="sse-divider flex items-center gap-3 border-b px-4 py-3.5">
              {user.avatar && !imgFailed ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={user.avatar}
                  alt={user.name}
                  onError={() => setImgFailed(true)}
                  className="h-10 w-10 shrink-0 rounded-full object-cover"
                />
              ) : (
                <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-emerald-500 to-teal-700 text-xs font-extrabold text-white">
                  {initials(user.name)}
                </span>
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="sse-text-primary truncate text-xs font-extrabold">
                    {user.name}
                  </span>
                  {user.isAdmin && (
                    <span className="shrink-0 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-extrabold uppercase text-emerald-400">
                      {user.role}
                    </span>
                  )}
                </div>
                <div className="sse-text-muted truncate text-[11px]">
                  {user.username ? `@${user.username}` : user.email}
                </div>
              </div>
            </div>

            <div className="space-y-2 p-2.5">
              {quota && (
                <div className="sse-inset rounded-xl p-2.5 text-[11px]">
                  <div className="sse-text-secondary font-bold">
                    Daily Page Quota
                  </div>
                  <div className="sse-text-muted mt-0.5">
                    {quota.is_unlimited
                      ? `Unlimited pages (${user.role})`
                      : `${quota.used_today} used · ${quota.remaining_today} left of ${quota.daily_limit}`}
                  </div>
                </div>
              )}

              {drive && (
                <div className="sse-inset rounded-xl p-2.5 text-[11px]">
                  <div className="sse-text-secondary flex items-center gap-1.5 font-bold">
                    <HardDrive className="h-3.5 w-3.5 text-emerald-400" />
                    <span>Google Drive (drive.file)</span>
                  </div>
                  {drive.connected ? (
                    <>
                      <p className="mt-0.5 truncate text-emerald-400">
                        Connected{drive.email ? `: ${drive.email}` : ""}
                      </p>
                      <button
                        type="button"
                        disabled={disconnecting}
                        onClick={async () => {
                          setDisconnecting(true);
                          try {
                            await handleDisconnectDrive();
                          } finally {
                            setDisconnecting(false);
                            setOpen(false);
                          }
                        }}
                        className="mt-1.5 inline-flex cursor-pointer items-center gap-1 text-[11px] font-bold text-amber-400 hover:underline disabled:opacity-60"
                      >
                        <Unlink className="h-3 w-3" />
                        {disconnecting ? "Disconnecting..." : "Disconnect Drive"}
                      </button>
                    </>
                  ) : (
                    <a
                      href={getDriveConnectUrl()}
                      onClick={() => setOpen(false)}
                      className="mt-1.5 inline-flex items-center gap-1 text-[11px] font-bold text-emerald-400 hover:underline"
                    >
                      <Link2 className="h-3 w-3" />
                      Connect Google Drive
                    </a>
                  )}
                </div>
              )}

              <a
                href={`${accountsUrl}/account`}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setOpen(false)}
                className="sse-row sse-text-primary flex items-center justify-between gap-2.5 rounded-xl px-3 py-2 text-xs font-bold"
              >
                <span className="inline-flex items-center gap-2.5">
                  <ShieldCheck className="h-4 w-4 text-violet-400" />
                  Manage SSE Account
                </span>
                <ExternalLink className="sse-text-muted h-3.5 w-3.5" />
              </a>
            </div>

            <div className="sse-divider border-t p-2">
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  signOut();
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-bold text-rose-400 transition hover:bg-rose-500/12"
              >
                <LogOut className="h-4 w-4" />
                Sign Out
              </button>
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
