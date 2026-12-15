import os
import re
import gc
import json
import uuid
import base64
import zipfile
import cv2
import numpy as np
import fitz  # PyMuPDF
from flask import Flask, request, send_file, render_template_string, after_this_request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024  # 250 MB limit

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
RENDER_DPI = 200

CAPTION_RE = re.compile(r"(?i)^\s*(?:fig(?:ure|\.)?)\s*[\d]+[a-z0-9\-\.\(\)]*")

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Figure Extractor (PDF & Images)</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: system-ui, sans-serif; max-width: 720px; margin: 40px auto; padding: 20px; color: #111; }
        .box { border: 2px dashed #ccc; padding: 24px; border-radius: 10px; background: #fafafa; }
        input[type="file"], input[type="text"] { margin: 10px 0 16px; width: 100%; box-sizing: border-box; padding: 8px; }
        .options { margin: 14px 0; background: #fff; padding: 14px; border-radius: 6px; border: 1px solid #e0e0e0; }
        .options label { display: block; margin-bottom: 10px; cursor: pointer; }
        .options label:last-child { margin-bottom: 0; }
        button { width: 100%; background: #0066ff; color: white; border: none; padding: 12px 24px; border-radius: 6px; font-size: 16px; cursor: pointer; font-weight: bold; }
        button:hover { background: #0052cc; }
        .note { font-size: 13px; color: #555; margin-top: 10px; }
        .error { color: #d93025; margin-top: 14px; font-weight: bold; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 16px; margin-top: 24px; }
        .card { border: 1px solid #ddd; border-radius: 8px; padding: 12px; background: #fff; text-align: center; }
        .card img { max-width: 100%; height: auto; border: 1px solid #eee; background: #fff; }
        .card .meta { font-size: 13px; color: #333; margin-top: 8px; font-weight: 600; word-break: break-word; }
    </style>
</head>
<body>
    <h2>Figure Extractor</h2>
    <p>Upload a <strong>PDF</strong> or <strong>Page Image</strong> to extract only the diagrams/figures.</p>
    <div class="box">
        <form method="POST" enctype="multipart/form-data">
            <label><strong>PDF or Image File:</strong></label>
            <input type="file" name="input_file" accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp" required>

            <label><strong>Page Range (PDF only, optional):</strong></label>
            <input type="text" name="page_range" placeholder="e.g. 1-5, 12 (leave blank for all pages)">

            <div class="options">
                <strong>Output Format:</strong><br><br>
                <label>
                    <input type="radio" name="output_mode" value="preview" checked>
                    <strong>Preview in Browser</strong> (Quick visual check)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="zip">
                    <strong>ZIP Archive</strong> (Extracted PNG figures + manifest JSON)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="json">
                    <strong>JSON Only</strong> (Figures embedded as Base64 data URIs)
                </label>
            </div>

            <button type="submit">Extract Figures</button>
            <p class="note">Note: Files over 10 MB automatically download as a ZIP archive to protect server memory.</p>
        </form>
        {% if error %}
            <p class="error">{{ error }}</p>
        {% endif %}
    </div>

    {% if preview_figures is not none %}
        <h3>Extracted Figures ({{ preview_figures|length }})</h3>
        {% if preview_figures|length == 0 %}
            <p class="note">No figures detected on the selected page(s).</p>
        {% else %}
            <div class="grid">
                {% for fig in preview_figures %}
                    <div class="card">
                        <img src="{{ fig.data_uri }}" alt="{{ fig.label }}">
                        <div class="meta">Page {{ fig.page }} — {{ fig.label }}</div>
                    </div>
                {% endfor %}
            </div>
        {% endif %}
    {% endif %}
</body>
</html>
"""


def parse_page_range(range_str, total_pages):
    """Parses 1-indexed page ranges like '1-3, 5' into sorted 0-indexed page numbers."""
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
    """Normalizes uneven scan shadows/off-white paper and extracts dark ink pixels."""
    h, w = gray.shape
    small = cv2.resize(gray, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    bg_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    bg_small = cv2.dilate(small, bg_kernel)
    bg_small = cv2.GaussianBlur(bg_small, (11, 11), 0)
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)

    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    ink = (norm < 210).astype(np.uint8) * 255

    # Remove thin outer scan border artifacts (1.2% margin)
    mx, my = max(4, int(w * 0.012)), max(4, int(h * 0.012))
    ink[:my, :] = 0
    ink[h - my:, :] = 0
    ink[:, :mx] = 0
    ink[:, w - mx:] = 0
    return ink


def extract_pdf_text_regions(page, img_w, img_h):
    """
    Separates PDF text layer lines into:
      - prose_boxes: body text, headers/footers (to erase from working mask)
      - caption_items: detected 'Figure ...' captions (used to anchor & name figures)
    Short isolated labels inside diagrams (e.g., '4a', 'P1', 'A', 'B') are intentionally kept.
    """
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
            line_h_pt = by1 - by0

            # Skip abnormal giant OCR boxes that sometimes wrap entire drawings
            if line_h_pt > 42:
                continue

            x0 = max(0, int(round((bx0 - rect.x0) * scale_x)))
            y0 = max(0, int(round((by0 - rect.y0) * scale_y)))
            x1 = min(img_w, int(round((bx1 - rect.x0) * scale_x)))
            y1 = min(img_h, int(round((by1 - rect.y0) * scale_y)))
            if x1 <= x0 or y1 <= y0:
                continue

            # Detect figure captions like "Figure 11-E1" or "Fig. 3.2"
            if CAPTION_RE.match(raw_text) and len(raw_text) <= 45:
                caption_items.append({"text": raw_text, "bbox": (x0, y0, x1, y1)})
                prose_boxes.append((x0, y0, x1, y1))
                continue

            # Running header / footer
            if y1 < int(img_h * 0.065) or y0 > int(img_h * 0.945):
                prose_boxes.append((x0, y0, x1, y1))
                continue

            words = [t for t in re.split(r"\s+", raw_text) if t]
            alpha_words = [t for t in words if sum(c.isalpha() for c in t) >= 3]

            # Erase body text lines while preserving short diagram labels ('A', 'B', '4a', 'P2')
            is_prose = (
                len(raw_text) >= 10
                or (len(words) >= 2 and len(alpha_words) >= 1)
                or (x1 - x0) > int(img_w * 0.14)
            )
            if is_prose:
                prose_boxes.append((x0, y0, x1, y1))

    return prose_boxes, caption_items


def suppress_visual_text_lines(ink):
    """
    Removes un-OCR'd horizontal text lines using connected components while
    preserving larger graphic strokes (circles, lines, blocks, axes, dashes).
    """
    h, w = ink.shape
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)

    char_min_h = max(8, int(h * 0.0045))
    char_max_h = max(32, int(h * 0.022))
    char_max_w = max(32, int(w * 0.026))

    char_mask = np.zeros_like(ink)
    graphic_mask = np.zeros_like(ink)

    for lbl in range(1, num_labels):
        cw = stats[lbl, cv2.CC_STAT_WIDTH]
        ch = stats[lbl, cv2.CC_STAT_HEIGHT]
        area = stats[lbl, cv2.CC_STAT_AREA]
        if area < 6:
            continue

        # Ignore full-page horizontal/vertical divider lines
        if (cw > w * 0.75 and ch < 12) or (ch > h * 0.75 and cw < 12):
            continue

        aspect = cw / float(ch) if ch > 0 else 0
        is_char_like = (
            char_min_h <= ch <= char_max_h
            and cw <= char_max_w
            and aspect < 3.2
        )

        if is_char_like:
            char_mask[labels == lbl] = 255
        else:
            graphic_mask[labels == lbl] = 255

    # Dilate char-like components horizontally to locate prose lines
    horiz_k = max(15, int(w * 0.015))
    line_dilated = cv2.dilate(
        char_mask,
        cv2.getStructuringElement(cv2.MORPH_RECT, (horiz_k, 3)),
        iterations=1,
    )
    contours, _ = cv2.findContours(line_dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    kept_chars = char_mask.copy()
    detected_text_boxes = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        # Long horizontal strip of characters = text line (not an isolated figure label)
        if cw > max(95, int(w * 0.085)) and ch < max(52, int(h * 0.032)) and (cw / float(ch)) > 3.2:
            kept_chars[y:y + ch, x:x + cw] = 0
            detected_text_boxes.append((x, y, x + cw, y + ch))

    cleaned = cv2.bitwise_or(graphic_mask, kept_chars)
    return cleaned, detected_text_boxes


def box_intersects_any(box, blockers):
    x1, y1, x2, y2 = box
    for bx1, by1, bx2, by2 in blockers:
        if x1 < bx2 and x2 > bx1 and y1 < by2 and y2 > by1:
            return True
    return False


def merge_figure_boxes(boxes, prose_boxes, caption_items, img_w, img_h):
    """Merges split parts of the same diagram without crossing prose or column gutters."""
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
                    # Avoid merging across a prose line or across the full page width
                    if (candidate[2] - candidate[0]) < img_w * 0.85 and not box_intersects_any(candidate, prose_boxes):
                        ax1, ay1, ax2, ay2 = candidate
                        used[j] = True
                        changed = True

            new_list.append((ax1, ay1, ax2, ay2))
        merged = new_list

    # Caption-guided merge: combine separated halves sitting directly above the same caption
    if caption_items and len(merged) > 1:
        cap_groups = {}
        ungrouped = []
        for idx, box in enumerate(merged):
            x1, y1, x2, y2 = box
            matched_cap = None
            best_dist = int(img_h * 0.08)

            for c_idx, cap in enumerate(caption_items):
                cx1, cy1, cx2, cy2 = cap["bbox"]
                # Box must be above caption and horizontally near caption's column zone
                vert_dist = cy1 - y2
                if -12 <= vert_dist <= best_dist:
                    cap_cx = (cx1 + cx2) / 2.0
                    if (x1 - int(img_w * 0.12)) <= cap_cx <= (x2 + int(img_w * 0.12)):
                        between_box = (min(x1, cx1), y2, max(x2, cx2), cy1)
                        # Ensure no prose line separates this box from the caption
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
            gx1 = min(b[0] for b in group)
            gy1 = min(b[1] for b in group)
            gx2 = max(b[2] for b in group)
            gy2 = max(b[3] for b in group)
            final_boxes.append((gx1, gy1, gx2, gy2))
        merged = final_boxes

    return merged


def match_caption(box, caption_items, img_w, img_h):
    """Finds the closest Figure caption directly underneath a cropped figure."""
    x1, y1, x2, y2 = box
    best_label = None
    best_dist = int(img_h * 0.075)

    for cap in caption_items:
        cx1, cy1, cx2, cy2 = cap["bbox"]
        vert_dist = cy1 - y2
        if -15 <= vert_dist <= best_dist:
            horiz_overlap = min(x2 + int(img_w * 0.06), cx2) - max(x1 - int(img_w * 0.06), cx1)
            if horiz_overlap > 0:
                best_dist = vert_dist
                best_label = cap["text"]
    return best_label


def detect_figures_on_image(img, prose_boxes=None, caption_items=None):
    """Detects and crops only figure regions from a BGR page image."""
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ink = build_ink_mask(gray)

    prose_boxes = list(prose_boxes or [])
    caption_items = list(caption_items or [])

    # 1. Mask out known PDF prose & caption lines on the working copy
    working = ink.copy()
    for px0, py0, px1, py1 in prose_boxes:
        pad = 3
        working[max(0, py0 - pad):min(h, py1 + pad), max(0, px0 - pad):min(w, px1 + pad)] = 0

    # 2. Suppress any remaining visual text lines (handles raw scans & uploaded images)
    working, visual_text_boxes = suppress_visual_text_lines(working)
    all_prose = prose_boxes + visual_text_boxes

    # 3. Group nearby diagram strokes and internal labels
    kx = max(12, int(w * 0.016))
    ky = max(10, int(h * 0.009))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky))
    grouped = cv2.dilate(working, kernel, iterations=1)
    contours, _ = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    raw_boxes = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        # Keep medium-to-large candidates before merging split parts
        if cw >= max(24, int(w * 0.018)) and ch >= max(24, int(h * 0.012)):
            raw_boxes.append((x, y, x + cw, y + ch))

    merged_boxes = merge_figure_boxes(raw_boxes, all_prose, caption_items, w, h)

    # 4. Validate boxes and crop from the clean original image
    min_w = max(55, int(w * 0.04))
    min_h = max(45, int(h * 0.025))
    graphic_min_dim = max(28, int(w * 0.02))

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

        # Ensure region contains an actual drawing stroke (not just leftover tiny text)
        if caption is None:
            n_cc, _, cc_stats, _ = cv2.connectedComponentsWithStats(roi_work, connectivity=8)
            has_graphic = False
            for lbl in range(1, n_cc):
                cc_w = cc_stats[lbl, cv2.CC_STAT_WIDTH]
                cc_h = cc_stats[lbl, cv2.CC_STAT_HEIGHT]
                cc_area = cc_stats[lbl, cv2.CC_STAT_AREA]
                if max(cc_w, cc_h) >= graphic_min_dim and cc_area >= 90:
                    has_graphic = True
                    break
            if not has_graphic:
                continue

        # Tighten bounds to exact ink pixels inside working ROI, then add clean padding
        ys, xs = np.where(roi_work > 0)
        if len(xs) == 0:
            continue
        tx1 = x1 + int(xs.min())
        ty1 = y1 + int(ys.min())
        tx2 = x1 + int(xs.max()) + 1
        ty2 = y1 + int(ys.max()) + 1

        pad = 12
        cx1, cy1 = max(0, tx1 - pad), max(0, ty1 - pad)
        cx2, cy2 = min(w, tx2 + pad), min(h, ty2 + pad)

        # Avoid clipping neighboring prose text into the padding margin
        for px0, py0, px1, py1 in all_prose:
            if px1 > cx1 and px0 < cx2:
                if py1 <= ty1 and py1 > cy1:
                    cy1 = min(ty1, py1 + 2)
                if py0 >= ty2 and py0 < cy2:
                    cy2 = max(ty2, py0 - 2)

        crop = img[cy1:cy2, cx1:cx2]
        if crop.size == 0:
            continue

        success, buf = cv2.imencode(".png", crop)
        if success:
            valid_entries.append({
                "bbox": (cx1, cy1, cx2, cy2),
                "caption": caption,
                "png_bytes": buf.tobytes(),
            })

    # Sort in two-column reading order (left column top-to-bottom, then right column)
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


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        if "input_file" not in request.files or request.files["input_file"].filename == "":
            return render_template_string(HTML_TEMPLATE, error="Please select a PDF or image file.", preview_figures=None)

        file = request.files["input_file"]
        output_mode = request.form.get("output_mode", "preview")
        page_range_str = request.form.get("page_range", "")
        ext = os.path.splitext(file.filename)[1].lower()

        if ext != ".pdf" and ext not in ALLOWED_IMAGE_EXTS:
            return render_template_string(
                HTML_TEMPLATE,
                error="Unsupported file type. Upload a PDF, PNG, JPG, WEBP, or BMP.",
                preview_figures=None,
            )

        job_id = str(uuid.uuid4())
        temp_in_path = f"/tmp/{job_id}{ext}"
        temp_out_path = f"/tmp/{job_id}_out"

        @after_this_request
        def cleanup(response):
            for path in (temp_in_path, temp_out_path):
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            return response

        zip_file = None
        try:
            file.save(temp_in_path)
            file_size = os.path.getsize(temp_in_path)

            if file_size > 10 * 1024 * 1024:
                output_mode = "zip"

            if output_mode == "zip":
                zip_file = zipfile.ZipFile(temp_out_path, "w", zipfile.ZIP_DEFLATED)

            extracted_pages = []
            preview_figures = []
            total_pages = 0

            if ext == ".pdf":
                doc = fitz.open(temp_in_path)
                total_pages = len(doc)
                target_pages = parse_page_range(page_range_str, total_pages)

                for page_num in target_pages:
                    page = doc[page_num]
                    pix = page.get_pixmap(dpi=RENDER_DPI, alpha=False)
                    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
                    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                    del pix, rgb

                    prose_boxes, caption_items = extract_pdf_text_regions(page, bgr.shape[1], bgr.shape[0])
                    figs = detect_figures_on_image(bgr, prose_boxes, caption_items)
                    del bgr

                    page_figures = []
                    for idx, fig in enumerate(figs, start=1):
                        label = fig["caption"] or f"fig_{idx}"
                        safe_label = sanitize_filename(label)
                        filename = f"page{page_num + 1}_{safe_label}.png"
                        png_bytes = fig["png_bytes"]

                        if output_mode == "zip":
                            zip_file.writestr(f"figures/{filename}", png_bytes)
                            page_figures.append({
                                "figure_id": f"fig_{idx}",
                                "label": label,
                                "bbox": list(fig["bbox"]),
                                "file_path": f"figures/{filename}",
                            })
                        else:
                            b64_str = base64.b64encode(png_bytes).decode("utf-8")
                            data_uri = f"data:image/png;base64,{b64_str}"
                            page_figures.append({
                                "figure_id": f"fig_{idx}",
                                "label": label,
                                "bbox": list(fig["bbox"]),
                                "data_uri": data_uri,
                            })
                            if output_mode == "preview":
                                preview_figures.append({
                                    "page": page_num + 1,
                                    "label": label,
                                    "data_uri": data_uri,
                                })

                    extracted_pages.append({"page": page_num + 1, "figures": page_figures})
                    gc.collect()

                doc.close()

            else:
                total_pages = 1
                bgr = cv2.imread(temp_in_path)
                if bgr is None:
                    raise ValueError("Could not read the uploaded image.")

                figs = detect_figures_on_image(bgr)
                page_figures = []
                for idx, fig in enumerate(figs, start=1):
                    label = fig["caption"] or f"fig_{idx}"
                    filename = f"image_fig{idx}.png"
                    png_bytes = fig["png_bytes"]

                    if output_mode == "zip":
                        zip_file.writestr(f"figures/{filename}", png_bytes)
                        page_figures.append({
                            "figure_id": f"fig_{idx}",
                            "label": label,
                            "bbox": list(fig["bbox"]),
                            "file_path": f"figures/{filename}",
                        })
                    else:
                        b64_str = base64.b64encode(png_bytes).decode("utf-8")
                        data_uri = f"data:image/png;base64,{b64_str}"
                        page_figures.append({
                            "figure_id": f"fig_{idx}",
                            "label": label,
                            "bbox": list(fig["bbox"]),
                            "data_uri": data_uri,
                        })
                        if output_mode == "preview":
                            preview_figures.append({
                                "page": 1,
                                "label": label,
                                "data_uri": data_uri,
                            })

                extracted_pages.append({"page": 1, "figures": page_figures})

            if output_mode == "preview":
                return render_template_string(HTML_TEMPLATE, error=None, preview_figures=preview_figures)

            result_payload = {"total_pages": total_pages, "data": extracted_pages}

            if output_mode == "json":
                with open(temp_out_path, "w", encoding="utf-8") as jf:
                    json.dump(result_payload, jf, indent=2, ensure_ascii=False)
                return send_file(
                    temp_out_path,
                    mimetype="application/json",
                    as_attachment=True,
                    download_name="figures_data.json",
                )

            zip_file.writestr("figures.json", json.dumps(result_payload, indent=2, ensure_ascii=False))
            zip_file.close()
            zip_file = None
            return send_file(
                temp_out_path,
                mimetype="application/zip",
                as_attachment=True,
                download_name="extracted_figures.zip",
            )

        except Exception as e:
            if zip_file is not None:
                zip_file.close()
            return render_template_string(HTML_TEMPLATE, error=f"Error processing file: {str(e)}", preview_figures=None)

    return render_template_string(HTML_TEMPLATE, error=None, preview_figures=None)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
