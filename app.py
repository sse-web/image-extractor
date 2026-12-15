import io
import re
import json
import base64
import zipfile
import fitz  # PyMuPDF
from flask import Flask, request, send_file, render_template_string

app = Flask(__name__)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Question & Figure Extractor</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: system-ui, sans-serif; max-width: 540px; margin: 50px auto; padding: 20px; }
        .box { border: 2px dashed #ccc; padding: 30px; border-radius: 10px; background: #fafafa; }
        input[type="file"] { margin: 15px 0; width: 100%; }
        .options { text-align: left; margin: 15px 0; background: #fff; padding: 15px; border-radius: 6px; border: 1px solid #e0e0e0; }
        .options label { display: block; margin-bottom: 10px; cursor: pointer; }
        .options label:last-child { margin-bottom: 0; }
        button { width: 100%; background: #0066ff; color: white; border: none; padding: 12px 24px; border-radius: 6px; font-size: 16px; cursor: pointer; font-weight: bold; }
        button:hover { background: #0052cc; }
        .error { color: #d93025; margin-top: 15px; font-weight: bold; }
    </style>
</head>
<body>
    <h2>Question & Figure Extractor</h2>
    <p>Upload a question PDF to extract text, options, and figures.</p>
    <div class="box">
        <form method="POST" enctype="multipart/form-data">
            <input type="file" name="pdf_file" accept=".pdf" required>
            
            <div class="options">
                <strong>Output Format:</strong><br><br>
                <label>
                    <input type="radio" name="output_mode" value="json" checked>
                    <strong>JSON Only</strong> (Figures embedded as Base64 data strings)
                </label>
                <label>
                    <input type="radio" name="output_mode" value="zip">
                    <strong>ZIP Archive</strong> (JSON + Separate image files)
                </label>
            </div>

            <button type="submit">Extract & Download</button>
        </form>
        {% if error %}
            <p class="error">{{ error }}</p>
        {% endif %}
    </div>
</body>
</html>
"""

def parse_questions_from_text(text):
    """Splits page text into question text and options (A/B/C/D or 1/2/3/4)."""
    # Split blocks starting with Q1., 1., Q.1, etc.
    blocks = re.split(r'(?=\n\s*(?:Q\.?\s*\d+|\d+[\.\)]))', "\n" + text.strip())
    parsed_items = []

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        # Attempt to separate options like (A), A., a), (1)
        parts = re.split(r'(?=\n\s*(?:\([A-Da-d1-4]\)|[A-Da-d1-4][\.\)]))', block)
        q_text = parts[0].strip()
        opts = [p.strip() for p in parts[1:] if p.strip()]

        parsed_items.append({
            "question": q_text,
            "options": opts
        })

    return parsed_items if parsed_items else [{"question": text.strip(), "options": []}]


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        if "pdf_file" not in request.files:
            return render_template_string(HTML_TEMPLATE, error="No file uploaded.")
        
        file = request.files["pdf_file"]
        output_mode = request.form.get("output_mode", "json")

        if file.filename == "":
            return render_template_string(HTML_TEMPLATE, error="Please select a PDF file.")

        try:
            pdf_bytes = file.read()
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            
            extracted_pages = []
            zip_buffer = io.BytesIO()
            zip_file = zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) if output_mode == "zip" else None

            for page_num in range(len(doc)):
                page = doc[page_num]
                raw_text = page.get_text("text")
                questions = parse_questions_from_text(raw_text)
                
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

            result_payload = {"total_pages": len(doc), "data": extracted_pages}

            if output_mode == "json":
                json_bytes = io.BytesIO(json.dumps(result_payload, indent=2, ensure_ascii=False).encode("utf-8"))
                json_bytes.seek(0)
                return send_file(
                    json_bytes,
                    mimetype="application/json",
                    as_attachment=True,
                    download_name="questions_data.json"
                )
            else:
                zip_file.writestr("questions.json", json.dumps(result_payload, indent=2, ensure_ascii=False))
                zip_file.close()
                zip_buffer.seek(0)
                return send_file(
                    zip_buffer,
                    mimetype="application/zip",
                    as_attachment=True,
                    download_name="questions_and_figures.zip"
                )

        except Exception as e:
            return render_template_string(HTML_TEMPLATE, error=f"Error processing PDF: {str(e)}")

    return render_template_string(HTML_TEMPLATE)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
