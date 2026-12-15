import type { PDFDocumentProxy } from "pdfjs-dist";

let pdfjsReady = false;

async function getPdfJs() {
  const pdfjs = await import("pdfjs-dist");
  if (!pdfjsReady && typeof window !== "undefined") {
    pdfjs.GlobalWorkerOptions.workerSrc = `https://cdn.jsdelivr.net/npm/pdfjs-dist@${pdfjs.version}/build/pdf.worker.min.mjs`;
    pdfjsReady = true;
  }
  return pdfjs;
}

export async function loadPdfFromMemory(file: File): Promise<PDFDocumentProxy> {
  const pdfjs = await getPdfJs();
  const buffer = await file.arrayBuffer();
  const loadingTask = pdfjs.getDocument({ data: new Uint8Array(buffer) });
  return loadingTask.promise;
}

export async function renderPdfPageToBlob(
  pdfDoc: PDFDocumentProxy,
  pageNumber: number,
  dpi: number
): Promise<Blob> {
  const page = await pdfDoc.getPage(pageNumber);
  const scale = dpi / 72;
  const viewport = page.getViewport({ scale });

  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) {
    throw new Error("Browser could not initialize 2D canvas.");
  }

  canvas.width = Math.max(1, Math.round(viewport.width));
  canvas.height = Math.max(1, Math.round(viewport.height));

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  await page.render({
    canvasContext: ctx,
    viewport,
  }).promise;

  // 0.90 quality JPEG cuts payload size ~10x vs lossless PNG (400 KB vs 5 MB)
  // while keeping 300 DPI line sharpness intact for fast mobile uploads.
  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (b) => {
        if (b) resolve(b);
        else reject(new Error(`Failed to encode page ${pageNumber} image.`));
      },
      "image/jpeg",
      0.9
    );
  });

  canvas.width = 0;
  canvas.height = 0;
  page.cleanup();
  return blob;
}

export function parsePageRange(rangeStr: string, totalPages: number): number[] {
  const trimmed = rangeStr.trim();
  if (!trimmed) {
    return Array.from({ length: totalPages }, (_, i) => i + 1);
  }

  const pageSet = new Set<number>();
  const parts = trimmed.split(",");

  for (const rawPart of parts) {
    const part = rawPart.trim();
    if (!part) continue;

    if (part.includes("-")) {
      const [startRaw, endRaw] = part.split("-", 2);
      const start = Math.max(1, parseInt(startRaw.trim(), 10));
      const end = Math.min(totalPages, parseInt(endRaw.trim(), 10));
      if (!Number.isNaN(start) && !Number.isNaN(end) && start <= end) {
        for (let p = start; p <= end; p++) {
          pageSet.add(p);
        }
      }
    } else {
      const p = parseInt(part, 10);
      if (!Number.isNaN(p) && p >= 1 && p <= totalPages) {
        pageSet.add(p);
      }
    }
  }

  return Array.from(pageSet).sort((a, b) => a - b);
}

export function blobToBase64DataUri(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("Could not convert blob to Data URI."));
      }
    };
    reader.onerror = () => reject(new Error("FileReader failed."));
    reader.readAsDataURL(blob);
  });
}
