import os
import re
import json
import time
import random
import base64
import cv2
import numpy as np
import requests
from requests.adapters import HTTPAdapter

GEMINI_MODEL_DEFAULT = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_DEFAULT = "gemini-3.5-flash,gemini-2.5-flash-lite"
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}

# Reuse persistent HTTPS connections across pages to eliminate TLS handshake overhead
_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)

EXTRACTION_PROMPT = """You are a high-precision academic textbook & question-paper extractor.
Analyze the provided single page image and return ONLY a valid JSON object matching this exact schema:
{
  "markdown": "string",
  "figures": [
    {
      "id": "fig_1",
      "label": "Figure 19-W2",
      "box_2d": [ymin, xmin, ymax, xmax]
    }
  ]
}

STRICT RULES:
1. TEXT -> MARKDOWN:
   - Extract all readable questions, solutions, paragraphs, headings, sub-parts (a), (b), options, and lists in natural reading order (handle two-column pages left column first, then right column).
   - Ignore running page headers, footers, page numbers, QR codes, decorative corner art, and diagonal watermarks (e.g., "NCERT not to be republished").
2. MATH & CALCULATIONS -> LATEX:
   - Convert ALL mathematical expressions, equations, fractions, vectors, units with exponents, and derivations into clean LaTeX: use $...$ for inline math and $$...$$ for display/block equations.
   - NEVER include pure equations, derivations, fractions, or text lines inside "figures". Equations MUST be written in LaTeX inside "markdown", NOT cropped as figures!
3. REAL DIAGRAMS / ILLUSTRATIONS ONLY -> "figures":
   - Include ONLY genuine visual diagrams, ray diagrams, circuits, graphs, biological illustrations, geometric figures, or scientific drawings.
   - Do NOT include QR codes, page headers, chapter titles, boxed text paragraphs, or pure equation blocks.
   - For each real figure, provide tight normalized coordinates "box_2d": [ymin, xmin, ymax, xmax] on a 0 to 1000 scale covering the complete diagram AND its own internal labels/dimension markers/arrows, while EXCLUDING surrounding body prose, "Solution :" headings, or unrelated equations above/below the diagram.
   - Assign sequential ids ("fig_1", "fig_2", ...) and put a standalone placeholder line [[FIG_1]], [[FIG_2]], etc. inside "markdown" at the exact location where each figure belongs.
   - Set "label" to the figure caption if printed (e.g. "Figure 19-W2", "Figure 2.1(a)"), otherwise a short descriptive name (e.g. "fig_1").
   - If the page has NO real figures, return "figures": [].
"""


def _strip_json_fences(raw_text):
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_gemini_json(raw_text):
    cleaned = _strip_json_fences(raw_text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start:end + 1])
        raise


