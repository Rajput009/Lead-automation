"""Authentication routes, session handling, role guards, and SQLite rate limiting.

Rate limits are fixed-window counters in ``auth_rate_limits`` keyed by
client IP + scope; passwords use PBKDF2-HMAC-SHA256 (see ``hash_password``
in ``backend.app``); session tokens are stored only as SHA-256 hashes.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import sqlite3
from datetime import timedelta
from functools import wraps
from typing import Any, Callable

from flask import current_app, g, jsonify, request

from .app import (
    ApiError,
    EMAIL_PATTERN,
    MAX_REMEMBERED_SESSION_SECONDS,
    MAX_TAB_SESSION_SECONDS,
    SESSION_COOKIE_NAME,
    clean_text,
    hash_password,
    iso_datetime,
    make_id,
    parse_json_object,
    serialize_user,
    utc_now,
    verify_password,
)
from .db import get_db


def session_ttl_seconds(remember_me: bool) -> int:
    remembered = min(
        MAX_REMEMBERED_SESSION_SECONDS,
        max(1, int(current_app.config["TOKEN_TTL_SECONDS"])),
    )
    if remember_me:
        return remembered
    tab_ttl = min(
        MAX_TAB_SESSION_SECONDS,
        max(1, int(current_app.config["NON_REMEMBERED_TOKEN_TTL_SECONDS"])),
    )
    return min(remembered, tab_ttl)

def client_ip_address() -> str:
    """Resolve a client address only through explicitly trusted proxies.

    Proxies must replace (not append untrusted client values to) the forwarded
    header. ``TRUSTED_PROXY_COUNT`` controls how many rightmost proxy hops are
    trusted; with the default zero, forwarded headers are ignored.
    """
    remote = request.remote_addr or "unknown"
    trusted_count = max(0, int(current_app.config.get("TRUSTED_PROXY_COUNT", 0)))
    if trusted_count <= 0:
        return remote
    raw_forwarded = request.headers.get("X-Forwarded-For", "")
    forwarded: list[str] = []
    for item in raw_forwarded.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            forwarded.append(str(ipaddress.ip_address(candidate)))
        except ValueError:
            continue
    if not forwarded:
        return remote
    chain = forwarded + [remote]
    client_index = max(0, len(chain) - trusted_count - 1)
    return chain[client_index]

def _auth_rate_limit_key(scope: str) -> str:
    client_address = client_ip_address()
    secret = current_app.config["AUTH_RATE_LIMIT_HASH_SECRET"]
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    key_material = f"{scope}\0{client_address}".encode("utf-8")
    return hmac.new(secret, key_material, hashlib.sha256).hexdigest()

def enforce_auth_rate_limit(scope: str, *, check_only: bool = False) -> None:
    """Apply a persistent per-client fixed-window limit.

    Public registration/recovery requests count on every attempt. Login calls
    this in check-only mode before auth, then records only failed credentials.
    """
    window_seconds = max(1, int(current_app.config["AUTH_RATE_LIMIT_WINDOW_SECONDS"]))
    max_attempts = max(1, int(current_app.config[f"{scope.upper()}_RATE_LIMIT_ATTEMPTS"]))
    key_hash = _auth_rate_limit_key(scope)
    now = int(utc_now().timestamp())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT window_started,request_count FROM auth_rate_limits WHERE key_hash=?",
            (key_hash,),
        ).fetchone()
        expired = row is None or now >= int(row["window_started"]) + window_seconds
        if not expired and int(row["request_count"]) >= max_attempts:
            retry_after = max(1, int(row["window_started"]) + window_seconds - now)
            conn.commit()
            label = {"login": "sign-in", "register": "registration", "forgot": "password reset", "reset": "password reset"}.get(scope, "request")
            raise ApiError(
                f"Too many {label} attempts. Try again in {retry_after} seconds.",
                429,
                {"Retry-After": str(retry_after)},
            )
        if not check_only:
            if expired:
                conn.execute(
                    """INSERT INTO auth_rate_limits (key_hash,window_started,request_count) VALUES (?,?,1)
                       ON CONFLICT(key_hash) DO UPDATE SET window_started=excluded.window_started,request_count=1""",
                    (key_hash, now),
                )
            else:
                conn.execute(
                    "UPDATE auth_rate_limits SET request_count=request_count+1 WHERE key_hash=?",
                    (key_hash,),
                )
        conn.execute("DELETE FROM auth_rate_limits WHERE window_started<?", (now - 2 * window_seconds,))
        conn.commit()
    except ApiError:
        if conn.in_transaction:
            conn.rollback()
        raise
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        raise

def clear_auth_rate_limit(scope: str) -> None:
    key_hash = _auth_rate_limit_key(scope)
    conn = get_db()
    conn.execute("DELETE FROM auth_rate_limits WHERE key_hash=?", (key_hash,))
    conn.commit()

def require_auth(fn: Callable) -> Callable:
    """Accept bearer/custom token headers first, then the HttpOnly session cookie."""

    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any):
        header = request.headers.get("Authorization", "")
        scheme, _, bearer_token = header.partition(" ")
        candidates: list[tuple[str, str]] = []
        if scheme.lower() == "bearer" and bearer_token.strip():
            candidates.append(("authorization", bearer_token.strip()))
        x_token = (request.headers.get("X-EstateIQ-Token") or "").strip()
        if x_token:
            candidates.append(("x-token", x_token))
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token:
            candidates.append(("cookie", cookie_token))
        if not candidates:
            current_app.logger.info("Auth rejected (no bearer): %s %s", request.method, request.path)
            raise ApiError("Authentication required. Sign in and retry.", 401)
        conn = get_db()
        now = iso_datetime()
        for _, token in candidates:
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            row = conn.execute(
                """SELECT users.* FROM sessions
                   JOIN users ON users.id=sessions.user_id
                   WHERE sessions.token_hash=? AND sessions.expires_at>? AND users.active=1""",
                (token_hash, now),
            ).fetchone()
            if row is not None:
                g.current_user = row
                return fn(*args, **kwargs)
            # The presented token did not authenticate: drop its row if it is
            # an expired/revoked leftover, then try the next candidate.
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
            conn.commit()
        current_app.logger.info("Auth rejected (unknown/expired token): %s %s", request.method, request.path)
        raise ApiError("Your session is invalid or has expired. Please sign in again.", 401)
    return wrapped

def current_user() -> sqlite3.Row:
    return g.current_user

def require_admin() -> None:
    if current_user()["role"] != "admin":
        raise ApiError("Administrator access is required for this action.", 403)


def register_auth_routes(app) -> None:
    """Register login/register/session/logout/reset endpoints on the app."""
    @app.post("/api/auth/login")
    def login():
        enforce_auth_rate_limit("login", check_only=True)
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        password = str(data.get("password") or "")
        remember_me = data.get("rememberMe", True)
        if not isinstance(remember_me, bool):
            raise ApiError("rememberMe must be true or false.")
        if len(password) > 1024:
            enforce_auth_rate_limit("login")
            raise ApiError("Email or password is incorrect.", 401)
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        if user_row is None or not user_row["active"] or not verify_password(password, user_row["password_hash"]):
            enforce_auth_rate_limit("login")
            raise ApiError("Email or password is incorrect.", 401)
        token = secrets.token_urlsafe(36)
        now = utc_now()
        expires = now + timedelta(seconds=session_ttl_seconds(remember_me))
        expires_at = iso_datetime(expires)
        conn.execute("DELETE FROM sessions WHERE expires_at<=?", (iso_datetime(now),))
        conn.execute(
            "INSERT INTO sessions (token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
            (hashlib.sha256(token.encode("utf-8")).hexdigest(), user_row["id"], iso_datetime(now), expires_at),
        )
        conn.commit()
        clear_auth_rate_limit("login")
        current_app.logger.info("Login issued session for user_id=%s", user_row["id"])
        resp = jsonify({"user": serialize_user(user_row), "token": token, "expiresAt": expires_at})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            max_age=session_ttl_seconds(remember_me),
            path="/",
        )
        return resp

    @app.post("/api/auth/register")
    def register():
        enforce_auth_rate_limit("register")
        data = parse_json_object()
        name = clean_text(data.get("name"), "Name", required=True, max_length=100)
        if len(name) < 2:
            raise ApiError("Name must contain at least 2 characters.")
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        if not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")
        password = str(data.get("password") or "")
        if len(password) < 8 or len(password) > 1024:
            raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
        phone = clean_text(data.get("phone"), "Phone number", max_length=40)
        conn = get_db()
        user_id = make_id("user")
        created_at = iso_datetime()
        try:
            conn.execute(
                """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (user_id, name, email, hash_password(password), "agent", phone, "Sales Agent", 1, created_at),
            )
            token = secrets.token_urlsafe(36)
            expires_at = iso_datetime(utc_now() + timedelta(seconds=session_ttl_seconds(True)))
            conn.execute(
                "INSERT INTO sessions (token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
                (hashlib.sha256(token.encode("utf-8")).hexdigest(), user_id, created_at, expires_at),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("An account with this email already exists.", 409) from None
        user_row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        resp = jsonify({"user": serialize_user(user_row), "token": token, "expiresAt": expires_at})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            max_age=session_ttl_seconds(True),
            path="/",
        )
        return resp, 201

    @app.get("/api/auth/me")
    @require_auth
    def current_session_user():
        return jsonify(serialize_user(current_user()))

    @app.post("/api/auth/logout")
    @require_auth
    def logout():
        header = request.headers.get("Authorization", "")
        scheme, _, bearer_token = header.partition(" ")
        tokens = set()
        if scheme.lower() == "bearer" and bearer_token.strip():
            tokens.add(bearer_token.strip())
        x_token = (request.headers.get("X-EstateIQ-Token") or "").strip()
        if x_token:
            tokens.add(x_token)
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token:
            tokens.add(cookie_token)
        for token in tokens:
            get_db().execute(
                "DELETE FROM sessions WHERE token_hash=?",
                (hashlib.sha256(token.encode("utf-8")).hexdigest(),),
            )
        get_db().commit()
        resp = jsonify({"success": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    @app.post("/api/auth/forgot")
    def forgot_password():
        """Issue a reset token; expose it only when local demo delivery is enabled."""
        enforce_auth_rate_limit("forgot")
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        dev_code = None
        if user_row is not None and user_row["active"]:
            token = secrets.token_urlsafe(24)
            now = utc_now()
            conn.execute(
                "DELETE FROM password_resets WHERE user_id=? OR expires_at<=?",
                (user_row["id"], iso_datetime(now)),
            )
            conn.execute(
                "INSERT INTO password_resets (id,user_id,token_hash,created_at,expires_at) VALUES (?,?,?,?,?)",
                (
                    make_id("reset"),
                    user_row["id"],
                    hashlib.sha256(token.encode("utf-8")).hexdigest(),
                    iso_datetime(now),
                    iso_datetime(now + timedelta(minutes=30)),
                ),
            )
            conn.commit()
            if current_app.config.get("DEMO_RESET_ENABLED", False):
                dev_code = token
        response = {
            "ok": True,
            "message": "If that email exists in this workspace, a reset code has been issued.",
        }
        if current_app.config.get("DEMO_RESET_ENABLED", False):
            response["devCode"] = dev_code
        return jsonify(response)

    @app.post("/api/auth/reset")
    def reset_password():
        enforce_auth_rate_limit("reset")
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        code = str(data.get("code") or "").strip()
        password = str(data.get("newPassword") or "")
        if not code:
            raise ApiError("Enter the reset code.")
        if len(password) < 8 or len(password) > 1024:
            raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        token_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
        row = None
        if user_row is not None:
            row = conn.execute(
                "SELECT * FROM password_resets WHERE user_id=? AND token_hash=? AND expires_at>?",
                (user_row["id"], token_hash, iso_datetime()),
            ).fetchone()
        if row is None:
            raise ApiError("That reset code is invalid or has expired.", 400)
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_row["id"]))
        conn.execute("DELETE FROM password_resets WHERE user_id=?", (user_row["id"],))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_row["id"],))
        conn.commit()
        current_app.logger.info("Password reset completed email=%s", email)
        return jsonify({"ok": True, "message": "Password updated. Sign in with your new password."})
