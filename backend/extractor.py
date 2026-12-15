import os
import re
import json
import time
import random
import base64
import threading
import cv2
import numpy as np
import requests
from requests.adapters import HTTPAdapter

GEMINI_MODEL_DEFAULT = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_DEFAULT = "gemini-3.5-flash,gemini-2.5-flash-lite"
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)

_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None


def _get_rapid_ocr():
    """Lazy-loads RapidOCR ONNX engine once on CPU for scanned pages without embedded PDF text."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
                try:
                    from rapidocr import RapidOCR
                    _OCR_ENGINE = ("v3", RapidOCR())
                except ImportError:
                    from rapidocr_onnxruntime import RapidOCR as LegacyRapidOCR
                    _OCR_ENGINE = ("legacy", LegacyRapidOCR())
    return _OCR_ENGINE


UNICODE_TO_LATEX = {
    "α": r"\alpha",
    "β": r"\beta",
    "γ": r"\gamma",
    "Γ": r"\Gamma",
    "δ": r"\delta",
    "Δ": r"\Delta",
    "ε": r"\varepsilon",
    "ϵ": r"\epsilon",
    "ζ": r"\zeta",
    "η": r"\eta",
    "θ": r"\theta",
    "Θ": r"\Theta",
    "ι": r"\iota",
    "κ": r"\kappa",
    "λ": r"\lambda",
    "Λ": r"\Lambda",
    "μ": r"\mu",
    "ν": r"\nu",
    "ξ": r"\xi",
    "π": r"\pi",
    "Π": r"\Pi",
    "ρ": r"\rho",
    "σ": r"\sigma",
    "Σ": r"\Sigma",
    "τ": r"\tau",
    "υ": r"\upsilon",
    "φ": r"\phi",
    "ϕ": r"\varphi",
    "Φ": r"\Phi",
    "χ": r"\chi",
    "ψ": r"\psi",
    "Ψ": r"\Psi",
    "ω": r"\omega",
    "Ω": r"\Omega",
    "×": r"\times",
    "÷": r"\div",
    "±": r"\pm",
    "∓": r"\mp",
    "·": r"\cdot",
    "≤": r"\le",
    "≥": r"\ge",
    "≠": r"\neq",
    "≈": r"\approx",
    "≡": r"\equiv",
    "∝": r"\propto",
    "∞": r"\infty",
    "∫": r"\int",
    "∮": r"\oint",
    "∑": r"\sum",
    "∏": r"\prod",
    "∂": r"\partial",
    "∇": r"\nabla",
    "→": r"\rightarrow",
    "←": r"\leftarrow",
    "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow",
    "°": r"^{\circ}",
    "∠": r"\angle",
    "⊥": r"\perp",
    "∥": r"\parallel",
    "∈": r"\in",
    "∉": r"\notin",
    "⊂": r"\subset",
    "∪": r"\cup",
    "∩": r"\cap",
    "∀": r"\forall",
    "∃": r"\exists",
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
}

LATEX_CMD_RE = re.compile(
    r"\\(?:frac|sqrt|alpha|beta|gamma|Gamma|delta|Delta|varepsilon|epsilon|zeta|eta|theta|Theta|"
    r"iota|kappa|lambda|Lambda|mu|nu|xi|pi|Pi|rho|sigma|Sigma|tau|upsilon|phi|varphi|Phi|chi|psi|Psi|"
    r"omega|Omega|times|div|pm|mp|cdot|le|ge|neq|approx|equiv|propto|infty|int|oint|sum|prod|partial|"
    r"nabla|rightarrow|leftarrow|leftrightarrow|Rightarrow|Leftrightarrow|circ|angle|perp|parallel|"
    r"sin|cos|tan|cot|sec|csc|log|ln|lim|vec|hat|bar|text)"
)

COMMON_ENGLISH_SHORT = {
    "a", "an", "as", "at", "be", "by", "do", "go", "he", "if", "in", "is", "it",
    "me", "my", "no", "of", "on", "or", "so", "to", "up", "us", "we",
    "all", "and", "any", "are", "but", "can", "did", "for", "get", "had", "has",
    "her", "him", "his", "how", "its", "let", "may", "new", "not", "now", "off",
    "old", "one", "our", "out", "own", "per", "put", "say", "see", "set", "she",
    "the", "too", "two", "use", "was", "way", "who", "why", "you",
}

PHYSICS_UNITS = {
    "N", "J", "W", "V", "A", "C", "F", "H", "T", "Pa", "Hz", "eV", "MeV", "GeV",
    "m", "cm", "mm", "km", "nm", "kg", "g", "mg", "s", "ms", "min", "hr", "K", "mol", "rad",
}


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


# ==============================================================================
# LATEX NORMALIZATION & POST-PROCESSING (JEE + H.C. VERMA PHYSICS/MATH)
# ==============================================================================
def _replace_unicode_math(text):
    out = text
    for ch, cmd in UNICODE_TO_LATEX.items():
        if ch in out:
            if cmd.startswith("\\"):
                out = out.replace(ch, f" {cmd} ")
            else:
                out = out.replace(ch, cmd)
    out = re.sub(r"\^\{([^{}]+)\}\s*\^\{([^{}]+)\}", r"^{\1\2}", out)
    out = re.sub(r"_\{([^{}]+)\}\s*_\{([^{}]+)\}", r"_{\1\2}", out)
    out = re.sub(r"√\s*\(([^()]+)\)", r"\\sqrt{\1}", out)
    out = re.sub(r"√\s*([A-Za-z0-9\\_{}^]+)", r"\\sqrt{\1}", out)
    return out


def _prepare_math_symbols(text):
    s = _replace_unicode_math(text)
    s = re.sub(r"([A-Za-z0-9\)\]\}])\^([\-+]?[A-Za-z0-9]+)", r"\1^{\2}", s)
    s = re.sub(r"([A-Za-z\)\]\}])_([A-Za-z0-9]+)", r"\1_{\2}", s)
    s = re.sub(
        r"\b(sin|cos|tan|cot|sec|csc|log|ln)\s*(\^\{[^{}]+\})?\s*([θθαβγφωA-Za-z0-9\\\(])",
        lambda m: f"\\{m.group(1)}{m.group(2) or ''} {m.group(3)}",
        s,
    )
    s = re.sub(
        r"(?<![A-Za-z0-9_:/])([A-Za-z0-9\\\{\}\^\*]+)\s*/\s*([A-Za-z0-9\\\{\}\^\*]+)(?![A-Za-z0-9_:/])",
        lambda m: (
            f"\\frac{{{m.group(1)}}}{{{m.group(2)}}}"
            if (
                re.search(r"[\^_\\0-9]", m.group(1) + m.group(2))
                and m.group(1).lower() not in {"and", "or", "a", "an", "the", "m"}
            )
            else m.group(0)
        ),
        s,
    )
    return re.sub(r"\s+", " ", s).strip()


def _format_mcq_option(prefix, body):
    """Formats JEE multiple-choice option bodies (e.g. (a) 2mg, (b) \\frac{mg}{2}) cleanly in LaTeX."""
    cleaned = _prepare_math_symbols(body)
    stripped_cmds = re.sub(LATEX_CMD_RE, "", cleaned)
    english_words = [
        w for w in re.findall(r"\b[A-Za-z]{2,}\b", stripped_cmds)
        if w not in PHYSICS_UNITS
    ]
    # Pure prose option (e.g., "(a) both assertion and reason are true")
    if len(english_words) >= 2:
        return _wrap_prose_line_inline_math(f"{prefix}{cleaned}")

    # Wrap units like N, m/s, kg in \text{...} if attached to a math expression
    def unit_sub(m):
        return f"\\text{{ {m.group(1)}}}"

    math_body = re.sub(
        r"(?<=[0-9\}\)])\s+(" + "|".join(sorted(PHYSICS_UNITS, key=len, reverse=True)) + r")(?=$|[,.;:?!])",
        unit_sub,
        cleaned,
    )
    return f"{prefix}${math_body}$"


def _wrap_prose_line_inline_math(line):
    s = _prepare_math_symbols(line)

    # Check if entire line is a standalone equation (display math $$...$$)
    words = [
        w for w in re.findall(r"\b[A-Za-z]{3,}\b", re.sub(LATEX_CMD_RE, "", s))
        if w not in PHYSICS_UNITS
    ]
    has_math_signal = bool(
        LATEX_CMD_RE.search(s)
        or "^{" in s
        or "_{" in s
        or re.search(r"[A-Za-z0-9\}\)]\s*=\s*[A-Za-z0-9\\\{\(\-]", s)
    )

    if has_math_signal and len(words) == 0 and len(s) <= 150:
        return f"$$\n{s}\n$$"

    if not has_math_signal:
        return s

    tokens = s.split(" ")
    n = len(tokens)

    def tok_has_explicit_math(idx):
        t = tokens[idx].strip(",.;:?!()")
        if not t:
            return False
        if LATEX_CMD_RE.search(t) or "^{" in t or "_{" in t:
            return True
        if "=" in t or "+" in t or "±" in t or "<" in t or ">" in t:
            return True
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[A-Za-z]+", t):
            return True
        return False

    def is_math_tok(idx):
        raw = tokens[idx]
        t = raw.strip(",.;:?!()")
        if not t:
            return False
        if tok_has_explicit_math(idx):
            return True
        # Single-letter physics/math variable (v, x, F, m, R, g, t, u, a) adjacent to '=' or math token
        if re.fullmatch(r"[A-Za-z]", t) and t.lower() not in {"a", "i"}:
            prev_math = idx > 0 and tok_has_explicit_math(idx - 1)
            next_math = (idx + 1 < n) and tok_has_explicit_math(idx + 1)
            if prev_math or next_math:
                return True
        # Standalone numeric constant adjacent to math operator/variable
        if re.fullmatch(r"[\-+]?[0-9]+(?:\.[0-9]+)?", t):
            prev_math = idx > 0 and tok_has_explicit_math(idx - 1)
            next_math = (idx + 1 < n) and tok_has_explicit_math(idx + 1)
            if prev_math or next_math:
                return True
        # Physics unit right after a math token
        if t in PHYSICS_UNITS and idx > 0 and is_math_tok(idx - 1):
            return True
        return False

    out_parts = []
    math_buf = []

    def flush_math():
        if not math_buf:
            return
        expr = " ".join(math_buf).strip()
        trailing = ""
        m_trail = re.search(r"([,.;:?!]+)$", expr)
        if m_trail:
            trailing = m_trail.group(1)
            expr = expr[: -len(trailing)].strip()
        # Format trailing standalone unit nicely inside LaTeX
        expr = re.sub(
            r"(?<=[0-9\}\)])\s+(" + "|".join(sorted(PHYSICS_UNITS, key=len, reverse=True)) + r")$",
            lambda m: f"\\text{{ {m.group(1)}}}",
            expr,
        )
        if expr:
            out_parts.append(f"${expr}${trailing}")
        elif trailing:
            out_parts.append(trailing)
        math_buf.clear()

    for idx, tok in enumerate(tokens):
        if not tok:
            continue
        if is_math_tok(idx):
            math_buf.append(tok)
        else:
            flush_math()
            out_parts.append(tok)
    flush_math()

    result = " ".join(out_parts)
    result = re.sub(r"\s+([,.;:?!])", r"\1", result)
    return result.strip()


def normalize_markdown_to_latex(raw_markdown):
    """Ensures all math expressions in Non-AI extracted text are properly formatted in LaTeX."""
    if not raw_markdown:
        return ""
    out_lines = []
    in_display_block = False

    for raw_line in raw_markdown.splitlines():
        line = raw_line.strip()
        if line == "$$":
            in_display_block = not in_display_block
            out_lines.append("$$")
            continue
        if in_display_block:
            cleaned = _prepare_math_symbols(line)
            out_lines.append(cleaned)
            continue
        if not line:
            out_lines.append("")
            continue
        if "$" in line or line.startswith("#") or line.startswith("!["):
            out_lines.append(_replace_unicode_math(line))
            continue

        opt_match = re.match(r"^(\([a-dA-D1-4]\)\s*|[a-dA-D]\.\s*)(.+)$", line)
        if opt_match:
            out_lines.append(_format_mcq_option(opt_match.group(1), opt_match.group(2)))
        else:
            out_lines.append(_wrap_prose_line_inline_math(line))

    joined = "\n".join(out_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    return joined


# ==============================================================================
# ENGINE 1: FAST NON-AI EXTRACTION (OPENCV LAYOUT + EMBEDDED LATEX / RAPIDOCR)
# ==============================================================================
def _is_equation_block_not_diagram(ink_roi, w_page, h_page):
    """
    Distinguishes standalone display equations (with fraction bars / integral signs)
    from true diagrams/illustrations so equations stay as LaTeX rather than PNG crops.
    """
    bh, bw = ink_roi.shape[:2]
    if bh > h_page * 0.14 or bw > w_page * 0.65:
        return False

    num_c, _, stats, _ = cv2.connectedComponentsWithStats(ink_roi, connectivity=8)
    if num_c <= 2:
        return False

    glyph_blobs = 0
    large_graphic_blobs = 0
    for idx in range(1, num_c):
        _, _, cw, ch, _ = stats[idx]
        if cw < 2 or ch < 2:
            continue
        if ch <= max(5, int(round(h_page * 0.005))) and cw > ch * 2.5:
            continue
        if cw <= w_page * 0.038 and ch <= h_page * 0.038:
            glyph_blobs += 1
        else:
            large_graphic_blobs += 1

    return glyph_blobs >= 4 and large_graphic_blobs == 0


def _detect_figures_opencv(bgr):
    """
    Deterministic non-AI diagram & illustration detector using OpenCV connected
    components, morphological grouping, and equation-block filtering.
    """
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    ink = ((gray < 218) | (hsv[:, :, 1] > 35)).astype(np.uint8) * 255

    top_margin = int(round(h * 0.045))
    bot_margin = int(round(h * 0.955))
    ink[:top_margin, :] = 0
    ink[bot_margin:, :] = 0

    horiz_k_w = max(25, int(round(w * 0.022)))
    horiz_k_h = max(2, int(round(h * 0.002)))
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (horiz_k_w, horiz_k_h))
    text_bands = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, horiz_kernel)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(text_bands, connectivity=8)
    non_text_ink = ink.copy()

    for lbl in range(1, num_labels):
        x, y, bw, bh, _ = stats[lbl]
        if bw <= 0 or bh <= 0:
            continue
        aspect = bw / float(bh)
        if bh < h * 0.032 and aspect > 3.2:
            non_text_ink[labels == lbl] = 0
        elif bw < w * 0.015 and bh < h * 0.015:
            non_text_ink[labels == lbl] = 0

    group_kx = max(18, int(round(w * 0.018)))
    group_ky = max(18, int(round(h * 0.014)))
    group_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (group_kx, group_ky))
    grouped = cv2.morphologyEx(non_text_ink, cv2.MORPH_CLOSE, group_kernel)

    c_num, _, c_stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    min_w = w * 0.08
    min_h = h * 0.055
    max_w = w * 0.94
    max_h = h * 0.85

    raw_boxes = []
    for lbl in range(1, c_num):
        x, y, bw, bh, _ = c_stats[lbl]
        if bw < min_w or bh < min_h:
            continue
        if bw > max_w and bh > max_h:
            continue

        roi_ink = ink[y:y + bh, x:x + bw]
        fill_ratio = float(np.count_nonzero(roi_ink)) / float(bw * bh)
        if fill_ratio < 0.015 or fill_ratio > 0.78:
            continue

        if _is_equation_block_not_diagram(roi_ink, w, h):
            continue

        raw_boxes.append([x, y, x + bw, y + bh])

    pad_merge = max(12, int(round(min(w, h) * 0.012)))
    merged = True
    while merged and len(raw_boxes) > 1:
        merged = False
        next_boxes = []
        used = [False] * len(raw_boxes)
        for i in range(len(raw_boxes)):
            if used[i]:
                continue
            ax1, ay1, ax2, ay2 = raw_boxes[i]
            for j in range(i + 1, len(raw_boxes)):
                if used[j]:
                    continue
                bx1, by1, bx2, by2 = raw_boxes[j]
                if not (
                    ax2 + pad_merge < bx1
                    or bx2 + pad_merge < ax1
                    or ay2 + pad_merge < by1
                    or by2 + pad_merge < ay1
                ):
                    ax1 = min(ax1, bx1)
                    ay1 = min(ay1, by1)
                    ax2 = max(ax2, bx2)
                    ay2 = max(ay2, by2)
                    used[j] = True
                    merged = True
            used[i] = True
            next_boxes.append([ax1, ay1, ax2, ay2])
        raw_boxes = next_boxes

    raw_boxes.sort(key=lambda b: (b[1] // max(1, int(h * 0.08)), b[0]))

    results = []
    out_pad = max(10, int(round(min(w, h) * 0.008)))
    for x1, y1, x2, y2 in raw_boxes:
        roi = ink[y1:y2, x1:x2]
        ys, xs = np.where(roi > 0)
        if len(xs) < 40:
            continue
        tx1 = max(0, x1 + int(xs.min()) - out_pad)
        ty1 = max(0, y1 + int(ys.min()) - out_pad)
        tx2 = min(w, x1 + int(xs.max()) + 1 + out_pad)
        ty2 = min(h, y1 + int(ys.max()) + 1 + out_pad)
        if (tx2 - tx1) < min_w or (ty2 - ty1) < min_h:
            continue
        crop = bgr[ty1:ty2, tx1:tx2]
        if crop.size > 0:
            results.append((crop, [tx1, ty1, tx2, ty2]))

    return results


def _ocr_page_with_rapidocr(bgr):
    """Runs CPU ONNX RapidOCR when a scanned image/PDF has no embedded text layer."""
    h, w = bgr.shape[:2]
    max_w = 1600
    if w > max_w:
        scale = max_w / float(w)
        img = cv2.resize(bgr, (max_w, max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    else:
        img = bgr

    mode, ocr = _get_rapid_ocr()
    lines = []

    if mode == "v3":
        out = ocr(img)
        boxes = getattr(out, "boxes", None)
        txts = getattr(out, "txts", None)
        scores = getattr(out, "scores", None)
        if boxes is None or not txts:
            return ""
        for idx, (box, raw_t) in enumerate(zip(boxes, txts)):
            text = str(raw_t).strip()
            conf = float(scores[idx]) if scores is not None and idx < len(scores) else 1.0
            if not text or conf < 0.45:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            lines.append((min(ys), min(xs), text))
    else:
        res, _ = ocr(img)
        if not res:
            return ""
        for item in res:
            box, text, conf = item[0], str(item[1]).strip(), float(item[2])
            if not text or conf < 0.45:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            lines.append((min(ys), min(xs), text))

    lines.sort(key=lambda t: (int(t[0] // 18), t[1]))
    return "\n".join(t[2] for t in lines).strip()


def _extract_non_ai(bgr, page_number, enhance=True, embedded_text=""):
    """100% deterministic non-AI extraction with LaTeX reconstruction & OpenCV figure cropping."""
    raw_text = (embedded_text or "").strip()
    if not raw_text:
        raw_text = _ocr_page_with_rapidocr(bgr)

    markdown = normalize_markdown_to_latex(raw_text)

    captions = re.findall(
        r"(?:Figure|Fig\.?)\s*\d+(?:[\.\-]\d+[a-zA-Z0-9\(\)]*)?",
        markdown,
        flags=re.IGNORECASE,
    )

    detected = _detect_figures_opencv(bgr)
    cropped_figures = []

    for idx, (crop_bgr, pixel_bbox) in enumerate(detected, start=1):
        label = captions[idx - 1].strip() if (idx - 1) < len(captions) else f"Figure {page_number}-{idx}"
        safe_label = sanitize_filename(label)
        filename = f"page{page_number}_{idx}_{safe_label}.png"

        png_bytes = encode_png(crop_bgr, enhance=enhance)
        thumb_uri = encode_preview_thumb(crop_bgr)

        cropped_figures.append({
            "figure_id": f"fig_{idx}",
            "label": label,
            "filename": filename,
            "bbox": pixel_bbox,
            "png_bytes": png_bytes,
            "preview_data_uri": thumb_uri,
        })

    if cropped_figures:
        fig_links = "\n\n".join(
            f"![{f['label']}](figures/{f['filename']})" for f in cropped_figures
        )
        markdown = f"{markdown}\n\n{fig_links}".strip() if markdown else fig_links

    return {
        "markdown": markdown,
        "figures": cropped_figures,
    }


# ==============================================================================
# ENGINE 2: OPTIONAL GEMINI VISION AI (FIXED MEDIA_RESOLUTION_MEDIUM)
# ==============================================================================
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
    cfg = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
        "mediaResolution": "MEDIA_RESOLUTION_MEDIUM",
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


def _extract_gemini_ai(bgr, page_number, enhance=True):
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not set on Render. Switch Engine to 'Fast Non-AI' or add GEMINI_API_KEY."
        )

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


def analyze_page_image(image_bytes, page_number, enhance=True, engine="non_ai", embedded_text=""):
    """
    Dispatches page extraction to either:
      - 'non_ai' (default): Fast deterministic OpenCV layout + PDF LaTeX / RapidOCR (zero AI, ~0.2s/page)
      - 'ai': Gemini Vision AI for complex handwritten/scanned LaTeX derivations
    """
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        raise ValueError("Could not decode uploaded page image.")

    selected = (engine or "non_ai").strip().lower()
    if selected == "ai":
        return _extract_gemini_ai(bgr, page_number=page_number, enhance=enhance)
    return _extract_non_ai(bgr, page_number=page_number, enhance=enhance, embedded_text=embedded_text)
