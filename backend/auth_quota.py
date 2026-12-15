import os
import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote
import jwt
import requests
from cryptography.fernet import Fernet
from flask import request, jsonify, g
from pymongo import MongoClient, ASCENDING

IST = timezone(timedelta(hours=5, minutes=30))
DAILY_PAGE_LIMIT = int((os.environ.get("DAILY_PAGE_LIMIT") or "100").strip())
UNLIMITED_ROLES = {"head", "owner", "admin", "superadmin", "core_developer"}

_mongo_client = None
_db = None


def get_db():
    global _mongo_client, _db
    if _db is None:
        uri = (os.environ.get("MONGODB_URI") or "").strip()
        if not uri:
            raise RuntimeError("MONGODB_URI environment variable is not set.")
        db_name = (os.environ.get("MONGODB_DB_NAME") or "sse_extractor").strip()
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
    secret = (os.environ.get("JWT_SECRET") or os.environ.get("SESSION_SECRET") or "").strip()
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


def _normalize_url(raw):
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(("http://", "https://")) else f"https://{cleaned}"


def get_accounts_base_url():
    return (
        _normalize_url(os.environ.get("SSE_ISSUER_URL"))
        or _normalize_url(os.environ.get("SSE_ACCOUNTS_URL"))
        or _normalize_url(os.environ.get("NEXT_PUBLIC_SSE_ACCOUNTS_URL"))
        or "https://sse-account.vercel.app"
    )


def get_oauth_endpoints():
    base = get_accounts_base_url()
    authorize_url = (
        _normalize_url(os.environ.get("SSE_OAUTH_AUTHORIZE_URL"))
        or f"{base}/api/auth/oauth2/authorize"
    )
    token_url = (
        _normalize_url(os.environ.get("SSE_OAUTH_TOKEN_URL"))
        or f"{base}/api/auth/oauth2/token"
    )
    userinfo_url = (
        _normalize_url(os.environ.get("SSE_OAUTH_USERINFO_URL"))
        or f"{base}/api/auth/oauth2/userinfo"
    )
    return authorize_url, token_url, userinfo_url


def get_sse_client_credentials():
    client_id = (
        os.environ.get("SSE_CLIENT_ID")
        or os.environ.get("SSE_OAUTH_CLIENT_ID")
        or ""
    ).strip()
    client_secret = (
        os.environ.get("SSE_CLIENT_SECRET")
        or os.environ.get("SSE_OAUTH_CLIENT_SECRET")
        or ""
    ).strip()
    return client_id, client_secret


def _parse_csv_lower(env_name, strip_at=False):
    raw = os.environ.get(env_name, "")
    out = set()
    for item in raw.split(","):
        val = item.strip().lower()
        if strip_at:
            val = val.lstrip("@")
        if val:
            out.add(val)
    return out


def resolve_user_role_and_admin(claims):
    """Matches SSE APK's exact role & permission resolution logic."""
    sse_role = str(claims.get("sse_role") or claims.get("role") or "member").strip()
    raw_roles = claims.get("sse_roles")
    if isinstance(raw_roles, list):
        sse_roles = [str(r).strip() for r in raw_roles if str(r).strip()]
    else:
        sse_roles = [sse_role]

    raw_perms = claims.get("sse_permissions")
    sse_permissions = (
        [str(p).strip().lower() for p in raw_perms if str(p).strip()]
        if isinstance(raw_perms, list)
        else []
    )

    roles_lower = {r.lower() for r in [sse_role, *sse_roles] if r}
    is_admin = bool(roles_lower & UNLIMITED_ROLES)

    if not is_admin:
        perms_set = set(sse_permissions)
        if perms_set & {"*", "accounts:admin", "extractor:admin"}:
            is_admin = True

    if not is_admin:
        admin_ids = _parse_csv_lower("ADMIN_IDENTIFIERS", strip_at=True)
        admin_discord = _parse_csv_lower("ADMIN_DISCORD_IDS")
        discord_id = str(claims.get("discord_id") or "").strip().lower()
        candidates = {
            str(claims.get("sub") or "").strip().lower(),
            str(claims.get("id") or "").strip().lower(),
            str(claims.get("email") or "").strip().lower(),
            str(claims.get("username") or "").strip().lower().lstrip("@"),
            str(claims.get("preferred_username") or "").strip().lower().lstrip("@"),
        }
        if (candidates & admin_ids) or (discord_id and discord_id in admin_discord):
            is_admin = True
            if sse_role.lower() not in UNLIMITED_ROLES:
                sse_role = "admin"

    display_role = sse_role if sse_role else ("admin" if is_admin else "member")
    return display_role, sse_roles, sse_permissions, is_admin


