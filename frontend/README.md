# SSE Doc Extractor — Next.js Frontend (Vercel)

## Features
- **Zero-Server-Disk PDF Handling:** Loads PDFs directly in browser RAM via `pdfjs-dist`, extracts vector text + 2D stacked fractions/superscripts/subscripts into LaTeX, and renders compressed 300/250 DPI page images.
- **Parallel Speed Modes:** Turbo (3 pages parallel), Balanced (2 pages parallel), or Strict 1-by-1 with live elapsed timer, ETA, speed indicator, and ordered previews.
- **Client-Side Packaging:** Bundles `.md`, `figures/*.png`, and base64 `.json` in the browser via `JSZip`, then triggers immediate cleanup of the user's temporary Google Drive folder.
- **SSE Ecosystem UI:** Dark/light theme toggle, SSE App Launcher, User Avatar Menu with Drive connect/disconnect, `/sign-in`, `/privacy`, and `/terms`.

## Run Locally
```bash
npm install
cp .env.example .env.local
npm run dev
```
