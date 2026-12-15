import os
import gc
import time
import uuid
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import requests
from dotenv import load_dotenv
from flask import Flask, request, jsonify, redirect, Response, g

load_dotenv()

from auth_quota import (
    get_db,
    get_accounts_base_url,
    get_oauth_endpoints,
    get_sse_client_credentials,
    create_oauth_state,
    verify_oauth_state,
    create_drive_oauth_state,
    verify_drive_oauth_state,
    create_session_token,
    verify_session_token,
    exchange_sse_oauth_code,
    get_user_drive_status,
    get_quota_status,
    check_can_consume_pages,
    increment_daily_usage,
    require_auth,
)
from drive_client import (
    build_drive_auth_url,
    exchange_and_store_drive_code,
    create_job_folder,
    upload_figures_parallel,
    download_file_bytes,
    delete_folder_permanently,
    revoke_and_disconnect_user_drive,
)
from extractor import analyze_page_image

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # Single-page image limit (25 MB)

JOB_TTL_MINUTES = int((os.environ.get("JOB_TTL_MINUTES") or "30").strip())

# Duplicate-callback & mobile prefetch deduplication (ported from SSE APK)
_OAUTH_LOCK = threading.Lock()
_OAUTH_COMPLETED = {}  # code -> {"jwt": str, "redirect_to": str, "expires_at": float}
_OAUTH_INFLIGHT = {}   # code -> threading.Event


def _get_allowed_origin():
    return (os.environ.get("FRONTEND_URL") or "http://localhost:3000").strip().rstrip("/")


def _get_backend_public_url():
    raw = (os.environ.get("BACKEND_PUBLIC_URL") or "").strip().rstrip("/")
    if raw:
        return raw
    fwd_host = (request.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
    fwd_proto = (request.headers.get("X-Forwarded-Proto") or "https").split(",")[0].strip()
    if fwd_host:
        return f"{fwd_proto}://{fwd_host}".rstrip("/")
    return request.url_root.rstrip("/")


def _sanitize_next_path(raw):
    if not raw:
        return "/"
    val = str(raw).strip()
    if not val.startswith("/") or val.startswith("//"):
        return "/"
    if "\\" in val or val.startswith("/auth"):
        return "/"
    return val


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get("Origin", "")
    allowed = _get_allowed_origin()
    if origin and (origin.rstrip("/") == allowed or origin.startswith("http://localhost:")):
        response.headers["Access-Control-Allow-Origin"] = origin
    else:
        response.headers["Access-Control-Allow-Origin"] = allowed
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
    return response


@app.route("/", methods=["GET"])
def root():
    return jsonify({
        "ok": True,
        "status": "ok",
        "service": "SSE Doc Extractor API",
        "health": "/api/health",
    })


@app.route("/api/health", methods=["GET"])
def health():
    db_state = "unknown"
    try:
        get_db().command("ping")
        db_state = "connected"
    except Exception as exc:
        db_state = f"error: {exc}"
    return jsonify({
        "ok": True,
        "status": "ok",
        "service": "SSE Doc Extractor API",
        "db": db_state,
    })


# ==============================================================================
# SSE ACCOUNTS OAUTH 2.1 + PKCE ROUTES (PORTED FROM SSE APK)
# ==============================================================================
@app.route("/auth/login", methods=["GET"])
def auth_login():
    authorize_url, _, _ = get_oauth_endpoints()
    client_id, _ = get_sse_client_credentials()
    backend_public = _get_backend_public_url()
    frontend_origin = (request.args.get("origin") or _get_allowed_origin()).strip().rstrip("/")
    next_path = _sanitize_next_path(request.args.get("next"))

    if not client_id:
        err = urlencode({"error": "SSE_CLIENT_ID is not configured on the backend."})
        return redirect(f"{frontend_origin}/sign-in?{err}")

    scopes = (
        os.environ.get("SSE_OAUTH_SCOPES")
        or "openid profile email offline_access sse:roles"
    ).strip()

    redirect_uri = f"{backend_public}/auth/callback"
    state, code_challenge = create_oauth_state(frontend_origin, next_path=next_path)

    params = urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    resp = redirect(f"{authorize_url}?{params}")
    resp.headers["Cache-Control"] = "private, no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/auth/callback", methods=["GET"])
