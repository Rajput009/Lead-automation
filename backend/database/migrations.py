"""Forward-only, versioned SQLite migrations.

Each migration runs exactly once and inside its own ``BEGIN IMMEDIATE``
transaction, so a failure rolls back cleanly and the previous version stays
intact and retryable. A database created by the earlier prototype (tables but no
``schema_migrations`` row) is normalised with the idempotent declarative schema
(missing newer tables are created without touching existing rows) and then
baselined at the current version, so existing installs upgrade without data loss.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..database.schema import SCHEMA

__all__ = ["SCHEMA_VERSION", "MIGRATIONS", "initialize_database", "ensure_column", "schema_status"]

MIGRATION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    applied_at TEXT NOT NULL
);
"""


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Add a column to an existing SQLite table when it is missing."""
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    apply: Callable[[sqlite3.Connection], None]
    creates_schema: bool = False


def _noop(conn: sqlite3.Connection) -> None:
    """Version 1 is executed as one script by ``_apply_migration``."""


def _optional_columns(conn: sqlite3.Connection) -> None:
    """Version 2: additive columns and indexes introduced after the first release."""
    ensure_column(conn, "leads", "required_size", "REAL")
    ensure_column(conn, "leads", "required_bedrooms", "INTEGER")
    ensure_column(conn, "leads", "financing_readiness", "TEXT NOT NULL DEFAULT 'Unknown'")
    ensure_column(conn, "leads", "preferred_contact_time", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "leads", "outcome", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "leads", "lost_reason", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "followups", "customer_response", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "installment_plans", "property_id", "TEXT REFERENCES properties(id) ON DELETE RESTRICT")
    ensure_column(conn, "installment_plans", "deal_id", "TEXT REFERENCES deals(id) ON DELETE SET NULL")
    ensure_column(conn, "payments", "property_id", "TEXT REFERENCES properties(id) ON DELETE RESTRICT")
    ensure_column(conn, "payments", "deal_id", "TEXT REFERENCES deals(id) ON DELETE SET NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_property_date ON payments(property_id, date DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_deal_date ON payments(deal_id, date DESC)")


def _session_indexes(conn: sqlite3.Connection) -> None:
    """Version 2: index session lookups and expiry sweeps."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_password_resets_user ON password_resets(user_id)")


def _hot_path_indexes(conn: sqlite3.Connection) -> None:
    """Version 3: cover the search, filter, notification and payment list paths.

    Leads are filtered by agent + status/temperature/source and searched by
    contact prefix; follow-ups and payments are listed newest-first; the
    notification sync sweeps pending follow-ups and overdue installments.
    """
    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_leads_agent_status ON leads(agent_id, status, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_leads_temperature ON leads(temperature)",
        "CREATE INDEX IF NOT EXISTS idx_leads_source ON leads(source)",
        "CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email COLLATE NOCASE)",
        "CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at DESC)",
        # Prefix search on the raw phone column (the digit-normalising scan stays a fallback).
        "CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone)",
        # DESC so "pending first" listing can read the index in order and stop at
        # the page limit instead of building a temp B-tree for every request.
        "CREATE INDEX IF NOT EXISTS idx_followups_status_due ON followups(status DESC, due_at, id)",
        "CREATE INDEX IF NOT EXISTS idx_followups_agent_status_due ON followups(agent_id, status, due_at)",
        "CREATE INDEX IF NOT EXISTS idx_followups_lead_due ON followups(lead_id, due_at)",
        "CREATE INDEX IF NOT EXISTS idx_payments_created ON payments(created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_installments_status_due ON installments(status, due_date)",
        "CREATE INDEX IF NOT EXISTS idx_properties_status ON properties(status, title)",
    ):
        conn.execute(statement)


def _normalized_phone_index(conn: sqlite3.Connection) -> None:
    """Version 4: index duplicate detection instead of scanning on every write.

    ``phones_match`` stores the last ten digits of a phone number. Duplicate
    checks previously normalised the ``phone`` column inside the WHERE clause,
    which disqualified every index and made each import row rescan the table.
    """
    ensure_column(conn, "leads", "phone_key", "TEXT NOT NULL DEFAULT ''")
    rows = conn.execute("SELECT id,phone FROM leads").fetchall()
    updates = []
    for row in rows:
        digits = "".join(ch for ch in (row["phone"] or "") if ch.isdigit())
        if len(digits) >= 7:
            updates.append((digits[-10:], row["id"]))
    if updates:
        conn.executemany("UPDATE leads SET phone_key=? WHERE id=?", updates)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_phone_key ON leads(phone_key)")


MIGRATIONS: tuple[Migration, ...] = (
    # Version 1 bootstraps a new database, or baselines an existing prototype
    # database (all its statements are CREATE/ALTER ... IF-not-exists style).
    Migration(1, "initial schema and additive columns", _optional_columns, creates_schema=True),
    Migration(2, "session and password-reset indexes", _session_indexes),
    Migration(3, "indexes for search, filters, notifications and payment lists", _hot_path_indexes),
    Migration(4, "indexed normalised phone key for duplicate detection", _normalized_phone_index),
)

