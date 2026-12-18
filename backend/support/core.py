"""Shared infrastructure: errors, time, ids, connection lifecycle, validation, auth, serialization.

Routes and services import from here; nothing in this module imports route code.
"""
from __future__ import annotations

import calendar
import hashlib
import hmac
import ipaddress
import json
import math
import re
import secrets
import sqlite3
import uuid
from datetime import date, datetime, time, timezone
from functools import wraps
from typing import Any, Callable

from flask import current_app, g, jsonify, request

from ..errors import ApiError
from .passwords import DEFAULT_ITERATIONS  # single application error type, re-exported for routes
from ..database.db import close_db, get_db, transaction  # noqa: F401  (re-exported for routes)
from ..database.migrations import initialize_database  # noqa: F401  (re-exported for app factory)
from ..matching import match_properties
from ..scoring import MODEL_VERSION, features_from_lead, predict, predict_many
from .constants import (
    EMAIL_PATTERN,
    FINANCING_READINESS,
    LEAD_LOST_REASONS,
    LEAD_OUTCOMES,
    LEAD_STATUSES,
    MAX_PAGE_SIZE,
    MAX_REMEMBERED_SESSION_SECONDS,
    MAX_TAB_SESSION_SECONDS,
    PAKISTAN_TZ,
    PROPERTY_SIZE_UNITS,
    PROPERTY_STATUSES,
    PROPERTY_TYPES,
    PURPOSES,
    SOURCES,
    TIMELINES,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_datetime(value: datetime | None = None) -> str:
    value = value or utc_now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local_today() -> date:
    return datetime.now(PAKISTAN_TZ).date()


def make_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:14]}"