def auth_callback():
    error = request.args.get("error")
    error_desc = request.args.get("error_description")
    code = (request.args.get("code") or "").strip()
    state = (request.args.get("state") or "").strip()

    fallback_frontend = _get_allowed_origin()

    def fail_redirect(origin, msg):
        qs = urlencode({"error": msg})
        r = redirect(f"{origin}/sign-in?{qs}")
        r.headers["Cache-Control"] = "private, no-store"
        return r

    if error:
        full_err = error_desc or f"SSE Accounts sign-in cancelled ({error})."
        return fail_redirect(fallback_frontend, full_err)

    if not code or not state:
        return fail_redirect(fallback_frontend, "Sign-in session expired or missing code. Please try again.")

    # Check duplicate/prefetched callback cache first
    now = time.time()
    wait_event = None
    is_owner = False

    with _OAUTH_LOCK:
        expired_keys = [k for k, v in _OAUTH_COMPLETED.items() if v["expires_at"] <= now]
        for k in expired_keys:
            _OAUTH_COMPLETED.pop(k, None)

        cached = _OAUTH_COMPLETED.get(code)
        if cached and cached["expires_at"] > now:
            r = redirect(cached["redirect_to"])
            r.headers["Cache-Control"] = "private, no-store"
            return r

        if code in _OAUTH_INFLIGHT:
            wait_event = _OAUTH_INFLIGHT[code]
        else:
            wait_event = threading.Event()
            _OAUTH_INFLIGHT[code] = wait_event
            is_owner = True

    if not is_owner and wait_event is not None:
        wait_event.wait(timeout=20)
        with _OAUTH_LOCK:
            cached = _OAUTH_COMPLETED.get(code)
            if cached:
                r = redirect(cached["redirect_to"])
                r.headers["Cache-Control"] = "private, no-store"
                return r
        return fail_redirect(fallback_frontend, "Duplicate callback timed out. Please try signing in again.")

    try:
        state_data = verify_oauth_state(state)
        frontend_origin = (state_data.get("origin") or fallback_frontend).rstrip("/")
        next_path = _sanitize_next_path(state_data.get("next"))
        code_verifier = state_data.get("cv") or ""
        redirect_uri = f"{_get_backend_public_url()}/auth/callback"

        user = exchange_sse_oauth_code(code, redirect_uri, code_verifier=code_verifier)
        session_jwt = create_session_token(user)
        target_url = f"{frontend_origin}/auth/callback#token={session_jwt}&next={urlencode({'n': next_path})[2:]}"

        with _OAUTH_LOCK:
            _OAUTH_COMPLETED[code] = {
                "jwt": session_jwt,
                "redirect_to": target_url,
                "expires_at": time.time() + 90.0,
            }

        r = redirect(target_url)
        r.headers["Cache-Control"] = "private, no-store"
        return r
    except Exception as exc:
        origin = fallback_frontend
        try:
            sd = verify_oauth_state(state)
            origin = (sd.get("origin") or fallback_frontend).rstrip("/")
        except Exception:
            pass
        return fail_redirect(origin, str(exc))
    finally:
        with _OAUTH_LOCK:
            ev = _OAUTH_INFLIGHT.pop(code, None)
            if ev:
                ev.set()


# ==============================================================================
# SSE ECOSYSTEM APP LAUNCHER PROXY (MATCHES SSE APK)
# ==============================================================================
FALLBACK_LAUNCHER_APPS = [
    {
        "id": "sse-accounts",
        "name": "SSE Accounts",
        "href": "https://sse-account.vercel.app",
        "domain": "sse-account.vercel.app",
        "badge": "SSO",
        "accent": "#10b981",
        "icon": None,
        "iconSvg": None,
    },
    {
        "id": "sse-apk",
        "name": "SSE APK",
        "href": "https://sse-apk.vercel.app",
        "domain": "sse-apk.vercel.app",
        "badge": "Apps",
        "accent": "#10b981",
        "icon": None,
        "iconSvg": None,
    },
    {
        "id": "sse-gitbox",
        "name": "SSE GitBox",
        "href": "https://sse-gitbox.vercel.app",
        "domain": "sse-gitbox.vercel.app",
        "badge": "GitHub",
        "accent": "#3b82f6",
        "icon": None,
        "iconSvg": None,
    },
    {
        "id": "sse-kanban",
        "name": "SSE Kanban",
        "href": "https://sse-kanban.vercel.app",
        "domain": "sse-kanban.vercel.app",
        "badge": "Boards",
        "accent": "#00a76f",
        "icon": None,
        "iconSvg": None,
    },
]


