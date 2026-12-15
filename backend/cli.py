"""Operator command line for a deployed EstateIQ instance.

    python -m backend.cli status
    python -m backend.cli create-admin --email ops@agency.com --name "Ops Lead"
    python -m backend.cli migrate
    python -m backend.cli backup /backups/estateiq-$(date +%F).sqlite3

The CLI uses the same configuration and database layer as the API, so a
migration or admin created here is exactly what the running service sees.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sqlite3
import sys
from datetime import datetime, timezone

from .app import create_app
from .database.migrations import initialize_database, schema_status
from .errors import ApiError
from .support.passwords import hash_password, validate_password


def _make_id(prefix: str) -> str:
    import uuid

    return f"{prefix}_{uuid.uuid4().hex[:14]}"


def _connect(app):
    conn = sqlite3.connect(str(app.config["DATABASE"]), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def cmd_status(app, args) -> int:
    conn = _connect(app)
    try:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("users", "leads", "properties", "followups", "installment_plans", "payments")
        }
        status = schema_status(conn)
    finally:
        conn.close()
    print(f"environment : {app.config['ENV']}")
    print(f"database    : {app.config['DATABASE']}")
    print(f"schema      : {status['current']}/{status['expected']} ({'up to date' if status['upToDate'] else 'MIGRATION REQUIRED'})")
    print(f"demo seed   : {'enabled' if app.config['SEED_DEMO_DATA'] else 'disabled'}")
    for table, count in counts.items():
        print(f"{table:<20}{count}")
    return 0 if status["upToDate"] else 1


def cmd_migrate(app, args) -> int:
    initialize_database(app)
    conn = _connect(app)
    try:
        status = schema_status(conn)
    finally:
        conn.close()
    print(f"schema {status['current']}/{status['expected']} — up to date")
    return 0


def cmd_create_admin(app, args) -> int:
    password = args.password or os.environ.get("ESTATEIQ_ADMIN_PASSWORD")
    if not password:
        if not sys.stdin.isatty():
            print("Provide --password or ESTATEIQ_ADMIN_PASSWORD (non-interactive session).", file=sys.stderr)
            return 2
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            print("Passwords do not match.", file=sys.stderr)
            return 2
    try:
        validate_password(
            password,
            email=args.email,
            name=args.name,
            min_length=int(app.config["PASSWORD_MIN_LENGTH"]),
            denylist_enabled=bool(app.config["PASSWORD_DENYLIST_ENABLED"]),
        )
    except ApiError as exc:
        print(f"Password rejected: {exc.message}", file=sys.stderr)
        return 2

    conn = _connect(app)
    try:
        existing = conn.execute("SELECT id FROM users WHERE email=? COLLATE NOCASE", (args.email.lower(),)).fetchone()
        if existing:
            print(f"An account with {args.email} already exists.", file=sys.stderr)
            return 1
        conn.execute(
            """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
               VALUES (?,?,?,?,'admin','',?,1,?)""",
            (
                _make_id("user"),
                args.name.strip(),
                args.email.lower().strip(),
                hash_password(password, iterations=int(app.config["PASSWORD_ITERATIONS"])),
                args.title,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"Administrator created: {args.email}")
    return 0


def cmd_backup(app, args) -> int:
    source = sqlite3.connect(str(app.config["DATABASE"]), timeout=30)
    target = sqlite3.connect(args.path)
    try:
        source.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")
    finally:
        target.close()
        source.close()
    size = os.path.getsize(args.path)
    print(f"Backup written to {args.path} ({size:,} bytes)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="backend.cli", description="EstateIQ operations CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show schema version and record counts").set_defaults(func=cmd_status)
    sub.add_parser("migrate", help="apply pending database migrations").set_defaults(func=cmd_migrate)

    admin = sub.add_parser("create-admin", help="create the first administrator for a real deployment")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument("--title", default="Administrator")
    admin.add_argument("--password", help="prefer ESTATEIQ_ADMIN_PASSWORD or the interactive prompt")
    admin.set_defaults(func=cmd_create_admin)

    backup = sub.add_parser("backup", help="write a consistent database snapshot")
    backup.add_argument("path")
    backup.set_defaults(func=cmd_backup)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = create_app()
    return int(args.func(app, args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
