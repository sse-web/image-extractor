import Link from "next/link";

export default function PrivacyPolicyPage() {
  return (
    <main className="mx-auto max-w-3xl px-4 py-12 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
      <h1 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
        Privacy Policy — SSE PDF Extractor
      </h1>
      <p className="mt-1 text-xs text-zinc-500">Last updated: December 15, 2026</p>

      <section className="mt-6 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            1. Data We Collect
          </h2>
          <p className="mt-1">
            When you sign in via SSE Accounts OAuth, we receive your basic account profile
            (user ID, display name, email address, avatar, and role) to authenticate your
            session and enforce the daily page quota (100 pages/day for standard users).
            We store only your user ID and daily page count in MongoDB.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            2. Document &amp; File Handling
          </h2>
          <p className="mt-1">
            Uploaded PDFs and images remain in your browser memory and are split into
            individual page renders locally. Each page image is processed in server memory
            solely to extract Markdown text, LaTeX equations, and figure crops—original
            documents are not permanently stored on our servers.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            3. Google Drive API Usage
          </h2>
          <p className="mt-1">
            Extracted figure images are temporarily staged in an isolated job folder on the
            application&apos;s Google Drive workspace during multi-page extraction. Once your
            archive is downloaded (or if you cancel a job), the temporary folder and all
            staged files are permanently deleted. Abandoned folders are automatically swept
            within 30 minutes. We do not sell, share, or use Google Drive data for advertising
            or unrelated AI training.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            4. Contact
          </h2>
          <p className="mt-1">
            For privacy or data deletion inquiries, contact{" "}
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
