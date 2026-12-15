import Link from "next/link";

export default function TermsOfServicePage() {
  return (
    <main className="mx-auto max-w-3xl px-4 py-12 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
      <h1 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
        Terms of Service — SSE Doc Extractor
      </h1>
      <p className="mt-1 text-xs text-zinc-500">Last updated: December 15, 2026</p>

      <section className="mt-6 space-y-5">
        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            1. Service Overview
          </h2>
          <p className="mt-1">
            SSE Doc Extractor converts user-provided academic pages into Markdown, LaTeX,
            JSON, and cropped diagram images on a sequential page-by-page basis using your
            connected Google Drive for temporary figure staging.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            2. User Responsibilities
          </h2>
          <p className="mt-1">
            You are responsible for ensuring you have the right to process any documents or
            images you upload. You agree not to abuse API endpoints or attempt to bypass
            authentication or daily usage quotas.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            3. Usage Limits &amp; Availability
          </h2>
          <p className="mt-1">
            Standard users may extract up to 100 pages per day (resetting daily at midnight
            IST). Admin and owner roles are exempt from daily limits. The service is
            provided &quot;as is&quot; without guarantees of uninterrupted uptime or
            error-free OCR/LaTeX output.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            4. Contact
          </h2>
          <p className="mt-1">
            Questions about these terms can be sent to{" "}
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
          ← Back to SSE Doc Extractor
        </Link>
      </div>
    </main>
  );
}
