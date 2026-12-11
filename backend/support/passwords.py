"""Password hashing and policy.

Hashes use PBKDF2-HMAC-SHA256 with a per-hash salt and an embedded iteration
count, so existing hashes keep verifying and the cost can be raised over time
(``needs_rehash`` drives transparent upgrades at login).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from ..errors import ApiError

MIN_LENGTH = 8
MAX_LENGTH = 1024
DEFAULT_ITERATIONS = 260_000

# A short, deliberately small denylist of the passwords that appear in every
# breach corpus. It is not a replacement for a full breach-list check.
COMMON_PASSWORDS = frozenset(
    {
        "password", "password1", "password123", "12345678", "123456789", "1234567890",
        "qwerty123", "qwertyuiop", "letmein1", "welcome1", "iloveyou", "admin123",
        "administrator", "changeme", "passw0rd", "abc12345", "11111111", "00000000",
        "estateiq1", "agent123",
    }
)


def hash_password(password: str, *, iterations: int | None = None) -> str:
    iterations = int(iterations or DEFAULT_ITERATIONS)
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, raw_iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(raw_iterations)
        if iterations < 10_000 or iterations > 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations).hex()
        return hmac.compare_digest(actual, expected)
    except (AttributeError, TypeError, ValueError):
        return False


def needs_rehash(encoded: str, *, iterations: int) -> bool:
    try:
        algorithm, raw_iterations, _salt, _digest = encoded.split("$", 3)
    except (AttributeError, ValueError):
        return True
    return algorithm != "pbkdf2_sha256" or int(raw_iterations) < int(iterations)


def password_problems(
    password: str,
    *,
    email: str = "",
    name: str = "",
    min_length: int = MIN_LENGTH,
    denylist_enabled: bool = True,
) -> list[str]:
    """Return human-readable policy failures; an empty list means the password is acceptable."""
    problems: list[str] = []
    if len(password) < min_length:
        problems.append(f"Password must be at least {min_length} characters.")
    if len(password) > MAX_LENGTH:
        problems.append(f"Password must be no more than {MAX_LENGTH} characters.")
    lowered = password.lower()
    if denylist_enabled:
        if lowered in COMMON_PASSWORDS:
            problems.append("Choose a password that is not a commonly used one.")
        local_part = email.split("@", 1)[0].strip().lower() if email else ""
        if local_part and len(local_part) >= 4 and local_part in lowered:
            problems.append("Password must not contain the account email address.")
        first_name = name.strip().split(" ", 1)[0].lower() if name.strip() else ""
        if first_name and len(first_name) >= 4 and first_name in lowered:
            problems.append("Password must not contain the account holder's name.")
    return problems


def validate_password(
    password: str,
    *,
    email: str = "",
    name: str = "",
    min_length: int = MIN_LENGTH,
    denylist_enabled: bool = True,
) -> str:
    """Validate a new password or raise a 400 ``ApiError`` listing every violation."""
    problems = password_problems(
        password, email=email, name=name, min_length=min_length, denylist_enabled=denylist_enabled
    )
    if problems:
        raise ApiError(" ".join(problems), 400, code="weak_password")
    return password