@app.route("/api/launcher-apps", methods=["GET"])
def api_launcher_apps():
    accounts_url = get_accounts_base_url()
    try:
        res = requests.get(
            f"{accounts_url}/api/apps",
            headers={"Accept": "application/json"},
            timeout=5,
        )
        if res.ok:
            j = res.json()
            raw_list = j.get("launcherApps") or j.get("apps") or []
            apps = []
            for a in raw_list[:9]:
                href = a.get("href")
                if isinstance(href, str) and href.startswith(("http://", "https://")):
                    apps.append({
                        "id": str(a.get("slug") or a.get("id") or a.get("name") or "app"),
                        "name": str(a.get("name") or "SSE App"),
                        "href": href,
                        "domain": str(a.get("domain") or ""),
                        "badge": str(a.get("badge") or "SSE App"),
                        "accent": str(a.get("accent") or "#10b981"),
                        "icon": a.get("icon") if isinstance(a.get("icon"), str) else None,
                        "iconSvg": a.get("iconSvg") if isinstance(a.get("iconSvg"), str) else None,
                    })
            if apps:
                return jsonify({
                    "apps": apps,
                    "accountsUrl": accounts_url,
                    "directoryUrl": f"{accounts_url}/apps",
                })
    except Exception:
        pass

    return jsonify({
        "apps": FALLBACK_LAUNCHER_APPS,
        "accountsUrl": accounts_url,
        "directoryUrl": f"{accounts_url}/apps",
    })


# ==============================================================================
# PER-USER GOOGLE DRIVE OAUTH 2.0 ROUTES (drive.file SCOPE)
# ==============================================================================
@app.route("/auth/google-drive/connect", methods=["GET"])
def auth_google_drive_connect():
    token = (request.args.get("token") or "").strip()
    frontend_url = (request.args.get("next") or _get_allowed_origin()).rstrip("/")
    if not token:
        return redirect(f"{frontend_url}/?drive_error=missing_session_token")

    try:
        user = verify_session_token(token)
        state = create_drive_oauth_state(user["id"], frontend_url)
        redirect_uri = f"{_get_backend_public_url()}/auth/google-drive/callback"
        return redirect(build_drive_auth_url(redirect_uri, state))
    except Exception as exc:
        err_qs = urlencode({"drive_error": str(exc)})
        return redirect(f"{frontend_url}/?{err_qs}")


@app.route("/auth/google-drive/callback", methods=["GET"])
def auth_google_drive_callback():
    error = request.args.get("error")
    code = request.args.get("code")
    state = request.args.get("state")
    fallback_frontend = _get_allowed_origin()

    if error:
        err_qs = urlencode({"drive_error": error})
        return redirect(f"{fallback_frontend}/?{err_qs}")

    if not code or not state:
        return redirect(f"{fallback_frontend}/?drive_error=missing_code_or_state")

    try:
        state_data = verify_drive_oauth_state(state)
        user_id = state_data["sub"]
        frontend_url = (state_data.get("origin") or fallback_frontend).rstrip("/")
        redirect_uri = f"{_get_backend_public_url()}/auth/google-drive/callback"

        exchange_and_store_drive_code(user_id, code, redirect_uri)
        return redirect(f"{frontend_url}/?drive=connected")
    except Exception as exc:
        err_qs = urlencode({"drive_error": str(exc)})
        return redirect(f"{fallback_frontend}/?{err_qs}")


