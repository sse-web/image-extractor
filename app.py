import io
import zipfile
import fitz  # PyMuPDF
from flask import Flask, request, send_file, render_template_string

app = Flask(__name__)

# Simple, clean HTML interface built right into the script
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>PDF Figure Extractor</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: system-ui, sans-serif; max-width: 500px; margin: 60px auto; padding: 20px; text-align: center; }
        .box { border: 2px dashed #ccc; padding: 30px; border-radius: 10px; background: #fafafa; }
        input[type="file"] { margin: 15px 0; }
        button { background: #0066ff; color: white; border: none; padding: 12px 24px; border-radius: 6px; font-size: 16px; cursor: pointer; }
        button:hover { background: #0052cc; }
        .error { color: #d93025; margin-top: 15px; font-weight: bold; }
    </style>
</head>
<body>
    <h2>PDF Question Figure Extractor</h2>
    <p>Upload a PDF to extract all embedded figures as a ZIP file.</p>
    <div class="box">
        <form method="POST" enctype="multipart/form-data">
            <input type="file" name="pdf_file" accept=".pdf" required><br>
            <button type="submit">Extract Figures</button>
        </form>
        {% if error %}
            <p class="error">{{ error }}</p>
        {% endif %}
    </div>
</body>
</html>
"""

@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        if "pdf_file" not in request.files:
            return render_template_string(HTML_TEMPLATE, error="No file uploaded.")
        
        file = request.files["pdf_file"]
        if file.filename == "":
            return render_template_string(HTML_TEMPLATE, error="Please select a PDF file.")

        try:
            # Read PDF directly from memory
            pdf_bytes = file.read()
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            
            # Create an in-memory ZIP file
            zip_buffer = io.BytesIO()
            image_count = 0

            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                for page_num in range(len(doc)):
                    page = doc[page_num]
                    image_list = page.get_images(full=True)
                    
                    for img_index, img in enumerate(image_list):
                        xref = img[0]
                        base_image = doc.extract_image(xref)
                        image_bytes = base_image["image"]
                        image_ext = base_image["ext"]
                        
                        image_count += 1
                        filename = f"page{page_num + 1}_fig{img_index + 1}.{image_ext}"
                        zip_file.writestr(filename, image_bytes)

            if image_count == 0:
                return render_template_string(
                    HTML_TEMPLATE, 
                    error="0 embedded images found. Your PDF likely uses vector drawings or scanned pages."
                )

            zip_buffer.seek(0)
            return send_file(
                zip_buffer,
                mimetype="application/zip",
                as_attachment=True,
                download_name="extracted_figures.zip"
            )

        except Exception as e:
            return render_template_string(HTML_TEMPLATE, error=f"Error processing PDF: {str(e)}")

    return render_template_string(HTML_TEMPLATE)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
  