def _prepare_vision_jpeg(bgr, max_width=1280):
    """Downscales vision copy to 1280px wide for fast inference while keeping full-res bgr for cropping."""
    h, w = bgr.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        resized = cv2.resize(bgr, (max_width, max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    else:
        resized = bgr
    ok, buf = cv2.imencode(".jpg", resized, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise RuntimeError("Failed to encode page image for vision analysis.")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _snap_crop_tight(bgr, box_2d):
    h, w = bgr.shape[:2]
    if not isinstance(box_2d, (list, tuple)) or len(box_2d) != 4:
        return None

    ymin, xmin, ymax, xmax = [float(v) for v in box_2d]
    ymin, ymax = sorted((max(0.0, min(1000.0, ymin)), max(0.0, min(1000.0, ymax))))
    xmin, xmax = sorted((max(0.0, min(1000.0, xmin)), max(0.0, min(1000.0, xmax))))

    x1 = int(round(xmin * w / 1000.0))
    y1 = int(round(ymin * h / 1000.0))
    x2 = int(round(xmax * w / 1000.0))
    y2 = int(round(ymax * h / 1000.0))

    if (x2 - x1) < 24 or (y2 - y1) < 24:
        return None

    pad_in_x = max(4, int(round(w * 0.010)))
    pad_in_y = max(4, int(round(h * 0.008)))
    rx1 = max(0, x1 - pad_in_x)
    ry1 = max(0, y1 - pad_in_y)
    rx2 = min(w, x2 + pad_in_x)
    ry2 = min(h, y2 + pad_in_y)

    roi = bgr[ry1:ry2, rx1:rx2]
    if roi.size == 0:
        return None

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    content = (gray < 235) | (hsv[:, :, 1] > 28)

    ys, xs = np.where(content)
    if len(xs) > 20:
        out_pad = max(8, int(round(min(w, h) * 0.006)))
        tx1 = max(0, rx1 + int(xs.min()) - out_pad)
        ty1 = max(0, ry1 + int(ys.min()) - out_pad)
        tx2 = min(w, rx1 + int(xs.max()) + 1 + out_pad)
        ty2 = min(h, ry1 + int(ys.max()) + 1 + out_pad)
    else:
        tx1, ty1, tx2, ty2 = x1, y1, x2, y2

    crop = bgr[ty1:ty2, tx1:tx2]
    if crop.size == 0 or crop.shape[0] < 20 or crop.shape[1] < 20:
        return None

    return crop, [tx1, ty1, tx2, ty2]


def encode_png(bgr, enhance=True):
    img = bgr
    if enhance:
        blur = cv2.GaussianBlur(img, (0, 0), sigmaX=1.0)
        img = cv2.addWeighted(img, 1.35, blur, -0.35, 0)
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise RuntimeError("Failed to encode cropped figure PNG.")
    return buf.tobytes()


def encode_preview_thumb(bgr, max_width=380):
    h, w = bgr.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        thumb = cv2.resize(bgr, (max_width, max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    else:
        thumb = bgr
    ok, buf = cv2.imencode(".jpg", thumb, [cv2.IMWRITE_JPEG_QUALITY, 75])
    if not ok:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def sanitize_filename(name):
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(name or "")).strip("_")
    return cleaned[:48] or "figure"


def _get_candidate_models():
    primary_raw = (os.environ.get("GEMINI_MODEL") or GEMINI_MODEL_DEFAULT).strip() or GEMINI_MODEL_DEFAULT
    fallbacks_raw = os.environ.get("GEMINI_FALLBACK_MODELS", GEMINI_FALLBACK_DEFAULT)

    models = []
    for raw in [primary_raw, *fallbacks_raw.split(",")]:
        cleaned = re.sub(r"^models/", "", raw.strip())
        if cleaned and cleaned not in models:
            models.append(cleaned)
    return models


def _build_generation_config_for_model(model):
    """Configures lowest-latency thinking & media resolution per Gemini model generation."""
    cfg = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
        "mediaResolution": "MEDIUM",
    }
    lower = model.lower()
    if lower.startswith("gemini-3"):
        cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
    elif lower.startswith("gemini-2.5"):
        cfg["thinkingConfig"] = {"thinkingBudget": 0}
    return cfg


def _call_gemini_with_retry(api_key, contents, max_retries_per_model=2):
    models = _get_candidate_models()
    last_error = "Gemini Vision request failed."

    for model_idx, model in enumerate(models):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": contents,
            "generationConfig": _build_generation_config_for_model(model),
        }

        for attempt in range(max_retries_per_model):
            try:
                resp = _HTTP_SESSION.post(
                    url,
                    params={"key": api_key},
                    json=payload,
                    timeout=75,
                )
            except requests.RequestException as exc:
                last_error = f"Network timeout/error calling {model}: {exc}"
                if attempt < max_retries_per_model - 1:
                    time.sleep(0.8 * (2 ** attempt) + random.uniform(0.1, 0.4))
                    continue
                break

            if resp.status_code < 400:
                return resp.json()

            last_error = f"Gemini Vision API error ({resp.status_code}) on {model}: {resp.text[:350]}"

            if resp.status_code == 404 and model_idx < len(models) - 1:
                break

            if resp.status_code in TRANSIENT_STATUS_CODES:
                if attempt < max_retries_per_model - 1:
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        delay = min(8.0, max(0.8, float(retry_after)))
                    else:
                        delay = (0.8 * (2 ** attempt)) + random.uniform(0.15, 0.5)
                    time.sleep(delay)
                    continue
                break

            raise RuntimeError(last_error)

    raise RuntimeError(last_error)


def analyze_page_image(image_bytes, page_number, enhance=True):
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set on the Python server.")

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        raise ValueError("Could not decode uploaded page image.")

    vision_b64 = _prepare_vision_jpeg(bgr)

    contents = [
        {
            "parts": [
                {"text": EXTRACTION_PROMPT},
                {
                    "inline_data": {
                        "mime_type": "image/jpeg",
                        "data": vision_b64,
                    }
                },
            ]
        }
    ]

    body = _call_gemini_with_retry(api_key, contents, max_retries_per_model=2)
    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError("Vision model returned no candidates for this page.")

    parts = candidates[0].get("content", {}).get("parts") or []
    raw_text = "".join(p.get("text", "") for p in parts)
    parsed = _parse_gemini_json(raw_text)

    markdown = str(parsed.get("markdown") or "").strip()
    raw_figures = parsed.get("figures") or []

    cropped_figures = []
    for idx, item in enumerate(raw_figures, start=1):
        if not isinstance(item, dict):
            continue
        snapped = _snap_crop_tight(bgr, item.get("box_2d"))
        if snapped is None:
            continue

        crop_bgr, pixel_bbox = snapped
        fig_id = str(item.get("id") or f"fig_{idx}").strip()
        label = str(item.get("label") or f"Figure {page_number}-{idx}").strip()
        safe_label = sanitize_filename(label)
        filename = f"page{page_number}_{idx}_{safe_label}.png"

        png_bytes = encode_png(crop_bgr, enhance=enhance)
        thumb_uri = encode_preview_thumb(crop_bgr)

        md_img = f"\n\n![{label}](figures/{filename})\n\n"
        placeholder_re = re.compile(rf"\[\[\s*(?:FIG_{idx}|{re.escape(fig_id)})\s*\]\]", re.IGNORECASE)
        if placeholder_re.search(markdown):
            markdown = placeholder_re.sub(md_img, markdown, count=1)
        else:
            markdown = (markdown + md_img).strip()

        cropped_figures.append({
            "figure_id": f"fig_{idx}",
            "label": label,
            "filename": filename,
            "bbox": pixel_bbox,
            "png_bytes": png_bytes,
            "preview_data_uri": thumb_uri,
        })

    markdown = re.sub(r"\[\[\s*FIG_\d+\s*\]\]", "", markdown, flags=re.IGNORECASE)
    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()

    return {
        "markdown": markdown,
        "figures": cropped_figures,
    }
