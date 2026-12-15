"""Environment-driven application configuration.

All tunables are read once, in one place, with production-safe defaults. A
deployment supplies ``ESTATEIQ_*`` environment variables; tests pass an
override mapping to ``create_app``.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "instance" / "estateiq.sqlite3"
DEFAULT_SYNTHETIC_CSV = ROOT / "ml" / "data" / "leads_synthetic.csv"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:  # fail fast on a typo instead of silently using the default
        raise RuntimeError(f"{name} must be an integer, got {raw!r}.") from exc


def default_settings() -> dict[str, object]:
    return {
        "DATABASE": os.environ.get("ESTATEIQ_DATABASE", str(DEFAULT_DB_PATH)),
        "SYNTHETIC_CSV": os.environ.get("ESTATEIQ_SYNTHETIC_CSV", str(DEFAULT_SYNTHETIC_CSV)),
        "PASSWORD_ITERATIONS": _env_int("ESTATEIQ_PASSWORD_ITERATIONS", 260_000),
        # Ceiling for legacy array responses (clients that do not paginate). The
        # UI always fetches bounded pages; this only guards the old shape.
        "MAX_UNBOUNDED_ROWS": _env_int("ESTATEIQ_MAX_UNBOUNDED_ROWS", 10_000),
        "PASSWORD_MIN_LENGTH": _env_int("ESTATEIQ_PASSWORD_MIN_LENGTH", 8),
        "PASSWORD_DENYLIST_ENABLED": _env_bool("ESTATEIQ_PASSWORD_DENYLIST", True),
        "TOKEN_TTL_SECONDS": _env_int("ESTATEIQ_TOKEN_TTL_SECONDS", 7 * 24 * 60 * 60),
        "NON_REMEMBERED_TOKEN_TTL_SECONDS": _env_int("ESTATEIQ_NON_REMEMBERED_TOKEN_TTL_SECONDS", 12 * 60 * 60),
        "AUTH_RATE_LIMIT_WINDOW_SECONDS": _env_int("ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS", 900),
        "LOGIN_RATE_LIMIT_ATTEMPTS": _env_int("ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS", 5),
        "REGISTER_RATE_LIMIT_ATTEMPTS": _env_int("ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS", 5),
        "INQUIRY_RATE_LIMIT_ATTEMPTS": _env_int("ESTATEIQ_INQUIRY_RATE_LIMIT_ATTEMPTS", 10),
        "FORGOT_RATE_LIMIT_ATTEMPTS": _env_int("ESTATEIQ_FORGOT_RATE_LIMIT_ATTEMPTS", 10),
        "RESET_RATE_LIMIT_ATTEMPTS": _env_int("ESTATEIQ_RESET_RATE_LIMIT_ATTEMPTS", 10),
        "AUTH_RATE_LIMIT_HASH_SECRET": os.environ.get("ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET", "estateiq-auth-rate-limit-v1"),
        "TRUSTED_PROXY_COUNT": max(0, _env_int("ESTATEIQ_TRUSTED_PROXY_COUNT", 0)),
        "HOT_SCORE_THRESHOLD": 70,
        "WARM_SCORE_THRESHOLD": 40,
        "DEMO_RESET_ENABLED": _env_bool("ESTATEIQ_DEMO_RESET", False),
        "SEED_DEMO_DATA": _env_bool("ESTATEIQ_SEED_DEMO_DATA", True),
        # Open self-registration grants an authenticated agent seat. Off in
        # production unless deliberately enabled; admins invite staff instead.
        "ALLOW_SELF_REGISTRATION": _env_bool("ESTATEIQ_ALLOW_SELF_REGISTRATION", False),
        "ENV": os.environ.get("ESTATEIQ_ENV", "development").strip().lower(),
        "APP_VERSION": os.environ.get("ESTATEIQ_VERSION", "1.1.0"),
        "SESSION_COOKIE_SECURE": _env_bool("ESTATEIQ_COOKIE_SECURE", False),
        "MAX_CONTENT_LENGTH": 1_000_000,
        "JSON_SORT_KEYS": False,
    }


def is_production(env: str) -> bool:
    return env in {"production", "prod", "staging"}
