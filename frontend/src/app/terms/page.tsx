import Link from "next/link";

export default function TermsOfServicePage() {
  return (
    <div className="sse-card mx-auto max-w-3xl rounded-3xl p-6 text-sm leading-relaxed sm:p-8">
      <h1 className="sse-text-primary text-2xl font-black">
        Terms of Service — SSE Doc Extractor
      </h1>
      <p className="sse-text-muted mt-1 text-xs">Last updated: December 15, 2026</p>

      <section className="sse-text-secondary mt-6 space-y-5 text-xs leading-relaxed sm:text-sm">
        <div>
          <h2 className="sse-text-primary text-base font-bold">
            1. Service Overview
          </h2>
          <p className="mt-1">
            SSE Doc Extractor converts user-provided academic pages into Markdown, LaTeX,
            JSON, and cropped diagram images on a sequential page-by-page basis using your
            connected Google Drive for temporary figure staging.
          </p>
        </div>

        <div>
          <h2 className="sse-text-primary text-base font-bold">
            2. User Responsibilities
          </h2>
          <p className="mt-1">
            You are responsible for ensuring you have the right to process any documents or
            images you upload. You agree not to abuse API endpoints or attempt to bypass
            authentication or daily usage quotas.
          </p>
        </div>

        <div>
          <h2 className="sse-text-primary text-base font-bold">
            3. Usage Limits &amp; Availability
          </h2>
          <p className="mt-1">
            Standard users may extract up to 100 pages per day (resetting daily at midnight
            IST). Admin, owner, head, and core developer roles are exempt from daily limits.
            The service is provided &quot;as is&quot; without guarantees of uninterrupted
            uptime or error-free OCR/LaTeX output.
          </p>
        </div>

        <div>
          <h2 className="sse-text-primary text-base font-bold">
            4. Contact
          </h2>
          <p className="mt-1">
            Questions about these terms can be sent to{" "}
            <a
              href="mailto:suryakantmaurya2007@gmail.com"
              className="text-emerald-400 underline"
            >
              suryakantmaurya2007@gmail.com
            </a>
            .
          </p>
        </div>
      </section>

      <div className="mt-8">
        <Link href="/" className="text-xs font-bold text-emerald-400 hover:underline">
          ← Back to SSE Doc Extractor
        </Link>
      </div>
    </div>
  );
}
