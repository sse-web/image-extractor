"use client";

import { useEffect, useRef, useState } from "react";
import JSZip from "jszip";
import type { PDFDocumentProxy } from "pdfjs-dist";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Copy,
  Download,
  FileCode2,
  FileText,
  HardDrive,
  Image as ImageIcon,
  Link2,
  Loader2,
  Play,
  Square,
  Trash2,
  Unlink,
  Upload,
} from "lucide-react";
import CustomDropdown from "./CustomDropdown";
import type {
  DpiOption,
  DriveStatus,
  ExtractedFigure,
  ExtractedPageResult,
  OutputMode,
  QuotaStatus,
} from "@/lib/types";
import {
  cleanupJobDrive,
  extractSinglePage,
  fetchDriveFigureBlob,
  getDriveConnectUrl,
  startExtractionJob,
} from "@/lib/api";
import {
  blobToBase64DataUri,
  loadPdfFromMemory,
  parsePageRange,
  renderPdfPageToBlob,
} from "@/lib/pdf-client";

interface ExtractorWorkspaceProps {
  quota: QuotaStatus;
  drive: DriveStatus;
  onQuotaChange: (q: QuotaStatus) => void;
  onDisconnectDrive: () => Promise<void>;
}

interface ReadyDownloads {
  zipUrl: string | null;
  jsonUrl: string | null;
  mdUrl: string | null;
  baseName: string;
}

