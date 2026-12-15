"""SQLite persistence layer.

``get_db``/``close_db`` provide one connection per request (extension point for a
future Postgres adapter), and ``transaction`` gives routes a single, explicit
write boundary instead of hand-written commit/rollback pairs.
"""
from __future__ import annotations

from .db import close_db, get_db, transaction
from .migrations import SCHEMA_VERSION, initialize_database, schema_status

__all__ = ["SCHEMA_VERSION", "close_db", "get_db", "initialize_database", "schema_status", "transaction"]
