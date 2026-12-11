"""Admin team management and in-app notifications."""
from __future__ import annotations

import sqlite3

from flask import Flask, current_app, jsonify
from ..support.constants import EMAIL_PATTERN
from ..support.passwords import validate_password
from ..support.core import (
    ApiError,
    clean_text,
    current_user,
    get_db,
    hash_password,
    iso_datetime,
    local_today,
    make_id,
    parse_json_object,
    require_admin,
    require_auth,
    serialize_notification,
    serialize_user,
)


def register_team_routes(app: Flask) -> None:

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

        if not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")
        role = str(data.get("role") or "agent").strip()
        if role not in {"admin", "agent"}:
            raise ApiError("Role must be admin or agent.")
        password = validate_password(
            str(data.get("password") or ""),
            email=email,
            name=name,
            min_length=int(current_app.config.get("PASSWORD_MIN_LENGTH", 8)),
            denylist_enabled=bool(current_app.config.get("PASSWORD_DENYLIST_ENABLED", True)),
        )
        phone = clean_text(data.get("phone"), "Phone number", max_length=40)
        title = clean_text(data.get("title"), "Title", max_length=100) or ("Managing Director" if role == "admin" else "Sales Agent")
        active = data.get("active", True)
        if not isinstance(active, bool):
            raise ApiError("active must be true or false.")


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

                conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new_password), user_id))
                # A password change revokes every existing session for that account.
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            if not active:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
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

    def sync_due_notifications(conn: sqlite3.Connection, user_id: str, is_admin: bool) -> None:
        now = iso_datetime()
        today = local_today().isoformat()

        if is_admin:
            followups = conn.execute(
                """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
                   WHERE f.status='Pending' AND f.due_at<=? ORDER BY f.due_at LIMIT 100""",
                (now,),
            ).fetchall()
        else:
            followups = conn.execute(
                """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
                   WHERE f.status='Pending' AND f.due_at<=? AND f.agent_id=? AND l.agent_id=?
                   ORDER BY f.due_at LIMIT 100""",
                (now, user_id, user_id),
            ).fetchall()

        for item in followups:
            conn.execute(
                """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                   VALUES (?,?,?,?,?,?,?,NULL)""",
                (
                    f"followup_due_{item['id']}", item["agent_id"], item["lead_id"], "followup",
                    f"{item['type']} due", f"{item['lead_name']} · {item['notes'] or 'Follow-up scheduled'}", now,
                ),
            )

        if is_admin:
            payments = conn.execute(
                """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
                   FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
                   WHERE i.status<>'Paid' AND i.due_date<=? ORDER BY i.due_date LIMIT 100""",
                (today,),
            ).fetchall()
        else:
            payments = conn.execute(
                """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
                   FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
                   WHERE i.status<>'Paid' AND i.due_date<=? AND p.agent_id=? AND l.agent_id=?
                   ORDER BY i.due_date LIMIT 100""",
                (today, user_id, user_id),
            ).fetchall()

        for item in payments:
            outstanding = max(0, int(item["amount"] or 0) - int(item["paid_amount"] or 0))
            conn.execute(
                """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                   VALUES (?,?,?,?,?,?,?,NULL)""",
                (
                    f"payment_due_{item['id']}", item["agent_id"], item["lead_id"], "payment",
                    "Overdue payment" if item["due_date"] < today else "Payment due today",
                    f"{item['lead_name']} · {item['property_title']} · PKR {outstanding:,}", now,
                ),
            )
        # Retire due-date notifications that no longer apply. Reading the small
        # set of unread due notifications and issuing one executemany beats both
        # per-row UPDATEs and a NOT IN list sized by the user's workload.
        active_ids = {f"followup_due_{item['id']}" for item in followups}
        active_ids.update(f"payment_due_{item['id']}" for item in payments)
        candidates = conn.execute(
            """SELECT id FROM notifications WHERE user_id=? AND read_at IS NULL
               AND (id LIKE 'followup_due_%' OR id LIKE 'payment_due_%')""",
            (user_id,),
        ).fetchall()
        stale = [(now, row["id"]) for row in candidates if row["id"] not in active_ids]
        if stale:
            conn.executemany("UPDATE notifications SET read_at=? WHERE id=?", stale)
        conn.commit()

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
