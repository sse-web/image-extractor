import Link from "next/link";

export default function PrivacyPolicyPage() {
  return (
    <main className="mx-auto max-w-3xl px-4 py-12 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
      <h1 className="text-2xl font-bold text-zinc-900 dark:text-zinc-100">
        Privacy Policy — SSE Doc Extractor
      </h1>
      <p className="mt-1 text-xs text-zinc-500">Last updated: December 15, 2026</p>

      <section className="mt-6 space-y-5">
        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            1. Account Information We Collect
          </h2>
          <p className="mt-1">
            When you sign in using SSE Accounts OAuth, we receive your account ID, display
            name, email address, avatar, and role to authenticate your session and enforce
            daily page limits (100 pages/day for standard users). We store your user ID and
            daily extracted page count in MongoDB.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            2. Zero Permanent Storage of Uploaded Documents
          </h2>
          <p className="mt-1">
            PDFs and images you select are loaded strictly in your browser&apos;s memory and
            split into individual page images locally. Each page image is processed in
            server RAM solely to extract Markdown text, LaTeX equations, and figure crops—your
            original files are never saved to any server disk or database.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            3. Google Drive API &amp; Temporary Folder Staging
          </h2>
          <p className="mt-1">
            SSE Doc Extractor requests only the{" "}
            <code className="font-mono">https://www.googleapis.com/auth/drive.file</code>{" "}
            scope, which restricts access exclusively to folders and files created by this
            application. Your Google OAuth tokens are encrypted at rest in MongoDB and used
            only to create a temporary staging folder in your Google Drive during active
            extraction, download your cropped figures for export, and permanently delete that
            temporary folder immediately after download or cancellation (abandoned folders are
            automatically purged within 30 minutes). You can disconnect your Google Drive at any
            time from the app header menu to revoke and delete stored tokens.
          </p>
        </div>

        <div>
          <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-100">
            4. Contact
          </h2>
          <p className="mt-1">
            For privacy or data removal inquiries, contact{" "}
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