@app.route("/api/drive/disconnect", methods=["DELETE", "POST"])
@require_auth
def api_drive_disconnect():
    user = g.user
    db = get_db()

    open_jobs = list(db.extraction_jobs.find({"user_id": user["id"]}))
    for job in open_jobs:
        try:
            delete_folder_permanently(user["id"], job.get("drive_folder_id"))
        except Exception:
            pass
        db.extraction_jobs.delete_one({"_id": job["_id"]})

    revoke_and_disconnect_user_drive(user["id"])
    return jsonify({
        "drive": get_user_drive_status(user["id"]),
    })


@app.route("/api/me", methods=["GET"])
@require_auth
def api_me():
    user = g.user
    quota = get_quota_status(user["id"], user["role"], is_admin=user.get("isAdmin", False))
    drive = get_user_drive_status(user["id"])
    return jsonify({
        "authenticated": True,
        "user": user,
        "quota": quota,
        "drive": drive,
        "accountsUrl": get_accounts_base_url(),
    })


# ==============================================================================
# STALE GOOGLE DRIVE JOB CLEANUP SWEEP
# ==============================================================================
def _sweep_stale_jobs_async():
    def _worker():
        try:
            db = get_db()
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=JOB_TTL_MINUTES)
            stale = list(db.extraction_jobs.find({"updated_at": {"$lt": cutoff}}).limit(20))
            for job in stale:
                uid = job.get("user_id")
                folder_id = job.get("drive_folder_id")
                try:
                    if uid and folder_id:
                        delete_folder_permanently(uid, folder_id)
                except Exception:
                    pass
                db.extraction_jobs.delete_one({"_id": job["_id"]})
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


# ==============================================================================
# EXTRACTION JOB LIFECYCLE & SEQUENTIAL PAGE API
# ==============================================================================
@app.route("/api/jobs/start", methods=["POST"])
@require_auth
def api_jobs_start():
    _sweep_stale_jobs_async()

    user = g.user
    drive = get_user_drive_status(user["id"])
    if not drive["connected"]:
        return jsonify({
            "error": "Connect your Google Drive first so extracted figures can be staged temporarily.",
            "code": "DRIVE_NOT_CONNECTED",
        }), 400

    payload = request.get_json(silent=True) or {}
    planned_pages = int(payload.get("total_pages") or 1)

    allowed, quota = check_can_consume_pages(
        user["id"], user["role"], is_admin=user.get("isAdmin", False), requested_pages=1
    )
    if not allowed:
        return jsonify({
            "error": "Daily limit reached (100 pages/day). Resets at midnight IST.",
            "quota": quota,
        }), 429

    if not quota["is_unlimited"] and planned_pages > quota["remaining_today"]:
        return jsonify({
            "error": f"You selected {planned_pages} pages, but only {quota['remaining_today']} pages remain in your daily quota.",
            "quota": quota,
        }), 429

    job_id = str(uuid.uuid4())
    try:
        folder_id, folder_name = create_job_folder(user["id"], job_id)
    except PermissionError as exc:
        return jsonify({"error": str(exc), "code": "DRIVE_NOT_CONNECTED"}), 400
    except Exception as exc:
        return jsonify({"error": f"Could not create temporary folder in your Google Drive: {exc}"}), 500

    now = datetime.now(timezone.utc)
    db = get_db()
    db.extraction_jobs.insert_one({
        "job_id": job_id,
        "user_id": user["id"],
        "drive_folder_id": folder_id,
        "drive_folder_name": folder_name,
        "status": "active",
        "files": [],
        "created_at": now,
        "updated_at": now,
    })

    return jsonify({
        "job_id": job_id,
        "drive_folder_name": folder_name,
        "quota": quota,
    }), 201


