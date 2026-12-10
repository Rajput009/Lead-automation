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

from .app import ROOT, SCHEMA_VERSION, initialize_database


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

            with patch("backend.app.ensure_column", side_effect=reject_column):
                with self.assertRaisesRegex(RuntimeError, "injected migration failure"):
                    initialize_database(app)
            self.assertEqual(self.snapshot(db_path), before)
            self.assertEqual([row[0] for row in before["versions"]], [SCHEMA_VERSION])
            self.assertEqual(before["lead_count"], 60)

            initialize_database(app)
            self.assertEqual(self.snapshot(db_path), before)

    def test_failed_new_migration_rolls_back_all_created_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "empty.sqlite3"
            app = self.make_app(db_path)
            with patch("backend.app.iso_datetime", side_effect=RuntimeError("injected version failure")):
                with self.assertRaisesRegex(RuntimeError, "injected version failure"):
                    initialize_database(app)
            conn = sqlite3.connect(db_path)
            try:
                tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            finally:
                conn.close()
            self.assertEqual(tables, [])
            initialize_database(app)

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
                self.assertEqual(conn.execute("SELECT version FROM schema_migrations").fetchall(), [(SCHEMA_VERSION,)])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 5)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 60)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