def hash_password(password: str, *, iterations: int | None = None) -> str:
    """Hash a new password (PBKDF2-HMAC-SHA256, per-hash salt, embedded cost)."""
    from .passwords import hash_password as _hash

    iterations = int(iterations or current_app.config.get("PASSWORD_ITERATIONS", DEFAULT_ITERATIONS))
    return _hash(password, iterations=iterations)


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time verification that tolerates malformed stored hashes."""
    from .passwords import verify_password as _verify

    return _verify(password, encoded)


def add_months(value: date, months: int) -> date:
    """Calendar month arithmetic used for installment dates (clamps to month end)."""
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def parse_json_object() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Send a JSON object in the request body.", 400)
    return data


def clean_text(value: Any, field: str, *, required: bool = False, max_length: int = 300, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    if required and not text:
        raise ApiError(f"{field} is required.")
    if len(text) > max_length:
        raise ApiError(f"{field} must be {max_length} characters or fewer.")
    return text


def parse_optional_number(value: Any, field: str, *, minimum: float = 0.0, maximum: float | None = None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError(f"{field} must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a number.") from None
    if not math.isfinite(number):
        raise ApiError(f"{field} must be a finite number.")
    if number < minimum:
        raise ApiError(f"{field} must be at least {minimum}.")
    if maximum is not None and number > maximum:
        raise ApiError(f"{field} must be no more than {maximum}.")
    return number


def parse_integer(value: Any, field: str, *, minimum: int | None = None, maximum: int | None = None, default: int | None = None) -> int:
    if value is None or value == "":
        if default is not None:
            return default
        raise ApiError(f"{field} is required.")
    if isinstance(value, bool):
        raise ApiError(f"{field} must be a whole number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a whole number.") from None
    if not math.isfinite(number) or not number.is_integer():
        raise ApiError(f"{field} must be a whole number.")
    result = int(number)
    if minimum is not None and result < minimum:
        raise ApiError(f"{field} must be at least {minimum}.")
    if maximum is not None and result > maximum:
        raise ApiError(f"{field} must be no more than {maximum}.")
    return result


def parse_pagination(*, default_page_size: int = 50) -> dict[str, int] | None:
    """Parse optional 1-based pagination. Omitting both params preserves array responses."""
    if "page" not in request.args and "pageSize" not in request.args:
        return None
    page = parse_integer(request.args.get("page", 1), "page", minimum=1, maximum=1_000_000, default=1)
    page_size = parse_integer(
        request.args.get("pageSize", default_page_size),
        "pageSize",
        minimum=1,
        maximum=MAX_PAGE_SIZE,
        default=default_page_size,
    )
    return {"page": page, "pageSize": page_size}


def pagination_envelope(
    conn: sqlite3.Connection,
    select_sql: str,
    count_sql: str,
    args: list[Any],
    serializer: Callable[[sqlite3.Row], dict[str, Any]],
    pagination: dict[str, int] | None,
    *,
    transform: Callable[[sqlite3.Row], dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
    columns: str | None = None,
    max_rows: int | None = None,
):
    """Paginate a collection.

    ``transform`` lets a route project a row to a narrower shape (for example,
    hiding email addresses from non-administrators) while keeping counts and
    pagination metadata identical. ``columns`` narrows the SELECT itself, which
    matters most on the unbounded (legacy array) path where the whole collection
    is streamed to the client.
    """
    if columns:
        prefix = select_sql.split(" FROM ", 1)
        if len(prefix) == 2:
            select_sql = f"{prefix[0].split('SELECT ', 1)[0]}SELECT {columns} FROM {prefix[1]}"

    def render(row: sqlite3.Row) -> dict[str, Any]:
        return transform(row) if transform is not None else serializer(row)

    if pagination is None:
        # Legacy array shape, still capped so one request cannot stream an
        # entire multi-year book of business into memory.
        truncated = False
        if max_rows is not None and max_rows > 0:
            rows = conn.execute(f"{select_sql} LIMIT {int(max_rows) + 1}", args).fetchall()
            truncated = len(rows) > max_rows
            rows = rows[:max_rows]
        else:
            rows = conn.execute(select_sql, args).fetchall()
        response = jsonify([render(row) for row in rows])
        if truncated:
            response.headers["X-EQ-Result-Truncated"] = "true"
            response.headers["X-EQ-Result-Limit"] = str(max_rows)
        return response

    total = int(conn.execute(count_sql, args).fetchone()[0])
    page_size = pagination["pageSize"]
    total_pages = max(1, math.ceil(total / page_size))
    page_number = min(pagination["page"], total_pages)
    offset = (page_number - 1) * page_size
    rows = conn.execute(f"{select_sql} LIMIT ? OFFSET ?", [*args, page_size, offset]).fetchall()
    result: dict[str, Any] = {
        "items": [render(row) for row in rows],
        "pagination": {
            "page": page_number,
            "pageSize": page_size,
            "totalItems": total,
            "totalPages": total_pages,
            "hasNext": page_number < total_pages,
            "hasPrevious": page_number > 1,
        },
    }
    if extra:
        result.update(extra)
    return jsonify(result)


def list_response(
    conn: sqlite3.Connection,
    select_sql: str,
    count_sql: str,
    args: list[Any],
    serializer: Callable[[sqlite3.Row], dict[str, Any]],
    pagination: dict[str, int] | None,
    *,
    extra: dict[str, Any] | None = None,
    max_rows: int | None = None,
):
    """Return the legacy array or a bounded page envelope for a collection route."""
    if pagination is None:
        # Legacy array shape: still bounded, so a single unbounded request can
        # never stream an entire multi-year book of business into memory.
        truncated = False
        if max_rows is not None and max_rows > 0:
            rows = conn.execute(f"{select_sql} LIMIT {int(max_rows) + 1}", args).fetchall()
            truncated = len(rows) > max_rows
            rows = rows[:max_rows]
        else:
            rows = conn.execute(select_sql, args).fetchall()
        response = jsonify([serializer(row) for row in rows])
        if truncated:
            response.headers["X-EQ-Result-Truncated"] = "true"
            response.headers["X-EQ-Result-Limit"] = str(max_rows)
        return response

    total = int(conn.execute(count_sql, args).fetchone()[0])
    page_size = pagination["pageSize"]
    total_pages = max(1, math.ceil(total / page_size))
    page_number = min(pagination["page"], total_pages)
    offset = (page_number - 1) * page_size
    rows = conn.execute(f"{select_sql} LIMIT ? OFFSET ?", [*args, page_size, offset]).fetchall()
    result: dict[str, Any] = {
        "items": [serializer(row) for row in rows],
        "pagination": {
            "page": page_number,
            "pageSize": page_size,
            "totalItems": total,
            "totalPages": total_pages,
            "hasNext": page_number < total_pages,
            "hasPrevious": page_number > 1,
        },
    }
    if extra:
        result.update(extra)
    return jsonify(result)


def session_ttl_seconds(remember_me: bool) -> int:
    remembered = min(
        MAX_REMEMBERED_SESSION_SECONDS,
        max(1, int(current_app.config["TOKEN_TTL_SECONDS"])),
    )
    if remember_me:
        return remembered
    tab_ttl = min(
        MAX_TAB_SESSION_SECONDS,
        max(1, int(current_app.config["NON_REMEMBERED_TOKEN_TTL_SECONDS"])),
    )
    return min(remembered, tab_ttl)


def client_ip_address() -> str:
    """Resolve a client address only through explicitly trusted proxies.

    Proxies must replace (not append untrusted client values to) the forwarded
    header. ``TRUSTED_PROXY_COUNT`` controls how many rightmost proxy hops are
    trusted; with the default zero, forwarded headers are ignored.
    """
    remote = request.remote_addr or "unknown"
    trusted_count = max(0, int(current_app.config.get("TRUSTED_PROXY_COUNT", 0)))
    if trusted_count <= 0:
        return remote
    raw_forwarded = request.headers.get("X-Forwarded-For", "")
    forwarded: list[str] = []
    for item in raw_forwarded.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            forwarded.append(str(ipaddress.ip_address(candidate)))
        except ValueError:
            continue
    if not forwarded:
        return remote
    chain = forwarded + [remote]
    client_index = max(0, len(chain) - trusted_count - 1)
    return chain[client_index]


def _auth_rate_limit_key(scope: str) -> str:
    client_address = client_ip_address()
    secret = current_app.config["AUTH_RATE_LIMIT_HASH_SECRET"]
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    key_material = f"{scope}\0{client_address}".encode("utf-8")
    return hmac.new(secret, key_material, hashlib.sha256).hexdigest()


def enforce_auth_rate_limit(scope: str, *, check_only: bool = False) -> None:
    """Apply a persistent per-client fixed-window limit.

    Public registration/recovery requests count on every attempt. Login calls
    this in check-only mode before auth, then records only failed credentials.
    """
    window_seconds = max(1, int(current_app.config["AUTH_RATE_LIMIT_WINDOW_SECONDS"]))
    max_attempts = max(1, int(current_app.config[f"{scope.upper()}_RATE_LIMIT_ATTEMPTS"]))
    key_hash = _auth_rate_limit_key(scope)
    now = int(utc_now().timestamp())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT window_started,request_count FROM auth_rate_limits WHERE key_hash=?",
            (key_hash,),
        ).fetchone()
        expired = row is None or now >= int(row["window_started"]) + window_seconds
        if not expired and int(row["request_count"]) >= max_attempts:
            retry_after = max(1, int(row["window_started"]) + window_seconds - now)
            conn.commit()
            label = {"login": "sign-in", "register": "registration", "forgot": "password reset", "reset": "password reset"}.get(scope, "request")
            raise ApiError(
                f"Too many {label} attempts. Try again in {retry_after} seconds.",
                429,
                {"Retry-After": str(retry_after)},
            )
        if not check_only:
            if expired:
                conn.execute(
                    """INSERT INTO auth_rate_limits (key_hash,window_started,request_count) VALUES (?,?,1)
                       ON CONFLICT(key_hash) DO UPDATE SET window_started=excluded.window_started,request_count=1""",
                    (key_hash, now),
                )
            else:
                conn.execute(
                    "UPDATE auth_rate_limits SET request_count=request_count+1 WHERE key_hash=?",
                    (key_hash,),
                )
        conn.execute("DELETE FROM auth_rate_limits WHERE window_started<?", (now - 2 * window_seconds,))
        conn.commit()
    except ApiError:
        if conn.in_transaction:
            conn.rollback()
        raise
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        raise


def clear_auth_rate_limit(scope: str) -> None:
    key_hash = _auth_rate_limit_key(scope)
    conn = get_db()
    conn.execute("DELETE FROM auth_rate_limits WHERE key_hash=?", (key_hash,))
    conn.commit()


def parse_date(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ApiError(f"{field} must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except (TypeError, ValueError):
        raise ApiError(f"{field} must use YYYY-MM-DD format.") from None


def parse_timestamp(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApiError(f"{field} must be a valid ISO 8601 date/time.")
    raw = value.strip()
    try:
        if len(raw) == 10:
            parsed = datetime.combine(date.fromisoformat(raw), time.min, tzinfo=timezone.utc)
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a valid ISO 8601 date/time.") from None
    return iso_datetime(parsed)


def enum_value(value: Any, field: str, options: set[str], *, default: str | None = None) -> str:
    normalized = str(value if value is not None else default or "").strip()
    if normalized not in options:
        valid = ", ".join(sorted(options))
        raise ApiError(f"{field} must be one of: {valid}.")
    return normalized


def serialize_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"],
        "phone": row["phone"], "title": row["title"], "active": bool(row["active"]), "createdAt": row["created_at"],
    }


def serialize_lead(row: sqlite3.Row) -> dict[str, Any]:
    raw_factors = row["factors_json"]
    if raw_factors and raw_factors not in ("[]", "", "null"):
        try:
            factors = json.loads(raw_factors)
        except (TypeError, json.JSONDecodeError):
            factors = []
    else:
        factors = []
    return {
        "id": row["id"], "name": row["name"], "email": row["email"], "phone": row["phone"],
        "source": row["source"], "propertyType": row["property_type"], "propertyTitle": row["property_title"],
        "location": row["location"], "budgetMin": row["budget_min"], "budgetMax": row["budget_max"],
        "purpose": row["purpose"], "timeline": row["timeline"], "status": row["status"],
        "temperature": row["temperature"], "score": row["score"], "probability": row["probability"],
        "factors": factors, "modelVersion": row["model_version"], "agentId": row["agent_id"], "notes": row["notes"],
        "createdAt": row["created_at"], "updatedAt": row["updated_at"], "lastContactAt": row["last_contact_at"],
        "followupsDone": row["followups_done"],
        "requiredSize": row["required_size"] if "required_size" in row.keys() else None,
        "requiredBedrooms": row["required_bedrooms"] if "required_bedrooms" in row.keys() else None,
        "financingReadiness": row["financing_readiness"] if "financing_readiness" in row.keys() else "Unknown",
        "preferredContactTime": row["preferred_contact_time"] if "preferred_contact_time" in row.keys() else "",
        "outcome": row["outcome"] if "outcome" in row.keys() else "",
        "lostReason": row["lost_reason"] if "lost_reason" in row.keys() else "",
    }


# Columns read by the summary projection; the SELECT and serializer must agree.
LEAD_SUMMARY_COLUMNS = (
    "id", "name", "email", "phone", "source", "property_type", "property_title", "location",
    "budget_min", "budget_max", "purpose", "timeline", "status", "temperature", "score",
    "agent_id", "created_at", "lost_reason",
)


def serialize_lead_summary(row: sqlite3.Row) -> dict[str, Any]:
    """Compact lead shape for dashboards, analytics and pickers.

    Omits notes, scoring factors and other detail fields that these screens never
    read, which roughly halves the payload of full-collection fetches.
    """
    keys = row.keys()
    return {
        "id": row["id"], "name": row["name"], "email": row["email"], "phone": row["phone"],
        "source": row["source"], "propertyType": row["property_type"], "propertyTitle": row["property_title"],
        "location": row["location"], "budgetMin": row["budget_min"], "budgetMax": row["budget_max"],
        "purpose": row["purpose"], "timeline": row["timeline"], "status": row["status"],
        "temperature": row["temperature"], "score": row["score"], "agentId": row["agent_id"],
        "createdAt": row["created_at"],
        "lostReason": row["lost_reason"] if "lost_reason" in keys else "",
    }


def serialize_followup(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "type": row["type"],
        "dueAt": row["due_at"], "status": row["status"], "completedAt": row["completed_at"],
        "outcome": row["outcome"], "notes": row["notes"], "createdAt": row["created_at"],
        "customerResponse": row["customer_response"] if "customer_response" in row.keys() else "",
    }


def serialize_property(row: sqlite3.Row) -> dict[str, Any]:
    try:
        features = json.loads(row["features_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        features = []
    return {
        "id": row["id"], "propertyTitle": row["title"], "title": row["title"], "location": row["location"],
        "propertyType": row["property_type"], "purpose": row["purpose"], "price": row["price"],
        "size": row["size"], "sizeUnit": row["size_unit"], "bedrooms": row["bedrooms"],
        "features": features if isinstance(features, list) else [], "status": row["status"],
        "imageUrl": row["image_url"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_plan(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"],
        "propertyTitle": row["property_title"],
        "propertyId": row["property_id"] if "property_id" in row.keys() else None,
        "dealId": row["deal_id"] if "deal_id" in row.keys() else None,
        "totalAmount": row["total_amount"], "downPayment": row["down_payment"],
        "installmentsCount": row["installments_count"], "frequency": row["frequency"], "startDate": row["start_date"],
        "status": row["status"], "createdAt": row["created_at"],
    }


def serialize_deal(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "propertyId": row["property_id"], "agentId": row["agent_id"],
        "stage": row["stage"], "agreedPrice": row["agreed_price"], "bookingAmount": row["booking_amount"],
        "notes": row["notes"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_notification(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "type": row["type"], "title": row["title"],
        "body": row["body"], "createdAt": row["created_at"], "readAt": row["read_at"],
        "unread": row["read_at"] is None,
    }


def serialize_installment(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "planId": row["plan_id"], "number": row["number"], "dueDate": row["due_date"],
        "amount": row["amount"], "paidAmount": row["paid_amount"], "status": row["status"], "paidDate": row["paid_date"],
    }


def serialize_payment(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "installmentId": row["installment_id"], "planId": row["plan_id"], "leadId": row["lead_id"],
        "propertyId": row["property_id"] if "property_id" in row.keys() else None,
        "dealId": row["deal_id"] if "deal_id" in row.keys() else None,
        "amount": row["amount"], "date": row["date"], "method": row["method"], "reference": row["reference"],
        "receiptNo": row["receipt_no"],
    }


def serialize_activity(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "type": row["type"], "text": row["text"], "at": row["at"]}


def record_activity(conn: sqlite3.Connection, lead_id: str | None, agent_id: str | None, event_type: str, text: str, *, at: str | None = None) -> None:
    conn.execute(
        "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
        (make_id("act"), lead_id, agent_id, event_type, text, at or iso_datetime()),
    )


def create_notification(
    conn: sqlite3.Connection,
    user_id: str | None,
    lead_id: str | None,
    notification_type: str,
    title: str,
    body: str = "",
    *,
    notification_id: str | None = None,
) -> None:
    if not user_id:
        return
    conn.execute(
        """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
           VALUES (?,?,?,?,?,?,?,NULL)""",
        (notification_id or make_id("notification"), user_id, lead_id, notification_type, title, body, iso_datetime()),
    )


def sync_due_notifications(conn: sqlite3.Connection, user_id: str, is_admin: bool) -> None:
    """Create/retire due reminder notifications without duplicating them.

    Shared by ``GET /api/notifications`` and the shell's ``GET /api/bootstrap``
    so both entry points see the same reminders.
    """
    now = iso_datetime()
    today = local_today().isoformat()

    if is_admin:
        followups = conn.execute(
            """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
               WHERE f.status='Pending' AND f.due_at<=? ORDER BY f.due_at LIMIT 100""",
            (now,),
        ).fetchall()
    else:
        followups = conn.execute(
            """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
               WHERE f.status='Pending' AND f.due_at<=? AND f.agent_id=? AND l.agent_id=?
               ORDER BY f.due_at LIMIT 100""",
            (now, user_id, user_id),
        ).fetchall()

    for item in followups:
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"followup_due_{item['id']}", item["agent_id"], item["lead_id"], "followup",
                f"{item['type']} due", f"{item['lead_name']} · {item['notes'] or 'Follow-up scheduled'}", now,
            ),
        )

    if is_admin:
        payments = conn.execute(
            """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
               FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
               WHERE i.status<>'Paid' AND i.due_date<=? ORDER BY i.due_date LIMIT 100""",
            (today,),
        ).fetchall()
    else:
        payments = conn.execute(
            """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
               FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
               WHERE i.status<>'Paid' AND i.due_date<=? AND p.agent_id=? AND l.agent_id=?
               ORDER BY i.due_date LIMIT 100""",
            (today, user_id, user_id),
        ).fetchall()

    for item in payments:
        outstanding = max(0, int(item["amount"] or 0) - int(item["paid_amount"] or 0))
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"payment_due_{item['id']}", item["agent_id"], item["lead_id"], "payment",
                "Overdue payment" if item["due_date"] < today else "Payment due today",
                f"{item['lead_name']} · {item['property_title']} · PKR {outstanding:,}", now,
            ),
        )

    # Retire due-date notifications that no longer apply. Reading the small set
    # of unread due notifications and issuing one executemany beats per-row
    # UPDATEs and a NOT IN list sized by the user's workload.
    active_ids = {f"followup_due_{item['id']}" for item in followups}
    active_ids.update(f"payment_due_{item['id']}" for item in payments)
    candidates = conn.execute(
        """SELECT id FROM notifications WHERE user_id=? AND read_at IS NULL
           AND (id LIKE 'followup_due_%' OR id LIKE 'payment_due_%')""",
        (user_id,),
    ).fetchall()
    stale = [(now, row["id"]) for row in candidates if row["id"] not in active_ids]
    if stale:
        conn.executemany("UPDATE notifications SET read_at=? WHERE id=?", stale)
    conn.commit()


def persist_property_matches(conn: sqlite3.Connection, lead_id: str, result: dict[str, Any]) -> None:
    conn.execute("DELETE FROM property_matches WHERE lead_id=?", (lead_id,))
    generated_at = iso_datetime()
    for item in result.get("matches") or []:
        conn.execute(
            """INSERT OR REPLACE INTO property_matches
               (id,lead_id,property_id,match_score,matching_reasons_json,unmet_requirements_json,match_type,generated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                make_id("match"), lead_id, item.get("propertyId"), int(item.get("matchScore") or 0),
                json.dumps(item.get("matchingReasons") or [], ensure_ascii=False),
                json.dumps(item.get("unmetRequirements") or [], ensure_ascii=False),
                item.get("matchType") or "exact", generated_at,
            ),
        )


