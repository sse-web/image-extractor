"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useExtractorAuth } from "@/components/AuthProvider";
import { setStoredToken } from "@/lib/api";

export default function AuthCallbackPage() {
  const router = useRouter();
  const { refreshAuth } = useExtractorAuth();

  useEffect(() => {
    const hash = window.location.hash.replace(/^#/, "");
    // Immediately wipe sensitive token fragment from browser URL bar
    window.history.replaceState(null, "", window.location.pathname);

    const params = new URLSearchParams(hash);
    const token = params.get("token");
    const err = params.get("error");
    const rawNext = params.get("next") || "/";
    const nextPath =
      rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/";

    if (err) {
      router.replace(`/sign-in?error=${encodeURIComponent(err)}`);
      return;
    }

    if (token) {
      setStoredToken(token);
      void refreshAuth().then(() => {
        router.replace(nextPath);
      });
      return;
    }

    router.replace(
      `/sign-in?error=${encodeURIComponent(
        "No session token received from SSE Accounts."
      )}`
    );
  }, [router, refreshAuth]);

  return (
    <div className="mx-auto mt-16 max-w-md">
      <div className="sse-hero rounded-3xl p-8 text-center">
        <Loader2 className="mx-auto mb-3 h-8 w-8 animate-spin text-emerald-400" />
        <h1 className="sse-text-primary text-lg font-black">
          Completing SSE Sign-In...
        </h1>
        <p className="sse-text-muted mt-1 text-xs">
          Redirecting to your workspace.
        </p>
      </div>
    </div>
  );
}
