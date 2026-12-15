import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SSE Doc Extractor — Markdown, LaTeX & Figures",
  description:
    "Extract Markdown text, LaTeX equations, and crisp 300 DPI figures page by page using your own Google Drive with automatic cleanup.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen">{children}</body>
    </html>
  );
}
