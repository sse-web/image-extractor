import os
import re
import gc
import time
import json
import uuid
import base64
import zipfile
import threading
import cv2
import numpy as np
import fitz  # PyMuPDF
from flask import Flask, request, jsonify, send_file, render_template_string

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024  # 250 MB limit

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
DETECT_TARGET_WIDTH = 1000  # Consistent Pass-1 scale across small & large PDFs
DEFAULT_CROP_DPI = 300      # 250 for smaller files, 300 for max clarity
JOB_TTL_SECONDS = 20 * 60   # Auto-clean finished jobs after 20 minutes

CAPTION_RE = re.compile(r"(?i)^\s*(?:fig(?:ure|\.)?)\s*[\d]+[a-z0-9\-\.\(\)]*")
QR_DETECTOR = cv2.QRCodeDetector()

JOBS = {}
JOBS_LOCK = threading.Lock()


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Figure Extractor API & UI</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: system-ui, sans-serif; max-width: 780px; margin: 36px auto; padding: 20px; color: #111; }
        .box { border: 2px dashed #ccc; padding: 24px; border-radius: 10px; background: #fafafa; }
        input[type="file"], input[type="text"] { margin: 8px 0 16px; width: 100%; box-sizing: border-box; padding: 8px; }
        .options { margin: 14px 0; background: #fff; padding: 14px; border-radius: 6px; border: 1px solid #e0e0e0; }
        .options label { display: block; margin-bottom: 10px; cursor: pointer; }
        .options label:last-child { margin-bottom: 0; }
        button { width: 100%; background: #0066ff; color: white; border: none; padding: 12px 24px; border-radius: 6px; font-size: 16px; cursor: pointer; font-weight: bold; }
        button:hover { background: #0052cc; }
        button:disabled { background: #8bb4f7; cursor: not-allowed; }
        .note { font-size: 13px; color: #555; margin-top: 10px; }
        .error { color: #d93025; margin-top: 14px; font-weight: bold; display: none; }

        .status-panel { display: none; margin-top: 20px; padding: 18px; border: 1px solid #dbe4f0; border-radius: 8px; background: #f4f8ff; }
        .status-top { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; font-weight: 600; font-size: 15px; }
        .bar-wrap { width: 100%; height: 12px; background: #dce6f5; border-radius: 999px; overflow: hidden; margin: 12px 0; }
        .bar-fill { height: 100%; width: 0%; background: #0066ff; transition: width 0.25s ease; }
        .metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-top: 12px; }
        .metric { background: #fff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px; }
        .metric-label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: #64748b; }
        .metric-val { font-size: 16px; font-weight: 700; margin-top: 4px; color: #0f172a; }

        .actions { margin-top: 14px; display: none; gap: 10px; flex-wrap: wrap; }
        .download-btn { display: inline-block; background: #16a34a; color: #fff; text-decoration: none; padding: 10px 16px; border-radius: 6px; font-weight: 600; font-size: 14px; }
        .download-btn:hover { background: #15803d; }

        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 16px; margin-top: 24px; }
        .card { border: 1px solid #ddd; border-radius: 8px; padding: 12px; background: #fff; text-align: center; }
        .card img { max-width: 100%; height: auto; border: 1px solid #eee; background: #fff; }
        .card .meta { font-size: 13px; color: #333; margin-top: 8px; font-weight: 600; word-break: break-word; }
    </style>
</head>
<body>
    <h2>Figure Extractor</h2>
    <p>Upload a <strong>PDF</strong> or <strong>Page Image</strong> to extract only diagrams/figures via API.</p>

    <div class="box">
        <form id="extractForm">
            <label><strong>PDF or Image File:</strong></label>
            <input type="file" id="fileInput" name="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp" required>

            <label><strong>Page Range (PDF only, optional):</strong></label>
            <input type="text" id="pageRange" name="page_range" placeholder="e.g. 1-5, 12 (leave blank for all pages)">

            <div class="options">
                <strong>Image Clarity (DPI):</strong><br><br>
                <label>
                    <input type="radio" name="crop_dpi" value="250">
                    <strong>250 DPI</strong> (Sharp &amp; smaller file size)
                </label>
                <label>
                    <input type="radio" name="crop_dpi" value="300" checked>
                    <strong>300 DPI</strong> (Print-grade clarity)
                </label>
                <input type="hidden" name="enhance" value="0">
                <label style="margin-top: 10px;">
                    <input type="checkbox" name="enhance" value="1" checked>
                    <strong>Crisp line sharpening</strong> (Recommended for scanned books)
                </label>
            </div>

            <div class="options">
                <strong>Output Format:</strong><br><br>
                <label>
                    <input type="radio" name="output_mode" value="preview" checked>
                    <strong>Preview in Browser</strong> (Live visual check)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="zip">
                    <strong>ZIP Archive</strong> (PNG figures + manifest JSON)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="json">
                    <strong>JSON Only</strong> (Base64 data URIs)
                </label>
            </div>

            <button type="submit" id="extractBtn">Extract Figures</button>
            <p class="note">Files over 10 MB automatically export as a ZIP archive to protect server memory.</p>
        </form>

        <p id="errorMsg" class="error"></p>

        <div id="statusPanel" class="status-panel">
            <div class="status-top">
                <span id="statusText">Starting extraction...</span>
                <span id="pageIndicator">Page 0 / 0</span>
            </div>
            <div class="bar-wrap"><div id="barFill" class="bar-fill"></div></div>
            <div class="metrics">
                <div class="metric">
                    <div class="metric-label">Elapsed Time</div>
                    <div class="metric-val" id="elapsedVal">00:00</div>
                </div>
                <div class="metric">
                    <div class="metric-label">Est. Time Left</div>
                    <div class="metric-val" id="etaVal">Estimating...</div>
                </div>
                <div class="metric">
                    <div class="metric-label">Speed</div>
                    <div class="metric-val" id="speedVal">--</div>
                </div>
                <div class="metric">
                    <div class="metric-label">Figures Found</div>
                    <div class="metric-val" id="figCountVal">0</div>
                </div>
            </div>
            <div id="downloadActions" class="actions">
                <a id="downloadLink" class="download-btn" href="#" download>Download Result</a>
            </div>
        </div>
    </div>

    <div id="resultsSection" style="display:none;">
        <h3 id="resultsTitle">Extracted Figures</h3>
        <div id="resultsGrid" class="grid"></div>
    </div>

    <script>
        const form = document.getElementById("extractForm");
        const extractBtn = document.getElementById("extractBtn");
        const errorMsg = document.getElementById("errorMsg");
        const statusPanel = document.getElementById("statusPanel");
        const statusText = document.getElementById("statusText");
        const pageIndicator = document.getElementById("pageIndicator");
        const barFill = document.getElementById("barFill");
        const elapsedVal = document.getElementById("elapsedVal");
        const etaVal = document.getElementById("etaVal");
        const speedVal = document.getElementById("speedVal");
        const figCountVal = document.getElementById("figCountVal");
        const downloadActions = document.getElementById("downloadActions");
        const downloadLink = document.getElementById("downloadLink");
        const resultsSection = document.getElementById("resultsSection");
        const resultsTitle = document.getElementById("resultsTitle");
        const resultsGrid = document.getElementById("resultsGrid");

        let pollTimer = null;
        let clockTimer = null;
        let startTimeMs = 0;

        function formatDuration(sec) {
            if (sec === null || sec === undefined || Number.isNaN(sec)) return "Estimating...";
            sec = Math.max(0, Math.round(sec));
            const m = Math.floor(sec / 60);
            const s = sec % 60;
            return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
        }

        function formatEta(sec) {
            if (sec === null || sec === undefined || Number.isNaN(sec)) return "Estimating...";
            sec = Math.max(0, Math.round(sec));
            if (sec === 0) return "Almost done";
            const m = Math.floor(sec / 60);
            const s = sec % 60;
            return m > 0 ? `~${m}m ${s}s` : `~${s}s`;
        }

        function escapeHtml(str) {
            return String(str).replace(/[&<>"']/g, (c) => ({
                "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
            }[c]));
        }

        function stopTimers() {
            if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
            if (clockTimer) { clearInterval(clockTimer); clockTimer = null; }
        }

        function showError(msg) {
            stopTimers();
            errorMsg.textContent = msg;
            errorMsg.style.display = "block";
            extractBtn.disabled = false;
            extractBtn.textContent = "Extract Figures";
        }

        form.addEventListener("submit", async (e) => {
            e.preventDefault();
            stopTimers();

            const fileInput = document.getElementById("fileInput");
            if (!fileInput.files.length) {
                showError("Please select a PDF or image file.");
                return;
            }

            errorMsg.style.display = "none";
            resultsSection.style.display = "none";
            resultsGrid.innerHTML = "";
            downloadActions.style.display = "none";

            extractBtn.disabled = true;
            extractBtn.textContent = "Extracting...";

            statusPanel.style.display = "block";
            statusText.textContent = "Uploading file...";
            pageIndicator.textContent = "Page 0 / 0";
            barFill.style.width = "0%";
            elapsedVal.textContent = "00:00";
            etaVal.textContent = "Estimating...";
            speedVal.textContent = "--";
            figCountVal.textContent = "0";

            startTimeMs = Date.now();
            clockTimer = setInterval(() => {
                const elapsed = (Date.now() - startTimeMs) / 1000;
                elapsedVal.textContent = formatDuration(elapsed);
            }, 500);

            const formData = new FormData(form);

            try {
                const res = await fetch("/api/extract", { method: "POST", body: formData });
                const data = await res.json();
                if (!res.ok) {
                    showError(data.error || "Failed to start extraction.");
                    return;
                }

                statusText.textContent = "Scanning pages...";
                pollStatus(data.job_id);
                pollTimer = setInterval(() => pollStatus(data.job_id), 500);
            } catch (err) {
                showError("Network error while starting extraction: " + err.message);
            }
        });

        async function pollStatus(jobId) {
            try {
                const res = await fetch(`/api/jobs/${jobId}/status`);
                const st = await res.json();
                if (!res.ok) {
                    showError(st.error || "Could not fetch job status.");
                    return;
                }

                const total = st.total_pages || 0;
                const done = st.processed_pages || 0;
                const pct = st.percent || 0;

                pageIndicator.textContent = total > 0
                    ? `Page ${done} of ${total} (${Math.round(pct)}%)`
                    : "Preparing pages...";
                barFill.style.width = `${Math.min(100, pct)}%`;
                figCountVal.textContent = String(st.figures_found || 0);

                if (st.avg_seconds_per_page !== null) {
                    speedVal.textContent = `${st.avg_seconds_per_page.toFixed(2)}s / page`;
                }

                if (st.status === "processing" || st.status === "queued") {
                    const phase = st.phase || "Extracting";
                    statusText.textContent = st.current_page
                        ? `${phase} — page ${st.current_page}...`
                        : "Queued...";
                    etaVal.textContent = formatEta(st.eta_seconds);
                } else if (st.status === "failed") {
                    statusText.textContent = "Extraction failed";
                    showError(st.error || "Unknown error during extraction.");
                } else if (st.status === "completed") {
                    stopTimers();
                    elapsedVal.textContent = formatDuration(st.elapsed_seconds);
                    etaVal.textContent = "Done";
                    barFill.style.width = "100%";
                    pageIndicator.textContent = `Page ${total} of ${total} (100%)`;
                    statusText.textContent = `Completed in ${st.elapsed_seconds.toFixed(1)}s`;
                    extractBtn.disabled = false;
                    extractBtn.textContent = "Extract Figures";

                    await handleCompletedJob(jobId, st);
                }
            } catch (err) {
                showError("Lost connection while checking progress.");
            }
        }

        async function handleCompletedJob(jobId, st) {
            const resultUrl = `/api/jobs/${jobId}/result`;

            if (st.output_mode === "preview") {
                const res = await fetch(resultUrl);
                const payload = await res.json();
                const allFigs = [];
                for (const p of (payload.data || [])) {
                    for (const f of (p.figures || [])) {
                        allFigs.push({ page: p.page, label: f.label, data_uri: f.data_uri });
                    }
                }

                resultsSection.style.display = "block";
                resultsTitle.textContent = `Extracted Figures (${allFigs.length})`;

                if (!allFigs.length) {
                    resultsGrid.innerHTML = `<p class="note">No figures detected on the selected page(s).</p>`;
                } else {
                    resultsGrid.innerHTML = allFigs.map((fig) => `
                        <div class="card">
                            <img src="${fig.data_uri}" alt="${escapeHtml(fig.label)}">
                            <div class="meta">Page ${fig.page} — ${escapeHtml(fig.label)}</div>
                        </div>
                    `).join("");
                }

                downloadLink.href = resultUrl + "?download=1";
                downloadLink.textContent = "Download JSON";
                downloadActions.style.display = "flex";
            } else {
                const downloadUrl = resultUrl + "?download=1";
                downloadLink.href = downloadUrl;
                downloadLink.textContent = st.output_mode === "zip" ? "Download ZIP Archive" : "Download JSON";
                downloadActions.style.display = "flex";

                const a = document.createElement("a");
                a.href = downloadUrl;
                a.download = "";
                document.body.appendChild(a);
                a.click();
                a.remove();
            }
        }
    </script>
</body>
</html>
"""


def cleanup_old_jobs():
    now = time.time()
    stale_paths = []
    with JOBS_LOCK:
        stale_ids = [
            jid for jid, job in JOBS.items()
            if job["status"] in ("completed", "failed")
            and (now - job.get("updated_at", now)) > JOB_TTL_SECONDS
        ]
        for jid in stale_ids:
            job = JOBS.pop(jid, None)
            if job and job.get("out_path"):
                stale_paths.append(job["out_path"])
    for path in stale_paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def parse_page_range(range_str, total_pages):
    if not range_str or not range_str.strip():
        return list(range(total_pages))

    pages = set()
    for part in range_str.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            start = max(1, int(bounds[0].strip()))
            end = min(total_pages, int(bounds[1].strip()))
            if start <= end:
                pages.update(range(start - 1, end))
        else:
            p = int(part)
            if 1 <= p <= total_pages:
                pages.add(p - 1)
    return sorted(pages)


def build_ink_and_chrome_masks(bgr):
    """
    Normalizes scan lighting, suppresses faint grey watermarks, and strips
    edge-touching headers, side page tabs, and attached corner ornaments.
    """
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    small = cv2.resize(gray, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    bg_small = cv2.GaussianBlur(
        cv2.dilate(small, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))),
        (11, 11),
        0,
    )
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)

    # Dual threshold keeps dark ink while ignoring faint grey watermarks
    ink = ((norm < 200) & (gray < 212)).astype(np.uint8) * 255

    # Catch coloured page chrome touching outer borders (e.g. NCERT headers & side tabs)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    color_edge_src = ((hsv[:, :, 1] > 45) & (hsv[:, :, 2] < 240)).astype(np.uint8) * 255
    edge_union = cv2.bitwise_or(ink, color_edge_src)

    n, labels, stats, _ = cv2.connectedComponentsWithStats(edge_union, connectivity=8)
    mx = max(5, int(w * 0.008))
    my = max(5, int(h * 0.008))

    chrome_lut = np.zeros(n, dtype=np.uint8)
    for lbl in range(1, n):
        x, y, cw, ch, _ = stats[lbl]
        touches_edge = (x <= mx or y <= my or (x + cw) >= (w - mx) or (y + ch) >= (h - my))
        if touches_edge and (cw * ch) < (w * h * 0.35):
            chrome_lut[lbl] = 255

    chrome_mask = chrome_lut[labels]
    ink_clean = ink.copy()
    ink_clean[chrome_mask > 0] = 0

    # Dilate edge-chrome mask to catch detached stems of corner header ornaments
    kx = max(25, int(w * 0.045))
    ky = max(20, int(h * 0.025))
    chrome_dil = cv2.dilate(chrome_mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kx, ky)))

    n2, labels2, stats2, _ = cv2.connectedComponentsWithStats(ink_clean, connectivity=8)
    drop_lut = np.zeros(n2, dtype=np.uint8)
    for lbl in range(1, n2):
        x, y, cw, ch, _ = stats2[lbl]
        in_chrome_band = (
            y < int(h * 0.125)
            or (y + ch) > int(h * 0.945)
            or x < int(w * 0.12)
            or (x + cw) > int(w * 0.88)
        )
        if in_chrome_band and cw < int(w * 0.25) and ch < int(h * 0.14):
            if np.any(chrome_dil[y:y + ch, x:x + cw] > 0):
                drop_lut[lbl] = 255
    ink_clean[drop_lut[labels2] > 0] = 0

    # Strip remaining 1% outer scan border artifacts
    bx, by = max(4, int(w * 0.01)), max(4, int(h * 0.01))
    ink_clean[:by, :] = 0
    ink_clean[h - by:, :] = 0
    ink_clean[:, :bx] = 0
    ink_clean[:, w - bx:] = 0

    return ink_clean


def extract_pdf_text_regions(page, img_w, img_h):
    prose_boxes = []
    caption_items = []

    rect = page.rect
    if rect.width <= 0 or rect.height <= 0:
        return prose_boxes, caption_items

    scale_x = img_w / rect.width
    scale_y = img_h / rect.height

    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            raw_text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
            if not raw_text:
                continue

            bx0, by0, bx1, by1 = line["bbox"]
            if (by1 - by0) > 42:
                continue

            x0 = max(0, int(round((bx0 - rect.x0) * scale_x)))
            y0 = max(0, int(round((by0 - rect.y0) * scale_y)))
            x1 = min(img_w, int(round((bx1 - rect.x0) * scale_x)))
            y1 = min(img_h, int(round((by1 - rect.y0) * scale_y)))
            if x1 <= x0 or y1 <= y0:
                continue

            if CAPTION_RE.match(raw_text) and len(raw_text) <= 45:
                caption_items.append({"text": raw_text, "bbox": (x0, y0, x1, y1)})
                prose_boxes.append((x0, y0, x1, y1))
                continue

            if y1 < int(img_h * 0.065) or y0 > int(img_h * 0.945):
                prose_boxes.append((x0, y0, x1, y1))
                continue

            words = [t for t in re.split(r"\s+", raw_text) if t]
            alpha_words = [t for t in words if sum(c.isalpha() for c in t) >= 3]

            is_prose = (
                len(raw_text) >= 10
                or (len(words) >= 2 and len(alpha_words) >= 1)
                or (x1 - x0) > int(img_w * 0.16)
            )
            if is_prose:
                prose_boxes.append((x0, y0, x1, y1))

    return prose_boxes, caption_items


def is_display_heading(roi_ink, page_h, page_w):
    """Detects horizontal display headings (CHAPTER 2, EXERCISES) and vertical titles (SUMMARY)."""
    rh, rw = roi_ink.shape[:2]
    if rh == 0 or rw == 0:
        return False
    aspect = rw / float(rh)

    n, _, stats, _ = cv2.connectedComponentsWithStats(roi_ink, connectivity=8)
    if n <= 4:
        return False

    ws = stats[1:, cv2.CC_STAT_WIDTH]
    hs = stats[1:, cv2.CC_STAT_HEIGHT]
    areas = stats[1:, cv2.CC_STAT_AREA]

    keep = areas >= 15
    if np.count_nonzero(keep) < 4:
        return False
    ws, hs = ws[keep], hs[keep]

    # Horizontal single-row display heading
    if aspect >= 2.2 and rh < page_h * 0.075:
        med_h = float(np.median(hs))
        if med_h >= 12:
            tall_letters = hs >= med_h * 0.65
            if np.count_nonzero(tall_letters) >= 4:
                th = hs[tall_letters]
                if (np.std(th) / max(med_h, 1.0)) < 0.22 and (rh <= med_h * 1.85):
                    return True

    # Vertical single-column rotated display heading
    if aspect <= 0.45 and rw < page_w * 0.11:
        med_w = float(np.median(ws))
        if med_w >= 12:
            wide_letters = ws >= med_w * 0.65
            if np.count_nonzero(wide_letters) >= 4:
                tw = ws[wide_letters]
                if (np.std(tw) / max(med_w, 1.0)) < 0.22 and (rw <= med_w * 1.85):
                    return True

    return False


def is_qr_code(bgr_crop):
    """Detects square B&W QR codes via OpenCV QRCodeDetector."""
    ch, cw = bgr_crop.shape[:2]
    if ch < 35 or cw < 35:
        return False
    aspect = cw / float(ch)
    if not (0.72 <= aspect <= 1.38):
        return False

    hsv = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2HSV)
    if (hsv[:, :, 1] > 40).mean() > 0.08:
        return False

    ok, _ = QR_DETECTOR.detect(bgr_crop)
    if ok:
        return True

    padded = cv2.copyMakeBorder(bgr_crop, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    ok, _ = QR_DETECTOR.detect(padded)
    return bool(ok)


def detect_visual_prose_blocks(ink, seed_mask):
    """
    Detects body-text lines from character-height components (allowing touching words).
    Distinguishes wide prose lines & stacked paragraphs from short diagram labels.
    """
    h, w = ink.shape
    text_only = cv2.bitwise_and(ink, cv2.bitwise_not(seed_mask))

    n, labels, stats, _ = cv2.connectedComponentsWithStats(text_only, connectivity=8)
    if n <= 1:
        return []

    ws = stats[:, cv2.CC_STAT_WIDTH]
    hs = stats[:, cv2.CC_STAT_HEIGHT]
    areas = stats[:, cv2.CC_STAT_AREA]
    char_min_h = max(4, int(h * 0.0035))
    char_max_h = max(18, int(h * 0.018))

    is_char = (areas >= 4) & (hs >= char_min_h) & (hs <= char_max_h) & (ws <= int(w * 0.28))
    is_char[0] = False

    lut = np.zeros(n, dtype=np.uint8)
    lut[is_char] = 255
    tmask = lut[labels]

    kx = max(10, int(w * 0.015))
    line_dil = cv2.dilate(tmask, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, 2)))
    cnts, _ = cv2.findContours(line_dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    candidates = []
    for c in cnts:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw >= int(w * 0.14) and ch <= int(h * 0.026) and (cw / float(ch)) >= 4.0:
            candidates.append((x, y, x + cw, y + ch))

    prose_boxes = []
    for i, (x1, y1, x2, y2) in enumerate(candidates):
        if (x2 - x1) >= int(w * 0.26):
            prose_boxes.append((x1, y1, x2, y2))
            continue

        neighbors = 0
        for j, (ox1, oy1, ox2, oy2) in enumerate(candidates):
            if i == j:
                continue
            vdist = min(abs(oy1 - y2), abs(y1 - oy2))
            if vdist <= int(h * 0.045) and abs(ox1 - x1) <= int(w * 0.035):
                neighbors += 1
        if neighbors >= 2:
            prose_boxes.append((x1, y1, x2, y2))

    return prose_boxes


def box_intersects_any(box, blockers):
    x1, y1, x2, y2 = box
    for bx1, by1, bx2, by2 in blockers:
        if x1 < bx2 and x2 > bx1 and y1 < by2 and y2 > by1:
            return True
    return False


def match_caption(box, caption_items, img_w, img_h):
    x1, y1, x2, y2 = box
    best_label = None
    best_dist = int(img_h * 0.075)

    for cap in caption_items:
        cx1, cy1, cx2, cy2 = cap["bbox"]
        vert_dist = cy1 - y2
        if -12 <= vert_dist <= best_dist:
            horiz_overlap = min(x2 + int(img_w * 0.06), cx2) - max(x1 - int(img_w * 0.06), cx1)
            if horiz_overlap > 0:
                best_dist = vert_dist
                best_label = cap["text"]
    return best_label


def merge_figure_boxes(boxes, all_prose, caption_items, img_w, img_h):
    if not boxes:
        return []

    merged = list(boxes)
    max_gap_x = int(img_w * 0.14)
    max_gap_y = int(img_h * 0.08)

    changed = True
    while changed:
        changed = False
        new_list = []
        used = [False] * len(merged)

        for i in range(len(merged)):
            if used[i]:
                continue
            ax1, ay1, ax2, ay2 = merged[i]
            used[i] = True

            for j in range(i + 1, len(merged)):
                if used[j]:
                    continue
                bx1, by1, bx2, by2 = merged[j]

                gap_x = max(0, max(ax1, bx1) - min(ax2, bx2))
                gap_y = max(0, max(ay1, by1) - min(ay2, by2))
                same_row = min(ay2, by2) - max(ay1, by1) > -int(img_h * 0.035)
                same_col = min(ax2, bx2) - max(ax1, bx1) > -int(img_w * 0.04)

                should_merge = (
                    (gap_x <= max_gap_x and same_row and gap_y <= max_gap_y)
                    or (gap_y <= max_gap_y and same_col and gap_x <= max_gap_x)
                )

                if should_merge:
                    cand = (min(ax1, bx1), min(ay1, by1), max(ax2, bx2), max(ay2, by2))
                    cand_area = (cand[2] - cand[0]) * (cand[3] - cand[1])
                    if (
                        (cand[2] - cand[0]) < img_w * 0.90
                        and (cand[3] - cand[1]) < img_h * 0.72
                        and cand_area < img_w * img_h * 0.65
                        and not box_intersects_any(cand, all_prose)
                    ):
                        ax1, ay1, ax2, ay2 = cand
                        used[j] = True
                        changed = True

            new_list.append((ax1, ay1, ax2, ay2))
        merged = new_list

    # Caption-guided merge for separated halves above the same Figure caption
    if caption_items and len(merged) > 1:
        cap_groups = {}
        ungrouped = []
        for box in merged:
            x1, y1, x2, y2 = box
            matched_cap = None
            best_dist = int(img_h * 0.08)

            for c_idx, cap in enumerate(caption_items):
                cx1, cy1, cx2, cy2 = cap["bbox"]
                vert_dist = cy1 - y2
                if -10 <= vert_dist <= best_dist:
                    cap_cx = (cx1 + cx2) / 2.0
                    if (x1 - int(img_w * 0.12)) <= cap_cx <= (x2 + int(img_w * 0.12)):
                        between_box = (min(x1, cx1), y2, max(x2, cx2), cy1)
                        non_cap_prose = [p for p in all_prose if p != cap["bbox"]]
                        if not box_intersects_any(between_box, non_cap_prose):
                            best_dist = vert_dist
                            matched_cap = c_idx

            if matched_cap is not None:
                cap_groups.setdefault(matched_cap, []).append(box)
            else:
                ungrouped.append(box)

        final_boxes = list(ungrouped)
        for group in cap_groups.values():
            final_boxes.append((
                min(b[0] for b in group),
                min(b[1] for b in group),
                max(b[2] for b in group),
                max(b[3] for b in group),
            ))
        merged = final_boxes

    return merged


def detect_figure_boxes(bgr, prose_boxes=None, caption_items=None):
    """Detects clean diagram boxes on a ~1000px-wide BGR page image."""
    h, w = bgr.shape[:2]
    ink = build_ink_and_chrome_masks(bgr)

    prose_boxes = list(prose_boxes or [])
    caption_items = list(caption_items or [])

    # 1. Erase known PDF prose boxes (when a text layer is present)
    working = ink.copy()
    pad_e = max(2, int(w * 0.002))
    for px0, py0, px1, py1 in prose_boxes:
        working[max(0, py0 - pad_e):min(h, py1 + pad_e), max(0, px0 - pad_e):min(w, px1 + pad_e)] = 0

    # 2. Extract genuine graphic seeds (height > typical character height)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(working, connectivity=8)
    char_max_h = max(16, int(h * 0.016))

    seed_lut = np.zeros(n, dtype=np.uint8)
    for lbl in range(1, n):
        x, y, cw, ch, area = stats[lbl]
        if area < 45:
            continue
        if (y + ch) < int(h * 0.055) or y > int(h * 0.955):
            continue
        if (cw > w * 0.70 and ch < 12) or (ch > h * 0.70 and cw < 12):
            continue
        if ch > char_max_h and (cw >= 10 or ch >= int(h * 0.025)):
            seed_lut[lbl] = 255

    seed_mask = seed_lut[labels]
    if np.count_nonzero(seed_mask) < 80:
        return []

    # 3. Detect visual prose lines (essential for rasterized PDFs with no text layer)
    visual_prose = detect_visual_prose_blocks(working, seed_mask)
    all_prose = prose_boxes + visual_prose

    non_prose_ink = working.copy()
    for px0, py0, px1, py1 in all_prose:
        non_prose_ink[max(0, py0 - pad_e):min(h, py1 + pad_e), max(0, px0 - pad_e):min(w, px1 + pad_e)] = 0

    # 4. Cluster graphic seeds and reject display headings / QR codes early
    kx = max(14, int(w * 0.024))
    ky = max(10, int(h * 0.015))
    seed_dil = cv2.dilate(seed_mask, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)))
    cnts, _ = cv2.findContours(seed_dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    raw_boxes = []
    min_raw_w = max(24, int(w * 0.025))
    min_raw_h = max(24, int(h * 0.018))
    for c in cnts:
        x, y, cw, ch = cv2.boundingRect(c)
        if cw < min_raw_w or ch < min_raw_h:
            continue

        roi_i = working[y:y + ch, x:x + cw]
        if is_display_heading(roi_i, h, w) or is_qr_code(bgr[y:y + ch, x:x + cw]):
            # Erase rejected headings/QR so label expansion never absorbs them
            non_prose_ink[y:y + ch, x:x + cw] = 0
            all_prose.append((x, y, x + cw, y + ch))
            continue

        raw_boxes.append((x, y, x + cw, y + ch))

    if not raw_boxes:
        return []

    # 5. Merge multi-part diagrams without crossing prose lines
    merged_boxes = merge_figure_boxes(raw_boxes, all_prose, caption_items, w, h)

    # 6. Expand core diagram boxes to include attached leader lines & nearby labels
    lkx = max(14, int(w * 0.025))
    lky = max(8, int(h * 0.010))
    np_dil = cv2.dilate(non_prose_ink, cv2.getStructuringElement(cv2.MORPH_RECT, (lkx, lky)))
    np_cnts, _ = cv2.findContours(np_dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    label_blobs = [cv2.boundingRect(c) for c in np_cnts]

    expanded = []
    max_lbl_dx = int(w * 0.055)
    max_lbl_dy = int(h * 0.028)
    for (x1, y1, x2, y2) in merged_boxes:
        ex1, ey1, ex2, ey2 = x1, y1, x2, y2
        grew = True
        iters = 0
        while grew and iters < 4:
            grew = False
            iters += 1
            for bx, by, bw, bh in label_blobs:
                bx2, by2 = bx + bw, by + bh
                if by2 < int(h * 0.055) or by > int(h * 0.955):
                    continue
                if bx >= ex1 and by >= ey1 and bx2 <= ex2 and by2 <= ey2:
                    continue

                gap_x = max(0, max(ex1, bx) - min(ex2, bx2))
                gap_y = max(0, max(ey1, by) - min(ey2, by2))
                horiz_adj = (gap_x <= max_lbl_dx) and (min(ey2, by2) - max(ey1, by) > -int(h * 0.012))
                vert_adj = (gap_y <= max_lbl_dy) and (min(ex2, bx2) - max(ex1, bx) > -int(w * 0.015))
                if horiz_adj or vert_adj:
                    cand = (min(ex1, bx), min(ey1, by), max(ex2, bx2), max(ey2, by2))
                    if (
                        (cand[2] - cand[0]) < w * 0.92
                        and (cand[3] - cand[1]) < h * 0.72
                        and not box_intersects_any(cand, all_prose)
                    ):
                        ex1, ey1, ex2, ey2 = cand
                        grew = True
        expanded.append((ex1, ey1, ex2, ey2))

    # 7. Tighten crops to exact ink, deduplicate, and sort in reading order
    min_w = max(35, int(w * 0.04))
    min_h = max(30, int(h * 0.025))
    pad = max(6, int(w * 0.008))

    valid_entries = []
    for box in expanded:
        x1, y1, x2, y2 = box
        cw, ch = x2 - x1, y2 - y1
        if cw < min_w or ch < min_h:
            continue
        if (cw * ch) / float(w * h) > 0.65:
            continue

        roi_np = non_prose_ink[y1:y2, x1:x2]
        ys, xs = np.where(roi_np > 0)
        if len(xs) == 0:
            continue

        tx1 = x1 + int(xs.min())
        ty1 = y1 + int(ys.min())
        tx2 = x1 + int(xs.max()) + 1
        ty2 = y1 + int(ys.max()) + 1

        cx1, cy1 = max(0, tx1 - pad), max(0, ty1 - pad)
        cx2, cy2 = min(w, tx2 + pad), min(h, ty2 + pad)

        for px0, py0, px1, py1 in all_prose:
            if px1 > cx1 and px0 < cx2:
                if py1 <= ty1 and py1 > cy1:
                    cy1 = min(ty1, py1 + 2)
                if py0 >= ty2 and py0 < cy2:
                    cy2 = max(ty2, py0 - 2)

        if cx2 > cx1 and cy2 > cy1:
            caption = match_caption((cx1, cy1, cx2, cy2), caption_items, w, h)
            valid_entries.append({"bbox": (cx1, cy1, cx2, cy2), "caption": caption})

    # Deduplicate overlapping boxes
    valid_entries.sort(
        key=lambda r: (r["bbox"][2] - r["bbox"][0]) * (r["bbox"][3] - r["bbox"][1]),
        reverse=True,
    )
    dedup = []
    for r in valid_entries:
        rx1, ry1, rx2, ry2 = r["bbox"]
        rarea = max(1, (rx2 - rx1) * (ry2 - ry1))
        dup = False
        for k in dedup:
            kx1, ky1, kx2, ky2 = k["bbox"]
            ix = max(0, min(rx2, kx2) - max(rx1, kx1))
            iy = max(0, min(ry2, ky2) - max(ry1, ky1))
            if (ix * iy) / float(rarea) > 0.5:
                dup = True
                break
        if not dup:
            dedup.append(r)

    mid_x = w * 0.5
    left_side = [e for e in dedup if (e["bbox"][0] + e["bbox"][2]) / 2.0 < mid_x]
    right_side = [e for e in dedup if (e["bbox"][0] + e["bbox"][2]) / 2.0 >= mid_x]

    if left_side and right_side:
        left_side.sort(key=lambda e: e["bbox"][1])
        right_side.sort(key=lambda e: e["bbox"][1])
        dedup = left_side + right_side
    else:
        dedup.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))

    return dedup


def filter_repeating_chrome(page_scans):
    """
    For multi-page PDFs (4+ pages), drops small margin/corner icons that repeat
    at the exact same normalized page coordinates across >= 25% of pages.
    """
    num_pages = len(page_scans)
    if num_pages < 4:
        return

    min_repeats = max(3, int(num_pages * 0.25))
    slot_pages = {}

    def slot_key(fig, dw, dh):
        x1, y1, x2, y2 = fig["bbox"]
        nx1, ny1, nx2, ny2 = x1 / float(dw), y1 / float(dh), x2 / float(dw), y2 / float(dh)
        area = (nx2 - nx1) * (ny2 - ny1)
        in_margin = (ny1 < 0.14 or ny2 > 0.88 or nx1 < 0.16 or nx2 > 0.84)
        if area > 0.045 or not in_margin:
            return None
        return (int(round(nx1 * 40)), int(round(ny1 * 40)), int(round(nx2 * 40)), int(round(ny2 * 40)))

    for scan in page_scans:
        for fig in scan["figs"]:
            k = slot_key(fig, scan["dw"], scan["dh"])
            if k is not None:
                slot_pages.setdefault(k, set()).add(scan["page_num"])

    chrome_slots = {k for k, pages in slot_pages.items() if len(pages) >= min_repeats}
    if not chrome_slots:
        return

    for scan in page_scans:
        scan["figs"] = [
            f for f in scan["figs"]
            if slot_key(f, scan["dw"], scan["dh"]) not in chrome_slots
        ]


def sanitize_filename(name):
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", name).strip("_")
    return cleaned or "figure"


def encode_figure_png(bgr, enhance=True):
    """Applies light unsharp masking for crisp diagram lines and encodes as PNG."""
    if bgr is None or bgr.size == 0:
        return None
    if enhance:
        blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=1.0)
        bgr = cv2.addWeighted(bgr, 1.35, blur, -0.35, 0)
    ok, buf = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    return buf.tobytes() if ok else None


def update_job(job_id, **kwargs):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kwargs)
            JOBS[job_id]["updated_at"] = time.time()


def run_extraction_job(job_id, temp_in_path, ext, output_mode, page_range_str, crop_dpi, enhance=True):
    out_path = f"/tmp/{job_id}_out"
    zip_file = None

    try:
        start_ts = time.time()
        update_job(job_id, status="processing", phase="Scanning pages", started_at=start_ts)

        if output_mode == "zip":
            zip_file = zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED)

        extracted_pages = []
        total_figs = 0

        if ext == ".pdf":
            doc = fitz.open(temp_in_path)
            doc_pages = len(doc)
            target_pages = parse_page_range(page_range_str, doc_pages)
            total_target = len(target_pages)

            update_job(job_id, total_pages=total_target, processed_pages=0)

            # Pass 1: Fast width-normalized detection across all target pages
            page_scans = []
            running_found = 0
            for idx_p, page_num in enumerate(target_pages):
                update_job(job_id, current_page=page_num + 1, phase="Scanning pages")
                page = doc[page_num]
                rect = page.rect
                scale = max(1.0, min(4.0, DETECT_TARGET_WIDTH / max(rect.width, 1.0)))

                detect_pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                dw, dh = detect_pix.width, detect_pix.height
                rgb = (
                    np.frombuffer(detect_pix.samples, dtype=np.uint8)
                    .reshape(dh, detect_pix.stride)[:, :dw * 3]
                    .reshape(dh, dw, 3)
                )
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                del detect_pix, rgb

                prose_boxes, caption_items = extract_pdf_text_regions(page, dw, dh)
                detected = detect_figure_boxes(bgr, prose_boxes, caption_items)
                del bgr

                page_scans.append({
                    "page_num": page_num,
                    "dw": dw,
                    "dh": dh,
                    "figs": detected,
                })
                running_found += len(detected)
                update_job(job_id, processed_pages=idx_p + 1, figures_found=running_found)

                if (idx_p + 1) % 10 == 0:
                    gc.collect()

            # Remove any small margin ornaments repeating across pages
            filter_repeating_chrome(page_scans)

            # Pass 2: High-res colour render ONLY for surviving figure clips
            update_job(job_id, phase=f"Rendering at {crop_dpi} DPI", processed_pages=0)
            total_figs = 0
            for idx_p, scan in enumerate(page_scans):
                page_num = scan["page_num"]
                dw, dh = scan["dw"], scan["dh"]
                update_job(job_id, current_page=page_num + 1)

                page = doc[page_num]
                rect = page.rect
                px_to_pt_x = rect.width / float(dw)
                px_to_pt_y = rect.height / float(dh)
                page_figures = []

                for idx, fig in enumerate(scan["figs"], start=1):
                    cx1, cy1, cx2, cy2 = fig["bbox"]
                    clip_rect = fitz.Rect(
                        rect.x0 + cx1 * px_to_pt_x,
                        rect.y0 + cy1 * px_to_pt_y,
                        rect.x0 + cx2 * px_to_pt_x,
                        rect.y0 + cy2 * px_to_pt_y,
                    ) & rect

                    if clip_rect.is_empty or clip_rect.width < 2 or clip_rect.height < 2:
                        continue

                    crop_pix = page.get_pixmap(dpi=crop_dpi, clip=clip_rect, alpha=False)
                    crop_rgb = (
                        np.frombuffer(crop_pix.samples, dtype=np.uint8)
                        .reshape(crop_pix.height, crop_pix.stride)[:, :crop_pix.width * 3]
                        .reshape(crop_pix.height, crop_pix.width, 3)
                    )
                    crop_bgr = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2BGR)
                    del crop_pix, crop_rgb

                    png_bytes = encode_figure_png(crop_bgr, enhance=enhance)
                    del crop_bgr
                    if not png_bytes:
                        continue

                    label = fig["caption"] or f"fig_{idx}"
                    safe_label = sanitize_filename(label)
                    filename = f"page{page_num + 1}_{safe_label}.png"

                    if output_mode == "zip":
                        zip_file.writestr(f"figures/{filename}", png_bytes)
                        page_figures.append({
                            "figure_id": f"fig_{idx}",
                            "label": label,
                            "bbox": [cx1, cy1, cx2, cy2],
                            "file_path": f"figures/{filename}",
                        })
                    else:
                        b64_str = base64.b64encode(png_bytes).decode("utf-8")
                        page_figures.append({
                            "figure_id": f"fig_{idx}",
                            "label": label,
                            "bbox": [cx1, cy1, cx2, cy2],
                            "data_uri": f"data:image/png;base64,{b64_str}",
                        })

                total_figs += len(page_figures)
                extracted_pages.append({"page": page_num + 1, "figures": page_figures})
                update_job(job_id, processed_pages=idx_p + 1, figures_found=total_figs)

                if (idx_p + 1) % 10 == 0:
                    gc.collect()

            doc.close()

        else:
            update_job(job_id, total_pages=1, processed_pages=0, current_page=1, phase="Extracting")
            bgr = cv2.imread(temp_in_path)
            if bgr is None:
                raise ValueError("Could not read the uploaded image.")

            orig_h, orig_w = bgr.shape[:2]
            scale = min(1.0, float(DETECT_TARGET_WIDTH) / float(orig_w))
            detect_bgr = (
                cv2.resize(bgr, (int(orig_w * scale), int(orig_h * scale)), interpolation=cv2.INTER_AREA)
                if scale < 1.0 else bgr
            )

            detected = detect_figure_boxes(detect_bgr)
            page_figures = []
            inv_scale = 1.0 / scale

            for idx, fig in enumerate(detected, start=1):
                cx1, cy1, cx2, cy2 = fig["bbox"]
                ox1 = max(0, int(round(cx1 * inv_scale)))
                oy1 = max(0, int(round(cy1 * inv_scale)))
                ox2 = min(orig_w, int(round(cx2 * inv_scale)))
                oy2 = min(orig_h, int(round(cy2 * inv_scale)))

                crop = bgr[oy1:oy2, ox1:ox2]
                png_bytes = encode_figure_png(crop, enhance=enhance)
                if not png_bytes:
                    continue

                label = fig["caption"] or f"fig_{idx}"
                filename = f"image_fig{idx}.png"

                if output_mode == "zip":
                    zip_file.writestr(f"figures/{filename}", png_bytes)
                    page_figures.append({
                        "figure_id": f"fig_{idx}",
                        "label": label,
                        "bbox": [ox1, oy1, ox2, oy2],
                        "file_path": f"figures/{filename}",
                    })
                else:
                    b64_str = base64.b64encode(png_bytes).decode("utf-8")
                    page_figures.append({
                        "figure_id": f"fig_{idx}",
                        "label": label,
                        "bbox": [ox1, oy1, ox2, oy2],
                        "data_uri": f"data:image/png;base64,{b64_str}",
                    })

            total_figs = len(page_figures)
            extracted_pages.append({"page": 1, "figures": page_figures})
            update_job(job_id, processed_pages=1, figures_found=total_figs)

        result_payload = {
            "total_pages": len(extracted_pages),
            "total_figures": total_figs,
            "data": extracted_pages,
        }

        if output_mode == "zip":
            zip_file.writestr("figures.json", json.dumps(result_payload, indent=2, ensure_ascii=False))
            zip_file.close()
            zip_file = None
            mime = "application/zip"
            download_name = "extracted_figures.zip"
        else:
            with open(out_path, "w", encoding="utf-8") as jf:
                json.dump(result_payload, jf, indent=2, ensure_ascii=False)
            mime = "application/json"
            download_name = "figures_data.json"

        update_job(
            job_id,
            status="completed",
            phase="Completed",
            finished_at=time.time(),
            out_path=out_path,
            mimetype=mime,
            download_name=download_name,
        )

    except Exception as e:
        if zip_file is not None:
            zip_file.close()
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        update_job(job_id, status="failed", finished_at=time.time(), error=str(e))
    finally:
        if os.path.exists(temp_in_path):
            try:
                os.remove(temp_in_path)
            except OSError:
                pass
        gc.collect()


@app.route("/", methods=["GET"])
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/api/extract", methods=["POST"])
def api_extract():
    cleanup_old_jobs()

    file = request.files.get("file") or request.files.get("input_file")
    if file is None or file.filename == "":
        return jsonify({"error": "Please upload a PDF or image file using form field 'file'."}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext != ".pdf" and ext not in ALLOWED_IMAGE_EXTS:
        return jsonify({"error": "Unsupported file type. Upload a PDF, PNG, JPG, WEBP, or BMP."}), 400

    output_mode = request.form.get("output_mode", "json").lower()
    if output_mode not in ("preview", "json", "zip"):
        output_mode = "json"

    page_range_str = request.form.get("page_range", "")
    try:
        crop_dpi = int(request.form.get("crop_dpi", DEFAULT_CROP_DPI))
        crop_dpi = max(150, min(350, crop_dpi))
    except ValueError:
        crop_dpi = DEFAULT_CROP_DPI

    enhance_vals = request.form.getlist("enhance")
    enhance = (enhance_vals[-1].lower() in ("1", "true", "yes", "on")) if enhance_vals else True

    job_id = str(uuid.uuid4())
    temp_in_path = f"/tmp/{job_id}{ext}"
    file.save(temp_in_path)

    if os.path.getsize(temp_in_path) > 10 * 1024 * 1024:
        output_mode = "zip"

    now = time.time()
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "phase": "Queued",
            "output_mode": output_mode,
            "total_pages": 0,
            "processed_pages": 0,
            "current_page": 0,
            "figures_found": 0,
            "created_at": now,
            "started_at": now,
            "finished_at": None,
            "updated_at": now,
            "out_path": None,
            "mimetype": None,
            "download_name": None,
            "error": None,
        }

    worker = threading.Thread(
        target=run_extraction_job,
        args=(job_id, temp_in_path, ext, output_mode, page_range_str, crop_dpi, enhance),
        daemon=True,
    )
    worker.start()

    return jsonify({
        "job_id": job_id,
        "status": "queued",
        "output_mode": output_mode,
        "crop_dpi": crop_dpi,
        "enhance": enhance,
        "status_url": f"/api/jobs/{job_id}/status",
        "result_url": f"/api/jobs/{job_id}/result",
    }), 202


@app.route("/api/jobs/<job_id>/status", methods=["GET"])
def api_job_status(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404
        snap = dict(job)

    end_ref = snap["finished_at"] or time.time()
    elapsed = max(0.0, end_ref - snap["started_at"])
    total = snap["total_pages"]
    done = snap["processed_pages"]

    percent = (done / float(total) * 100.0) if total > 0 else 0.0
    avg_per_page = (elapsed / float(done)) if done > 0 else None
    remaining = max(0, total - done)
    eta = (avg_per_page * remaining) if (avg_per_page is not None and snap["status"] == "processing") else None

    return jsonify({
        "job_id": snap["job_id"],
        "status": snap["status"],
        "phase": snap.get("phase", ""),
        "output_mode": snap["output_mode"],
        "total_pages": total,
        "processed_pages": done,
        "current_page": snap["current_page"],
        "figures_found": snap["figures_found"],
        "percent": round(percent, 1),
        "elapsed_seconds": round(elapsed, 2),
        "avg_seconds_per_page": round(avg_per_page, 3) if avg_per_page is not None else None,
        "eta_seconds": round(eta, 1) if eta is not None else None,
        "error": snap["error"],
        "result_url": f"/api/jobs/{job_id}/result" if snap["status"] == "completed" else None,
    })


@app.route("/api/jobs/<job_id>/result", methods=["GET"])
def api_job_result(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404
        snap = dict(job)

    if snap["status"] == "failed":
        return jsonify({"error": snap["error"]}), 500
    if snap["status"] != "completed":
        return jsonify({"error": "Job is still processing.", "status": snap["status"]}), 202

    out_path = snap["out_path"]
    if not out_path or not os.path.exists(out_path):
        return jsonify({"error": "Result file expired or missing."}), 410

    force_download = request.args.get("download") == "1" or snap["output_mode"] == "zip"
    return send_file(
        out_path,
        mimetype=snap["mimetype"],
        as_attachment=force_download,
        download_name=snap["download_name"],
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
