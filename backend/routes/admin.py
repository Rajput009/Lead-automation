"""Administrator operations: database backup, active-user directory, and demo data reset."""
from __future__ import annotations

import io
import os
import sqlite3
import tempfile
from pathlib import Path

from flask import Flask, current_app, jsonify, send_file

from ..seed import seed_demo_data
from ..support.core import (
    ApiError,
    current_user,
    get_db,
    hash_password,
    list_response,
    parse_pagination,
    require_admin,
    require_auth,
    serialize_user,
    utc_now,
)

def register_admin_routes(app: Flask) -> None:
    @app.get("/api/backup")
    @require_auth
    def backup_database():
        require_admin()
        db_path = current_app.config["DATABASE"]
        if not os.path.exists(db_path):
            raise ApiError("Database file not found.", 404)
        # Copy through SQLite's backup API instead of streaming the live file.
        # A raw send_file can capture a write in progress (or miss WAL pages)
        # and produce a corrupt or stale snapshot.
        file_descriptor, snapshot_path = tempfile.mkstemp(prefix="estateiq-backup-", suffix=".sqlite3")
        os.close(file_descriptor)
        try:
            target = sqlite3.connect(snapshot_path)
            try:
                get_db().backup(target)
                target.execute("PRAGMA journal_mode = DELETE")
            finally:
                target.close()
            with open(snapshot_path, "rb") as handle:
                payload = handle.read()
        finally:
            try:
                os.unlink(snapshot_path)
            except OSError:
                pass
        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        return send_file(
            io.BytesIO(payload),
            as_attachment=True,
            download_name=f"estateiq-backup-{stamp}.sqlite3",
            mimetype="application/vnd.sqlite3",
        )

    @app.get("/api/users")
    @require_auth
    def users():
        """Agent directory used by assignment pickers, ordered by current workload.

        Agents receive only the fields needed to pick an assignee; administrators
        may request the full directory including email addresses.
        """
        conn = get_db()
        select_sql = (
            "SELECT u.* FROM users u WHERE u.active=1 "
            "ORDER BY CASE u.role WHEN 'admin' THEN 0 ELSE 1 END,"
            "(SELECT COUNT(*) FROM leads l WHERE l.agent_id=u.id AND l.status NOT IN ('Closed Won','Closed Lost')),"
            "u.name COLLATE NOCASE"
        )
        if current_user()["role"] == "admin":
            return list_response(
                conn,
                select_sql,
                "SELECT COUNT(*) FROM users WHERE active=1",
                [],
                serialize_user,
                parse_pagination(default_page_size=50),
            )
        from ..support.core import pagination_envelope  # local import avoids widening the public surface

        return pagination_envelope(
            conn,
            select_sql,
            "SELECT COUNT(*) FROM users WHERE active=1",
            [],
            serialize_user,
            parse_pagination(default_page_size=50),
            transform=lambda row: {
                "id": row["id"],
                "name": row["name"],
                "role": row["role"],
                "title": row["title"],
                "active": bool(row["active"]),
            },
        )

    @app.post("/api/demo/reset")
    @require_auth
    def reset_demo():
        if not current_app.config["DEMO_RESET_ENABLED"]:
            raise ApiError("Demo reset is disabled. Set ESTATEIQ_DEMO_RESET=1 in a local development environment to enable it.", 404)
        require_admin()
        conn = get_db()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in (
                "notifications", "activities", "payment_idempotency", "payments", "installments",
                "installment_plans", "followups", "deals", "leads", "property_matches",
            ):
                conn.execute(f"DELETE FROM {table}")
            seed_demo_data(
                conn,
                csv_path=Path(current_app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=current_app.config["PASSWORD_ITERATIONS"],
                seed_users=False,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return jsonify({"success": True, "message": "Synthetic demo CRM data has been restored."})