def lead_matching_response(conn: sqlite3.Connection, lead_id: str, *, limit: int = 5) -> dict[str, Any]:
    lead_row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if lead_row is None:
        raise ApiError("Lead not found.", 404)
    property_rows = conn.execute("SELECT * FROM properties WHERE status='Available' ORDER BY title COLLATE NOCASE").fetchall()
    result = match_properties(serialize_lead(lead_row), [serialize_property(row) for row in property_rows], limit=limit)
    persist_property_matches(conn, lead_id, result)
    return result


# HttpOnly mirror of the bearer token, set at login. It lets the browser
# authenticate automatically even when a proxy/tunnel in front of the app
# (e.g. the Arena LM preview) strips the Authorization header.
SESSION_COOKIE_NAME = "estateiq_session"


def require_auth(fn: Callable) -> Callable:
    """Accept bearer/custom token headers first, then the HttpOnly session cookie."""

    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any):
        header = request.headers.get("Authorization", "")
        scheme, _, bearer_token = header.partition(" ")
        candidates: list[tuple[str, str]] = []
        if scheme.lower() == "bearer" and bearer_token.strip():
            candidates.append(("authorization", bearer_token.strip()))
        x_token = (request.headers.get("X-EstateIQ-Token") or "").strip()
        if x_token:
            candidates.append(("x-token", x_token))
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token:
            candidates.append(("cookie", cookie_token))
        if not candidates:
            current_app.logger.info("Auth rejected (no bearer): %s %s", request.method, request.path)
            raise ApiError("Authentication required. Sign in and retry.", 401)
        conn = get_db()
        now = iso_datetime()
        for _, token in candidates:
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            row = conn.execute(
                """SELECT users.* FROM sessions
                   JOIN users ON users.id=sessions.user_id
                   WHERE sessions.token_hash=? AND sessions.expires_at>? AND users.active=1""",
                (token_hash, now),
            ).fetchone()
            if row is not None:
                g.current_user = row
                return fn(*args, **kwargs)
            # The presented token did not authenticate: drop its row if it is
            # an expired/revoked leftover, then try the next candidate.
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
            conn.commit()
        current_app.logger.info("Auth rejected (unknown/expired token): %s %s", request.method, request.path)
        raise ApiError("Your session is invalid or has expired. Please sign in again.", 401)
    return wrapped


