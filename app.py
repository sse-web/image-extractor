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
DETECT_DPI = 120
DEFAULT_CROP_DPI = 300  # 250 for smaller files, 300 for max clarity
JOB_TTL_SECONDS = 20 * 60  # Auto-clean finished jobs after 20 minutes

CAPTION_RE = re.compile(r"(?i)^\s*(?:fig(?:ure|\.)?)\s*[\d]+[a-z0-9\-\.\(\)]*")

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
            if (m > 0) return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
            return `00:${String(s).padStart(2, "0")}`;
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

                statusText.textContent = "Extracting figures...";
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
                    statusText.textContent = st.current_page
                        ? `Extracting page ${st.current_page}...`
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


def build_ink_mask(gray):
    """Normalizes uneven scan lighting and returns dark ink pixels."""
    h, w = gray.shape
    small = cv2.resize(gray, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    bg_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    bg_small = cv2.dilate(small, bg_kernel)
    bg_small = cv2.GaussianBlur(bg_small, (11, 11), 0)
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)

    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    ink = (norm < 210).astype(np.uint8) * 255

    # Strip thin outer scan border artifacts (1.2% margin)
    mx, my = max(4, int(w * 0.012)), max(4, int(h * 0.012))
    ink[:my, :] = 0
    ink[h - my:, :] = 0
    ink[:, :mx] = 0
    ink[:, w - mx:] = 0
    return ink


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
                or (x1 - x0) > int(img_w * 0.14)
            )
            if is_prose:
                prose_boxes.append((x0, y0, x1, y1))

    return prose_boxes, caption_items