function formatClock(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function formatEta(sec: number | null): string {
  if (sec === null || Number.isNaN(sec)) return "Estimating...";
  const s = Math.max(0, Math.round(sec));
  if (s === 0) return "Almost done";
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return m > 0 ? `~${m}m ${rem}s` : `~${rem}s`;
}

function triggerDownload(url: string, filename: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

export default function ExtractorWorkspace({
  quota,
  drive,
  onQuotaChange,
  onDisconnectDrive,
}: ExtractorWorkspaceProps) {
  const [file, setFile] = useState<File | null>(null);
  const [isPdf, setIsPdf] = useState(false);
  const [pdfTotalPages, setPdfTotalPages] = useState(0);
  const [pageRange, setPageRange] = useState("");
  const [dpi, setDpi] = useState<DpiOption>("300");
  const [enhance, setEnhance] = useState(true);
  const [outputMode, setOutputMode] = useState<OutputMode>("zip");
  const [disconnectingDrive, setDisconnectingDrive] = useState(false);

  const [running, setRunning] = useState(false);
  const [phase, setPhase] = useState("Idle");
  const [driveStatus, setDriveStatus] = useState("Idle");
  const [error, setError] = useState<string | null>(null);

  const [targetCount, setTargetCount] = useState(0);
  const [processedCount, setProcessedCount] = useState(0);
  const [currentPageNum, setCurrentPageNum] = useState(0);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [etaSec, setEtaSec] = useState<number | null>(null);
  const [speedSecPerPage, setSpeedSecPerPage] = useState<number | null>(null);

  const [pagesOutput, setPagesOutput] = useState<ExtractedPageResult[]>([]);
  const [activeTab, setActiveTab] = useState<"markdown" | "figures">("figures");
  const [copiedMd, setCopiedMd] = useState(false);
  const [downloads, setDownloads] = useState<ReadyDownloads | null>(null);

  const pdfDocRef = useRef<PDFDocumentProxy | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const activeJobIdRef = useRef<string | null>(null);
  const clockIntervalRef = useRef<number | null>(null);

  function revokeDownloads(prev: ReadyDownloads | null) {
    if (!prev) return;
    if (prev.zipUrl) URL.revokeObjectURL(prev.zipUrl);
    if (prev.jsonUrl) URL.revokeObjectURL(prev.jsonUrl);
    if (prev.mdUrl) URL.revokeObjectURL(prev.mdUrl);
  }

  useEffect(() => {
    return () => {
      if (clockIntervalRef.current) window.clearInterval(clockIntervalRef.current);
      if (pdfDocRef.current) {
        pdfDocRef.current.destroy().catch(() => {});
      }
      if (activeJobIdRef.current) {
        cleanupJobDrive(activeJobIdRef.current).catch(() => {});
      }
    };
  }, []);

  async function handleFileSelect(selected: File | null) {
    setError(null);
    setPagesOutput([]);
    revokeDownloads(downloads);
    setDownloads(null);
    setDriveStatus("Idle");

    if (pdfDocRef.current) {
      await pdfDocRef.current.destroy().catch(() => {});
      pdfDocRef.current = null;
    }

    if (!selected) {
      setFile(null);
      setIsPdf(false);
      setPdfTotalPages(0);
      return;
    }

    const lower = selected.name.toLowerCase();
    const pdfFlag = lower.endsWith(".pdf") || selected.type === "application/pdf";

    setFile(selected);
    setIsPdf(pdfFlag);

    if (pdfFlag) {
      try {
        const doc = await loadPdfFromMemory(selected);
        pdfDocRef.current = doc;
        setPdfTotalPages(doc.numPages);
      } catch (err) {
        setError(
          err instanceof Error ? `Could not read PDF: ${err.message}` : "Could not read PDF."
        );
        setPdfTotalPages(0);
      }
    } else {
      setPdfTotalPages(1);
    }
  }

  async function handleCancel() {
    abortRef.current?.abort();
    const jid = activeJobIdRef.current;
    if (jid) {
      setDriveStatus("Cleaning up your Google Drive...");
      try {
        await cleanupJobDrive(jid);
        setDriveStatus("Temporary Drive files deleted");
      } catch {
        setDriveStatus("Cleanup queued");
      }
      activeJobIdRef.current = null;
    }
  }

  async function handleStartExtraction() {
    if (!drive.connected) {
      setError("Connect your Google Drive first so extracted figures can be staged temporarily.");
      return;
    }

    if (!file) {
      setError("Please choose a PDF or image file first.");
      return;
    }

    const pagesToProcess = isPdf
      ? parsePageRange(pageRange, pdfTotalPages)
      : [1];

    if (pagesToProcess.length === 0) {
      setError("No valid pages matched your page range.");
      return;
    }

    if (!quota.is_unlimited && quota.remaining_today !== null) {
      if (pagesToProcess.length > quota.remaining_today) {
        setError(
          `Selected ${pagesToProcess.length} pages, but only ${quota.remaining_today} pages remain in your daily quota.`
        );
        return;
      }
    }

    setError(null);
    setPagesOutput([]);
    revokeDownloads(downloads);
    setDownloads(null);

    setRunning(true);
    setTargetCount(pagesToProcess.length);
    setProcessedCount(0);
    setCurrentPageNum(pagesToProcess[0]);
    setElapsedSec(0);
    setEtaSec(null);
    setSpeedSecPerPage(null);
    setPhase("Creating temporary folder in your Google Drive...");
    setDriveStatus("Creating temporary folder...");

    const controller = new AbortController();
    abortRef.current = controller;

    const startMs = Date.now();
    clockIntervalRef.current = window.setInterval(() => {
      setElapsedSec((Date.now() - startMs) / 1000);
    }, 500);

    let jobId: string | null = null;
    const collectedPages: ExtractedPageResult[] = [];

    try {
      const started = await startExtractionJob(pagesToProcess.length);
      jobId = started.job_id;
      activeJobIdRef.current = jobId;
      onQuotaChange(started.quota);
      setDriveStatus(`Staging in ${started.drive_folder_name}`);

      const numericDpi = parseInt(dpi, 10) || 300;

      // Sequential page-by-page loop: Page 1 -> Page 2 -> Page 3...
      for (let i = 0; i < pagesToProcess.length; i++) {
        if (controller.signal.aborted) {
          throw new DOMException("Extraction cancelled by user.", "AbortError");
        }

        const pageNum = pagesToProcess[i];
        setCurrentPageNum(pageNum);
        setPhase(`Rendering page ${pageNum} in browser...`);

        const pageBlob =
          isPdf && pdfDocRef.current
            ? await renderPdfPageToBlob(pdfDocRef.current, pageNum, numericDpi)
            : file;

        if (controller.signal.aborted) {
          throw new DOMException("Extraction cancelled by user.", "AbortError");
        }

        setPhase(`Extracting Markdown, LaTeX & figures — Page ${pageNum}...`);
        const pageRes = await extractSinglePage({
          jobId,
          pageNumber: pageNum,
          pageBlob,
          enhance,
          signal: controller.signal,
        });

        collectedPages.push(pageRes);
        setPagesOutput([...collectedPages]);
        onQuotaChange(pageRes.quota);

        const done = i + 1;
        setProcessedCount(done);
        const nowElapsed = (Date.now() - startMs) / 1000;
        const avgPerPage = nowElapsed / done;
        setSpeedSecPerPage(avgPerPage);
        setEtaSec(avgPerPage * Math.max(0, pagesToProcess.length - done));
      }

      // Assemble Markdown file + fetch full-res figures from user's Google Drive
      setPhase("Fetching full-res figures from your Google Drive...");
      setDriveStatus("Downloading staged figures...");

      const zip = new JSZip();
      const figuresFolder = zip.folder("figures");

      const fullMarkdown = collectedPages
        .map((p) => `<!-- Page ${p.page} -->

${p.markdown}`)
        .join("\n\n---\n\n");

      const jsonPages: Array<{
        page: number;
        markdown: string;
        figures: Array<{
          figure_id: string;
          label: string;
          filename: string;
          bbox: [number, number, number, number];
          data_uri: string;
        }>;
      }> = [];

      for (const pageRes of collectedPages) {
        const jsonFigs = [];
        for (const fig of pageRes.figures) {
          const fullBlob = await fetchDriveFigureBlob(
            jobId,
            fig.drive_file_id,
            controller.signal
          );
          if (figuresFolder) {
            figuresFolder.file(fig.filename, fullBlob);
          }
          const b64Uri = await blobToBase64DataUri(fullBlob);
          jsonFigs.push({
            figure_id: fig.figure_id,
            label: fig.label,
            filename: fig.filename,
            bbox: fig.bbox,
            data_uri: b64Uri,
          });
        }
        jsonPages.push({
          page: pageRes.page,
          markdown: pageRes.markdown,
          figures: jsonFigs,
        });
      }

      const baseName =
        file.name.replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_\-]+/g, "_") ||
        "extracted";

      const jsonPayload = {
        source_filename: file.name,
        total_pages_extracted: collectedPages.length,
        total_figures: jsonPages.reduce((acc, p) => acc + p.figures.length, 0),
        dpi: numericDpi,
        pages: jsonPages,
      };

      const jsonString = JSON.stringify(jsonPayload, null, 2);
      zip.file(`${baseName}.md`, fullMarkdown);
      zip.file(`${baseName}.json`, jsonString);

      setPhase("Building downloadable archive...");
      const zipBlob = await zip.generateAsync({ type: "blob" });
      const jsonBlob = new Blob([jsonString], {
        type: "application/json;charset=utf-8",
      });
      const mdBlob = new Blob([fullMarkdown], {
        type: "text/markdown;charset=utf-8",
      });

      const ready: ReadyDownloads = {
        zipUrl: URL.createObjectURL(zipBlob),
        jsonUrl: URL.createObjectURL(jsonBlob),
        mdUrl: URL.createObjectURL(mdBlob),
        baseName,
      };
      setDownloads(ready);

      if (outputMode === "zip" || outputMode === "both") {
        if (ready.zipUrl) triggerDownload(ready.zipUrl, `${baseName}_extracted.zip`);
      }
      if (outputMode === "json" || outputMode === "both") {
        if (ready.jsonUrl) triggerDownload(ready.jsonUrl, `${baseName}_extracted.json`);
      }

      // Immediately delete the temporary folder from the user's Google Drive
      setPhase("Deleting temporary folder from your Google Drive...");
      setDriveStatus("Deleting from your Drive...");
      await cleanupJobDrive(jobId);
      activeJobIdRef.current = null;
      setDriveStatus("Deleted from your Drive");
      setPhase("Extraction complete");
      setEtaSec(0);
    } catch (err) {
      if (jobId) {
        try {
          await cleanupJobDrive(jobId);
          setDriveStatus("Cleaned up from your Drive");
        } catch {
          // ignore secondary cleanup error
        }
        activeJobIdRef.current = null;
      }

      if (err instanceof DOMException && err.name === "AbortError") {
        setPhase("Cancelled");
        setError("Extraction was cancelled. Temporary Google Drive files were removed.");
      } else {
        setPhase("Failed");
        setError(err instanceof Error ? err.message : "Extraction failed.");
      }
    } finally {
      if (clockIntervalRef.current) {
        window.clearInterval(clockIntervalRef.current);
        clockIntervalRef.current = null;
      }
      setElapsedSec((Date.now() - startMs) / 1000);
      setRunning(false);
    }
  }

  const allFigures: Array<ExtractedFigure & { page: number }> = pagesOutput.flatMap(
    (p) => p.figures.map((f) => ({ ...f, page: p.page }))
  );

  const combinedMarkdown = pagesOutput
    .map((p) => `<!-- Page ${p.page} -->

${p.markdown}`)
    .join("\n\n---\n\n");

  const progressPct =
    targetCount > 0 ? Math.min(100, (processedCount / targetCount) * 100) : 0;

  return (
    <div className="space-y-6">
      {/* Per-User Google Drive Connection Card */}
      <section className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm sm:p-5 dark:border-zinc-800 dark:bg-zinc-900/70">
        {drive.connected ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-950/60 dark:text-emerald-400">
                <HardDrive className="h-5 w-5" />
              </div>
              <div>
                <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                  <span>Google Drive Connected</span>
                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold uppercase text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
                    drive.file
                  </span>
                </div>
                <p className="text-xs text-zinc-500 dark:text-zinc-400">
                  {drive.email
                    ? `Staging figures temporarily in ${drive.email} · Deleted automatically after download`
                    : "Staging figures temporarily in your Google Drive · Deleted automatically after download"}
                </p>
              </div>
            </div>

            <button
              type="button"
              disabled={running || disconnectingDrive}
              onClick={async () => {
                setDisconnectingDrive(true);
                try {
                  await onDisconnectDrive();
                } finally {
                  setDisconnectingDrive(false);
                }
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 px-3 py-1.5 text-xs font-semibold text-zinc-700 transition hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              <Unlink className="h-3.5 w-3.5" />
              {disconnectingDrive ? "Disconnecting..." : "Disconnect"}
            </button>
          </div>
        ) : (
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-950/60 dark:text-amber-400">
                <HardDrive className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">
                  Connect Your Google Drive to Stage Figures
                </h3>
                <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                  Uses the restricted <code className="font-mono">drive.file</code> permission:
                  this app can only access the temporary folder it creates and deletes it
                  immediately after download.
                </p>
              </div>
            </div>

            <a
              href={getDriveConnectUrl()}
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700"
            >
              <Link2 className="h-4 w-4" />
              Connect Google Drive
            </a>
          </div>
        )}
      </section>

      {/* Upload & Settings Card */}
      <section className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm sm:p-6 dark:border-zinc-800 dark:bg-zinc-900/70">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-bold text-zinc-900 dark:text-zinc-100">
              Upload Document
            </h2>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              Your file stays in browser memory and is never saved to any server.
            </p>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-zinc-100 px-3 py-1 text-xs font-medium text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
            Sequential 1-page-at-a-time processing
          </span>
        </div>

        <label className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-zinc-300 bg-zinc-50/70 px-4 py-7 text-center transition hover:border-blue-500 dark:border-zinc-700 dark:bg-zinc-950/50 dark:hover:border-blue-500">
          <Upload className="mb-2 h-7 w-7 text-blue-600 dark:text-blue-400" />
          <span className="text-sm font-semibold text-zinc-800 dark:text-zinc-200">
            {file ? file.name : "Tap or drop a PDF / Page Image"}
          </span>
          <span className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
            {file
              ? `${(file.size / (1024 * 1024)).toFixed(2)} MB · ${pdfTotalPages} page${
                  pdfTotalPages === 1 ? "" : "s"
                } detected locally`
              : "Supports PDF, PNG, JPG, WEBP"}
          </span>
          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp"
            disabled={running}
            className="hidden"
            onChange={(e) => handleFileSelect(e.target.files?.[0] || null)}
          />
        </label>

        {/* Settings Grid */}
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <span className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-zinc-500 dark:text-zinc-400">
              Page Range {isPdf && pdfTotalPages > 0 ? `(1–${pdfTotalPages})` : ""}
            </span>
            <input
              type="text"
              value={pageRange}
              disabled={running || !isPdf}
              onChange={(e) => setPageRange(e.target.value)}
              placeholder={isPdf ? "e.g. 1-5, 8 (blank = all)" : "Single image"}
              className="w-full rounded-xl border border-zinc-200 bg-white px-3.5 py-2.5 text-sm text-zinc-900 shadow-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500 disabled:cursor-not-allowed disabled:opacity-60 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
            />
          </div>

          <CustomDropdown<DpiOption>
            label="Figure Clarity (DPI)"
            value={dpi}
            disabled={running}
            onChange={setDpi}
            options={[
              {
                value: "300",
                label: "300 DPI (Print-grade)",
                description: "Sharpest diagrams & fine labels",
              },
              {
                value: "250",
                label: "250 DPI (Balanced)",
                description: "Crisp figures with smaller ZIP size",
              },
            ]}
          />

          <CustomDropdown<OutputMode>
            label="Auto-Download Format"
            value={outputMode}
            disabled={running}
            onChange={setOutputMode}
            options={[
              {
                value: "zip",
                label: "ZIP (Markdown + Figures)",
                description: "Includes .md, figures/ & .json",
              },
              {
                value: "json",
                label: "JSON Only (Base64)",
                description: "Markdown, LaTeX & embedded images",
              },
              {
                value: "both",
                label: "Both ZIP & JSON",
                description: "Downloads both archives on finish",
              },
            ]}
          />
        </div>

        {/* Sharpening Checkbox + Action Button */}
        <div className="mt-5 flex flex-col justify-between gap-4 border-t border-zinc-100 pt-4 sm:flex-row sm:items-center dark:border-zinc-800">
          <label className="inline-flex cursor-pointer items-center gap-2.5 text-sm text-zinc-700 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={enhance}
              disabled={running}
              onChange={(e) => setEnhance(e.target.checked)}
              className="h-4 w-4 rounded border-zinc-300 text-blue-600 focus:ring-blue-500"
            />
            <span>Crisp line sharpening for scanned books</span>
          </label>

          <div className="flex items-center gap-2.5">
            {running ? (
              <button
                type="button"
                onClick={handleCancel}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-red-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-red-700 sm:w-auto"
              >
                <Square className="h-4 w-4 fill-current" />
                Stop & Clean Drive
              </button>
            ) : (
              <button
                type="button"
                disabled={!file || !drive.connected}
                onClick={handleStartExtraction}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-6 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
              >
                <Play className="h-4 w-4 fill-current" />
                Extract Page by Page
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="mt-4 flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3.5 text-sm text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </section>

      {/* Live Timer, Page Indicator & Drive Telemetry */}
      {(running || processedCount > 0 || downloads) && (
        <section className="rounded-2xl border border-blue-200/80 bg-blue-50/50 p-5 shadow-sm dark:border-blue-900/50 dark:bg-blue-950/20">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              {running ? (
                <Loader2 className="h-4 w-4 animate-spin text-blue-600 dark:text-blue-400" />
              ) : downloads ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              ) : (
                <Clock className="h-4 w-4 text-zinc-500" />
              )}
              <span>{phase}</span>
            </div>
            <span className="text-sm font-bold text-blue-700 dark:text-blue-300">
              Page {processedCount} of {targetCount} ({Math.round(progressPct)}%)
            </span>
          </div>

          <div className="my-3 h-2.5 w-full overflow-hidden rounded-full bg-blue-100 dark:bg-zinc-800">
            <div
              className="h-full rounded-full bg-blue-600 transition-all duration-300"
              style={{ width: `${progressPct}%` }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <div className="rounded-xl border border-zinc-200/80 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Elapsed Time
              </div>
              <div className="mt-1 text-base font-bold">{formatClock(elapsedSec)}</div>
            </div>

            <div className="rounded-xl border border-zinc-200/80 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Est. Time Left
              </div>
              <div className="mt-1 text-base font-bold">
                {running ? formatEta(etaSec) : "Done"}
              </div>
            </div>

            <div className="rounded-xl border border-zinc-200/80 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Speed
              </div>
              <div className="mt-1 text-base font-bold">
                {speedSecPerPage ? `${speedSecPerPage.toFixed(1)}s / pg` : "--"}
              </div>
            </div>

            <div className="rounded-xl border border-zinc-200/80 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Figures Found
              </div>
              <div className="mt-1 text-base font-bold">{allFigures.length}</div>
            </div>

            <div className="col-span-2 rounded-xl border border-zinc-200/80 bg-white p-3 sm:col-span-1 dark:border-zinc-800 dark:bg-zinc-900">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
                Your Drive
              </div>
              <div className="mt-1 flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                <Trash2 className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{driveStatus}</span>
              </div>
            </div>
          </div>

          {downloads && (
            <div className="mt-4 flex flex-wrap gap-2.5 border-t border-blue-200/60 pt-4 dark:border-blue-900/50">
              {downloads.zipUrl && (
                <a
                  href={downloads.zipUrl}
                  download={`${downloads.baseName}_extracted.zip`}
                  className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-700"
                >
                  <Download className="h-4 w-4" />
                  Download ZIP (MD + Figures)
                </a>
              )}
              {downloads.jsonUrl && (
                <a
                  href={downloads.jsonUrl}
                  download={`${downloads.baseName}_extracted.json`}
                  className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 bg-white px-4 py-2 text-sm font-semibold text-zinc-800 transition hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
                >
                  <FileCode2 className="h-4 w-4" />
                  Download JSON
                </a>
              )}
              {downloads.mdUrl && (
                <a
                  href={downloads.mdUrl}
                  download={`${downloads.baseName}.md`}
                  className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 bg-white px-4 py-2 text-sm font-semibold text-zinc-800 transition hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
                >
                  <FileText className="h-4 w-4" />
                  Download Markdown (.md)
                </a>
              )}
            </div>
          )}
        </section>
      )}

      {/* Live Preview: Extracted Figures & Markdown/LaTeX */}
      {pagesOutput.length > 0 && (
        <section className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm dark:border-zinc-800 dark:bg-zinc-900/70">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-xl bg-zinc-100 p-1 dark:bg-zinc-950">
              <button
                type="button"
                onClick={() => setActiveTab("figures")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-semibold transition ${
                  activeTab === "figures"
                    ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-white"
                    : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400"
                }`}
              >
                <ImageIcon className="h-4 w-4" />
                Figures ({allFigures.length})
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("markdown")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-semibold transition ${
                  activeTab === "markdown"
                    ? "bg-white text-zinc-900 shadow-sm dark:bg-zinc-800 dark:text-white"
                    : "text-zinc-500 hover:text-zinc-800 dark:text-zinc-400"
                }`}
              >
                <FileText className="h-4 w-4" />
                Markdown &amp; LaTeX ({pagesOutput.length} pg)
              </button>
            </div>

            {activeTab === "markdown" && (
              <button
                type="button"
                onClick={async () => {
                  await navigator.clipboard.writeText(combinedMarkdown);
                  setCopiedMd(true);
                  window.setTimeout(() => setCopiedMd(false), 1800);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 px-3 py-1.5 text-xs font-semibold text-zinc-700 transition hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                <Copy className="h-3.5 w-3.5" />
                {copiedMd ? "Copied!" : "Copy Markdown"}
              </button>
            )}
          </div>

          {activeTab === "figures" ? (
            allFigures.length === 0 ? (
              <p className="py-6 text-center text-sm text-zinc-500 dark:text-zinc-400">
                No diagrams detected so far (math equations are preserved as LaTeX in the Markdown tab).
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {allFigures.map((fig) => (
                  <div
                    key={`${fig.page}-${fig.drive_file_id}`}
                    className="flex flex-col justify-between rounded-xl border border-zinc-200 bg-zinc-50 p-3 dark:border-zinc-800 dark:bg-zinc-950"
                  >
                    <div className="flex items-center justify-center overflow-hidden rounded-lg bg-white p-2">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={fig.preview_data_uri}
                        alt={fig.label}
                        className="max-h-56 w-auto object-contain"
                      />
                    </div>
                    <div className="mt-2.5 text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                      Page {fig.page} — {fig.label}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : (
            <pre className="max-h-[480px] overflow-auto whitespace-pre-wrap rounded-xl border border-zinc-200 bg-zinc-50 p-4 font-mono text-xs leading-relaxed text-zinc-800 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-200">
              {combinedMarkdown}
            </pre>
          )}
        </section>
      )}
    </div>
  );
}
