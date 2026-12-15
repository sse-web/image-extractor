import os
import gc
import uuid
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from dotenv import load_dotenv
from flask import Flask, request, jsonify, redirect, Response, g

load_dotenv()

from auth_quota import (
    get_db,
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
    upload_png_bytes,
    download_file_bytes,
    delete_folder_permanently,
    revoke_and_disconnect_user_drive,
)
from extractor import analyze_page_image

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # Single-page image limit (25 MB)

JOB_TTL_MINUTES = int(os.environ.get("JOB_TTL_MINUTES", "30"))


def _get_allowed_origin():
    return os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")


def _get_backend_public_url():
    return os.environ.get("BACKEND_PUBLIC_URL", request.url_root.rstrip("/")).rstrip("/")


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
        "status": "ok",
        "service": "sse-doc-extractor-api",
        "health": "/api/health",
    })


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "sse-doc-extractor-api"})


# ==============================================================================
# SSE ACCOUNTS OAUTH 2.0 ROUTES (USER LOGIN WITH PKCE S256)
# ==============================================================================
@app.route("/auth/login", methods=["GET"])
def auth_login():
    authorize_url = (os.environ.get("SSE_OAUTH_AUTHORIZE_URL") or "").strip()
    client_id = (os.environ.get("SSE_OAUTH_CLIENT_ID") or "").strip()
    backend_public = _get_backend_public_url()
    scopes = (os.environ.get("SSE_OAUTH_SCOPES") or "openid profile email").strip()
    frontend_url = (request.args.get("next") or _get_allowed_origin()).rstrip("/")

    if not authorize_url or not client_id:
        return jsonify({"error": "SSE OAuth is not configured on the server."}), 500

    redirect_uri = f"{backend_public}/auth/callback"
    state, code_challenge = create_oauth_state(frontend_url)
    params = urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    return redirect(f"{authorize_url}?{params}")


@app.route("/auth/callback", methods=["GET"])
def auth_callback():
    error = request.args.get("error")
    error_desc = request.args.get("error_description")
    code = request.args.get("code")
    state = request.args.get("state")

    fallback_frontend = _get_allowed_origin()
    if error:
        full_err = f"{error}: {error_desc}" if error_desc else error
        err_qs = urlencode({"error": full_err})
        return redirect(f"{fallback_frontend}/auth/callback#{err_qs}")

    if not code or not state:
        return redirect(f"{fallback_frontend}/auth/callback#error=missing_code_or_state")

    try:
        state_data = verify_oauth_state(state)
        frontend_url = (state_data.get("next") or fallback_frontend).rstrip("/")
        code_verifier = state_data.get("cv") or ""
        redirect_uri = f"{_get_backend_public_url()}/auth/callback"

        user = exchange_sse_oauth_code(code, redirect_uri, code_verifier=code_verifier)
        session_jwt = create_session_token(user)
        return redirect(f"{frontend_url}/auth/callback#token={session_jwt}")
    except Exception as exc:
        err_qs = urlencode({"error": str(exc)})
        return redirect(f"{fallback_frontend}/auth/callback#{err_qs}")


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
        frontend_url = (state_data.get("next") or fallback_frontend).rstrip("/")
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
    quota = get_quota_status(user["id"], user["role"])
    drive = get_user_drive_status(user["id"])
    return jsonify({
        "user": user,
        "quota": quota,
        "drive": drive,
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

    allowed, quota = check_can_consume_pages(user["id"], user["role"], requested_pages=1)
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
    job = db.extraction_jobs.find_one({"job_id": job_id, "user_id": user["id"]})
    if not job:
        return jsonify({"error": "Job not found or already cleaned up."}), 404

    allowed, quota = check_can_consume_pages(user["id"], user["role"], requested_pages=1)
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

    page_bytes = file.read()
    if not page_bytes:
        return jsonify({"error": "Uploaded page image is empty."}), 400

    try:
        result = analyze_page_image(page_bytes, page_number=page_number, enhance=enhance)
        del page_bytes

        folder_id = job["drive_folder_id"]
        response_figures = []
        file_records = []

        for fig in result["figures"]:
            drive_file_id = upload_png_bytes(user["id"], folder_id, fig["filename"], fig["png_bytes"])
            file_records.append({
                "drive_file_id": drive_file_id,
                "filename": fig["filename"],
                "page": page_number,
                "uploaded_at": datetime.now(timezone.utc),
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
        updated_quota = get_quota_status(user["id"], user["role"])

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
