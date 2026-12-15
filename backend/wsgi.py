"""WSGI entry point for production servers.

    gunicorn --workers 3 --bind 0.0.0.0:8000 --access-logfile - backend.wsgi:app

Concurrency note: SQLite allows one writer at a time. Multiple worker
*processes* are safe because each request takes ``BEGIN IMMEDIATE`` and waits on
``busy_timeout``; keep the worker count modest and run the database on fast
local disk. Moving to Postgres is a driver swap in ``backend/database``.
"""
from __future__ import annotations

from .app import create_app

app = create_app()