def create_oauth_state(frontend_origin, next_path="/"):
    """Creates signed OAuth state JWT along with PKCE S256 verifier/challenge."""
    code_verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    payload = {
        "typ": "oauth_state",
        "nonce": secrets.token_urlsafe(16),
        "origin": frontend_origin,
        "next": next_path or "/",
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
        "origin": frontend_origin,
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
        "discordId": user.get("discordId") or "",
        "role": user["role"],
        "sseRoles": user.get("sseRoles") or [user["role"]],
        "isAdmin": bool(user.get("isAdmin")),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(days=30),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def verify_session_token(token):
    data = jwt.decode(token, get_jwt_secret(), algorithms=["HS256"])
    if data.get("typ") != "session" or not data.get("sub"):
        raise ValueError("Invalid session token.")
    role = data.get("role") or "member"
    is_admin = bool(data.get("isAdmin")) or (str(role).lower() in UNLIMITED_ROLES)
    return {
        "id": str(data["sub"]),
        "name": data.get("name") or "User",
        "username": data.get("username") or "",
        "email": data.get("email") or "",
        "avatar": data.get("avatar") or "",
        "discordId": data.get("discordId") or "",
        "role": role,
        "sseRoles": data.get("sseRoles") or [role],
        "isAdmin": is_admin,
    }


def _post_token_request(token_url, code, redirect_uri, code_verifier, client_id, client_secret, auth_method):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }
    if code_verifier:
        form["code_verifier"] = code_verifier

    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }

    if auth_method == "basic":
        enc_id = quote(client_id, safe="")
        enc_sec = quote(client_secret, safe="")
        b64 = base64.b64encode(f"{enc_id}:{enc_sec}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {b64}"
    elif auth_method == "post":
        form["client_id"] = client_id
        form["client_secret"] = client_secret
    else:
        form["client_id"] = client_id

    resp = requests.post(
        token_url,
        data=form,
        headers=headers,
        timeout=20,
    )
    try:
        data = resp.json()
    except Exception:
        data = None
    return resp.status_code, data, resp.text


def exchange_sse_oauth_code(code, redirect_uri, code_verifier=""):
    """
    Exchanges authorization code with SSE Accounts using the exact same Basic -> POST
    fallback strategy as SSE APK.
    """
    _, token_url, userinfo_url = get_oauth_endpoints()
    client_id, client_secret = get_sse_client_credentials()

    if not client_id:
        raise RuntimeError("SSE_CLIENT_ID is not configured on the server.")

    first_method = "basic" if client_secret else "none"
    status, data, raw_text = _post_token_request(
        token_url, code, redirect_uri, code_verifier, client_id, client_secret, first_method
    )

    if (
        status >= 400
        and client_secret
        and status in (400, 401)
        and isinstance(data, dict)
        and data.get("error") == "invalid_client"
    ):
        status, data, raw_text = _post_token_request(
            token_url, code, redirect_uri, code_verifier, client_id, client_secret, "post"
        )

    if status >= 400 or not isinstance(data, dict) or not data.get("access_token"):
        err_detail = ""
        if isinstance(data, dict):
            err_detail = data.get("error_description") or data.get("error") or ""
        if not err_detail:
            err_detail = raw_text[:250]
        raise RuntimeError(f"OAuth token exchange failed ({status}): {err_detail}")

    access_token = data["access_token"]
    user_resp = requests.get(
        userinfo_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
        timeout=20,
    )
    if user_resp.status_code >= 400:
        raise RuntimeError(f"Could not load your SSE Accounts profile ({user_resp.status_code}).")

    claims = user_resp.json()
    sub = str(claims.get("sub") or claims.get("id") or claims.get("userId") or "").strip()
    if not sub:
        raise RuntimeError("Invalid SSE Accounts user payload.")

    username = (
        claims.get("username")
        or claims.get("preferred_username")
        or ""
    )
    email = (
        claims.get("email")
        if isinstance(claims.get("email"), str) and claims.get("email").strip()
        else f"{sub}@sse-world.local"
    )
    avatar = (
        claims.get("picture")
        if isinstance(claims.get("picture"), str)
        else (claims.get("image") if isinstance(claims.get("image"), str) else "")
    )
    discord_id = claims.get("discord_id") if isinstance(claims.get("discord_id"), str) else ""

    role, sse_roles, _, is_admin = resolve_user_role_and_admin(claims)

    return {
        "id": sub,
        "name": str(claims.get("name") or username or email),
        "username": str(username),
        "email": str(email),
        "avatar": str(avatar),
        "discordId": discord_id,
        "role": role,
        "sseRoles": sse_roles,
        "isAdmin": is_admin,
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
def get_quota_status(user_id, role, is_admin=False):
    unlimited = bool(is_admin) or (str(role or "").strip().lower() in UNLIMITED_ROLES)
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


def check_can_consume_pages(user_id, role, is_admin=False, requested_pages=1):
    quota = get_quota_status(user_id, role, is_admin=is_admin)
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