@app.route("/api/extract-page", methods=["POST"])
@require_auth
def api_extract_page():
    user = g.user
    job_id = (request.form.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"error": "Missing job_id. Call /api/jobs/start first."}), 400

    db = get_db()
    job = db.extraction_jobs.find_one({"job_id": job_id, "user_id": user["id"]}, {"drive_folder_id": 1})
    if not job:
        return jsonify({"error": "Job not found or already cleaned up."}), 404

    allowed, quota = check_can_consume_pages(
        user["id"], user["role"], is_admin=user.get("isAdmin", False), requested_pages=1
    )
    if not allowed:
        return jsonify({
            "error": "Daily limit reached (100 pages/day). Resets at midnight IST.",
            "quota": quota,
        }), 429

    file = request.files.get("file")
    if file is None or file.filename == "":
        return jsonify({"error": "Missing page image in form field 'file'."}), 400

    try:
        page_number = max(1, int(request.form.get("page_number", "1")))
    except ValueError:
        page_number = 1

    enhance_raw = (request.form.get("enhance") or "1").lower()
    enhance = enhance_raw in ("1", "true", "yes", "on")
    engine = (request.form.get("engine") or "non_ai").strip().lower()
    embedded_text = request.form.get("embedded_text") or ""

    page_bytes = file.read()
    if not page_bytes:
        return jsonify({"error": "Uploaded page image is empty."}), 400

    try:
        result = analyze_page_image(
            page_bytes,
            page_number=page_number,
            enhance=enhance,
            engine=engine,
            embedded_text=embedded_text,
        )
        del page_bytes

        folder_id = job["drive_folder_id"]
        response_figures = []
        file_records = []

        figs = result["figures"]
        drive_ids = upload_figures_parallel(user["id"], folder_id, figs)
        now_utc = datetime.now(timezone.utc)

        for fig, drive_file_id in zip(figs, drive_ids):
            file_records.append({
                "drive_file_id": drive_file_id,
                "filename": fig["filename"],
                "page": page_number,
                "uploaded_at": now_utc,
            })
            response_figures.append({
                "figure_id": fig["figure_id"],
                "label": fig["label"],
                "filename": fig["filename"],
                "drive_file_id": drive_file_id,
                "bbox": fig["bbox"],
                "preview_data_uri": fig["preview_data_uri"],
            })

        increment_daily_usage(user["id"], pages=1)
        updated_quota = get_quota_status(
            user["id"], user["role"], is_admin=user.get("isAdmin", False)
        )

        update_ops = {"$set": {"updated_at": datetime.now(timezone.utc)}}
        if file_records:
            update_ops["$push"] = {"files": {"$each": file_records}}
        db.extraction_jobs.update_one({"_id": job["_id"]}, update_ops)

        gc.collect()
        return jsonify({
            "page": page_number,
            "markdown": result["markdown"],
            "figures": response_figures,
            "quota": updated_quota,
        })
    except Exception as exc:
        gc.collect()
        return jsonify({"error": f"Extraction failed on page {page_number}: {exc}"}), 500


@app.route("/api/jobs/<job_id>/file/<drive_file_id>", methods=["GET"])
@require_auth
def api_job_download_file(job_id, drive_file_id):
    user = g.user
    db = get_db()
    job = db.extraction_jobs.find_one({"job_id": job_id, "user_id": user["id"]})
    if not job:
        return jsonify({"error": "Job not found or already cleaned up."}), 404

    match = next((f for f in job.get("files", []) if f.get("drive_file_id") == drive_file_id), None)
    if not match:
        return jsonify({"error": "File does not belong to this job."}), 404

    try:
        png_bytes = download_file_bytes(user["id"], drive_file_id)
        return Response(
            png_bytes,
            mimetype="image/png",
            headers={"Content-Disposition": f'inline; filename="{match["filename"]}"'},
        )
    except Exception as exc:
        return jsonify({"error": f"Could not fetch staged figure from your Google Drive: {exc}"}), 500


@app.route("/api/jobs/<job_id>/cleanup", methods=["DELETE", "POST"])
@require_auth
def api_job_cleanup(job_id):
    user = g.user
    db = get_db()
    job = db.extraction_jobs.find_one({"job_id": job_id, "user_id": user["id"]})
    if not job:
        return jsonify({"status": "already_cleaned"})

    folder_id = job.get("drive_folder_id")
    try:
        delete_folder_permanently(user["id"], folder_id)
    except Exception as exc:
        return jsonify({"error": f"Failed to delete temporary folder from your Drive: {exc}"}), 500

    db.extraction_jobs.delete_one({"_id": job["_id"]})
    return jsonify({"status": "cleaned", "job_id": job_id})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), threaded=True)
