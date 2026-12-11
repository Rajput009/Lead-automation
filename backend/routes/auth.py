"""Authentication: login, registration, session identity, logout, and password recovery."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import timedelta

from flask import Flask, current_app, jsonify, request


from ..support.constants import EMAIL_PATTERN
from ..support.passwords import needs_rehash, validate_password
from ..support.core import (
    SESSION_COOKIE_NAME,
    ApiError,
    clean_text,
    clear_auth_rate_limit,
    current_user,
    enforce_auth_rate_limit,
    get_db,
    hash_password,
    iso_datetime,
    make_id,
    parse_json_object,
    require_auth,
    serialize_user,
    session_ttl_seconds,
    utc_now,
    verify_password,
)


def _validated_password(data: dict, *, email: str = "", name: str = "") -> str:
    """Apply the configured password policy to a new or reset password."""
    return validate_password(
        str(data.get("password") or ""),
        email=email,
        name=name,
        min_length=int(current_app.config.get("PASSWORD_MIN_LENGTH", 8)),
        denylist_enabled=bool(current_app.config.get("PASSWORD_DENYLIST_ENABLED", True)),
    )


def _transparently_upgrade_hash(conn, user_row, password: str) -> None:
    """Raise the stored hash cost after a successful login when it is below policy."""
    target = int(current_app.config["PASSWORD_ITERATIONS"])
    if needs_rehash(user_row["password_hash"], iterations=target):
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_row["id"]))
        conn.commit()


def register_auth_routes(app: Flask) -> None:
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
        _transparently_upgrade_hash(conn, user_row, password)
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
            secure=bool(current_app.config.get("SESSION_COOKIE_SECURE", False)),
            samesite="Lax",
            max_age=session_ttl_seconds(remember_me),
            path="/",
        )
        return resp

    @app.post("/api/auth/register")
    def register():
        if not current_app.config.get("ALLOW_SELF_REGISTRATION", False):
            raise ApiError(
                "Self-registration is disabled. Ask an administrator to create your account.",
                403,
                code="registration_disabled",
            )
        enforce_auth_rate_limit("register")
        data = parse_json_object()
        name = clean_text(data.get("name"), "Name", required=True, max_length=100)
        if len(name) < 2:
            raise ApiError("Name must contain at least 2 characters.")
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        if not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")
        password = _validated_password(data, email=email, name=name)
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
            secure=bool(current_app.config.get("SESSION_COOKIE_SECURE", False)),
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
        password = _validated_password({"password": password}, email=email)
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
