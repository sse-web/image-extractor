import os
import re
import gc
import json
import uuid
import base64
import zipfile
import cv2
import numpy as np
import pytesseract
import fitz  # PyMuPDF
from PIL import Image
from flask import Flask, request, send_file, render_template_string, after_this_request

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 250 * 1024 * 1024  # 250 MB limit

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Question & Figure Extractor (PDF & Images)</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: system-ui, sans-serif; max-width: 560px; margin: 50px auto; padding: 20px; }
        .box { border: 2px dashed #ccc; padding: 30px; border-radius: 10px; background: #fafafa; }
        input[type="file"] { margin: 15px 0; width: 100%; }
        .options { text-align: left; margin: 15px 0; background: #fff; padding: 15px; border-radius: 6px; border: 1px solid #e0e0e0; }
        .options label { display: block; margin-bottom: 10px; cursor: pointer; }
        .options label:last-child { margin-bottom: 0; }
        button { width: 100%; background: #0066ff; color: white; border: none; padding: 12px 24px; border-radius: 6px; font-size: 16px; cursor: pointer; font-weight: bold; }
        button:hover { background: #0052cc; }
        .note { font-size: 13px; color: #555; margin-top: 12px; }
        .error { color: #d93025; margin-top: 15px; font-weight: bold; }
    </style>
</head>
<body>
    <h2>Question & Figure Extractor</h2>
    <p>Upload a <strong>PDF</strong> or a <strong>Question Image</strong> (PNG, JPG, WEBP) to extract text, options, and figures.</p>
    <div class="box">
        <form method="POST" enctype="multipart/form-data">
            <input type="file" name="input_file" accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp" required>
            
            <div class="options">
                <strong>Output Format:</strong><br><br>
                <label>
                    <input type="radio" name="output_mode" value="json" checked>
                    <strong>JSON Only</strong> (Figures embedded as Base64 data strings)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="zip">
                    <strong>ZIP Archive</strong> (JSON + Separate figure image files)
                </label>
            </div>

            <button type="submit">Extract Questions & Figures</button>
            <p class="note">Note: Files over 10 MB automatically download as a ZIP archive to protect server memory.</p>
        </form>
        {% if error %}
            <p class="error">{{ error }}</p>
        {% endif %}
    </div>
</body>
</html>
"""

def parse_questions_from_text(text):
    """Splits text into question text and options (A/B/C/D or 1/2/3/4)."""
    blocks = re.split(r'(?=\n\s*(?:Q\.?\s*\d+|\d+[\.\)]))', "\n" + text.strip())
    parsed_items = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        parts = re.split(r'(?=\n\s*(?:\([A-Da-d1-4]\)|[A-Da-d1-4][\.\)]))', block)
        parsed_items.append({
            "question": parts[0].strip(),
            "options": [p.strip() for p in parts[1:] if p.strip()]
        })
    return parsed_items if parsed_items else [{"question": text.strip(), "options": []}]


def extract_from_image(image_path):
    """Runs OCR for text/options and OpenCV contour detection to crop diagrams."""
    img = cv2.imread(image_path)
    if img is None:
        raise ValueError("Could not read the uploaded image.")

    h, w, _ = img.shape
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # 1. Extract text & options via Tesseract OCR
    ocr_text = pytesseract.image_to_string(gray)
    questions = parse_questions_from_text(ocr_text)

    # 2. Detect and crop non-text diagram regions using OpenCV
    _, thresh = cv2.threshold(gray, 240, 255, cv2.THRESH_BINARY_INV)
    # Connect diagram lines while keeping text lines separate
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    dilated = cv2.dilate(thresh, kernel, iterations=2)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    cropped_figures = []
    # Sort contours top-to-bottom
    contours = sorted(contours, key=lambda c: cv2.boundingRect(c)[1])

    for idx, cnt in enumerate(contours):
        x, y, cw, ch = cv2.boundingRect(cnt)
        area_ratio = (cw * ch) / float(w * h)
        aspect_ratio = cw / float(ch) if ch > 0 else 0

        # Filter out tiny noise, full-page borders, and single horizontal text lines
        if 0.015 < area_ratio < 0.75 and ch > 45 and cw > 45 and aspect_ratio < 8.0:
            # Verify region isn't purely dense text by checking connected components
            roi_thresh = thresh[y:y+ch, x:x+cw]
            num_labels, _ = cv2.connectedComponents(roi_thresh)
            if num_labels < 45:  # Diagrams have fewer disconnected strokes than paragraphs
                pad = 8
                x1, y1 = max(0, x - pad), max(0, y - pad)
                x2, y2 = min(w, x + cw + pad), min(h, y + ch + pad)
                crop = img[y1:y2, x1:x2]
                success, buf = cv2.imencode(".png", crop)
                if success:
                    cropped_figures.append(buf.tobytes())

    return questions, cropped_figures


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        if "input_file" not in request.files or request.files["input_file"].filename == "":
            return render_template_string(HTML_TEMPLATE, error="Please select a PDF or image file.")

        file = request.files["input_file"]
        output_mode = request.form.get("output_mode", "json")
        ext = os.path.splitext(file.filename)[1].lower()

        if ext != ".pdf" and ext not in ALLOWED_IMAGE_EXTS:
            return render_template_string(HTML_TEMPLATE, error="Unsupported file type. Upload a PDF, PNG, JPG, or WEBP.")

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

        try:
            file.save(temp_in_path)
            file_size = os.path.getsize(temp_in_path)

            # Force ZIP mode for files larger than 10 MB to prevent RAM crashes
            if file_size > 10 * 1024 * 1024:
                output_mode = "zip"

            extracted_pages = []
            zip_file = zipfile.ZipFile(temp_out_path, "w", zipfile.ZIP_DEFLATED) if output_mode == "zip" else None

            if ext == ".pdf":
                doc = fitz.open(temp_in_path)
                total_pages = len(doc)

                for page_num in range(total_pages):
                    page = doc[page_num]
                    questions = parse_questions_from_text(page.get_text("text"))
                    image_list = page.get_images(full=True)
                    figures = []

                    for img_index, img in enumerate(image_list):
                        xref = img[0]
                        base_image = doc.extract_image(xref)
                        image_bytes = base_image["image"]
                        image_ext = base_image["ext"]
                        filename = f"page{page_num + 1}_fig{img_index + 1}.{image_ext}"

                        if output_mode == "json":
                            b64_str = base64.b64encode(image_bytes).decode("utf-8")
                            figures.append({
                                "figure_id": f"fig_{img_index + 1}",
                                "data_uri": f"data:image/{image_ext};base64,{b64_str}"
                            })
                        else:
                            zip_file.writestr(f"figures/{filename}", image_bytes)
                            figures.append({
                                "figure_id": f"fig_{img_index + 1}",
                                "file_path": f"figures/{filename}"
                            })

                    extracted_pages.append({
                        "page": page_num + 1,
                        "questions": questions,
                        "figures": figures
                    })

                    if page_num % 20 == 0:
                        gc.collect()
                doc.close()

            else:
                # Process uploaded image file
                total_pages = 1
                questions, cropped_figs = extract_from_image(temp_in_path)
                figures = []

                for idx, fig_bytes in enumerate(cropped_figs):
                    filename = f"image_fig{idx + 1}.png"
                    if output_mode == "json":
                        b64_str = base64.b64encode(fig_bytes).decode("utf-8")
                        figures.append({
                            "figure_id": f"fig_{idx + 1}",
                            "data_uri": f"data:image/png;base64,{b64_str}"
                        })
                    else:
                        zip_file.writestr(f"figures/{filename}", fig_bytes)
                        figures.append({
                            "figure_id": f"fig_{idx + 1}",
                            "file_path": f"figures/{filename}"
                        })

                extracted_pages.append({
                    "page": 1,
                    "questions": questions,
                    "figures": figures
                })

            result_payload = {"total_pages": total_pages, "data": extracted_pages}

            if output_mode == "json":
                with open(temp_out_path, "w", encoding="utf-8") as jf:
                    json.dump(result_payload, jf, indent=2, ensure_ascii=False)
                return send_file(
                    temp_out_path,
                    mimetype="application/json",
                    as_attachment=True,
                    download_name="questions_data.json"
                )
            else:
                zip_file.writestr("questions.json", json.dumps(result_payload, indent=2, ensure_ascii=False))
                zip_file.close()
                return send_file(
                    temp_out_path,
                    mimetype="application/zip",
                    as_attachment=True,
                    download_name="questions_and_figures.zip"
                )

        except Exception as e:
            return render_template_string(HTML_TEMPLATE, error=f"Error processing file: {str(e)}")

    return render_template_string(HTML_TEMPLATE)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
