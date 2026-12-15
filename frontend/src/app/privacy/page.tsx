import Link from "next/link";

export default function PrivacyPolicyPage() {
  return (
    <div className="sse-card mx-auto max-w-3xl rounded-3xl p-6 text-sm leading-relaxed sm:p-8">
      <h1 className="sse-text-primary text-2xl font-black">
        Privacy Policy — SSE Doc Extractor
      </h1>
      <p className="sse-text-muted mt-1 text-xs">Last updated: December 15, 2026</p>

      <section className="sse-text-secondary mt-6 space-y-5 text-xs leading-relaxed sm:text-sm">
        <div>
          <h2 className="sse-text-primary text-base font-bold">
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
          <h2 className="sse-text-primary text-base font-bold">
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
          <h2 className="sse-text-primary text-base font-bold">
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
          <h2 className="sse-text-primary text-base font-bold">
            4. Contact
          </h2>
          <p className="mt-1">
            For privacy or data removal inquiries, contact{" "}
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
