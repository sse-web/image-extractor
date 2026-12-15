import os
import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
import jwt
import requests
from cryptography.fernet import Fernet
from flask import request, jsonify, g
from pymongo import MongoClient, ASCENDING

IST = timezone(timedelta(hours=5, minutes=30))
DAILY_PAGE_LIMIT = int(os.environ.get("DAILY_PAGE_LIMIT", "100"))
UNLIMITED_ROLES = {"admin", "owner", "superadmin"}

_mongo_client = None
_db = None


def get_db():
    global _mongo_client, _db
    if _db is None:
        uri = os.environ.get("MONGODB_URI")
        if not uri:
            raise RuntimeError("MONGODB_URI environment variable is not set.")
        db_name = os.environ.get("MONGODB_DB_NAME", "sse_extractor")
        _mongo_client = MongoClient(uri, serverSelectionTimeoutMS=8000)
        _db = _mongo_client[db_name]
        _db.daily_usage.create_index(
            [("user_id", ASCENDING), ("date_ist", ASCENDING)],
            unique=True,
        )
        _db.user_drive_tokens.create_index([("user_id", ASCENDING)], unique=True)
        _db.extraction_jobs.create_index([("job_id", ASCENDING)], unique=True)
        _db.extraction_jobs.create_index([("user_id", ASCENDING)])
        _db.extraction_jobs.create_index([("updated_at", ASCENDING)])
    return _db


def get_jwt_secret():
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is not set.")
    return secret


def _get_fernet():
    digest = hashlib.sha256(get_jwt_secret().encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(plaintext):
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext):
    if not ciphertext:
        return ""
    return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")


def get_ist_date_str():
    return datetime.now(IST).strftime("%Y-%m-%d")


