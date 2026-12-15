import io
import os
import json
import threading
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]
_creds_lock = threading.Lock()
_cached_creds = None


def _get_credentials():
    """
    Supports two Google Drive auth modes:
      1. OAuth2 Refresh Token (recommended for personal Gmail Google Drive)
      2. Service Account JSON (for Google Workspace Shared Drives)
    """
    global _cached_creds
    with _creds_lock:
        if _cached_creds is not None:
            if getattr(_cached_creds, "expired", False) and getattr(_cached_creds, "refresh_token", None):
                _cached_creds.refresh(Request())
            return _cached_creds

        client_id = os.environ.get("GOOGLE_DRIVE_CLIENT_ID")
        client_secret = os.environ.get("GOOGLE_DRIVE_CLIENT_SECRET")
        refresh_token = os.environ.get("GOOGLE_DRIVE_REFRESH_TOKEN")

        if client_id and client_secret and refresh_token:
            creds = Credentials(
                token=None,
                refresh_token=refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=client_id,
                client_secret=client_secret,
                scopes=DRIVE_SCOPES,
            )
            creds.refresh(Request())
            _cached_creds = creds
            return _cached_creds

        sa_raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if sa_raw:
            info = json.loads(sa_raw)
            creds = service_account.Credentials.from_service_account_info(info, scopes=DRIVE_SCOPES)
            _cached_creds = creds
            return _cached_creds

        raise RuntimeError(
            "Google Drive credentials are not configured. Set GOOGLE_DRIVE_CLIENT_ID / "
            "GOOGLE_DRIVE_CLIENT_SECRET / GOOGLE_DRIVE_REFRESH_TOKEN or GOOGLE_SERVICE_ACCOUNT_JSON."
        )


def _build_service():
    creds = _get_credentials()
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def create_job_folder(job_id):
    parent_id = os.environ.get("GOOGLE_DRIVE_PARENT_FOLDER_ID")
    service = _build_service()
    metadata = {
        "name": f"sse_job_{job_id}",
        "mimeType": "application/vnd.google-apps.folder",
    }
    if parent_id:
        metadata["parents"] = [parent_id]

    folder = (
        service.files()
        .create(body=metadata, fields="id", supportsAllDrives=True)
        .execute()
    )
    return folder["id"]


def upload_png_bytes(folder_id, filename, png_bytes):
    service = _build_service()
    media = MediaIoBaseUpload(io.BytesIO(png_bytes), mimetype="image/png", resumable=False)
    metadata = {
        "name": filename,
        "parents": [folder_id],
    }
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id, name, size", supportsAllDrives=True)
        .execute()
    )
    return created["id"]


def download_file_bytes(file_id):
    service = _build_service()
    req = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()


def delete_folder_permanently(folder_id):
    """Permanently deletes a job folder and all files inside it from Google Drive."""
    if not folder_id:
        return
    service = _build_service()
    try:
        service.files().delete(fileId=folder_id, supportsAllDrives=True).execute()
    except Exception as exc:
        # Ignore 404 (already deleted)
        if "404" not in str(exc):
            raise
