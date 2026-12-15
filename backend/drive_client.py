import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

from auth_quota import (
    get_user_drive_tokens,
    save_user_drive_tokens,
    update_user_drive_access_token,
    delete_user_drive_tokens,
)

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

_CREDS_LOCK = threading.Lock()
_CREDS_CACHE = {}  # user_id -> Credentials


def _get_google_client_config():
    client_id = (os.environ.get("GOOGLE_DRIVE_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("GOOGLE_DRIVE_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        raise RuntimeError(
            "Google Drive OAuth client credentials are not configured on the server "
            "(GOOGLE_DRIVE_CLIENT_ID / GOOGLE_DRIVE_CLIENT_SECRET)."
        )
    return client_id, client_secret


def invalidate_cached_user_creds(user_id):
    with _CREDS_LOCK:
        _CREDS_CACHE.pop(str(user_id), None)


def build_drive_auth_url(redirect_uri, state):
    client_id, _ = _get_google_client_config()
    params = urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    })
    return f"{GOOGLE_AUTH_URL}?{params}"


def exchange_and_store_drive_code(user_id, code, redirect_uri):
    client_id, client_secret = _get_google_client_config()
    resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        headers={"Accept": "application/json"},
        timeout=20,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Google Drive token exchange failed ({resp.status_code}): {resp.text[:300]}")

    data = resp.json()
    access_token = data.get("access_token")
    refresh_token = data.get("refresh_token")
    expires_in = int(data.get("expires_in") or 3500)
    if not access_token:
        raise RuntimeError("Google OAuth did not return an access token.")

    expiry_dt = datetime.now(timezone.utc) + timedelta(seconds=max(60, expires_in - 60))
    expiry_iso = expiry_dt.isoformat()

    drive_email = ""
    drive_name = "Google Drive"
    try:
        creds = Credentials(
            token=access_token,
            refresh_token=refresh_token,
            token_uri=GOOGLE_TOKEN_URL,
            client_id=client_id,
            client_secret=client_secret,
            scopes=[DRIVE_SCOPE],
        )
        service = build("drive", "v3", credentials=creds, cache_discovery=False)
        about = service.about().get(fields="user(emailAddress,displayName)").execute()
        uinfo = about.get("user") or {}
        drive_email = uinfo.get("emailAddress") or ""
        drive_name = uinfo.get("displayName") or drive_email or "Google Drive"
    except Exception:
        pass

    save_user_drive_tokens(
        user_id=user_id,
        access_token=access_token,
        refresh_token=refresh_token,
        expiry_iso=expiry_iso,
        drive_email=drive_email,
        drive_name=drive_name,
    )
    invalidate_cached_user_creds(user_id)


def _get_user_credentials(user_id):
    uid = str(user_id)
    with _CREDS_LOCK:
        cached = _CREDS_CACHE.get(uid)
        if cached is not None and cached.valid and not cached.expired:
            return cached

    token_record = get_user_drive_tokens(uid)
    if not token_record or not token_record.get("refresh_token"):
        raise PermissionError("Google Drive is not connected for your account.")

    client_id, client_secret = _get_google_client_config()
    expiry_naive_utc = None
    if token_record.get("expiry_iso"):
        try:
            dt = datetime.fromisoformat(token_record["expiry_iso"])
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            expiry_naive_utc = dt
        except ValueError:
            expiry_naive_utc = None

    creds = Credentials(
        token=token_record.get("access_token") or None,
        refresh_token=token_record["refresh_token"],
        token_uri=GOOGLE_TOKEN_URL,
        client_id=client_id,
        client_secret=client_secret,
        scopes=[DRIVE_SCOPE],
        expiry=expiry_naive_utc,
    )

    if not creds.valid or creds.expired:
        creds.refresh(Request())
        new_expiry_iso = (
            creds.expiry.replace(tzinfo=timezone.utc).isoformat()
            if creds.expiry
            else ""
        )
        update_user_drive_access_token(uid, creds.token, new_expiry_iso)

    with _CREDS_LOCK:
        _CREDS_CACHE[uid] = creds
    return creds


def _get_user_service(user_id):
    creds = _get_user_credentials(user_id)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def create_job_folder(user_id, job_id):
    """Creates a temporary staging folder inside the user's own Google Drive."""
    service = _get_user_service(user_id)
    folder_name = f"SSE_Extractor_Temp_{job_id[:8]}"
    metadata = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    folder = service.files().create(body=metadata, fields="id, name").execute()
    return folder["id"], folder.get("name") or folder_name


def upload_png_bytes(user_id, folder_id, filename, png_bytes, creds=None):
    active_creds = creds or _get_user_credentials(user_id)
    service = build("drive", "v3", credentials=active_creds, cache_discovery=False)
    media = MediaIoBaseUpload(io.BytesIO(png_bytes), mimetype="image/png", resumable=False)
    metadata = {
        "name": filename,
        "parents": [folder_id],
    }
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id")
        .execute()
    )
    return created["id"]


def upload_figures_parallel(user_id, folder_id, figures):
    """Uploads all cropped figures for a page concurrently to Google Drive."""
    if not figures:
        return []
    creds = _get_user_credentials(user_id)
    if len(figures) == 1:
        fid = upload_png_bytes(
            user_id, folder_id, figures[0]["filename"], figures[0]["png_bytes"], creds=creds
        )
        return [fid]

    workers = min(4, len(figures))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                upload_png_bytes,
                user_id,
                folder_id,
                fig["filename"],
                fig["png_bytes"],
                creds,
            )
            for fig in figures
        ]
        return [fut.result() for fut in futures]


def download_file_bytes(user_id, file_id):
    service = _get_user_service(user_id)
    req = service.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()


def delete_folder_permanently(user_id, folder_id):
    """Permanently deletes the temporary folder & all staged figures from the user's Google Drive."""
    if not folder_id:
        return
    service = _get_user_service(user_id)
    try:
        service.files().delete(fileId=folder_id).execute()
    except Exception as exc:
        if "404" not in str(exc):
            raise


def revoke_and_disconnect_user_drive(user_id):
    invalidate_cached_user_creds(user_id)
    token_record = get_user_drive_tokens(user_id)
    if token_record:
        tok = token_record.get("refresh_token") or token_record.get("access_token")
        if tok:
            try:
                requests.post(
                    GOOGLE_REVOKE_URL,
                    params={"token": tok},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=10,
                )
            except Exception:
                pass
    delete_user_drive_tokens(user_id)