def get_next_ist_reset_iso():
    now_ist = datetime.now(IST)
    tomorrow = (now_ist + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.isoformat()


def _parse_admin_identifiers():
    raw = os.environ.get("ADMIN_IDENTIFIERS", "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def resolve_user_role(userinfo):
    role = (
        userinfo.get("role")
        or userinfo.get("user_role")
        or (userinfo.get("roles")[0] if isinstance(userinfo.get("roles"), list) and userinfo.get("roles") else None)
        or "user"
    )
    role_str = str(role).strip().lower()

    admin_ids = _parse_admin_identifiers()
    candidates = {
        str(userinfo.get("sub") or "").lower(),
        str(userinfo.get("id") or "").lower(),
        str(userinfo.get("email") or "").lower(),
        str(userinfo.get("username") or "").lower(),
        str(userinfo.get("preferred_username") or "").lower(),
    }
    if role_str not in UNLIMITED_ROLES and (candidates & admin_ids):
        role_str = "admin"

    return role_str


def is_unlimited_role(role):
    return str(role or "").strip().lower() in UNLIMITED_ROLES


def create_oauth_state(frontend_origin):
    """Creates signed OAuth state JWT along with PKCE S256 verifier/challenge."""
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    payload = {
        "typ": "oauth_state",
        "nonce": secrets.token_urlsafe(16),
        "next": frontend_origin,
        "cv": code_verifier,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    state_token = jwt.encode(payload, get_jwt_secret(), algorithm="HS256")
    return state_token, code_challenge


def verify_oauth_state(state_token):
    data = jwt.decode(state_token, get_jwt_secret(), algorithms=["HS256"])
    if data.get("typ") != "oauth_state":
        raise ValueError("Invalid OAuth state token.")
    return data


def create_drive_oauth_state(user_id, frontend_origin):
    payload = {
        "typ": "drive_oauth_state",
        "sub": str(user_id),
        "nonce": secrets.token_urlsafe(16),
        "next": frontend_origin,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def verify_drive_oauth_state(state_token):
    data = jwt.decode(state_token, get_jwt_secret(), algorithms=["HS256"])
    if data.get("typ") != "drive_oauth_state" or not data.get("sub"):
        raise ValueError("Invalid Google Drive OAuth state token.")
    return data


def create_session_token(user):
    payload = {
        "typ": "session",
        "sub": user["id"],
        "name": user["name"],
        "username": user.get("username") or "",
        "email": user.get("email") or "",
        "avatar": user.get("avatar") or "",
        "role": user["role"],
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def verify_session_token(token):
    data = jwt.decode(token, get_jwt_secret(), algorithms=["HS256"])
    if data.get("typ") != "session" or not data.get("sub"):
        raise ValueError("Invalid session token.")
    return {
        "id": str(data["sub"]),
        "name": data.get("name") or "User",
        "username": data.get("username") or "",
        "email": data.get("email") or "",
        "avatar": data.get("avatar") or "",
        "role": data.get("role") or "user",
    }


def exchange_sse_oauth_code(code, redirect_uri, code_verifier=""):
    token_url = os.environ.get("SSE_OAUTH_TOKEN_URL")
    userinfo_url = os.environ.get("SSE_OAUTH_USERINFO_URL")
    client_id = os.environ.get("SSE_OAUTH_CLIENT_ID")
    client_secret = os.environ.get("SSE_OAUTH_CLIENT_SECRET")

    if not all([token_url, userinfo_url, client_id, client_secret]):
        raise RuntimeError("SSE OAuth environment variables are incomplete.")

    token_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if code_verifier:
        token_data["code_verifier"] = code_verifier

    token_resp = requests.post(
        token_url,
        data=token_data,
        headers={"Accept": "application/json"},
        timeout=20,
    )
    if token_resp.status_code >= 400:
        raise RuntimeError(f"OAuth token exchange failed ({token_resp.status_code}): {token_resp.text[:300]}")

    token_json = token_resp.json()
    access_token = token_json.get("access_token")
    if not access_token:
        raise RuntimeError("No access_token returned by SSE Accounts.")

    user_resp = requests.get(
        userinfo_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
        timeout=20,
    )
    if user_resp.status_code >= 400:
        raise RuntimeError(f"OAuth userinfo fetch failed ({user_resp.status_code}): {user_resp.text[:300]}")

    info = user_resp.json()
    user_id = str(info.get("sub") or info.get("id") or info.get("userId") or "")
    if not user_id:
        raise RuntimeError("SSE Accounts userinfo did not return a user ID.")

    role = resolve_user_role(info)
    return {
        "id": user_id,
        "name": info.get("name") or info.get("username") or info.get("preferred_username") or "User",
        "username": info.get("username") or info.get("preferred_username") or "",
        "email": info.get("email") or "",
        "avatar": info.get("picture") or info.get("image") or info.get("avatar") or "",
        "role": role,
    }


# ==============================================================================
# PER-USER GOOGLE DRIVE TOKEN STORAGE IN MONGODB
# ==============================================================================
def save_user_drive_tokens(
    user_id,
    access_token,
    refresh_token=None,
    expiry_iso=None,
    drive_email="",
    drive_name="",
):
    db = get_db()
    existing = db.user_drive_tokens.find_one({"user_id": user_id})

    enc_refresh = encrypt_secret(refresh_token) if refresh_token else (
        existing.get("refresh_token_enc", "") if existing else ""
    )
    if not enc_refresh:
        raise RuntimeError(
            "Google did not return a refresh token. Please remove app access in your Google Account "
            "security settings and reconnect Google Drive."
        )

    now = datetime.now(timezone.utc)
    update_doc = {
        "user_id": user_id,
        "access_token_enc": encrypt_secret(access_token),
        "refresh_token_enc": enc_refresh,
        "expiry_iso": expiry_iso or "",
        "drive_email": drive_email or (existing.get("drive_email", "") if existing else ""),
        "drive_name": drive_name or (existing.get("drive_name", "") if existing else ""),
        "updated_at": now,
    }

    db.user_drive_tokens.update_one(
        {"user_id": user_id},
        {
            "$set": update_doc,
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )


def get_user_drive_tokens(user_id):
    db = get_db()
    doc = db.user_drive_tokens.find_one({"user_id": user_id})
    if not doc:
        return None
    return {
        "user_id": user_id,
        "access_token": decrypt_secret(doc.get("access_token_enc", "")),
        "refresh_token": decrypt_secret(doc.get("refresh_token_enc", "")),
        "expiry_iso": doc.get("expiry_iso") or "",
        "drive_email": doc.get("drive_email") or "",
        "drive_name": doc.get("drive_name") or "",
    }


def update_user_drive_access_token(user_id, access_token, expiry_iso=""):
    db = get_db()
    db.user_drive_tokens.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "access_token_enc": encrypt_secret(access_token),
                "expiry_iso": expiry_iso or "",
                "updated_at": datetime.now(timezone.utc),
            }
        },
    )


def get_user_drive_status(user_id):
    db = get_db()
    doc = db.user_drive_tokens.find_one({"user_id": user_id})
    if not doc or not doc.get("refresh_token_enc"):
        return {
            "connected": False,
            "email": None,
            "display_name": None,
        }
    return {
        "connected": True,
        "email": doc.get("drive_email") or None,
        "display_name": doc.get("drive_name") or "Google Drive",
    }


def delete_user_drive_tokens(user_id):
    db = get_db()
    db.user_drive_tokens.delete_one({"user_id": user_id})


# ==============================================================================
# DAILY QUOTA STORAGE IN MONGODB
# ==============================================================================
def get_quota_status(user_id, role):
    unlimited = is_unlimited_role(role)
    today = get_ist_date_str()
    db = get_db()
    doc = db.daily_usage.find_one({"user_id": user_id, "date_ist": today})
    used = int(doc["pages_used"]) if doc else 0

    return {
        "date_ist": today,
        "daily_limit": None if unlimited else DAILY_PAGE_LIMIT,
        "used_today": used,
        "remaining_today": None if unlimited else max(0, DAILY_PAGE_LIMIT - used),
        "is_unlimited": unlimited,
        "resets_at_ist": get_next_ist_reset_iso(),
    }


def check_can_consume_pages(user_id, role, requested_pages=1):
    quota = get_quota_status(user_id, role)
    if quota["is_unlimited"]:
        return True, quota
    return (quota["remaining_today"] >= requested_pages), quota


def increment_daily_usage(user_id, pages=1):
    today = get_ist_date_str()
    db = get_db()
    db.daily_usage.update_one(
        {"user_id": user_id, "date_ist": today},
        {
            "$inc": {"pages_used": int(pages)},
            "$set": {"updated_at": datetime.now(timezone.utc)},
            "$setOnInsert": {"created_at": datetime.now(timezone.utc)},
        },
        upsert=True,
    )


def require_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        token = ""
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        elif request.args.get("token"):
            token = request.args.get("token", "").strip()

        if not token:
            return jsonify({"error": "Authentication required. Sign in with SSE Accounts."}), 401

        try:
            g.user = verify_session_token(token)
        except Exception:
            return jsonify({"error": "Session expired or invalid. Please sign in again."}), 401

        return fn(*args, **kwargs)

    return wrapper