SCHEMA_VERSION = max(migration.version for migration in MIGRATIONS)


def _connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if path != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                conn.close()
                raise
            # Another initializer holds SQLite; BEGIN IMMEDIATE below still serialises migration.
    return conn


def _upgrade_migration_table(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first migration table shipped.

    Databases created before the description column existed (including the
    current production schema) must be upgraded before any new version row is
    written, otherwise ``_record`` fails with "no column named description".
    """
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if exists:
        ensure_column(conn, "schema_migrations", "description", "TEXT NOT NULL DEFAULT ''")


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not has_table:
        return set()
    return {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations").fetchall()}


def _has_legacy_schema(conn: sqlite3.Connection) -> bool:
    """True for an unversioned database created by the earlier prototype."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='leads'"
    ).fetchone() is not None


def _record(conn: sqlite3.Connection, migration: Migration) -> None:
    conn.execute(
        "INSERT INTO schema_migrations(version,description,applied_at) VALUES (?,?,?)",
        (migration.version, migration.description, _iso_now()),
    )


def _already_applied(conn: sqlite3.Connection, version: int) -> bool:
    """Re-check inside the write lock: another process may have migrated first."""
    return conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone() is not None


def _apply_migration(conn: sqlite3.Connection, migration: Migration) -> None:
    if migration.creates_schema:
        # The first migration creates the version table and the whole schema in
        # ONE script/transaction, so a failure leaves an empty database and a
        # success is visible atomically to concurrent initializers.
        # (executescript commits any pending transaction, hence the explicit BEGIN.)
        conn.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_TABLE + "\n" + SCHEMA)
        try:
            if _already_applied(conn, migration.version):
                conn.rollback()
                return
            migration.apply(conn)
            _record(conn, migration)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if _already_applied(conn, migration.version):
            conn.commit()
            return
        migration.apply(conn)
        _record(conn, migration)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _baseline_legacy_database(conn: sqlite3.Connection) -> None:
    """Mark an existing prototype database as current after normalising it.

    The declarative schema runs first so tables added after the prototype was
    created (for example ``password_resets`` and ``auth_rate_limits``) exist
    before later migrations create indexes on them. All ``CREATE`` statements
    are ``IF NOT EXISTS``, so existing rows are preserved.
    """
    conn.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_TABLE + "\n" + SCHEMA)
    try:
        for migration in MIGRATIONS:
            migration.apply(conn)
            _record(conn, migration)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def initialize_database(app) -> None:
    """Create or upgrade the SQLite database; seed demo data only when enabled."""
    from ..seed import seed_demo_data
    from ..support.core import hash_password

    path = str(app.config["DATABASE"])
    conn = _connect(path)
    try:
        _upgrade_migration_table(conn)
        applied = _applied_versions(conn)
        if not applied and _has_legacy_schema(conn):
            _baseline_legacy_database(conn)
            applied = _applied_versions(conn)

        for migration in MIGRATIONS:
            if migration.version in applied:
                continue
            _apply_migration(conn, migration)

        if app.config.get("SEED_DEMO_DATA", True) and conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            conn.execute("BEGIN IMMEDIATE")
            try:
                seed_demo_data(
                    conn,
                    csv_path=Path(app.config["SYNTHETIC_CSV"]),
                    password_hasher=hash_password,
                    iterations=app.config["PASSWORD_ITERATIONS"],
                    commit=False,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

        if _ownership_needs_repair(conn):
            _repair_ownership(conn)
    finally:
        conn.close()


def _ownership_needs_repair(conn: sqlite3.Connection) -> bool:
    """Cheap existence check before the (rarer) ownership repair write."""
    return bool(
        conn.execute(
            """SELECT 1 FROM followups
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=followups.lead_id) LIMIT 1"""
        ).fetchone()
        or conn.execute(
            """SELECT 1 FROM installment_plans
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=installment_plans.lead_id) LIMIT 1"""
        ).fetchone()
    )


def _repair_ownership(conn: sqlite3.Connection) -> None:
    """Repair denormalised owner columns left stale by pre-fix lead transfers.

    ``activities`` is intentionally untouched: its ``agent_id`` is audit history.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """UPDATE followups SET agent_id=(SELECT leads.agent_id FROM leads WHERE leads.id=followups.lead_id)
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=followups.lead_id)"""
        )
        conn.execute(
            """UPDATE installment_plans SET agent_id=(SELECT leads.agent_id FROM leads WHERE leads.id=installment_plans.lead_id)
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=installment_plans.lead_id)"""
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def schema_status(conn: sqlite3.Connection) -> dict[str, object]:
    """Applied and expected schema versions, for diagnostics and health checks."""
    applied = sorted(_applied_versions(conn))
    current = applied[-1] if applied else 0
    return {"current": current, "expected": SCHEMA_VERSION, "upToDate": current == SCHEMA_VERSION}
