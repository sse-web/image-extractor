"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUpRight, ExternalLink, LayoutGrid, RefreshCw } from "lucide-react";
import { useExtractorAuth } from "@/components/AuthProvider";
import { AppIconBadge } from "@/components/AppIconBadge";

export function AppLauncher() {
  const { launcherApps, accountsUrl, refreshLauncher } = useExtractorAuth();
  const [open, setOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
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
    const width = Math.min(332, window.innerWidth - 24);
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

  const currentHost =
    typeof window !== "undefined"
      ? window.location.hostname.replace(/^www\./i, "").toLowerCase()
      : "";

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label="SSE App Launcher"
        aria-expanded={open}
        title="SSE Ecosystem Apps"
        className="sse-icon-btn inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-xl"
      >
        <LayoutGrid className="h-4 w-4" />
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
            <div className="sse-divider flex items-center justify-between border-b px-3.5 py-2.5">
              <div className="flex items-center gap-2">
                <span className="sse-text-primary text-xs font-extrabold">
                  SSE Apps
                </span>
                <span className="rounded-md bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-400">
                  {launcherApps.length}
                </span>
              </div>
              <button
                type="button"
                disabled={refreshing}
                onClick={async () => {
                  setRefreshing(true);
                  await refreshLauncher();
                  setRefreshing(false);
                }}
                aria-label="Refresh apps"
                className="sse-text-muted inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-lg hover:text-emerald-400"
              >
                <RefreshCw
                  className={`h-3 w-3 ${refreshing ? "animate-spin" : ""}`}
                />
              </button>
            </div>

            <div className="grid grid-cols-3 gap-1.5 p-2.5">
              {launcherApps.map((app) => {
                const isHere =
                  Boolean(currentHost) &&
                  app.domain.replace(/^www\./i, "").toLowerCase() ===
                    currentHost;
                return (
                  <a
                    key={app.id}
                    href={app.href}
                    target={isHere ? undefined : "_blank"}
                    rel={isHere ? undefined : "noopener noreferrer"}
                    onClick={() => setOpen(false)}
                    className={`sse-row flex flex-col items-center gap-1.5 rounded-xl border p-2.5 text-center ${
                      isHere
                        ? "border-emerald-500/40 bg-emerald-500/10"
                        : "border-transparent"
                    }`}
                  >
                    <AppIconBadge
                      name={app.name}
                      accent={app.accent}
                      icon={app.icon}
                      iconSvg={app.iconSvg}
                      size="sm"
                    />
                    <span className="sse-text-primary w-full truncate text-[11px] font-bold">
                      {app.name.replace(/^SSE\s+/i, "")}
                    </span>
                    <span className="sse-text-muted w-full truncate text-[9px] font-semibold">
                      {isHere ? "Here" : app.badge}
                    </span>
                  </a>
                );
              })}
            </div>

            <div className="sse-divider border-t p-2">
              <a
                href={`${accountsUrl}/apps`}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setOpen(false)}
                className="sse-row flex w-full items-center justify-between rounded-xl px-3 py-2 text-xs font-bold text-emerald-400"
              >
                <span className="inline-flex items-center gap-1.5">
                  More SSE Apps
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </span>
                <ExternalLink className="h-3 w-3 opacity-70" />
              </a>
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
