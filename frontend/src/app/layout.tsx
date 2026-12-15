import type { Metadata, Viewport } from "next";
import Link from "next/link";
import "./globals.css";
import { ThemeProvider } from "@/components/ThemeProvider";
import { AuthProvider } from "@/components/AuthProvider";
import { TopNavbar } from "@/components/TopNavbar";

export const metadata: Metadata = {
  title: "SSE Doc Extractor — Markdown, LaTeX & 300 DPI Figures",
  description:
    "Extract textbooks and question papers page by page into Markdown, LaTeX equations, and crisp 300 DPI figures using your own Google Drive with automatic cleanup.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#070b14" },
    { media: "(prefers-color-scheme: light)", color: "#f5f7fb" },
  ],
};

const themeScript = `(function(){try{var m=localStorage.getItem("sse_extractor_theme")==="light"?"light":"dark";var r=document.documentElement;r.classList.remove("light","dark");r.classList.add(m);}catch(e){}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="flex min-h-screen flex-col antialiased">
        <ThemeProvider>
          <AuthProvider>
            <TopNavbar />
            <main className="mx-auto w-full max-w-6xl flex-1 px-4 pb-16 pt-6 sm:px-6 lg:px-8">
              {children}
            </main>
            <footer className="sse-divider mt-auto border-t py-6">
              <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-4 text-xs sm:flex-row sm:px-6 lg:px-8">
                <div className="sse-text-muted font-medium">
                  © {new Date().getFullYear()} SSE World · SSE Doc Extractor
                </div>
                <div className="flex flex-wrap items-center gap-4 font-semibold">
                  <Link href="/" className="sse-text-secondary hover:text-emerald-400">
                    Extractor
                  </Link>
                  <Link href="/privacy" className="sse-text-secondary hover:text-emerald-400">
                    Privacy Policy
                  </Link>
                  <Link href="/terms" className="sse-text-secondary hover:text-emerald-400">
                    Terms of Service
                  </Link>
                </div>
              </div>
            </footer>
          </AuthProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
