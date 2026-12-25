"""Admin team management and in-app notifications."""
from __future__ import annotations

import sqlite3

from flask import Flask, jsonify, request


def register_team_routes(app: Flask) -> None:
    from .app import ApiError, clean_text, current_user, get_db, iso_datetime, make_id, parse_json_object, require_admin, require_auth, serialize_user

    @app.get("/api/team")
    @require_auth
    def team():
        require_admin()
        rows = get_db().execute(
            "SELECT * FROM users ORDER BY active DESC,CASE role WHEN 'admin' THEN 0 ELSE 1 END,name COLLATE NOCASE"
        ).fetchall()
        return jsonify([serialize_user(row) for row in rows])

    @app.post("/api/team")
    @require_auth
    def team_create():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Name", required=True, max_length=100)
        if len(name) < 2:
            raise ApiError("Name must contain at least 2 characters.")
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        from .app import EMAIL_PATTERN

        if not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")
        password = str(data.get("password") or "")
        if len(password) < 8 or len(password) > 1024:
            raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
        role = str(data.get("role") or "agent").strip()
        if role not in {"admin", "agent"}:
            raise ApiError("Role must be admin or agent.")
        phone = clean_text(data.get("phone"), "Phone number", max_length=40)
        title = clean_text(data.get("title"), "Title", max_length=100) or ("Managing Director" if role == "admin" else "Sales Agent")
        active = data.get("active", True)
        if not isinstance(active, bool):
            raise ApiError("active must be true or false.")

        from .app import hash_password

        conn = get_db()
        user_id = make_id("user")
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (user_id, name, email, hash_password(password), role, phone, title, int(active), iso_datetime()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("An account with this email already exists.", 409) from None
        saved = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return jsonify(serialize_user(saved)), 201

    @app.patch("/api/team/<user_id>")
    @require_auth
    def team_update(user_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if existing is None:
                raise ApiError("User not found.", 404)

            name = clean_text(data.get("name", existing["name"]), "Name", required=True, max_length=100)
            if len(name) < 2:
                raise ApiError("Name must contain at least 2 characters.")
            email = clean_text(data.get("email", existing["email"]), "Email", required=True, max_length=254).lower()
            from .app import EMAIL_PATTERN

            if not EMAIL_PATTERN.fullmatch(email):
                raise ApiError("Enter a valid email address.")
            phone = clean_text(data.get("phone", existing["phone"]), "Phone number", max_length=40)
            title = clean_text(data.get("title", existing["title"]), "Title", max_length=100)
            role = str(data.get("role", existing["role"]) or "").strip()
            if role not in {"admin", "agent"}:
                raise ApiError("Role must be admin or agent.")
            active = data.get("active", bool(existing["active"]))
            if not isinstance(active, bool):
                raise ApiError("active must be true or false.")

            # Never strand the workspace without an active administrator.
            removing_admin = existing["role"] == "admin" and bool(existing["active"]) and (role != "admin" or not active)
            if removing_admin:
                other_admins = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id<>?", (user_id,)
                ).fetchone()[0]
                if int(other_admins) < 1:
                    raise ApiError("At least one active administrator must remain.", 409)

            conn.execute(
                "UPDATE users SET name=?,email=?,phone=?,title=?,role=?,active=? WHERE id=?",
                (name, email, phone, title, role, int(active), user_id),
            )

            new_password = str(data.get("newPassword") or "")
            if new_password:
                if len(new_password) < 8 or len(new_password) > 1024:
                    raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
                from .app import hash_password

                conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new_password), user_id))
            if not active:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                if bool(existing["active"]) and existing["role"] == "agent":
                    from .routing import handle_agent_unavailable
                    handle_agent_unavailable(
                        conn, user_id, actor_id=current_user()["id"],
                        reason="Agent deactivated", force_deactivated=True,
                    )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("An account with this email already exists.", 409) from None
        saved = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return jsonify(serialize_user(saved))


def register_notification_routes(app: Flask) -> None:
    from .app import clean_text, current_user, get_db, iso_datetime, make_id, parse_json_object, require_auth, serialize_notification, sync_due_notifications

    @app.get("/api/notifications")
    @require_auth
    def notifications():
        user = current_user()
        conn = get_db()
        sync_due_notifications(conn, user["id"], user["role"] == "admin")
        limit = 100
        rows = conn.execute(
            "SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC,id DESC LIMIT ?",
            (user["id"], limit),
        ).fetchall()
        unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL", (user["id"],)).fetchone()[0]
        items = [serialize_notification(row) for row in rows]
        return jsonify({"items": items, "notifications": items, "unreadCount": int(unread)})

    @app.post("/api/notifications")
    @require_auth
    def create_user_notification():
        data = parse_json_object()
        title = clean_text(data.get("title"), "Title", required=True, max_length=200)
        body = clean_text(data.get("body"), "Body", max_length=1000)
        lead_id = clean_text(data.get("leadId"), "Lead", max_length=100) or None
        notification_id = make_id("notification")
        conn = get_db()
        conn.execute(
            """INSERT INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (notification_id, current_user()["id"], lead_id, "custom", title, body, iso_datetime()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM notifications WHERE id=?", (notification_id,)).fetchone()
        return jsonify(serialize_notification(row)), 201

    @app.patch("/api/notifications/<notification_id>/read")
    @require_auth
    def mark_notification_read(notification_id: str):
        conn = get_db()
        cursor = conn.execute(
            "UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND read_at IS NULL",
            (iso_datetime(), notification_id, current_user()["id"]),
        )
        if cursor.rowcount == 0:
            exists = conn.execute("SELECT 1 FROM notifications WHERE id=? AND user_id=?", (notification_id, current_user()["id"])).fetchone()
            if not exists:
                conn.rollback()
                from .app import ApiError

                raise ApiError("Notification not found.", 404)
        conn.commit()
        row = conn.execute("SELECT * FROM notifications WHERE id=? AND user_id=?", (notification_id, current_user()["id"])).fetchone()
        return jsonify(serialize_notification(row))

    @app.post("/api/notifications/read-all")
    @require_auth
    def mark_all_notifications_read():
        conn = get_db()
        conn.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (iso_datetime(), current_user()["id"]))
        conn.commit()
        return jsonify({"success": True})
