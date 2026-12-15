"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, AlertCircle } from "lucide-react";
import { setStoredToken } from "@/lib/api";

export default function AuthCallbackPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const hash = window.location.hash.replace(/^#/, "");
    const params = new URLSearchParams(hash);
    const token = params.get("token");
    const err = params.get("error");

    if (err) {
      setError(decodeURIComponent(err));
      return;
    }

    if (token) {
      setStoredToken(token);
      router.replace("/");
      return;
    }

    setError("No session token received from SSE Accounts.");
  }, [router]);

  return (
    <main className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-md rounded-2xl border border-zinc-200 bg-white p-6 text-center shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
        {error ? (
          <>
            <AlertCircle className="mx-auto mb-3 h-8 w-8 text-red-500" />
            <h1 className="text-lg font-bold">Sign-In Failed</h1>
            <p className="mt-2 text-sm text-zinc-500 dark:text-zinc-400">{error}</p>
            <button
              type="button"
              onClick={() => router.replace("/")}
              className="mt-5 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-700"
            >
              Return Home
            </button>
          </>
        ) : (
          <>
            <Loader2 className="mx-auto mb-3 h-8 w-8 animate-spin text-blue-600" />
            <h1 className="text-lg font-bold">Completing SSE Sign-In...</h1>
            <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
              Redirecting to your workspace.
            </p>
          </>
        )}
      </div>
    </main>
  );
}
