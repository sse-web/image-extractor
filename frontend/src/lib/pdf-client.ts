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

interface PositionedTextItem {
  str: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

interface ReconstructedLine {
  text: string;
  xMin: number;
  xMax: number;
  y: number;
  height: number;
  isFractionBar: boolean;
}

const UNICODE_SYMBOL_MAP: Record<string, string> = {
  "α": "\\alpha",
  "β": "\\beta",
  "γ": "\\gamma",
  "Γ": "\\Gamma",
  "δ": "\\delta",
  "Δ": "\\Delta",
  "ε": "\\varepsilon",
  "ϵ": "\\epsilon",
  "ζ": "\\zeta",
  "η": "\\eta",
  "θ": "\\theta",
  "Θ": "\\Theta",
  "ι": "\\iota",
  "κ": "\\kappa",
  "λ": "\\lambda",
  "Λ": "\\Lambda",
  "μ": "\\mu",
  "ν": "\\nu",
  "ξ": "\\xi",
  "π": "\\pi",
  "Π": "\\Pi",
  "ρ": "\\rho",
  "σ": "\\sigma",
  "Σ": "\\Sigma",
  "τ": "\\tau",
  "υ": "\\upsilon",
  "φ": "\\phi",
  "ϕ": "\\varphi",
  "Φ": "\\Phi",
  "χ": "\\chi",
  "ψ": "\\psi",
  "Ψ": "\\Psi",
  "ω": "\\omega",
  "Ω": "\\Omega",
  "×": "\\times",
  "÷": "\\div",
  "±": "\\pm",
  "∓": "\\mp",
  "·": "\\cdot",
  "≤": "\\le",
  "≥": "\\ge",
  "≠": "\\neq",
  "≈": "\\approx",
  "≡": "\\equiv",
  "∝": "\\propto",
  "∞": "\\infty",
  "∫": "\\int",
  "∮": "\\oint",
  "∑": "\\sum",
  "∏": "\\prod",
  "∂": "\\partial",
  "∇": "\\nabla",
  "→": "\\rightarrow",
  "←": "\\leftarrow",
  "↔": "\\leftrightarrow",
  "⇒": "\\Rightarrow",
  "⇔": "\\Leftrightarrow",
  "°": "^{\\circ}",
  "∠": "\\angle",
  "⊥": "\\perp",
  "∥": "\\parallel",
  "²": "^{2}",
  "³": "^{3}",
  "¹": "^{1}",
  "⁰": "^{0}",
  "⁴": "^{4}",
  "⁵": "^{5}",
  "⁶": "^{6}",
  "⁷": "^{7}",
  "⁸": "^{8}",
  "⁹": "^{9}",
  "⁻": "^{-}",
  "⁺": "^{+}",
  "₀": "_{0}",
  "₁": "_{1}",
  "₂": "_{2}",
  "₃": "_{3}",
  "₄": "_{4}",
  "₅": "_{5}",
  "₆": "_{6}",
  "₇": "_{7}",
  "₈": "_{8}",
  "₉": "_{9}",
};

function mapMathSymbols(raw: string): string {
  let out = raw;
  for (const [ch, cmd] of Object.entries(UNICODE_SYMBOL_MAP)) {
    if (out.includes(ch)) {
      out = out.split(ch).join(cmd.startsWith("\\") ? ` ${cmd} ` : cmd);
    }
  }
  out = out.replace(/\^\{([^{}]+)\}\s*\^\{([^{}]+)\}/g, "^{$1$2}");
  out = out.replace(/_\{([^{}]+)\}\s*_\{([^{}]+)\}/g, "_{$1$2}");
  out = out.replace(/√\s*\(([^()]+)\)/g, "\\sqrt{$1}");
  out = out.replace(/√\s*([A-Za-z0-9\\_{}^]+)/g, "\\sqrt{$1}");
  return out;
}

function isMathLikeFragment(text: string): boolean {
  const s = text.trim();
  if (!s || s.length > 48) return false;
  if (/[.?!:]$/.test(s)) return false;
  const englishWords = s
    .replace(/\\[a-zA-Z]+/g, "")
    .match(/\b[A-Za-z]{4,}\b/g);
  if (englishWords && englishWords.length > 0) return false;
  return /[0-9a-zA-Z\\^_{}+\-×÷±πθαβγΔωΩ]/.test(s);
}

function reconstructColumnLines(
  list: PositionedTextItem[],
  pageWidth: number,
  medianHeight: number
): string {
  if (list.length === 0) return "";

  const sorted = [...list].sort((a, b) => {
    const rowA = Math.round(a.y / Math.max(4, medianHeight * 0.55));
    const rowB = Math.round(b.y / Math.max(4, medianHeight * 0.55));
    if (rowA !== rowB) return rowA - rowB;
    return a.x - b.x;
  });

  // Step 1: Group into horizontal lines while fusing superscripts/subscripts by Y-offset & font scale
  const rawLines: ReconstructedLine[] = [];
  let lineItems: PositionedTextItem[] = [];
  let anchorY = sorted[0].y;
  let anchorHeight = sorted[0].height;

  const flushLineItems = () => {
    if (lineItems.length === 0) return;
    lineItems.sort((a, b) => a.x - b.x);

    const parts: string[] = [];
    let baseY = anchorY;
    let baseH = anchorHeight;
    let prevRight = lineItems[0].x;
    let xMin = lineItems[0].x;
    let xMax = lineItems[0].x + Math.max(4, lineItems[0].width);
    let maxH = lineItems[0].height;

    let scriptMode: "sup" | "sub" | null = null;
    let scriptBuf = "";

    const flushScript = () => {
      if (!scriptMode || !scriptBuf.trim()) {
        scriptMode = null;
        scriptBuf = "";
        return;
      }
      const cleanScript = mapMathSymbols(scriptBuf.trim());
      if (parts.length > 0) {
        parts[parts.length - 1] =
          scriptMode === "sup"
            ? `${parts[parts.length - 1]}^{${cleanScript}}`
            : `${parts[parts.length - 1]}_{${cleanScript}}`;
      } else {
        parts.push(
          scriptMode === "sup" ? `^{${cleanScript}}` : `_{${cleanScript}}`
        );
      }
      scriptMode = null;
      scriptBuf = "";
    };

    for (let i = 0; i < lineItems.length; i++) {
      const it = lineItems[i];
      const tok = it.str.trim();
      if (!tok) continue;

      xMin = Math.min(xMin, it.x);
      xMax = Math.max(xMax, it.x + Math.max(4, it.width));
      maxH = Math.max(maxH, it.height);

      const gapX = it.x - prevRight;
      const isSmaller = it.height <= baseH * 0.85;
      const isCloseX = gapX >= -3 && gapX <= baseH * 0.85;
      const isSup = isSmaller && isCloseX && it.y < baseY - baseH * 0.16;
      const isSub = isSmaller && isCloseX && it.y > baseY + baseH * 0.14;

      if (isSup) {
        if (scriptMode === "sub") flushScript();
        scriptMode = "sup";
        scriptBuf += tok;
      } else if (isSub) {
        if (scriptMode === "sup") flushScript();
        scriptMode = "sub";
        scriptBuf += tok;
      } else {
        flushScript();
        baseY = it.y;
        baseH = Math.max(it.height, medianHeight * 0.85);
        parts.push(mapMathSymbols(tok));
      }
      prevRight = it.x + Math.max(2, it.width);
    }
    flushScript();

    const joined = parts
      .join(" ")
      .replace(/\s+([,.;:?!])/g, "$1")
      .replace(/\s+/g, " ")
      .trim();

    if (joined) {
      const isBar = /^[\-–—―−─_=]+$/.test(joined) && joined.length >= 1;
      rawLines.push({
        text: joined,
        xMin,
        xMax,
        y: anchorY,
        height: maxH,
        isFractionBar: isBar,
      });
    }
    lineItems = [];
  };

  for (const item of sorted) {
    const isScriptOfCurrent =
      lineItems.length > 0 &&
      item.height <= anchorHeight * 0.85 &&
      Math.abs(item.y - anchorY) <= anchorHeight * 0.65;

    if (
      lineItems.length > 0 &&
      !isScriptOfCurrent &&
      Math.abs(item.y - anchorY) > Math.max(anchorHeight, item.height) * 0.62
    ) {
      flushLineItems();
      anchorY = item.y;
      anchorHeight = item.height;
    }

    if (lineItems.length === 0) {
      anchorY = item.y;
      anchorHeight = item.height;
    }
    lineItems.push(item);
  }
  flushLineItems();

  // Step 2: Detect 2D stacked fractions (Numerator over Bar over Denominator, or stacked math terms)
  const consumed = new Set<number>();
  const mergedLines: ReconstructedLine[] = [];

  for (let i = 0; i < rawLines.length; i++) {
    if (consumed.has(i)) continue;
    const curr = rawLines[i];

    // Case A: Numerator (i) + Fraction Bar (i+1) + Denominator (i+2)
    if (i + 2 < rawLines.length && rawLines[i + 1].isFractionBar) {
      const bar = rawLines[i + 1];
      const den = rawLines[i + 2];
      const dy1 = bar.y - curr.y;
      const dy2 = den.y - bar.y;
      const centerDist = Math.abs(
        (curr.xMin + curr.xMax) * 0.5 - (den.xMin + den.xMax) * 0.5
      );
      if (
        dy1 > 0 &&
        dy1 < medianHeight * 1.8 &&
        dy2 > 0 &&
        dy2 < medianHeight * 1.8 &&
        centerDist < pageWidth * 0.14 &&
        isMathLikeFragment(curr.text) &&
        isMathLikeFragment(den.text)
      ) {
        const fracLatex = `\\frac{${curr.text}}{${den.text}}`;
        const midY = (curr.y + den.y) * 0.5;
        consumed.add(i);
        consumed.add(i + 1);
        consumed.add(i + 2);

        // Attach to preceding equation prefix if it sits on the same baseline (e.g. "F =" before fraction)
        const prevOut = mergedLines[mergedLines.length - 1];
        if (
          prevOut &&
          Math.abs(prevOut.y - midY) < medianHeight * 0.95 &&
          prevOut.xMax <= Math.min(curr.xMin, den.xMin) + 8
        ) {
          prevOut.text = `${prevOut.text} ${fracLatex}`.trim();
          prevOut.xMax = Math.max(prevOut.xMax, curr.xMax, den.xMax);
        } else {
          mergedLines.push({
            text: fracLatex,
            xMin: Math.min(curr.xMin, den.xMin),
            xMax: Math.max(curr.xMax, den.xMax),
            y: midY,
            height: medianHeight,
            isFractionBar: false,
          });
        }
        continue;
      }
    }

    // Case B: Two stacked narrow math lines where the fraction rule was drawn as a vector stroke
    if (i + 1 < rawLines.length && !curr.isFractionBar && !rawLines[i + 1].isFractionBar) {
      const next = rawLines[i + 1];
      const dy = next.y - curr.y;
      const w1 = curr.xMax - curr.xMin;
      const w2 = next.xMax - next.xMin;
      const overlap = Math.min(curr.xMax, next.xMax) - Math.max(curr.xMin, next.xMin);
      const minW = Math.max(1, Math.min(w1, w2));

      if (
        dy >= medianHeight * 0.55 &&
        dy <= medianHeight * 1.95 &&
        w1 < pageWidth * 0.28 &&
        w2 < pageWidth * 0.28 &&
        overlap / minW >= 0.5 &&
        isMathLikeFragment(curr.text) &&
        isMathLikeFragment(next.text) &&
        (/[0-9^_{}\\]/.test(curr.text) || /[0-9^_{}\\]/.test(next.text))
      ) {
        const fracLatex = `\\frac{${curr.text}}{${next.text}}`;
        const midY = (curr.y + next.y) * 0.5;
        consumed.add(i);
        consumed.add(i + 1);

        const prevOut = mergedLines[mergedLines.length - 1];
        if (
          prevOut &&
          Math.abs(prevOut.y - midY) < medianHeight * 0.95 &&
          prevOut.xMax <= Math.min(curr.xMin, next.xMin) + 8
        ) {
          prevOut.text = `${prevOut.text} ${fracLatex}`.trim();
          prevOut.xMax = Math.max(prevOut.xMax, curr.xMax, next.xMax);
        } else {
          mergedLines.push({
            text: fracLatex,
            xMin: Math.min(curr.xMin, next.xMin),
            xMax: Math.max(curr.xMax, next.xMax),
            y: midY,
            height: medianHeight,
            isFractionBar: false,
          });
        }
        continue;
      }
    }

    if (!curr.isFractionBar) {
      // Merge trailing right-hand equation part on same Y as a newly created fraction (e.g. "= 0")
      const prevOut = mergedLines[mergedLines.length - 1];
      if (
        prevOut &&
        prevOut.text.includes("\\frac{") &&
        Math.abs(curr.y - prevOut.y) < medianHeight * 0.95 &&
        curr.xMin >= prevOut.xMax - 6
      ) {
        prevOut.text = `${prevOut.text} ${curr.text}`.trim();
        prevOut.xMax = curr.xMax;
      } else {
        mergedLines.push(curr);
      }
    }
  }

  // Step 3: Emit Markdown with paragraph spacing and headings
  const outLines: string[] = [];
  for (let i = 0; i < mergedLines.length; i++) {
    const ln = mergedLines[i];
    if (i > 0 && ln.y - mergedLines[i - 1].y > medianHeight * 1.65) {
      outLines.push("");
    }
    if (ln.height >= medianHeight * 1.32 && ln.text.length <= 120 && !ln.text.includes("=")) {
      outLines.push(`## ${ln.text}`);
    } else {
      outLines.push(ln.text);
    }
  }

  return outLines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}

function formatTextItemsToMarkdown(
  items: PositionedTextItem[],
  pageWidth: number,
  pageHeight: number
): string {
  // Ignore running top/bottom headers & footers (top 4.5% and bottom 4.5%)
  const valid = items.filter(
    (it) =>
      it.str.trim().length > 0 &&
      it.y > pageHeight * 0.045 &&
      it.y < pageHeight * 0.955
  );
  if (valid.length === 0) return "";

  const heights = valid.map((v) => v.height).sort((a, b) => a - b);
  const medianHeight = heights[Math.floor(heights.length / 2)] || 11;

  // Detect two-column layout (H.C. Verma, NCERT, JEE dual-column papers)
  const midX = pageWidth * 0.5;
  const leftCount = valid.filter((v) => v.x < midX * 0.88).length;
  const rightCount = valid.filter((v) => v.x > midX * 0.96).length;
  const isTwoColumn = leftCount > 12 && rightCount > 12;

  if (isTwoColumn) {
    const leftCol = valid.filter((v) => v.x < midX * 0.96);
    const rightCol = valid.filter((v) => v.x >= midX * 0.96);
    return [
      reconstructColumnLines(leftCol, pageWidth * 0.5, medianHeight),
      reconstructColumnLines(rightCol, pageWidth * 0.5, medianHeight),
    ]
      .filter(Boolean)
      .join("\n\n");
  }

  return reconstructColumnLines(valid, pageWidth, medianHeight);
}

export async function renderPdfPageAndExtractText(
  pdfDoc: PDFDocumentProxy,
  pageNumber: number,
  dpi: number
): Promise<{ blob: Blob; embeddedText: string }> {
  const page = await pdfDoc.getPage(pageNumber);
  const baseViewport = page.getViewport({ scale: 1 });
  const scale = dpi / 72;
  const viewport = page.getViewport({ scale });

  let embeddedText = "";
  try {
    const textContent = await page.getTextContent();
    const positioned: PositionedTextItem[] = [];
    for (const rawItem of textContent.items) {
      if ("str" in rawItem && typeof rawItem.str === "string") {
        const tx = rawItem.transform;
        const x = Number(tx[4]) || 0;
        const pdfY = Number(tx[5]) || 0;
        const yFromTop = baseViewport.height - pdfY;
        const height = Math.abs(Number(tx[3])) || Number(rawItem.height) || 11;
        const width = Number(rawItem.width) || rawItem.str.length * height * 0.5;
        positioned.push({
          str: rawItem.str,
          x,
          y: yFromTop,
          width,
          height,
        });
      }
    }
    embeddedText = formatTextItemsToMarkdown(
      positioned,
      baseViewport.width,
      baseViewport.height
    );
  } catch {
    embeddedText = "";
  }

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
  return { blob, embeddedText };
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
