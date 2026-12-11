"""EstateIQ API application factory.

Layering (dependencies point downward only):

    backend/app.py            composition root: config, handlers, routes, startup
    backend/routes/*          HTTP: parse, authorize, delegate, serialize
    backend/services/*        business rules shared across routes
    backend/database/*        schema, migrations, connection lifecycle
    backend/support/*         constants, validation, auth, serialization helpers
    backend/scoring.py        trained-model scoring (fails closed)
    backend/matching.py       property matching

Run locally with ``python3 -m backend.app``; deploy with a WSGI server using
``backend.wsgi:app`` (see ``docs/DEPLOYMENT.md``).
"""
from __future__ import annotations

import logging
import os
import re
import secrets  # noqa: F401  (re-exported: token generation lives in routes.auth)
import sys
from typing import Any

from flask import Flask
from werkzeug.serving import WSGIRequestHandler

from .config import ROOT, default_settings, is_production
from .database import close_db
from .database.migrations import ensure_column, initialize_database  # noqa: F401  (compatibility surface)
from .errors import register_error_handlers
from .observability import install_request_logging, install_security_headers, scrub_log_path  # noqa: F401
from .observability import register_health_routes
from .routes import register_all_routes
from .support import constants  # noqa: F401
from .support.core import client_ip_address, iso_datetime  # noqa: F401  (compatibility surface)

__all__ = ["create_app", "main", "ROOT"]


def configure_logging() -> None:
    """INFO-level, line-oriented logs suitable for a container log collector."""
    level = os.environ.get("ESTATEIQ_LOG_LEVEL", "INFO").upper()
    root = logging.getLogger("estateiq")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(handler)
    root.setLevel(getattr(logging, level, logging.INFO))


def _validate_production_config(app: Flask) -> None:
    """Refuse to start a production deployment with demo-only settings."""
    problems: list[str] = []
    default_secret = "estateiq-auth-rate-limit-v1"
    if app.config["AUTH_RATE_LIMIT_HASH_SECRET"] == default_secret:
        problems.append("ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET must be a unique secret")
    if app.config["SEED_DEMO_DATA"]:
        problems.append("ESTATEIQ_SEED_DEMO_DATA must be 0 so published demo accounts are not created")
    if app.config["DEMO_RESET_ENABLED"]:
        problems.append("ESTATEIQ_DEMO_RESET must be 0")
    if app.config["ALLOW_SELF_REGISTRATION"]:
        problems.append(
            "ESTATEIQ_ALLOW_SELF_REGISTRATION must be 0 (any visitor would receive an authenticated agent seat)"
        )
    if not app.config["SESSION_COOKIE_SECURE"]:
        problems.append("ESTATEIQ_COOKIE_SECURE must be 1 behind HTTPS")
    if app.config["AUTH_RATE_LIMIT_WINDOW_SECONDS"] < 60:
        problems.append("ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS should be at least 60")
    if problems:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))


def create_app(config: dict[str, Any] | None = None) -> Flask:
    configure_logging()
    app = Flask(__name__)
    app.config.from_mapping(default_settings())
    if config:
        app.config.update(config)

    if is_production(app.config["ENV"]):
        _validate_production_config(app)
    if app.config["ALLOW_SELF_REGISTRATION"]:
        app.logger.warning("Open self-registration is enabled; anyone who can reach the app can create an agent account.")
    if app.config["DEMO_RESET_ENABLED"]:
        app.logger.warning("Demo reset endpoint is enabled; never expose this outside local development.")

    app.teardown_appcontext(close_db)
    register_error_handlers(app)
    install_security_headers(app)
    install_request_logging(app)
    register_health_routes(app)
    register_all_routes(app)

    with app.app_context():
        initialize_database(app)
    return app


_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)((?<![A-Za-z0-9_])(?:eq_token|token|access_token|reset|code|password|newPassword)=)[^&\s]+"
)


class RedactingWSGIRequestHandler(WSGIRequestHandler):
    """Keep credentials that appear in query strings out of request logs."""

    def log_request(self, code: str = "-", size: str = "-") -> None:  # pragma: no cover - dev server only
        original_path = getattr(self, "path", "")
        original_requestline = getattr(self, "requestline", "")
        try:
            self.path = _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", original_path)
            self.requestline = _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", original_requestline)
            super().log_request(code, size)
        finally:
            self.path = original_path
            self.requestline = original_requestline


def main() -> None:
    """Local development server. Production must use ``backend.wsgi:app``."""
    if __name__ == "__main__":
        # `python -m backend.app` executes this file as __main__; alias it under
        # its package name so no second, divergent copy of the module exists.
        sys.modules.setdefault("backend.app", sys.modules[__name__])
        _parent = sys.modules.get("backend")
        if _parent is not None:
            _parent.app = sys.modules[__name__]

    app = create_app()
    host = os.environ.get("ESTATEIQ_API_HOST", "127.0.0.1")
    port = int(os.environ.get("ESTATEIQ_API_PORT", "5000"))
    debug = os.environ.get("ESTATEIQ_FLASK_DEBUG", "0").lower() in {"1", "true", "yes"}
    if debug:
        app.logger.warning("Flask debug mode is enabled; use only on a local machine.")
    app.config["TRUST_PROXY"] = os.environ.get("ESTATEIQ_TRUST_PROXY", "0").lower() in {"1", "true", "yes"}
    app.run(host=host, port=port, debug=debug, use_reloader=False, request_handler=RedactingWSGIRequestHandler)


if __name__ == "__main__":
    main()