def suppress_visual_text_lines(ink):
    """Vectorized connected-component text-line filter."""
    h, w = ink.shape
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if num_labels <= 1:
        return ink, []

    widths = stats[:, cv2.CC_STAT_WIDTH]
    heights = stats[:, cv2.CC_STAT_HEIGHT]
    areas = stats[:, cv2.CC_STAT_AREA]

    char_min_h = max(5, int(h * 0.0045))
    char_max_h = max(20, int(h * 0.022))
    char_max_w = max(20, int(w * 0.026))

    valid = areas >= 4
    valid[0] = False

    is_divider = ((widths > w * 0.75) & (heights < 10)) | ((heights > h * 0.75) & (widths < 10))
    valid &= ~is_divider

    aspect = widths / np.maximum(heights, 1).astype(np.float32)
    is_char = valid & (heights >= char_min_h) & (heights <= char_max_h) & (widths <= char_max_w) & (aspect < 3.2)
    is_graphic = valid & ~is_char

    char_lut = np.zeros(num_labels, dtype=np.uint8)
    graphic_lut = np.zeros(num_labels, dtype=np.uint8)
    char_lut[is_char] = 255
    graphic_lut[is_graphic] = 255

    char_mask = char_lut[labels]
    graphic_mask = graphic_lut[labels]

    horiz_k = max(10, int(w * 0.015))
    line_dilated = cv2.dilate(
        char_mask,
        cv2.getStructuringElement(cv2.MORPH_RECT, (horiz_k, 3)),
        iterations=1,
    )
    contours, _ = cv2.findContours(line_dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    detected_text_boxes = []
    min_line_w = max(55, int(w * 0.085))
    max_line_h = max(32, int(h * 0.032))

    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw > min_line_w and ch < max_line_h and (cw / float(ch)) > 3.2:
            char_mask[y:y + ch, x:x + cw] = 0
            detected_text_boxes.append((x, y, x + cw, y + ch))

    cleaned = cv2.bitwise_or(graphic_mask, char_mask)
    return cleaned, detected_text_boxes


def box_intersects_any(box, blockers):
    x1, y1, x2, y2 = box
    for bx1, by1, bx2, by2 in blockers:
        if x1 < bx2 and x2 > bx1 and y1 < by2 and y2 > by1:
            return True
    return False


def merge_figure_boxes(boxes, prose_boxes, caption_items, img_w, img_h):
    if not boxes:
        return []

    merged = list(boxes)
    max_gap_x = int(img_w * 0.045)
    max_gap_y = int(img_h * 0.022)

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
                same_row = min(ay2, by2) - max(ay1, by1) > -max_gap_y
                same_col = min(ax2, bx2) - max(ax1, bx1) > -max_gap_x

                should_merge = (
                    (gap_x <= max_gap_x and same_row and gap_y <= max_gap_y)
                    or (gap_y <= max_gap_y and same_col and gap_x <= max_gap_x)
                )

                if should_merge:
                    candidate = (min(ax1, bx1), min(ay1, by1), max(ax2, bx2), max(ay2, by2))
                    if (candidate[2] - candidate[0]) < img_w * 0.85 and not box_intersects_any(candidate, prose_boxes):
                        ax1, ay1, ax2, ay2 = candidate
                        used[j] = True
                        changed = True

            new_list.append((ax1, ay1, ax2, ay2))
        merged = new_list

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
                        non_cap_prose = [p for p in prose_boxes if p != cap["bbox"]]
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


def detect_figure_boxes(gray, prose_boxes=None, caption_items=None):
    """Detects figure bounding boxes and matched captions from a grayscale page."""
    h, w = gray.shape[:2]
    ink = build_ink_mask(gray)

    prose_boxes = list(prose_boxes or [])
    caption_items = list(caption_items or [])

    working = ink.copy()
    pad_erase = max(2, int(w * 0.002))
    for px0, py0, px1, py1 in prose_boxes:
        working[max(0, py0 - pad_erase):min(h, py1 + pad_erase), max(0, px0 - pad_erase):min(w, px1 + pad_erase)] = 0

    working, visual_text_boxes = suppress_visual_text_lines(working)
    if np.count_nonzero(working) < 80:
        return []

    all_prose = prose_boxes + visual_text_boxes

    kx = max(8, int(w * 0.016))
    ky = max(6, int(h * 0.009))
    grouped = cv2.dilate(working, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)), iterations=1)
    contours, _ = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    raw_boxes = []
    min_raw_w = max(16, int(w * 0.018))
    min_raw_h = max(16, int(h * 0.012))
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw >= min_raw_w and ch >= min_raw_h:
            raw_boxes.append((x, y, x + cw, y + ch))

    if not raw_boxes:
        return []

    merged_boxes = merge_figure_boxes(raw_boxes, all_prose, caption_items, w, h)

    min_w = max(35, int(w * 0.04))
    min_h = max(30, int(h * 0.025))
    graphic_min_dim = max(18, int(w * 0.02))
    graphic_min_area = max(35, int((w * h) * 0.00003))
    pad = max(6, int(w * 0.008))

    valid_entries = []
    for box in merged_boxes:
        x1, y1, x2, y2 = box
        cw, ch = x2 - x1, y2 - y1
        area_ratio = (cw * ch) / float(w * h)
        aspect = cw / float(ch) if ch > 0 else 0

        if cw < min_w or ch < min_h:
            continue
        if area_ratio > 0.65 or aspect > 8.5 or aspect < 0.12:
            continue

        roi_work = working[y1:y2, x1:x2]
        ink_ratio = np.count_nonzero(roi_work) / float(cw * ch)
        if ink_ratio < 0.005 or ink_ratio > 0.75:
            continue

        caption = match_caption(box, caption_items, w, h)

        if caption is None:
            n_cc, _, cc_stats, _ = cv2.connectedComponentsWithStats(roi_work, connectivity=8)
            if n_cc <= 1:
                continue
            cc_w = cc_stats[1:, cv2.CC_STAT_WIDTH]
            cc_h = cc_stats[1:, cv2.CC_STAT_HEIGHT]
            cc_a = cc_stats[1:, cv2.CC_STAT_AREA]
            if not np.any((np.maximum(cc_w, cc_h) >= graphic_min_dim) & (cc_a >= graphic_min_area)):
                continue

        ys, xs = np.where(roi_work > 0)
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
            valid_entries.append({"bbox": (cx1, cy1, cx2, cy2), "caption": caption})

    # Two-column reading order
    mid_x = w * 0.5
    left_side = [e for e in valid_entries if (e["bbox"][0] + e["bbox"][2]) / 2.0 < mid_x]
    right_side = [e for e in valid_entries if (e["bbox"][0] + e["bbox"][2]) / 2.0 >= mid_x]

    if left_side and right_side:
        left_side.sort(key=lambda e: e["bbox"][1])
        right_side.sort(key=lambda e: e["bbox"][1])
        valid_entries = left_side + right_side
    else:
        valid_entries.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))

    return valid_entries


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
        update_job(job_id, status="processing", started_at=start_ts)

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

            for done_idx, page_num in enumerate(target_pages):
                update_job(job_id, current_page=page_num + 1)
                page = doc[page_num]

                # Pass 1: Fast grayscale render for detection
                detect_pix = page.get_pixmap(dpi=DETECT_DPI, colorspace=fitz.csGRAY, alpha=False)
                dw, dh = detect_pix.width, detect_pix.height
                gray = np.frombuffer(detect_pix.samples, dtype=np.uint8).reshape(dh, detect_pix.stride)[:, :dw]

                prose_boxes, caption_items = extract_pdf_text_regions(page, dw, dh)
                detected = detect_figure_boxes(gray, prose_boxes, caption_items)
                del detect_pix, gray

                # Pass 2: High-res colour render ONLY for detected figure clips
                page_figures = []
                rect = page.rect
                px_to_pt_x = rect.width / float(dw)
                px_to_pt_y = rect.height / float(dh)

                for idx, fig in enumerate(detected, start=1):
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
                update_job(job_id, processed_pages=done_idx + 1, figures_found=total_figs)

                if (done_idx + 1) % 10 == 0:
                    gc.collect()

            doc.close()

        else:
            update_job(job_id, total_pages=1, processed_pages=0, current_page=1)
            bgr = cv2.imread(temp_in_path)
            if bgr is None:
                raise ValueError("Could not read the uploaded image.")

            orig_h, orig_w = bgr.shape[:2]
            scale = min(1.0, 1000.0 / float(orig_w))
            gray_full = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            detect_gray = (
                cv2.resize(gray_full, (int(orig_w * scale), int(orig_h * scale)), interpolation=cv2.INTER_AREA)
                if scale < 1.0 else gray_full
            )

            detected = detect_figure_boxes(detect_gray)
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
