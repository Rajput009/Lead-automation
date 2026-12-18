"""Transactional, versioned SQLite migration regressions using scratch databases."""
from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from .app import ROOT
from .database.migrations import SCHEMA_VERSION, initialize_database


class MigrationTests(unittest.TestCase):
    def make_app(self, db_path: Path) -> Flask:
        app = Flask(__name__)
        app.config.update(
            DATABASE=str(db_path),
            SYNTHETIC_CSV=ROOT / "ml" / "data" / "leads_synthetic.csv",
            PASSWORD_ITERATIONS=10_000,
            TESTING=True,
        )
        return app

    def snapshot(self, db_path: Path) -> dict:
        conn = sqlite3.connect(db_path)
        try:
            return {
                "schema": conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall(),
                "users": conn.execute("SELECT * FROM users ORDER BY id").fetchall(),
                "leads": conn.execute("SELECT * FROM leads ORDER BY id").fetchall(),
                "versions": conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall(),
                "lead_count": conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
            }
        finally:
            conn.close()

    def state_after(self, before: dict) -> dict:
        state = dict(before)
        state["versions"] = [row[:2] for row in before["versions"]]
        return state

    def state(self, db_path: Path) -> dict:
        """Snapshot without migration timestamps, which legitimately change on re-run."""
        snap = self.snapshot(db_path)
        snap["versions"] = [row[:2] for row in snap["versions"]]
        return snap

    def test_failed_migration_on_populated_db_is_atomic_and_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "migration.sqlite3"
            app = self.make_app(db_path)
            initialize_database(app)
            conn = sqlite3.connect(db_path)
            conn.execute("UPDATE users SET name='Preserved synthetic admin' WHERE id='u_admin'")
            conn.commit()
            conn.close()
            before = self.snapshot(db_path)

            def reject_column(conn, table, column, definition):  # noqa: ANN001
                raise RuntimeError("injected migration failure")

            # A database that already records this version is not re-migrated.
            initialize_database(app)
            self.assertEqual(self.state(db_path), self.state_after(before))

            # Simulate an older on-disk database that still needs migration, then
            # inject a failure: the whole upgrade must roll back atomically.
            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM schema_migrations")
            conn.commit()
            conn.close()
            unmigrated = self.state(db_path)
            with patch("backend.database.migrations.ensure_column", side_effect=reject_column):
                with self.assertRaisesRegex(RuntimeError, "injected migration failure"):
                    initialize_database(app)
            self.assertEqual(self.state(db_path), unmigrated)
            self.assertEqual(before["versions"][-1][0], SCHEMA_VERSION)
            self.assertEqual(before["lead_count"], 60)

            initialize_database(app)
            self.assertEqual(self.state(db_path), self.state_after(before))

    def test_failed_new_migration_rolls_back_all_created_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "empty.sqlite3"
            app = self.make_app(db_path)
            with patch("backend.database.migrations._iso_now", side_effect=RuntimeError("injected version failure")):
                with self.assertRaisesRegex(RuntimeError, "injected version failure"):
                    initialize_database(app)
            conn = sqlite3.connect(db_path)
            try:
                tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            finally:
                conn.close()
            self.assertEqual(tables, [])
            initialize_database(app)

    def test_database_from_older_migration_table_shape_upgrades(self) -> None:
        """A schema_migrations table without ``description`` must upgrade, not crash."""
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "older-table.sqlite3"
            app = self.make_app(db_path)
            initialize_database(app)
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    ALTER TABLE schema_migrations RENAME TO schema_migrations_old;
                    CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                    INSERT INTO schema_migrations(version, applied_at)
                        SELECT version, applied_at FROM schema_migrations_old;
                    DROP TABLE schema_migrations_old;
                    """
                )
                conn.commit()
                before = conn.execute("SELECT version,applied_at FROM schema_migrations ORDER BY version").fetchall()
            finally:
                conn.close()

            initialize_database(app)

            conn = sqlite3.connect(db_path)
            try:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(schema_migrations)")}
                self.assertIn("description", columns)
                self.assertEqual(
                    conn.execute("SELECT version,applied_at FROM schema_migrations ORDER BY version").fetchall(),
                    before,
                )
                self.assertEqual(
                    conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone(),
                    (SCHEMA_VERSION,),
                )
            finally:
                conn.close()

    def test_legacy_database_missing_newer_tables_baselines_without_data_loss(self) -> None:
        """A prototype database predating password_resets/auth_rate_limits must upgrade."""
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "legacy.sqlite3"
            app = self.make_app(db_path)
            initialize_database(app)
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("UPDATE users SET name='Preserved synthetic admin' WHERE id='u_admin'")
                conn.execute("DROP TABLE password_resets")
                conn.execute("DROP TABLE auth_rate_limits")
                conn.execute("DROP TABLE schema_migrations")
                conn.commit()
                leads_before = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            finally:
                conn.close()

            initialize_database(app)

            conn = sqlite3.connect(db_path)
            try:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("password_resets", tables)
                self.assertIn("auth_rate_limits", tables)
                self.assertEqual(
                    conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone(),
                    (SCHEMA_VERSION,),
                )
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0], leads_before)
                self.assertEqual(
                    conn.execute("SELECT name FROM users WHERE id='u_admin'").fetchone()[0],
                    "Preserved synthetic admin",
                )
            finally:
                conn.close()

    def test_concurrent_initialization_on_empty_db_is_serialized(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "concurrent.sqlite3"
            app = self.make_app(db_path)
            barrier = threading.Barrier(2)

            def run_migration() -> None:
                barrier.wait(timeout=5)
                initialize_database(app)

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(run_migration)
                second = pool.submit(run_migration)
                first.result(timeout=60)
                second.result(timeout=60)
            conn = sqlite3.connect(db_path)
            try:
                self.assertEqual(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone(), (SCHEMA_VERSION,))
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 5)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 60)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
