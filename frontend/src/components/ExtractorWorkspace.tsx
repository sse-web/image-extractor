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
import { CustomSelect } from "./CustomSelect";
import type {
  ConcurrencyOption,
  DpiOption,
  DriveStatus,
  EngineOption,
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
  renderPdfPageAndExtractText,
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
  const [engine, setEngine] = useState<EngineOption>("non_ai");
  const [dpi, setDpi] = useState<DpiOption>("300");
  const [concurrency, setConcurrency] = useState<ConcurrencyOption>("3");
  const [enhance, setEnhance] = useState(true);
  const [outputMode, setOutputMode] = useState<OutputMode>("zip");
  const [disconnectingDrive, setDisconnectingDrive] = useState(false);

  const [running, setRunning] = useState(false);
  const [phase, setPhase] = useState("Idle");
  const [driveStatus, setDriveStatus] = useState("Idle");
  const [error, setError] = useState<string | null>(null);

  const [targetCount, setTargetCount] = useState(0);
  const [processedCount, setProcessedCount] = useState(0);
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
    const resultsByIndex = new Map<number, ExtractedPageResult>();

    try {
      const started = await startExtractionJob(pagesToProcess.length);
      jobId = started.job_id;
      activeJobIdRef.current = jobId;
      onQuotaChange(started.quota);
      setDriveStatus(`Staging in ${started.drive_folder_name}`);

      const numericDpi = parseInt(dpi, 10) || 300;
      const workerCount = Math.min(
        pagesToProcess.length,
        Math.max(1, parseInt(concurrency, 10) || 3)
      );

      let renderChain: Promise<void> = Promise.resolve();
      const renderPageSerialized = (
        pageNum: number
      ): Promise<{ blob: Blob; embeddedText: string }> => {
        if (!isPdf || !pdfDocRef.current) {
          return Promise.resolve({ blob: file, embeddedText: "" });
        }
        const doc = pdfDocRef.current;
        const nextTask = renderChain.then(() =>
          renderPdfPageAndExtractText(doc, pageNum, numericDpi)
        );
        renderChain = nextTask.then(
          () => {},
          () => {}
        );
        return nextTask;
      };

      let nextIdx = 0;
      let completedCounter = 0;

      const worker = async () => {
        while (true) {
          if (controller.signal.aborted) {
            throw new DOMException("Extraction cancelled by user.", "AbortError");
          }
          const idx = nextIdx++;
          if (idx >= pagesToProcess.length) break;

          const pageNum = pagesToProcess[idx];
          setPhase(
            engine === "non_ai"
              ? `Extracting locally (No AI) — Page ${pageNum}...`
              : `Extracting with Gemini Vision — Page ${pageNum}...`
          );

          const { blob: pageBlob, embeddedText } = await renderPageSerialized(pageNum);
          if (controller.signal.aborted) {
            throw new DOMException("Extraction cancelled by user.", "AbortError");
          }

          const pageRes = await extractSinglePage({
            jobId: jobId!,
            pageNumber: pageNum,
            pageBlob,
            enhance,
            engine,
            embeddedText,
            signal: controller.signal,
          });

          resultsByIndex.set(idx, pageRes);
          completedCounter += 1;

          const orderedSoFar = Array.from(resultsByIndex.entries())
            .sort((a, b) => a[0] - b[0])
            .map((entry) => entry[1]);
          setPagesOutput(orderedSoFar);
          onQuotaChange(pageRes.quota);

          setProcessedCount(completedCounter);
          const nowElapsed = (Date.now() - startMs) / 1000;
          const avgPerPage = nowElapsed / completedCounter;
          setSpeedSecPerPage(avgPerPage);
          setEtaSec(
            avgPerPage * Math.max(0, pagesToProcess.length - completedCounter)
          );
        }
      };

      await Promise.all(Array.from({ length: workerCount }, () => worker()));

      const collectedPages = pagesToProcess.map(
        (_, idx) => resultsByIndex.get(idx)!
      );

      setPhase("Fetching full-res figures from your Google Drive...");
      setDriveStatus("Downloading staged figures...");

      const zip = new JSZip();
      const figuresFolder = zip.folder("figures");

      const fullMarkdown = collectedPages
        .map((p) => `<!-- Page ${p.page} -->\n\n${p.markdown}`)
        .join("\n\n---\n\n");

      const flatTasks: Array<{
        pageIdx: number;
        fig: ExtractedFigure;
      }> = [];
      collectedPages.forEach((p, pageIdx) => {
        for (const fig of p.figures) {
          flatTasks.push({ pageIdx, fig });
        }
      });

      const fetchedByPage: Array<
        Array<{
          figure_id: string;
          label: string;
          filename: string;
          bbox: [number, number, number, number];
          data_uri: string;
        }>
      > = collectedPages.map(() => []);

      const DOWNLOAD_BATCH = 4;
      for (let i = 0; i < flatTasks.length; i += DOWNLOAD_BATCH) {
        if (controller.signal.aborted) {
          throw new DOMException("Extraction cancelled by user.", "AbortError");
        }
        const slice = flatTasks.slice(i, i + DOWNLOAD_BATCH);
        const batchResults = await Promise.all(
          slice.map(async ({ pageIdx, fig }) => {
            const fullBlob = await fetchDriveFigureBlob(
              jobId!,
              fig.drive_file_id,
              controller.signal
            );
            if (figuresFolder) {
              figuresFolder.file(fig.filename, fullBlob);
            }
            const b64Uri = await blobToBase64DataUri(fullBlob);
            return {
              pageIdx,
              entry: {
                figure_id: fig.figure_id,
                label: fig.label,
                filename: fig.filename,
                bbox: fig.bbox,
                data_uri: b64Uri,
              },
            };
          })
        );
        for (const item of batchResults) {
          fetchedByPage[item.pageIdx].push(item.entry);
        }
      }

      const jsonPages = collectedPages.map((p, idx) => ({
        page: p.page,
        markdown: p.markdown,
        figures: fetchedByPage[idx],
      }));

      const baseName =
        file.name.replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_\-]+/g, "_") ||
        "extracted";

      const jsonPayload = {
        source_filename: file.name,
        engine,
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
    .map((p) => `<!-- Page ${p.page} -->\n\n${p.markdown}`)
    .join("\n\n---\n\n");

  const progressPct =
    targetCount > 0 ? Math.min(100, (processedCount / targetCount) * 100) : 0;

  return (
    <div className="space-y-6">
      {/* Per-User Google Drive Connection Card */}
      <section className="sse-card rounded-2xl p-4 sm:p-5">
        {drive.connected ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
                <HardDrive className="h-5 w-5" />
              </div>
              <div>
                <div className="flex items-center gap-2 text-sm font-extrabold sse-text-primary">
                  <span>Google Drive Connected</span>
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-400">
                    drive.file
                  </span>
                </div>
                <p className="sse-text-muted text-xs">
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
              className="sse-icon-btn inline-flex cursor-pointer items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-bold disabled:opacity-50"
            >
              <Unlink className="h-3.5 w-3.5" />
              {disconnectingDrive ? "Disconnecting..." : "Disconnect"}
            </button>
          </div>
        ) : (
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-400">
                <HardDrive className="h-5 w-5" />
              </div>
              <div>
                <h3 className="sse-text-primary text-sm font-extrabold">
                  Connect Your Google Drive to Stage Figures
                </h3>
                <p className="sse-text-muted mt-0.5 text-xs">
                  Uses the non-sensitive <code className="font-mono">drive.file</code> scope:
                  this app only accesses the temporary folder it creates and deletes it
                  immediately after download.
                </p>
              </div>
            </div>

            <a
              href={getDriveConnectUrl()}
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-extrabold text-white shadow-md shadow-emerald-600/20 transition hover:bg-emerald-500"
            >
              <Link2 className="h-4 w-4" />
              Connect Google Drive
            </a>
          </div>
        )}
      </section>

      {/* Upload & Settings Card */}
      <section className="sse-card rounded-2xl p-5 sm:p-6">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="sse-text-primary text-lg font-black tracking-tight">
              Upload Document
            </h2>
            <p className="sse-text-muted text-xs">
              Your file stays in browser memory and is never saved to any server.
            </p>
          </div>
          <span className="sse-inset sse-text-secondary inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-bold">
            {engine === "non_ai"
              ? "Non-AI LaTeX + Figures · Zero API limits"
              : "Gemini Vision AI · LaTeX mode"}
          </span>
        </div>

        <label className="sse-inset flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-4 py-7 text-center transition hover:border-emerald-500/60">
          <Upload className="mb-2 h-7 w-7 text-emerald-400" />
          <span className="sse-text-primary text-sm font-extrabold">
            {file ? file.name : "Tap or drop a PDF / Page Image"}
          </span>
          <span className="sse-text-muted mt-1 text-xs">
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
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <span className="sse-text-muted mb-1.5 block text-[11px] font-bold uppercase tracking-wide">
              Extraction Engine
            </span>
            <CustomSelect
              value={engine}
              disabled={running}
              onChange={(val) => setEngine(val as EngineOption)}
              options={[
                {
                  value: "non_ai",
                  label: "Fast Non-AI (LaTeX + Figures)",
                  description: "2D LaTeX parser + OpenCV crops + OCR",
                },
                {
                  value: "ai",
                  label: "Gemini AI (LaTeX Vision)",
                  description: "AI math & scanned equation parser",
                },
              ]}
            />
          </div>

          <div>
            <span className="sse-text-muted mb-1.5 block text-[11px] font-bold uppercase tracking-wide">
              Page Range {isPdf && pdfTotalPages > 0 ? `(1–${pdfTotalPages})` : ""}
            </span>
            <input
              type="text"
              value={pageRange}
              disabled={running || !isPdf}
              onChange={(e) => setPageRange(e.target.value)}
              placeholder={isPdf ? "e.g. 1-5, 8 (blank = all)" : "Single image"}
              className="sse-input w-full rounded-xl px-3.5 py-2.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60"
            />
          </div>

          <div>
            <span className="sse-text-muted mb-1.5 block text-[11px] font-bold uppercase tracking-wide">
              Figure Clarity (DPI)
            </span>
            <CustomSelect
              value={dpi}
              disabled={running}
              onChange={(val) => setDpi(val as DpiOption)}
              options={[
                {
                  value: "300",
                  label: "300 DPI (Print-grade)",
                  description: "Sharpest diagrams & fine labels",
                },
                {
                  value: "250",
                  label: "250 DPI (Faster)",
                  description: "Crisp figures with faster rendering",
                },
              ]}
            />
          </div>

          <div>
            <span className="sse-text-muted mb-1.5 block text-[11px] font-bold uppercase tracking-wide">
              Parallel Speed
            </span>
            <CustomSelect
              value={concurrency}
              disabled={running || !isPdf}
              onChange={(val) => setConcurrency(val as ConcurrencyOption)}
              options={[
                {
                  value: "3",
                  label: "Turbo (3 pages parallel)",
                  description: "Fastest multi-page extraction",
                },
                {
                  value: "2",
                  label: "Balanced (2 pages parallel)",
                  description: "Smooth on slower connections",
                },
                {
                  value: "1",
                  label: "Strict 1-by-1",
                  description: "One page at a time",
                },
              ]}
            />
          </div>

          <div>
            <span className="sse-text-muted mb-1.5 block text-[11px] font-bold uppercase tracking-wide">
              Download Format
            </span>
            <CustomSelect
              value={outputMode}
              disabled={running}
              onChange={(val) => setOutputMode(val as OutputMode)}
              options={[
                {
                  value: "zip",
                  label: "ZIP (Markdown + Figures)",
                  description: "Includes .md, figures/ & .json",
                },
                {
                  value: "json",
                  label: "JSON Only (Base64)",
                  description: "Markdown & embedded images",
                },
                {
                  value: "both",
                  label: "Both ZIP & JSON",
                  description: "Downloads both archives on finish",
                },
              ]}
            />
          </div>
        </div>

        {/* Sharpening Checkbox + Action Button */}
        <div className="sse-divider mt-5 flex flex-col justify-between gap-4 border-t pt-4 sm:flex-row sm:items-center">
          <label className="sse-text-secondary inline-flex cursor-pointer items-center gap-2.5 text-xs font-semibold">
            <input
              type="checkbox"
              checked={enhance}
              disabled={running}
              onChange={(e) => setEnhance(e.target.checked)}
              className="h-4 w-4 rounded accent-emerald-500"
            />
            <span>Crisp line sharpening for scanned books</span>
          </label>

          <div className="flex items-center gap-2.5">
            {running ? (
              <button
                type="button"
                onClick={handleCancel}
                className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-rose-600 px-5 py-2.5 text-xs font-extrabold text-white shadow-md transition hover:bg-rose-500 sm:w-auto"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
                Stop & Clean Drive
              </button>
            ) : (
              <button
                type="button"
                disabled={!file || !drive.connected}
                onClick={handleStartExtraction}
                className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-emerald-600 px-6 py-2.5 text-xs font-extrabold text-white shadow-lg shadow-emerald-600/20 transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
              >
                <Play className="h-3.5 w-3.5 fill-current" />
                Extract Pages
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="mt-4 flex items-start gap-2.5 rounded-2xl border border-rose-500/40 bg-rose-500/10 p-3.5 text-xs text-rose-400">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </section>

      {/* Live Timer, Page Indicator & Drive Telemetry */}
      {(running || processedCount > 0 || downloads) && (
        <section className="sse-hero rounded-2xl p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="sse-text-primary flex items-center gap-2 text-xs font-extrabold sm:text-sm">
              {running ? (
                <Loader2 className="h-4 w-4 animate-spin text-emerald-400" />
              ) : downloads ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              ) : (
                <Clock className="sse-text-muted h-4 w-4" />
              )}
              <span>{phase}</span>
            </div>
            <span className="text-xs font-extrabold text-emerald-400 sm:text-sm">
              Page {processedCount} of {targetCount} ({Math.round(progressPct)}%)
            </span>
          </div>

          <div className="sse-inset my-3 h-2.5 w-full overflow-hidden rounded-full">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-cyan-500 transition-all duration-300"
              style={{ width: `${progressPct}%` }}
            />
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <div className="sse-inset rounded-xl p-3">
              <div className="sse-text-muted text-[10px] font-bold uppercase tracking-wide">
                Elapsed Time
              </div>
              <div className="sse-text-primary mt-1 text-base font-black">
                {formatClock(elapsedSec)}
              </div>
            </div>

            <div className="sse-inset rounded-xl p-3">
              <div className="sse-text-muted text-[10px] font-bold uppercase tracking-wide">
                Est. Time Left
              </div>
              <div className="sse-text-primary mt-1 text-base font-black">
                {running ? formatEta(etaSec) : "Done"}
              </div>
            </div>

            <div className="sse-inset rounded-xl p-3">
              <div className="sse-text-muted text-[10px] font-bold uppercase tracking-wide">
                Speed
              </div>
              <div className="sse-text-primary mt-1 text-base font-black">
                {speedSecPerPage ? `${speedSecPerPage.toFixed(1)}s / pg` : "--"}
              </div>
            </div>

            <div className="sse-inset rounded-xl p-3">
              <div className="sse-text-muted text-[10px] font-bold uppercase tracking-wide">
                Figures Found
              </div>
              <div className="sse-text-primary mt-1 text-base font-black">
                {allFigures.length}
              </div>
            </div>

            <div className="sse-inset col-span-2 rounded-xl p-3 sm:col-span-1">
              <div className="sse-text-muted text-[10px] font-bold uppercase tracking-wide">
                Your Drive
              </div>
              <div className="mt-1 flex items-center gap-1 text-xs font-extrabold text-emerald-400">
                <Trash2 className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{driveStatus}</span>
              </div>
            </div>
          </div>

          {downloads && (
            <div className="sse-divider mt-4 flex flex-wrap gap-2.5 border-t pt-4">
              {downloads.zipUrl && (
                <a
                  href={downloads.zipUrl}
                  download={`${downloads.baseName}_extracted.zip`}
                  className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-extrabold text-white shadow-md shadow-emerald-600/20 transition hover:bg-emerald-500"
                >
                  <Download className="h-4 w-4" />
                  Download ZIP (MD + Figures)
                </a>
              )}
              {downloads.jsonUrl && (
                <a
                  href={downloads.jsonUrl}
                  download={`${downloads.baseName}_extracted.json`}
                  className="sse-icon-btn inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-bold"
                >
                  <FileCode2 className="h-4 w-4" />
                  Download JSON
                </a>
              )}
              {downloads.mdUrl && (
                <a
                  href={downloads.mdUrl}
                  download={`${downloads.baseName}.md`}
                  className="sse-icon-btn inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-bold"
                >
                  <FileText className="h-4 w-4" />
                  Download Markdown (.md)
                </a>
              )}
            </div>
          )}
        </section>
      )}

      {/* Live Preview: Extracted Figures & Markdown */}
      {pagesOutput.length > 0 && (
        <section className="sse-card rounded-2xl p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="sse-inset inline-flex rounded-xl p-1">
              <button
                type="button"
                onClick={() => setActiveTab("figures")}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-extrabold transition ${
                  activeTab === "figures"
                    ? "bg-emerald-500/20 text-emerald-400"
                    : "sse-text-muted hover:text-emerald-400"
                }`}
              >
                <ImageIcon className="h-3.5 w-3.5" />
                Figures ({allFigures.length})
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("markdown")}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-extrabold transition ${
                  activeTab === "markdown"
                    ? "bg-emerald-500/20 text-emerald-400"
                    : "sse-text-muted hover:text-emerald-400"
                }`}
              >
                <FileText className="h-3.5 w-3.5" />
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
                className="sse-icon-btn inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold"
              >
                <Copy className="h-3.5 w-3.5" />
                {copiedMd ? "Copied!" : "Copy Markdown"}
              </button>
            )}
          </div>

          {activeTab === "figures" ? (
            allFigures.length === 0 ? (
              <p className="sse-text-muted py-6 text-center text-xs">
                No diagrams detected on the processed pages.
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {allFigures.map((fig) => (
                  <div
                    key={`${fig.page}-${fig.drive_file_id}`}
                    className="sse-inset flex flex-col justify-between rounded-xl p-3"
                  >
                    <div className="flex items-center justify-center overflow-hidden rounded-lg bg-white p-2">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={fig.preview_data_uri}
                        alt={fig.label}
                        className="max-h-56 w-auto object-contain"
                      />
                    </div>
                    <div className="sse-text-secondary mt-2.5 text-xs font-bold">
                      Page {fig.page} — {fig.label}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : (
            <pre className="sse-inset sse-text-primary max-h-[480px] overflow-auto whitespace-pre-wrap rounded-xl p-4 font-mono text-xs leading-relaxed">
              {combinedMarkdown}
            </pre>
          )}
        </section>
      )}
    </div>
  );
}
