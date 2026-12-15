import Link from "next/link";

export default function TermsOfServicePage() {
  return (
    <main className="mx-auto max-w-3xl px-4 py-12 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
      <h1 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
        Terms of Service — SSE PDF Extractor
      </h1>
      <p className="mt-1 text-xs text-zinc-500">Last updated: December 15, 2026</p>

      <section className="mt-6 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            1. Service Overview
          </h2>
          <p className="mt-1">
            SSE PDF Extractor converts user-provided academic pages into Markdown, LaTeX,
            JSON, and cropped diagram images on a page-by-page basis.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            2. User Responsibilities
          </h2>
          <p className="mt-1">
            You are responsible for ensuring you have the legal right to process any PDFs or
            images you upload. Do not attempt to bypass authentication, daily page quotas, or
            rate limits.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            3. Usage Limits &amp; Availability
          </h2>
          <p className="mt-1">
            Standard accounts are limited to 100 extracted pages per day (resetting at
            midnight IST). Admin and owner roles are exempt from this quota. The service is
            provided &quot;as is&quot; without warranties of uninterrupted availability or
            perfect OCR accuracy.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            4. Contact
          </h2>
          <p className="mt-1">
            Questions regarding these terms can be sent to{" "}
            <a
              href="mailto:suryakantmaurya2007@gmail.com"
              className="text-blue-600 underline dark:text-blue-400"
            >
              suryakantmaurya2007@gmail.com
            </a>
            .
          </p>
        </div>
      </section>

      <div className="mt-8">
        <Link href="/" className="text-blue-600 hover:underline dark:text-blue-400">
          ← Back to SSE PDF Extractor
        </Link>
      </div>
    </main>
  );
}
