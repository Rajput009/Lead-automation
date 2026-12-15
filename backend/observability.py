"""Structured request logging, security headers, and health probes."""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

from flask import Flask, current_app, g, jsonify, request

from .database.migrations import schema_status
from .scoring import MODEL_VERSION
from .support.core import get_db

logger = logging.getLogger("estateiq.request")

_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)((?<![A-Za-z0-9_])(?:eq_token|token|access_token|reset|code|password|newPassword)=)[^&\s]+"
)


def scrub_log_path(value: str) -> str:
    """Remove credentials that could appear in a query string."""
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", value or "")


def _wants_json() -> bool:
    return request.path.startswith("/api") or "application/json" in (request.headers.get("Accept") or "")


def install_request_logging(app: Flask) -> None:
    """Log one structured line per request with a correlation id and duration."""

    @app.before_request
    def _start_timer() -> None:
        g.request_started_at = time.perf_counter()
        incoming = (request.headers.get("X-Request-Id") or "").strip()
        g.request_id = incoming[:64] if incoming else uuid.uuid4().hex[:16]

    @app.after_request
    def _log_and_harden(response):
        started = g.pop("request_started_at", None)
        duration_ms = round((time.perf_counter() - started) * 1000, 2) if started else None
        request_id = g.get("request_id", "-")
        response.headers.setdefault("X-Request-Id", request_id)

        if request.path.startswith("/api"):
            record: dict[str, Any] = {
                "event": "request",
                "request_id": request_id,
                "method": request.method,
                "path": scrub_log_path(request.path),
                "status": response.status_code,
                "duration_ms": duration_ms,
                "user_id": (g.get("current_user")["id"] if g.get("current_user") else None),
            }
            logger.info(json.dumps(record, separators=(",", ":")))
        return response

    @app.teardown_request
    def _log_unhandled(_error: BaseException | None) -> None:
        if _error is not None and not current_app.testing:
            logger.exception("Request failed with an unhandled error", exc_info=_error)


CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'self'"
)


def install_security_headers(app: Flask) -> None:
    @app.after_request
    def _security_headers(response):
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.path.startswith("/api"):
            headers.setdefault("Content-Security-Policy", CSP_POLICY)
            headers.setdefault("Cache-Control", "no-store")
        if current_app.config.get("SESSION_COOKIE_SECURE"):
            headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


def register_health_routes(app: Flask) -> None:
    @app.get("/api/health/live")
    def health_live():
        """Process liveness: does not touch the database."""
        return jsonify({"status": "ok", "service": "estateiq-api"})

    @app.get("/api/health")
    def health():
        """Readiness: verifies the database answers and reports the model version."""
        conn = get_db()
        try:
            conn.execute("SELECT 1").fetchone()
            migrations = schema_status(conn)
        except Exception:  # pragma: no cover - only reachable with a broken database
            logger.exception("Readiness check failed")
            return jsonify({"status": "degraded", "service": "estateiq-api", "database": "unavailable"}), 503
        if not migrations["upToDate"]:
            return jsonify({"status": "degraded", "service": "estateiq-api", "database": "outdated-schema", "schema": migrations}), 503
        return jsonify(
            {
                "status": "ok",
                "service": "estateiq-api",
                "database": "sqlite",
                "model": MODEL_VERSION,
                "version": current_app.config.get("APP_VERSION", "1.1.0"),
                "env": current_app.config.get("ENV", "development"),
                "schema": migrations,
            }
        )
