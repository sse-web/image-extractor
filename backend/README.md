# SSE Doc Extractor — Python Flask Backend (Render)

## Features
- **Fast Non-AI Engine (Default):** Deterministic LaTeX normalization (`$...$` / `$$...$$`), `RapidOCR` ONNX CPU fallback for scanned documents, and `OpenCV` diagram cropping with equation-block filtering.
- **Optional Gemini Vision AI Engine:** Multi-model retry and failover (`gemini-3.5-flash-lite` -> `gemini-3.5-flash` -> `gemini-2.5-flash-lite`) with `MINIMAL` thinking and `MEDIA_RESOLUTION_MEDIUM`.
- **Per-User Google Drive Staging (`drive.file`):** Encrypted OAuth tokens in MongoDB, temporary `SSE_Extractor_Temp_<id>` folders per job, parallel figure uploads, and automatic permanent deletion after download or 30-minute TTL sweep.
- **SSE Accounts OAuth 2.1 + PKCE (`S256`):** Duplicate-callback deduplication, `Basic` -> `POST` token auth fallback, and IST daily page quota enforcement (100 pages/day; unlimited for `admin`, `owner`, `head`, `core_developer`).

## Run Locally
```bash
pip install -r requirements.txt
cp .env.example .env
python app.py
```

## Render Start Command
```bash
gunicorn --bind 0.0.0.0:$PORT --timeout 180 --workers 1 --threads 4 app:app
```
