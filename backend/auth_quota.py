import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
import jwt
import requests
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
        _db.extraction_jobs.create_index([("job_id", ASCENDING)], unique=True)
        _db.extraction_jobs.create_index([("updated_at", ASCENDING)])
    return _db


def get_jwt_secret():
    secret = os.environ.get("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is not set.")
    return secret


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
    payload = {
        "typ": "oauth_state",
        "nonce": secrets.token_urlsafe(16),
        "next": frontend_origin,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def verify_oauth_state(state_token):
    data = jwt.decode(state_token, get_jwt_secret(), algorithms=["HS256"])
    if data.get("typ") != "oauth_state":
        raise ValueError("Invalid OAuth state token.")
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


def exchange_sse_oauth_code(code, redirect_uri):
    token_url = os.environ.get("SSE_OAUTH_TOKEN_URL")
    userinfo_url = os.environ.get("SSE_OAUTH_USERINFO_URL")
    client_id = os.environ.get("SSE_OAUTH_CLIENT_ID")
    client_secret = os.environ.get("SSE_OAUTH_CLIENT_SECRET")

    if not all([token_url, userinfo_url, client_id, client_secret]):
        raise RuntimeError("SSE OAuth environment variables are incomplete.")

    token_resp = requests.post(
        token_url,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        },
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