def current_user() -> sqlite3.Row:
    return g.current_user


def require_admin() -> None:
    if current_user()["role"] != "admin":
        raise ApiError("Administrator access is required for this action.", 403)


def active_agent(conn: sqlite3.Connection, agent_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id=? AND role='agent' AND active=1", (agent_id,)).fetchone()
    if row is None:
        raise ApiError("Choose an active sales agent.", 400)
    return row


def get_visible_lead(conn: sqlite3.Connection, lead_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
        raise ApiError("Lead not found.", 404)
    return row


def get_visible_plan(conn: sqlite3.Connection, plan_id: str) -> sqlite3.Row:
    row = conn.execute(
        """SELECT p.*,l.agent_id AS lead_agent_id
           FROM installment_plans p JOIN leads l ON l.id=p.lead_id WHERE p.id=?""",
        (plan_id,),
    ).fetchone()
    user = current_user()
    if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
        raise ApiError("Installment plan not found.", 404)
    return row


def property_values(data: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    old = existing or {}
    merged: dict[str, Any] = dict(old)
    merged.update(data)
    if data.get("title") is not None and data.get("propertyTitle") is None:
        merged["propertyTitle"] = data["title"]
    title = clean_text(merged.get("propertyTitle") or merged.get("title"), "Property title", required=True, max_length=200)
    location = clean_text(merged.get("location"), "Location", required=True, max_length=200)
    property_type = enum_value(merged.get("propertyType"), "Property type", PROPERTY_TYPES)
    purpose = enum_value(merged.get("purpose", "Buy"), "Purpose", PURPOSES, default="Buy")
    if merged.get("price") is None or merged.get("price") == "":
        raise ApiError("Price is required.")
    price = parse_integer(merged.get("price"), "Price", minimum=0, maximum=10**15)
    size = parse_optional_number(merged.get("size"), "Size", minimum=0, maximum=10**12)
    size_unit = enum_value(merged.get("sizeUnit", "sqft"), "Size unit", PROPERTY_SIZE_UNITS, default="sqft")
    bedrooms_raw = merged.get("bedrooms")
    bedrooms = None if bedrooms_raw is None or bedrooms_raw == "" else parse_integer(bedrooms_raw, "Bedrooms", minimum=0, maximum=100, default=0)
    status = enum_value(merged.get("status", "Available"), "Property status", PROPERTY_STATUSES, default="Available")
    image_url = clean_text(merged.get("imageUrl"), "Image URL", max_length=1000)
    raw_features = merged.get("features") or []
    if isinstance(raw_features, str):
        raw_features = [part.strip() for part in raw_features.split(",") if part.strip()]
    if not isinstance(raw_features, list):
        raise ApiError("Features must be a list or comma-separated string.")
    features = [clean_text(item, "Feature", max_length=120) for item in raw_features if clean_text(item, "Feature", max_length=120)]
    return {
        "title": title, "location": location, "property_type": property_type, "purpose": purpose,
        "price": price, "size": size, "size_unit": size_unit, "bedrooms": bedrooms,
        "features_json": json.dumps(features, ensure_ascii=False), "status": status, "image_url": image_url,
    }


def build_lead_values(data: dict[str, Any], *, existing: sqlite3.Row | None = None) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    old = serialize_lead(existing) if existing else {}
    allowed = {
        "name", "email", "phone", "source", "propertyType", "propertyTitle", "location", "budgetMin", "budgetMax",
        "purpose", "timeline", "status", "agentId", "notes", "requiredSize", "requiredBedrooms",
        "financingReadiness", "preferredContactTime", "outcome", "lostReason",
    }
    for key in allowed:
        if key in data:
            merged[key] = data[key]
        elif key in old:
            merged[key] = old[key]

    name = clean_text(merged.get("name"), "Name", required=True, max_length=100)
    if len(name) < 2:
        raise ApiError("Name must contain at least 2 characters.")
    email = clean_text(merged.get("email"), "Email", max_length=254).lower()
    if email and not EMAIL_PATTERN.fullmatch(email):
        raise ApiError("Enter a valid email address.")
    phone = clean_text(merged.get("phone"), "Phone number", max_length=40)
    if not email and not phone:
        raise ApiError("Provide a phone number or email address so the team can contact this lead.")
    source = enum_value(merged.get("source"), "Lead source", SOURCES)
    property_type = enum_value(merged.get("propertyType"), "Property type", PROPERTY_TYPES)
    location = clean_text(merged.get("location"), "Location", required=True, max_length=200)
    property_title = clean_text(merged.get("propertyTitle"), "Property title", max_length=200, default=f"{property_type} · {location}") or f"{property_type} · {location}"
    purpose = enum_value(merged.get("purpose"), "Purpose", PURPOSES)
    timeline = enum_value(merged.get("timeline"), "Timeline", TIMELINES)
    status = enum_value(merged.get("status", "New"), "Pipeline stage", LEAD_STATUSES)
    budget_min = parse_integer(merged.get("budgetMin", 0), "Minimum budget", minimum=0, default=0)
    budget_max = parse_integer(merged.get("budgetMax"), "Maximum budget", minimum=1)
    if budget_min > budget_max:
        raise ApiError("Minimum budget must be less than or equal to maximum budget.")
    notes = clean_text(merged.get("notes"), "Notes", max_length=4000)
    agent_id = clean_text(merged.get("agentId"), "Assigned agent", max_length=100)
    required_size = parse_optional_number(merged.get("requiredSize"), "Required size", minimum=0, maximum=10**12)
    required_bedrooms_raw = merged.get("requiredBedrooms")
    required_bedrooms = (
        None
        if required_bedrooms_raw is None or required_bedrooms_raw == ""
        else parse_integer(required_bedrooms_raw, "Required bedrooms", minimum=0, maximum=100, default=0)
    )
    financing_readiness = enum_value(merged.get("financingReadiness", "Unknown"), "Financing readiness", FINANCING_READINESS, default="Unknown")
    preferred_contact_time = clean_text(merged.get("preferredContactTime"), "Preferred contact time", max_length=100)
    outcome = enum_value(merged.get("outcome", ""), "Lead outcome", LEAD_OUTCOMES, default="")
    lost_reason = enum_value(merged.get("lostReason", ""), "Lost reason", LEAD_LOST_REASONS, default="")
    if status != "Closed Lost":
        lost_reason = ""
    return {
        "name": name, "email": email, "phone": phone, "source": source, "property_type": property_type,
        "property_title": property_title, "location": location, "budget_min": budget_min, "budget_max": budget_max,
        "purpose": purpose, "timeline": timeline, "status": status, "notes": notes, "agent_id": agent_id,
        "required_size": required_size, "required_bedrooms": required_bedrooms,
        "financing_readiness": financing_readiness, "preferred_contact_time": preferred_contact_time,
        "outcome": outcome, "lost_reason": lost_reason,
    }


def scoring_thresholds() -> tuple[int, int]:
    return (
        int(current_app.config["HOT_SCORE_THRESHOLD"]),
        int(current_app.config["WARM_SCORE_THRESHOLD"]),
    )


def apply_prediction(conn: sqlite3.Connection, lead_id: str, prediction: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE leads SET temperature=?,score=?,probability=?,factors_json=?,model_version=? WHERE id=?",
        (
            prediction["temperature"],
            prediction["score"],
            prediction["probability"],
            json.dumps(prediction["factors"], ensure_ascii=False),
            prediction["modelVersion"],
            lead_id,
        ),
    )


def save_prediction(conn: sqlite3.Connection, lead_id: str, *, now: datetime | None = None) -> sqlite3.Row:
    """Score and persist one lead (single-item paths: create, update, complete)."""
    row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    hot, warm = scoring_thresholds()
    prediction = predict(features_from_lead(serialize_lead(row), now=now), hot_threshold=hot, warm_threshold=warm)
    apply_prediction(conn, lead_id, prediction)
    return conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()


def save_predictions(conn: sqlite3.Connection, lead_ids: list[str], *, now: datetime | None = None) -> None:
    """Score and persist many leads with one model call (bulk paths such as import)."""
    if not lead_ids:
        return
    rows = conn.execute(
        f"SELECT * FROM leads WHERE id IN ({','.join('?' for _ in lead_ids)})", lead_ids
    ).fetchall()
    features = [features_from_lead(serialize_lead(row), now=now) for row in rows]
    hot, warm = scoring_thresholds()
    predictions = predict_many(features, hot_threshold=hot, warm_threshold=warm)
    for row, prediction in zip(rows, predictions):
        apply_prediction(conn, row["id"], prediction)


def normalize_phone_digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def phone_search_key(text: str) -> str:
    """Normalise user-typed digits the same way ``phone_key`` is stored.

    Supports local (``0300 5551037``), national (``+92 300 5551037``) and bare
    subscriber forms so a phone lookup is an indexed equality probe.
    """
    digits = normalize_phone_digits(text)
    digits = digits.lstrip("0")
    if digits.startswith("92"):
        digits = digits[2:]
    return digits[-10:] if len(digits) >= 7 else ""


def phone_lookup_key(phone: str) -> str:
    """Last ten digits of a phone number, stored in ``leads.phone_key``.

    The column is written on every insert/update so duplicate detection is a
    single indexed equality probe rather than a full-table scan.
    """
    digits = normalize_phone_digits(phone)
    return digits[-10:] if len(digits) >= 7 else ""


def find_duplicate_lead(
    conn: sqlite3.Connection,
    values: dict[str, Any],
    *,
    exclude_id: str | None = None,
    owner_id: str | None = None,
) -> sqlite3.Row | None:
    """Find an existing lead sharing this email or phone number.

    Both probes are index-backed (``idx_leads_email``, ``idx_leads_phone_key``),
    so a bulk import costs one lookup per row instead of a table scan.
    ``owner_id`` restricts the search to leads the caller owns, so an agent can
    never learn that another agent holds a lead with the same contact details.
    """
    clauses: list[str] = []
    args: list[Any] = []
    if values.get("email"):
        clauses.append("email=? COLLATE NOCASE")
        args.append(values["email"])
    key = phone_lookup_key(values.get("phone", ""))
    if key:
        clauses.append("phone_key=?")
        args.append(key)
    if not clauses:
        return None
    sql = f"SELECT id,name,created_at FROM leads WHERE ({' OR '.join(clauses)})"
    if exclude_id:
        sql += " AND id<>?"
        args.append(exclude_id)
    if owner_id:
        sql += " AND agent_id=?"
        args.append(owner_id)
    sql += " ORDER BY created_at DESC,id DESC LIMIT 1"
    return conn.execute(sql, args).fetchone()


def insert_lead_record(
    conn: sqlite3.Connection, values: dict[str, Any], assigned: str, *, score: bool = True
) -> sqlite3.Row:
    """Insert a lead and record its creation activity.

    ``score=False`` leaves the initial Cold/0 placeholder in place so a bulk
    caller can score the whole batch with a single model call afterwards.
    """
    now = iso_datetime()
    lead_id = make_id("lead")
    conn.execute(
        """INSERT INTO leads
           (id,name,email,phone,source,property_type,property_title,location,budget_min,budget_max,purpose,timeline,status,
            temperature,score,probability,factors_json,model_version,agent_id,notes,created_at,updated_at,last_contact_at,followups_done,
            required_size,required_bedrooms,financing_readiness,preferred_contact_time,outcome,lost_reason,phone_key)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (lead_id, values["name"], values["email"], values["phone"], values["source"], values["property_type"], values["property_title"],
         values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"],
         "Cold", 0, 0.0, "[]", MODEL_VERSION, assigned, values["notes"], now, now, None, 0,
         values["required_size"], values["required_bedrooms"], values["financing_readiness"],
         values["preferred_contact_time"], values["outcome"], values["lost_reason"], phone_lookup_key(values["phone"])),
    )
    saved = save_prediction(conn, lead_id) if score else conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    agent = conn.execute("SELECT name FROM users WHERE id=?", (assigned,)).fetchone()
    record_activity(
        conn, lead_id, assigned, "lead_created",
        f"{agent['name'] if agent else 'Someone'} added lead {values['name']}", at=now,
    )
    return saved
