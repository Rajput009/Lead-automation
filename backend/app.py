"""EstateIQ JSON API using Flask and SQLite.

Run locally with ``python3 -m backend.app``. This built-in Flask server is for
local development only; use a production WSGI server and HTTPS in deployment.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from flask import Flask, current_app, g, jsonify, request
from werkzeug.serving import WSGIRequestHandler
from werkzeug.exceptions import HTTPException

from .matching import match_properties
from .scoring import MODEL_VERSION, ModelUnavailableError, features_from_lead, metrics as model_metrics, predict
from .seed import seed_demo_data
from .db import ROOT, SCHEMA, SCHEMA_VERSION, close_db, ensure_column, get_db, initialize_database

if __name__ == "__main__":
    # `python -m backend.app` runs this file as __main__, but sibling route
    # modules do `from .app import ...`, which would execute a SECOND copy of
    # this module with a divergent ApiError class — error handlers registered
    # for the first class then miss the siblings' exceptions (401s came back
    # as 500s). Alias the running module under its real name so every import
    # resolves to this single instance.
    sys.modules.setdefault("backend.app", sys.modules[__name__])
    _parent = sys.modules.get("backend")
    if _parent is not None:
        _parent.app = sys.modules[__name__]

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "instance" / "estateiq.sqlite3"
DEFAULT_SYNTHETIC_CSV = ROOT / "ml" / "data" / "leads_synthetic.csv"
PAKISTAN_TZ = ZoneInfo("Asia/Karachi")

SOURCES = {"Property Portal", "Website", "Referral", "Walk-in", "Social Media", "Billboard", "Cold Call"}
PROPERTY_TYPES = {"Apartment", "Flat", "House", "Villa", "Plot", "Commercial"}
PROPERTY_STATUSES = {"Available", "Reserved", "Sold"}
PROPERTY_SIZE_UNITS = {"sqft", "sqm", "marla", "kanal", "acre"}
PURPOSES = {"Buy", "Invest", "Rent"}
TIMELINES = {"Immediate", "1-3 Months", "3-6 Months", "6+ Months"}
LEAD_STATUSES = {"New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost"}
LEAD_OUTCOMES = {"", "Information Only", "Pending Response", "Interested", "Not Interested", "No Match", "Property Unavailable"}
LEAD_LOST_REASONS = {"", "Budget", "Chose competitor", "No response", "Location mismatch", "Timing", "Other"}
FINANCING_READINESS = {"", "Unknown", "Ready / Self-funded", "Financing Required", "Bank Approval Pending", "Bank Approved"}
PLAN_ELIGIBLE_STATUSES = {"Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won"}
FOLLOWUP_TYPES = {"Call", "WhatsApp", "Email", "Meeting", "Site Visit"}
FOLLOWUP_RESPONSES = {
    "",
    "Interested",
    "Not Interested",
    "Pending Response",
    "Requested Alternatives",
    "Requested Callback",
    "Site Visit Scheduled",
    "No Match",
    "Property Unavailable",
    "Information Only",
}
FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME = {
    "Interested": "Interested",
    "Not Interested": "Not Interested",
    "Pending Response": "Pending Response",
    "Requested Alternatives": "Pending Response",
    "Requested Callback": "Pending Response",
    "Site Visit Scheduled": "Interested",
    "No Match": "No Match",
    "Property Unavailable": "Property Unavailable",
    "Information Only": "Information Only",
}
PAYMENT_METHODS = {"Bank Transfer", "Cash", "Card", "Cheque"}
FREQUENCIES = {"Monthly", "Quarterly"}
# Phase 1 CRM foundation: contact preferences, tasks, communications, consent.
PREFERRED_CHANNELS = {"", "Call", "WhatsApp", "SMS", "Email"}
PREFERRED_LANGUAGES = {"", "English", "Urdu", "English/Urdu"}
LEAD_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
TASK_TYPES = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Site Visit", "Document", "Escalation", "General"}
TASK_STATUSES = {"Pending", "InProgress", "Completed", "Cancelled"}
TASK_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
COMMUNICATION_CHANNELS = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Note"}
COMMUNICATION_DIRECTIONS = {"Outbound", "Inbound", "Internal"}
COMMUNICATION_STATUSES = {"Logged", "Draft", "Sent", "Delivered", "Read", "Failed", "Received"}
CONSENT_CHANNELS = {"WhatsApp", "SMS", "Email", "Call"}
CONSENT_STATUSES = {"Granted", "Denied", "OptedOut", "Unknown"}
CAMPAIGN_STATUSES = {"Active", "Paused", "Completed"}
AUTOMATION_RUN_STATUSES = {"Queued", "Executed", "Skipped", "Failed"}
# Default pipeline seeded into pipeline_stages on first migration (admin-configurable thereafter).
DEFAULT_PIPELINE_STAGES = [
    ("New", 1, "#4d8de8", 0, 0),
    ("Contacted", 2, "#36a4cc", 0, 0),
    ("Qualified", 3, "#8168df", 0, 0),
    ("Site Visit", 4, "#dd79a8", 0, 0),
    ("Negotiation", 5, "#eaa149", 0, 0),
    ("Booking", 6, "#4386e8", 0, 0),
    ("Closed Won", 7, "#27a77d", 1, 0),
    ("Closed Lost", 8, "#a0aab5", 0, 1),
]
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MAX_REMEMBERED_SESSION_SECONDS = 7 * 24 * 60 * 60
MAX_TAB_SESSION_SECONDS = 12 * 60 * 60
MAX_PAGE_SIZE = 5000


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.headers = headers or {}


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
    iterations = int(iterations or current_app.config.get("PASSWORD_ITERATIONS", 260_000))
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


def list_response(
    conn: sqlite3.Connection,
    select_sql: str,
    count_sql: str,
    args: list[Any],
    serializer: Callable[[sqlite3.Row], dict[str, Any]],
    pagination: dict[str, int] | None,
    *,
    extra: dict[str, Any] | None = None,
):
    """Return the legacy array or a bounded page envelope for a collection route."""
    if pagination is None:
        rows = conn.execute(select_sql, args).fetchall()
        return jsonify([serializer(row) for row in rows])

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
    try:
        factors = json.loads(row["factors_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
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
        "preferredChannel": row["preferred_channel"] if "preferred_channel" in row.keys() else "",
        "preferredLanguage": row["preferred_language"] if "preferred_language" in row.keys() else "",
        "doNotContact": bool(row["do_not_contact"]) if "do_not_contact" in row.keys() else False,
        "nextAction": row["next_action"] if "next_action" in row.keys() else "",
        "campaignId": row["campaign_id"] if "campaign_id" in row.keys() else None,
        "priority": row["priority"] if "priority" in row.keys() else "Normal",
        "stageEnteredAt": row["stage_entered_at"] if "stage_entered_at" in row.keys() else None,
        "lastOutboundAt": row["last_outbound_at"] if "last_outbound_at" in row.keys() else None,
        "lastInboundAt": row["last_inbound_at"] if "last_inbound_at" in row.keys() else None,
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


def serialize_pipeline_stage(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "position": row["position"], "color": row["color"],
        "isWon": bool(row["is_won"]), "isLost": bool(row["is_lost"]), "isActive": bool(row["is_active"]),
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_consent(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "channel": row["channel"], "status": row["status"],
        "source": row["source"], "recordedBy": row["recorded_by"], "recordedAt": row["recorded_at"], "notes": row["notes"],
    }


def serialize_communication(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "channel": row["channel"],
        "direction": row["direction"], "status": "Queued" if row["status"] == "Draft" and row["queued_at"] else row["status"], "subject": row["subject"], "body": row["body"],
        "provider": row["provider"], "providerMessageId": row["provider_message_id"], "queuedAt": row["queued_at"],
        "outcome": row["outcome"], "occurredAt": row["occurred_at"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "title": row["title"],
        "type": row["type"], "priority": row["priority"], "status": row["status"], "dueAt": row["due_at"],
        "completedAt": row["completed_at"], "notes": row["notes"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_tag(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "color": row["color"], "createdBy": row["created_by"], "createdAt": row["created_at"],
    }


def serialize_campaign(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "source": row["source"], "status": row["status"], "notes": row["notes"],
        "createdBy": row["created_by"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_automation_rule(row: sqlite3.Row) -> dict[str, Any]:
    try:
        condition = json.loads(row["condition_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        condition = {}
    try:
        action = json.loads(row["action_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        action = {}
    return {
        "id": row["id"], "name": row["name"], "triggerType": row["trigger_type"], "condition": condition, "action": action,
        "isActive": bool(row["is_active"]), "createdBy": row["created_by"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_automation_run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "ruleId": row["rule_id"], "leadId": row["lead_id"], "status": row["status"],
        "detail": row["detail"], "createdAt": row["created_at"],
    }


def serialize_sla_policy(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "firstResponseHours": row["first_response_hours"],
        "followupOverdueHours": row["followup_overdue_hours"], "escalateToAdmin": bool(row["escalate_to_admin"]),
        "isActive": bool(row["is_active"]), "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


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
    """Create/retire due reminder notifications without duplicating them."""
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
    active_followup_notifications = {f"followup_due_{item['id']}" for item in followups}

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
    active_payment_notifications = {f"payment_due_{item['id']}" for item in payments}

    # Phase 1: overdue tasks also surface as notifications (same idempotent pattern).
    try:
        if is_admin:
            tasks = conn.execute(
                """SELECT t.*,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                   WHERE t.status IN ('Pending','InProgress') AND t.due_at<=? ORDER BY t.due_at LIMIT 100""",
                (now,),
            ).fetchall()
        else:
            tasks = conn.execute(
                """SELECT t.*,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                   WHERE t.status IN ('Pending','InProgress') AND t.due_at<=? AND t.agent_id=? AND l.agent_id=?
                   ORDER BY t.due_at LIMIT 100""",
                (now, user_id, user_id),
            ).fetchall()
    except sqlite3.OperationalError:
        tasks = []
    for item in tasks:
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"task_due_{item['id']}", item["agent_id"], item["lead_id"], "task",
                f"Task overdue: {item['title']}", f"{item['lead_name']} · {item['type']} · {item['priority']}", now,
            ),
        )
    active_task_notifications = {f"task_due_{item['id']}" for item in tasks}

    # Phase 1 SLA rules: first-response timer + overdue-task escalation to admins.
    sla_first_response: set[str] = set()
    sla_task_escalations: set[str] = set()
    try:
        policy = conn.execute("SELECT * FROM sla_policies WHERE is_active=1 ORDER BY created_at LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        policy = None
    if policy is not None:
        fr_cutoff = iso_datetime(utc_now() - timedelta(hours=int(policy["first_response_hours"])))
        fu_cutoff = iso_datetime(utc_now() - timedelta(hours=int(policy["followup_overdue_hours"])))
        sla_scope = "" if is_admin else " AND l.agent_id=?"
        sla_args: list[Any] = [] if is_admin else [user_id]
        breaches = conn.execute(
            f"""SELECT l.id,l.name,l.agent_id,coalesce(l.stage_entered_at,l.created_at) AS entered FROM leads l
                WHERE l.do_not_contact=0
                  AND COALESCE(l.stage_entered_at,l.created_at) <= ?
                  AND (l.last_outbound_at IS NULL OR l.last_outbound_at < COALESCE(l.stage_entered_at,l.created_at))
                  AND l.status NOT IN (SELECT name FROM pipeline_stages WHERE is_won=1 OR is_lost=1)
                  {sla_scope}""",
            [fr_cutoff, *sla_args],
        ).fetchall()
        admin_ids: list[str] = []
        if is_admin and policy["escalate_to_admin"]:
            admin_ids = [r["id"] for r in conn.execute("SELECT id FROM users WHERE role='admin' AND active=1").fetchall()]
        for item in breaches:
            conn.execute(
                """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                   VALUES (?,?,?,?,?,?,?,NULL)""",
                (
                    f"sla_first_{item['id']}_{item['entered']}", item["agent_id"], item["id"], "sla",
                    "First response SLA breached",
                    f"{item['name']} has had no outbound contact since entering the pipeline", now,
                ),
            )
            sla_first_response.add(f"sla_first_{item['id']}_{item['entered']}")
            for admin_id in admin_ids:
                if admin_id == item["agent_id"]:
                    continue
                esc_id = f"sla_first_{item['id']}_{item['entered']}_a{admin_id}"
                conn.execute(
                    """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                       VALUES (?,?,?,?,?,?,?,NULL)""",
                    (
                        esc_id, admin_id, item["id"], "sla",
                        "First response SLA breached (escalated)",
                        f"{item['name']} has had no outbound contact since entering the pipeline", now,
                    ),
                )
                sla_first_response.add(esc_id)
        if policy["escalate_to_admin"] and admin_ids:
            overdue_tasks = conn.execute(
                f"""SELECT t.id,t.title,t.lead_id,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                    WHERE t.status IN ('Pending','InProgress') AND t.due_at <= ?
                      AND l.do_not_contact=0 AND l.status NOT IN (SELECT name FROM pipeline_stages WHERE is_won=1 OR is_lost=1)
                      {'AND t.agent_id=?' if not is_admin else ''}""",
                [fu_cutoff, *([] if is_admin else [user_id])],
            ).fetchall()
            for item in overdue_tasks:
                for admin_id in admin_ids:
                    esc_id = f"task_escal_{item['id']}_a{admin_id}"
                    conn.execute(
                        """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                           VALUES (?,?,?,?,?,?,?,NULL)""",
                        (
                            esc_id, admin_id, item["lead_id"], "sla",
                            "Overdue task escalated",
                            f"{item['lead_name']} · {item['title']}", now,
                        ),
                    )
                    sla_task_escalations.add(esc_id)
        # Timer-generated SLA alerts retire when a follow-up is resolved or rescheduled.
        pending = conn.execute("""SELECT f.id,f.agent_id FROM followups f JOIN leads l ON l.id=f.lead_id
            WHERE f.status='Pending' AND f.due_at<=? AND l.do_not_contact=0 AND
            l.status NOT IN (SELECT name FROM pipeline_stages WHERE is_won=1 OR is_lost=1)""", (fu_cutoff,))
        for item in pending:
            if item["agent_id"] == user_id:
                sla_task_escalations.add("fu_escal_" + item["id"])
            if is_admin and policy["escalate_to_admin"]:
                sla_task_escalations.add("fu_escal_" + item["id"] + "_a" + user_id)
    active_notification_ids = (
        active_followup_notifications | active_payment_notifications | active_task_notifications
        | sla_first_response | sla_task_escalations
    )

    stale = conn.execute(
        """SELECT id FROM notifications WHERE user_id=? AND read_at IS NULL
           AND (id LIKE 'followup_due_%' OR id LIKE 'payment_due_%' OR id LIKE 'task_due_%'
                OR id LIKE 'sla_first_%' OR id LIKE 'task_escal_%' OR id LIKE 'fu_escal_%')""",
        (user_id,),
    ).fetchall()
    for item in stale:
        if item["id"] not in active_notification_ids:
            conn.execute("UPDATE notifications SET read_at=? WHERE id=?", (now, item["id"]))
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


def active_stage_names(conn: sqlite3.Connection) -> set[str]:
    """Active pipeline stage names from the configurable table (fallback to defaults)."""
    try:
        rows = conn.execute("SELECT name FROM pipeline_stages WHERE is_active=1").fetchall()
    except sqlite3.OperationalError:
        return set(LEAD_STATUSES)
    names = {row["name"] for row in rows}
    return names if names else set(LEAD_STATUSES)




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


def default_stage_name(conn: sqlite3.Connection | None) -> str:
    """Default lead stage = the first ACTIVE pipeline stage by position.

    Falls back to the shipped default only when the pipeline table is
    unavailable (conn=None callers), never silently to the literal "New" —
    an admin may rename that stage out of the pipeline.
    """
    if conn is not None:
        row = conn.execute(
            "SELECT name FROM pipeline_stages WHERE is_active=1 ORDER BY position LIMIT 1"
        ).fetchone()
        if row is not None:
            return row["name"]
    return DEFAULT_PIPELINE_STAGES[0][0]




def build_lead_values(
    data: dict[str, Any], *, existing: sqlite3.Row | None = None, conn: sqlite3.Connection | None = None
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    old = serialize_lead(existing) if existing else {}
    allowed = {
        "name", "email", "phone", "source", "propertyType", "propertyTitle", "location", "budgetMin", "budgetMax",
        "purpose", "timeline", "status", "agentId", "notes", "requiredSize", "requiredBedrooms",
        "financingReadiness", "preferredContactTime", "outcome", "lostReason",
        "preferredChannel", "preferredLanguage", "doNotContact", "nextAction", "campaignId", "priority",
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
    valid_stages = active_stage_names(conn) if conn is not None else set(LEAD_STATUSES)
    # No explicit status (public inquiries, minimal creates) → first ACTIVE
    # stage by position; never the literal "New", which may have been renamed.
    status = enum_value(merged.get("status") or default_stage_name(conn), "Pipeline stage", valid_stages)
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
    preferred_channel = enum_value(merged.get("preferredChannel", ""), "Preferred channel", PREFERRED_CHANNELS, default="")
    preferred_language = enum_value(merged.get("preferredLanguage", ""), "Preferred language", PREFERRED_LANGUAGES, default="")
    dnc_raw = merged.get("doNotContact", False)
    if isinstance(dnc_raw, bool):
        do_not_contact = 1 if dnc_raw else 0
    elif isinstance(dnc_raw, int) and dnc_raw in (0, 1):
        do_not_contact = dnc_raw
    elif isinstance(dnc_raw, str) and dnc_raw.strip().lower() in {"true", "1", "yes"}:
        do_not_contact = 1
    elif isinstance(dnc_raw, str) and dnc_raw.strip().lower() in {"false", "0", "no", ""}:
        do_not_contact = 0
    else:
        raise ApiError("doNotContact must be true or false.")
    next_action = clean_text(merged.get("nextAction"), "Next action", max_length=500)
    campaign_id = clean_text(merged.get("campaignId"), "Campaign", max_length=100) or None
    if conn is not None and campaign_id:
        if conn.execute("SELECT 1 FROM campaigns WHERE id=?", (campaign_id,)).fetchone() is None:
            raise ApiError("Campaign not found.")
    priority = enum_value(merged.get("priority", "Normal"), "Priority", LEAD_PRIORITIES, default="Normal")
    return {
        "name": name, "email": email, "phone": phone, "source": source, "property_type": property_type,
        "property_title": property_title, "location": location, "budget_min": budget_min, "budget_max": budget_max,
        "purpose": purpose, "timeline": timeline, "status": status, "notes": notes, "agent_id": agent_id,
        "required_size": required_size, "required_bedrooms": required_bedrooms,
        "financing_readiness": financing_readiness, "preferred_contact_time": preferred_contact_time,
        "outcome": outcome, "lost_reason": lost_reason,
        "preferred_channel": preferred_channel, "preferred_language": preferred_language,
        "do_not_contact": do_not_contact, "next_action": next_action, "campaign_id": campaign_id, "priority": priority,
    }


def save_prediction(conn: sqlite3.Connection, lead_id: str, *, now: datetime | None = None) -> sqlite3.Row:
    """Score a lead with the trained model and persist the result on the leads row.

    Called after lead create/update and follow-up completion. Raises
    ModelUnavailableError (mapped to HTTP 503) when the model cannot score.
    """
    row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    lead = serialize_lead(row)
    prediction = predict(
        features_from_lead(lead, now=now),
        hot_threshold=current_app.config["HOT_SCORE_THRESHOLD"],
        warm_threshold=current_app.config["WARM_SCORE_THRESHOLD"],
    )
    conn.execute(
        "UPDATE leads SET temperature=?,score=?,probability=?,factors_json=?,model_version=? WHERE id=?",
        (prediction["temperature"], prediction["score"], prediction["probability"], json.dumps(prediction["factors"], ensure_ascii=False), prediction["modelVersion"], lead_id),
    )
    return conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()


def normalize_phone_digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def find_duplicate_lead(
    conn: sqlite3.Connection, values: dict[str, Any], *, exclude_id: str | None = None
) -> sqlite3.Row | None:
    """Find an existing lead sharing this email or the last 10 phone digits."""
    clauses: list[str] = []
    args: list[Any] = []
    if values.get("email"):
        clauses.append("email=? COLLATE NOCASE")
        args.append(values["email"])
    digits = normalize_phone_digits(values.get("phone", ""))
    suffix = digits[-10:] if len(digits) >= 7 else ""
    if suffix:
        normalized_phone = (
            "replace(replace(replace(replace(replace(phone,' ',''),'-',''),'+',''),'(',''),')','')"
        )
        clauses.append(f"{normalized_phone} LIKE '%' || ?")
        args.append(suffix)
    if not clauses:
        return None
    sql = f"SELECT id,name,created_at FROM leads WHERE ({' OR '.join(clauses)})"
    if exclude_id:
        sql += " AND id<>?"
        args.append(exclude_id)
    sql += " ORDER BY created_at DESC,id DESC LIMIT 1"
    return conn.execute(sql, args).fetchone()


def insert_lead_record(conn: sqlite3.Connection, values: dict[str, Any], assigned: str) -> sqlite3.Row:
    now = iso_datetime()
    lead_id = make_id("lead")
    conn.execute(
        """INSERT INTO leads
           (id,name,email,phone,source,property_type,property_title,location,budget_min,budget_max,purpose,timeline,status,
            temperature,score,probability,factors_json,model_version,agent_id,notes,created_at,updated_at,last_contact_at,followups_done,
            required_size,required_bedrooms,financing_readiness,preferred_contact_time,outcome,lost_reason,
            preferred_channel,preferred_language,do_not_contact,next_action,campaign_id,priority,stage_entered_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (lead_id, values["name"], values["email"], values["phone"], values["source"], values["property_type"], values["property_title"],
         values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"],
         "Cold", 0, 0.0, "[]", MODEL_VERSION, assigned, values["notes"], now, now, None, 0,
         values["required_size"], values["required_bedrooms"], values["financing_readiness"],
         values["preferred_contact_time"], values["outcome"], values["lost_reason"],
         values.get("preferred_channel", ""), values.get("preferred_language", ""), values.get("do_not_contact", 0),
         values.get("next_action", ""), values.get("campaign_id"), values.get("priority", "Normal"), now),
    )
    saved = save_prediction(conn, lead_id)
    agent = conn.execute("SELECT name FROM users WHERE id=?", (assigned,)).fetchone()
    record_activity(
        conn, lead_id, assigned, "lead_created",
        f"{agent['name'] if agent else 'Someone'} added lead {values['name']}", at=now,
    )
    from .automation import run
    run(conn, "lead_created", lead_id)
    return saved




from .auth_routes import current_user, require_admin, require_auth
# ^ module-level binding: helpers such as get_visible_lead (defined above) call
#   current_user() at request time; auth_routes imports only names defined
#   earlier in this module, so this circular import resolves safely.

# Backward-compatible re-exports: sibling route modules and tests import these
# helpers from backend.app, but they now live in backend.auth_routes (imported
# lazily here so auth_routes can itself import shared helpers from this module).
_AUTH_ROUTE_HELPERS = {
    "clear_auth_rate_limit",
    "client_ip_address",
    "current_user",
    "enforce_auth_rate_limit",
    "require_admin",
    "require_auth",
    "session_ttl_seconds",
}


def __getattr__(name: str):
    if name in _AUTH_ROUTE_HELPERS:
        from . import auth_routes

        return getattr(auth_routes, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def create_app(config: dict[str, Any] | None = None) -> Flask:
    from .crm_routes import register_crm_routes
    from .messaging import register_messaging
    from .replies import register_replies
    from .work_queue import register_work_queue
    from .payment_routes import register_payment_routes
    from .auth_routes import current_user, require_admin, require_auth, register_auth_routes
    app = Flask(__name__)
    app.logger.setLevel(logging.INFO)
    # Runtime configuration. DATABASE is the SQLite file every request opens via
    # backend/db.py:get_db(); SYNTHETIC_CSV seeds a brand-new database.
    app.config.from_mapping(
        AUTOMATION_ENABLED=os.getenv("ESTATEIQ_AUTOMATION_ENABLED", "0") == "1",
        AUTO_MESSAGING_ENABLED=os.getenv("ESTATEIQ_AUTO_MESSAGING_ENABLED", "0") == "1",
        DATABASE=os.environ.get("ESTATEIQ_DATABASE", str(DEFAULT_DB_PATH)),
        SYNTHETIC_CSV=os.environ.get("ESTATEIQ_SYNTHETIC_CSV", str(DEFAULT_SYNTHETIC_CSV)),
        PASSWORD_ITERATIONS=int(os.environ.get("ESTATEIQ_PASSWORD_ITERATIONS", "260000")),
        TOKEN_TTL_SECONDS=int(os.environ.get("ESTATEIQ_TOKEN_TTL_SECONDS", str(7 * 24 * 60 * 60))),
        NON_REMEMBERED_TOKEN_TTL_SECONDS=int(os.environ.get("ESTATEIQ_NON_REMEMBERED_TOKEN_TTL_SECONDS", str(12 * 60 * 60))),
        AUTH_RATE_LIMIT_WINDOW_SECONDS=int(os.environ.get("ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS", "900")),
        LOGIN_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS", "5")),
        REGISTER_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS", "5")),
        INQUIRY_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_INQUIRY_RATE_LIMIT_ATTEMPTS", "10")),
        FORGOT_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_FORGOT_RATE_LIMIT_ATTEMPTS", "10")),
        RESET_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_RESET_RATE_LIMIT_ATTEMPTS", "10")),
        AUTH_RATE_LIMIT_HASH_SECRET=os.environ.get("ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET", "estateiq-auth-rate-limit-v1"),
        TRUSTED_PROXY_COUNT=max(0, int(os.environ.get("ESTATEIQ_TRUSTED_PROXY_COUNT", "0"))),
        HOT_SCORE_THRESHOLD=70,
        WARM_SCORE_THRESHOLD=40,
        DEMO_RESET_ENABLED=os.environ.get("ESTATEIQ_DEMO_RESET", "0").lower() in {"1", "true", "yes"},
        MAX_CONTENT_LENGTH=1_000_000,
    )
    if config:
        app.config.update(config)
    # Close the request-scoped SQLite connection when the app context ends.
    app.teardown_appcontext(close_db)

    @app.errorhandler(ModelUnavailableError)
    def handle_model_unavailable(error: ModelUnavailableError):
        return jsonify({"message": str(error), "code": "model_unavailable"}), 503

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError):
        response = jsonify({"message": error.message})
        response.status_code = error.status
        for name, value in error.headers.items():
            response.headers[name] = value
        return response

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        return jsonify({"message": error.description or "Request failed."}), error.code or 500

    @app.errorhandler(sqlite3.IntegrityError)
    def handle_integrity_error(error: sqlite3.IntegrityError):
        current_app.logger.info("Rejected conflicting database write: %s", error)
        return jsonify({"message": "The request conflicts with an existing record or violates a data rule."}), 409

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        current_app.logger.exception("Unhandled EstateIQ API error")
        if app.testing:
            raise error
        return jsonify({"message": "An unexpected server error occurred."}), 500

    @app.get("/api/health")
    def health():
        conn = get_db()
        conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok", "service": "estateiq-api", "database": "sqlite", "model": MODEL_VERSION})







    @app.get("/api/backup")
    @require_auth
    def backup_database():
        require_admin()
        from flask import send_file

        db_path = current_app.config["DATABASE"]
        if not os.path.exists(db_path):
            raise ApiError("Database file not found.", 404)
        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        return send_file(db_path, as_attachment=True, download_name=f"estateiq-backup-{stamp}.sqlite3")

    @app.post("/api/backup/restore")
    @require_auth
    def restore_database():
        require_admin()
        import tempfile

        uploaded = request.files.get("file")
        if uploaded is None:
            raise ApiError("Upload a SQLite backup file in the 'file' field.", 400)
        raw = uploaded.read()
        if not raw or not raw.startswith(b"SQLite format 3\x00"):
            raise ApiError("The uploaded file is not a valid SQLite database.", 400)
        if len(raw) > 200 * 1024 * 1024:
            raise ApiError("Backup file exceeds the 200 MB limit.", 413)

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tmp:
                tmp.write(raw)
                tmp_path = tmp.name
            src = sqlite3.connect(tmp_path)
            try:
                integrity = src.execute("PRAGMA integrity_check").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise ApiError("Backup integrity check failed.", 400)
                tables = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                required = {"users", "leads", "sessions"}
                missing = sorted(required - tables)
                if missing:
                    raise ApiError(f"Backup is missing required tables: {', '.join(missing)}.", 400)

                db_path = str(current_app.config["DATABASE"])
                if db_path == ":memory:":
                    dst = get_db()
                    src.backup(dst)
                    dst.commit()
                else:
                    close_db()
                    dst = sqlite3.connect(db_path, timeout=30)
                    try:
                        src.backup(dst)
                        dst.commit()
                    finally:
                        dst.close()
            finally:
                src.close()
        except sqlite3.DatabaseError as exc:
            raise ApiError(f"Invalid SQLite backup: {exc}", 400) from None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        return jsonify({"success": True, "message": "Database backup restored."})

    @app.get("/api/users")
    @require_auth
    def users():
        conn = get_db()
        select_sql = "SELECT * FROM users WHERE active=1 ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END,name COLLATE NOCASE"
        return list_response(
            conn,
            select_sql,
            "SELECT COUNT(*) FROM users WHERE active=1",
            [],
            serialize_user,
            parse_pagination(default_page_size=50),
        )

    @app.get("/api/bootstrap")
    @require_auth
    def bootstrap():
        """One shell request for current user, unread badge and follow-up badges."""
        user = current_user()
        conn = get_db()
        sync_due_notifications(conn, user["id"], user["role"] == "admin")
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL",
            (user["id"],),
        ).fetchone()[0]
        today = local_today().isoformat()
        scope = ""
        scope_args: list[Any] = []
        if user["role"] != "admin":
            scope = " AND f.agent_id=? AND EXISTS (SELECT 1 FROM leads owned WHERE owned.id=f.lead_id AND owned.agent_id=?)"
            scope_args = [user["id"], user["id"]]
        counts = conn.execute(
            f"""SELECT
                  COALESCE(SUM(CASE WHEN f.status='Pending' AND date(f.due_at,'+5 hours') < ? THEN 1 ELSE 0 END),0) AS overdue,
                  COALESCE(SUM(CASE WHEN f.status='Pending' AND date(f.due_at,'+5 hours') = ? THEN 1 ELSE 0 END),0) AS today
                FROM followups f WHERE 1=1{scope}""",
            [today, today, *scope_args],
        ).fetchone()
        task_scope = scope.replace("f.agent_id", "t.agent_id").replace("f.lead_id", "t.lead_id")
        task_counts = conn.execute(
            f"""SELECT
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') AND date(t.due_at,'+5 hours') < ? THEN 1 ELSE 0 END),0) AS overdue,
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') AND date(t.due_at,'+5 hours') = ? THEN 1 ELSE 0 END),0) AS today,
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') THEN 1 ELSE 0 END),0) AS open
                FROM tasks t WHERE 1=1{task_scope}""",
            [today, today, *scope_args],
        ).fetchone()
        stages = [serialize_pipeline_stage(row) for row in conn.execute(
            "SELECT * FROM pipeline_stages WHERE is_active=1 ORDER BY position"
        ).fetchall()]
        tags = [serialize_tag(row) for row in conn.execute("SELECT * FROM tags ORDER BY name COLLATE NOCASE").fetchall()]
        campaigns = [serialize_campaign(row) for row in conn.execute(
            "SELECT * FROM campaigns WHERE status='Active' ORDER BY created_at DESC"
        ).fetchall()]
        sla_row = conn.execute("SELECT * FROM sla_policies WHERE is_active=1 ORDER BY created_at LIMIT 1").fetchone()
        return jsonify({
            "user": serialize_user(user),
            "unreadCount": int(unread),
            "followupCounts": {"today": int(counts["today"]), "overdue": int(counts["overdue"])},
            "taskCounts": {"today": int(task_counts["today"]), "overdue": int(task_counts["overdue"]), "open": int(task_counts["open"])},
            "crm": {
                "stages": stages,
                "messaging": {key: provider.name for key, provider in app.extensions["channels"].items()},
                "stageNames": [stage["name"] for stage in stages],
                "tags": tags,
                "campaigns": campaigns,
                "sla": serialize_sla_policy(sla_row) if sla_row else None,
                "options": {
                    "preferredChannels": sorted(PREFERRED_CHANNELS - {""}),
                    "preferredLanguages": sorted(PREFERRED_LANGUAGES - {""}),
                    "priorities": sorted(LEAD_PRIORITIES),
                    "taskTypes": sorted(TASK_TYPES),
                    "taskStatuses": sorted(TASK_STATUSES),
                    "communicationChannels": sorted(COMMUNICATION_CHANNELS),
                    "communicationDirections": sorted(COMMUNICATION_DIRECTIONS),
                    "communicationStatuses": sorted(COMMUNICATION_STATUSES),
                    "consentChannels": sorted(CONSENT_CHANNELS),
                    "consentStatuses": sorted(CONSENT_STATUSES),
                },
            },
        })

    @app.get("/api/leads")
    @require_auth
    def leads():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("agent_id=?")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        filter_map = {"temperature": "temperature", "status": "status", "source": "source", "propertyType": "property_type", "purpose": "purpose"}
        for query_name, column in filter_map.items():
            val = request.args.get(query_name, "").strip()
            if val:
                clauses.append(f"{column}=?")
                args.append(val)
        # Phase 1 filters: campaign, priority, do-not-contact, tag.
        campaign_id = request.args.get("campaignId", "").strip()
        if campaign_id:
            clauses.append("campaign_id=?")
            args.append(campaign_id)
        priority = request.args.get("priority", "").strip()
        if priority:
            clauses.append("priority=?")
            args.append(enum_value(priority, "Priority", LEAD_PRIORITIES))
        dnc = request.args.get("doNotContact", "").strip().lower()
        if dnc in {"1", "true", "yes"}:
            clauses.append("do_not_contact=1")
        elif dnc in {"0", "false", "no"}:
            clauses.append("do_not_contact=0")
        elif dnc:
            raise ApiError("doNotContact must be true or false.")
        tag_id = request.args.get("tagId", "").strip()
        if tag_id:
            clauses.append("EXISTS (SELECT 1 FROM lead_tags ft WHERE ft.lead_id=leads.id AND ft.tag_id=?)")
            args.append(tag_id)
        search = request.args.get("q", request.args.get("search", "")).strip()
        if search:
            pattern = f"%{search}%"
            clauses.append("(name LIKE ? OR email LIKE ? OR phone LIKE ? OR location LIKE ? OR property_title LIKE ? OR source LIKE ?)")
            args.extend([pattern] * 6)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sort_key = request.args.get("sort", "newest").strip()
        sort_sql = {
            "newest": "created_at DESC,id",
            "score": "score DESC,created_at DESC,id",
            "score-asc": "score ASC,created_at DESC,id",
            "budget": "budget_max DESC,created_at DESC,id",
        }.get(sort_key)
        if sort_sql is None:
            raise ApiError("sort must be newest, score, score-asc or budget.")
        select_sql = f"SELECT * FROM leads{where} ORDER BY {sort_sql}"
        scope_clauses = []
        scope_args: list[Any] = []
        if user["role"] != "admin":
            scope_clauses.append("agent_id=?")
            scope_args.append(user["id"])
        scope_where = " WHERE " + " AND ".join(scope_clauses) if scope_clauses else ""
        temperature_rows = conn.execute(
            f"SELECT temperature,COUNT(*) AS count FROM leads{scope_where} GROUP BY temperature",
            scope_args,
        ).fetchall()
        temperature_counts = {"All": sum(int(row["count"]) for row in temperature_rows)}
        temperature_counts.update({row["temperature"]: int(row["count"]) for row in temperature_rows})
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM leads{where}",
            args,
            serialize_lead,
            parse_pagination(default_page_size=25),
            extra={"temperatureCounts": temperature_counts},
        )

    @app.post("/api/leads")
    @require_auth
    def create_lead():
        data = parse_json_object()
        user = current_user()
        conn = get_db()
        values = build_lead_values(data, conn=conn)
        if not data.get("allowDuplicate"):
            duplicate = find_duplicate_lead(conn, values)
            if duplicate:
                raise ApiError(
                    f"A lead with this phone or email already exists: {duplicate['name']} "
                    f"(added {duplicate['created_at'][:10]}). Open that lead instead, or confirm to create a duplicate.",
                    409,
                )
        if user["role"] == "admin":
            assigned = values["agent_id"]
            if not assigned:
                row = conn.execute("SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1").fetchone()
                if row is None:
                    raise ApiError("Create an active sales agent before adding a lead.", 400)
                assigned = row["id"]
            active_agent(conn, assigned)
        else:
            assigned = user["id"]
        try:
            saved = insert_lead_record(conn, values, assigned)
            conn.commit()
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved)), 201

    @app.post("/api/leads/import")
    @require_auth
    def import_leads():
        data = parse_json_object()
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ApiError("Provide a rows array to import.", 400)
        if len(rows) > 500:
            raise ApiError("Import up to 500 rows at a time.", 400)
        user = current_user()
        conn = get_db()
        created: list[str] = []
        skipped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for index, raw in enumerate(rows):
            if not isinstance(raw, dict):
                skipped.append({"index": index, "reason": "Row is not an object."})
                continue
            try:
                values = build_lead_values(raw, conn=conn)
            except ApiError as err:
                skipped.append({"index": index, "reason": str(err)})
                continue
            batch_key = f"{values['email']}|{normalize_phone_digits(values['phone'])[-10:]}"
            duplicate = find_duplicate_lead(conn, values)
            if duplicate or batch_key in seen_keys:
                skipped.append({"index": index, "name": values["name"], "reason": "Duplicate phone or email."})
                continue
            if user["role"] == "admin":
                assigned = values["agent_id"]
                if not assigned:
                    row = conn.execute("SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1").fetchone()
                    assigned = row["id"] if row else None
                if not assigned:
                    skipped.append({"index": index, "reason": "No active sales agent is available."})
                    continue
                try:
                    active_agent(conn, assigned)
                except ApiError as err:
                    skipped.append({"index": index, "reason": str(err)})
                    continue
            else:
                assigned = user["id"]
            try:
                saved = insert_lead_record(conn, values, assigned)
            except ModelUnavailableError:
                conn.rollback()
                raise
            except sqlite3.IntegrityError:
                skipped.append({"index": index, "reason": "Conflicts with existing data."})
                continue
            created.append(saved["id"])
            seen_keys.add(batch_key)
        conn.commit()
        return jsonify(
            {
                "created": created,
                "skipped": skipped,
                "imported": len(created),
                "skippedCount": len(skipped),
            }
        ), 201

    @app.get("/api/leads/<lead_id>")
    @require_auth
    def get_lead(lead_id: str):
        return jsonify(serialize_lead(get_visible_lead(get_db(), lead_id)))

    @app.patch("/api/leads/<lead_id>")
    @require_auth
    def update_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Read and authorize only after taking the write lock so a stale owner
            # cannot overwrite a concurrent admin transfer.
            existing = get_visible_lead(conn, lead_id)
            data = parse_json_object()
            values = build_lead_values(data, existing=existing, conn=conn)
            if not data.get("allowDuplicate"):
                duplicate = find_duplicate_lead(conn, values, exclude_id=lead_id)
                if duplicate:
                    raise ApiError(
                        f"A lead with this phone or email already exists: {duplicate['name']} "
                        f"(added {duplicate['created_at'][:10]}). Open that lead instead, or confirm to create a duplicate.",
                        409,
                    )
            user = current_user()
            if user["role"] == "admin":
                assigned = values["agent_id"] or existing["agent_id"]
                active_agent(conn, assigned)
            else:
                if "agentId" in data and data.get("agentId") not in (None, "", user["id"]):
                    raise ApiError("Agents cannot reassign lead ownership.", 403)
                assigned = user["id"]
            now = iso_datetime()
            owner_changed = assigned != existing["agent_id"]
            existing_deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            status_changed = values["status"] != existing["status"]
            conn.execute(
                """UPDATE leads SET name=?,email=?,phone=?,source=?,property_type=?,property_title=?,location=?,budget_min=?,budget_max=?,
                   purpose=?,timeline=?,status=?,agent_id=?,notes=?,updated_at=?,
                   required_size=?,required_bedrooms=?,financing_readiness=?,preferred_contact_time=?,outcome=?,lost_reason=?,
                   preferred_channel=?,preferred_language=?,do_not_contact=?,next_action=?,campaign_id=?,priority=?,
                   stage_entered_at=CASE WHEN status<>? THEN ? ELSE stage_entered_at END WHERE id=?""",
                (values["name"], values["email"], values["phone"], values["source"], values["property_type"], values["property_title"],
                 values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"], assigned, values["notes"], now,
                 values["required_size"], values["required_bedrooms"], values["financing_readiness"], values["preferred_contact_time"],
                 values["outcome"], values["lost_reason"],
                 values["preferred_channel"], values["preferred_language"], values["do_not_contact"], values["next_action"],
                 values["campaign_id"], values["priority"],
                 existing["status"], now, lead_id),
            )
            if existing_deal and status_changed:
                from .property_routes import DEAL_STAGES, apply_deal_stage

                if values["status"] not in DEAL_STAGES:
                    raise ApiError("Leads with a Deal can only move to Negotiation, Booking, Closed Won, or Closed Lost.", 409)
                conn.execute(
                    "UPDATE deals SET stage=?,updated_at=? WHERE id=?",
                    (values["status"], now, existing_deal["id"]),
                )
                apply_deal_stage(conn, existing_deal, values["status"], now=now)
                create_notification(
                    conn, existing_deal["agent_id"], lead_id, "deal", "Deal updated",
                    f"Stage changed to {values['status']}", notification_id=f"deal_updated_{existing_deal['id']}_{values['status']}",
                )
            if owner_changed:
                from .appointments import check_transfer
                check_transfer(conn, lead_id, assigned)
                # Child records inherit the lead owner so a transfer revokes the previous agent's access.
                conn.execute("UPDATE followups SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE tasks SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE installment_plans SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE deals SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE auto_message_queue SET agent_id=? WHERE lead_id=? AND status IN ('PendingApproval','Queued','Deferred')", (assigned, lead_id))
                from .nurturing import reassign_for_lead
                reassign_for_lead(conn, lead_id, assigned, at=now)
                conn.execute(
                    "UPDATE scheduling_requests SET agent_id=?, updated_at=? WHERE lead_id=? AND status IN ('PendingClarification','SlotsOffered')",
                    (assigned, now, lead_id),
                )
                record_activity(conn, lead_id, user["id"], "lead_reassigned", f"Lead ownership transferred from {existing['agent_id']} to {assigned}", at=now)
            if values["do_not_contact"] and not existing["do_not_contact"]:
                from .auto_messaging import cancel_pending_for_lead
                cancel_pending_for_lead(conn, lead_id, reason="Contact blocked")
                from .nurturing import exit_for_lead
                exit_for_lead(conn, lead_id, status="Cancelled", reason="Opt-out / Do Not Contact", at=now)
            else:
                from .auto_messaging import cancel_pending_for_lead
                if (values["phone"] or "") != (existing["phone"] or ""):
                    cancel_pending_for_lead(conn, lead_id, channel="WhatsApp", reason="Recipient phone changed — re-approval required")
                    cancel_pending_for_lead(conn, lead_id, channel="SMS", reason="Recipient phone changed — re-approval required")
                if (values["email"] or "").lower() != (existing["email"] or "").lower():
                    cancel_pending_for_lead(conn, lead_id, channel="Email", reason="Recipient email changed — re-approval required")
            if status_changed:
                stage_row = conn.execute("SELECT is_won,is_lost FROM pipeline_stages WHERE name=?", (values["status"],)).fetchone()
                if stage_row and (stage_row["is_won"] or stage_row["is_lost"]):
                    from .auto_messaging import cancel_pending_for_lead
                    cancel_pending_for_lead(conn, lead_id, reason="Lead closed")
                    from .nurturing import exit_for_lead
                    exit_for_lead(conn, lead_id, status="Exited",
                                  reason="Lead converted" if stage_row["is_won"] else "Lead closed", at=now)
                if existing_deal:
                    record_activity(conn, lead_id, user["id"], "deal_updated", f"Deal stage updated to {values['status']}", at=now)
                else:
                    record_activity(conn, lead_id, user["id"], "stage_changed", f"{values['name']} moved from {existing['status']} to {values['status']}", at=now)
            elif not owner_changed:
                record_activity(conn, lead_id, user["id"], "lead_updated", f"Lead details updated for {values['name']}", at=now)
            saved = save_prediction(conn, lead_id)
            if status_changed:
                from .automation import run
                run(conn, "stage_changed", lead_id)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead update conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved))

    @app.delete("/api/leads/<lead_id>")
    @require_auth
    def delete_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            get_visible_lead(conn, lead_id)
            if conn.execute("SELECT 1 FROM communications WHERE lead_id=? AND provider<>''", (lead_id,)).fetchone():
                raise ApiError("A lead with provider messages cannot be deleted. Preserve its delivery history.", 409)
            if conn.execute("SELECT 1 FROM installment_plans WHERE lead_id=?", (lead_id,)).fetchone():
                raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409)
            deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            if deal is not None:
                property_row = conn.execute("SELECT status FROM properties WHERE id=?", (deal["property_id"],)).fetchone()
                if deal["stage"] == "Closed Won" or (property_row is not None and property_row["status"] == "Sold"):
                    raise ApiError("A lead with a completed sale cannot be deleted; its sales history must be preserved.", 409)
                # Remove a Deal-only Booking atomically; release reserved inventory when no other deal owns it.
                conn.execute("DELETE FROM deals WHERE id=?", (deal["id"],))
                other_active = conn.execute(
                    """SELECT 1 FROM deals WHERE property_id=? AND id<>?
                       AND stage IN ('Negotiation','Booking','Closed Won')""",
                    (deal["property_id"], deal["id"]),
                ).fetchone()
                if not other_active:
                    conn.execute(
                        """UPDATE properties SET status='Available',updated_at=?
                           WHERE id=? AND status='Reserved'""",
                        (iso_datetime(), deal["property_id"]),
                    )
            conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409) from None
        return jsonify({"success": True})

    @app.post("/api/leads/<lead_id>/quick-log")
    @require_auth
    def quick_log_lead(lead_id: str):
        """One-tap contact log: records a completed follow-up and touches the lead."""
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            channel = enum_value(data.get("channel", "Call"), "Channel", FOLLOWUP_TYPES)
            result = enum_value(
                data.get("result"),
                "Result",
                {"Interested", "Not Interested", "No Answer", "Left Message", "Callback Scheduled", "Message Sent"},
            )
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            now = iso_datetime()
            followup_id = make_id("fu")
            summary = note or f"{channel} · {result}"
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?, 'Completed', ?,?,?,?)""",
                (followup_id, lead_id, lead["agent_id"], channel, now, now, result, summary, now),
            )
            outcome = lead["outcome"]
            if result == "Interested":
                outcome = "Interested"
            elif result == "Not Interested":
                outcome = "Not Interested"
            conn.execute(
                "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=?,last_outbound_at=? WHERE id=?",
                (now, now, outcome, now, lead_id),
            )
            save_prediction(conn, lead_id)
            record_activity(
                conn, lead_id, current_user()["id"], "followup_completed",
                f"{channel} logged · {result} — {lead['name']}", at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        return jsonify(serialize_followup(saved)), 201

    @app.post("/api/ml/predict")
    @require_auth
    def predict_lead():
        # Stateless scoring for the lead form's live preview. The payload already
        # uses the model's camelCase feature names; only type-check the numerics.
        features = parse_json_object()
        for name in ("budget", "followupsDone", "daysSinceLastContact"):
            value = features.get(name)
            if value is None or value == "":
                continue
            if name == "budget":
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    raise ApiError("budget must be a non-negative number.") from None
                if not math.isfinite(numeric) or numeric < 0:
                    raise ApiError("budget must be a non-negative number.")
            else:
                parse_integer(value, name, minimum=0, maximum=100_000)
        result = predict(
            features,
            hot_threshold=current_app.config["HOT_SCORE_THRESHOLD"],
            warm_threshold=current_app.config["WARM_SCORE_THRESHOLD"],
        )
        return jsonify(result)

    @app.get("/api/ml/metrics")
    @require_auth
    def get_model_metrics():
        return jsonify(model_metrics())

    @app.get("/api/followups")
    @require_auth
    def get_followups():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("f.agent_id=?")
            args.append(user["id"])
            clauses.append("EXISTS (SELECT 1 FROM leads owned WHERE owned.id=f.lead_id AND owned.agent_id=?)")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("f.agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("f.lead_id=?")
            args.append(lead_id)
        status = request.args.get("status", "").strip()
        today = local_today().isoformat()
        if status == "Completed":
            clauses.append("f.status='Completed'")
        elif status == "Overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif status == "Pending":
            clauses.append("f.status='Pending'")
        elif status:
            raise ApiError("status must be Pending, Overdue or Completed.")
        bucket = request.args.get("bucket", "").strip().lower()
        if bucket == "overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif bucket == "today":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')=?"])
            args.append(today)
        elif bucket == "upcoming":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')>?"])
            args.append(today)
        elif bucket == "completed":
            clauses.append("f.status='Completed'")
        elif bucket and bucket not in {"all"}:
            raise ApiError("bucket must be overdue, today, upcoming, completed or all.")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT f.* FROM followups f{where} ORDER BY CASE f.status WHEN 'Completed' THEN 1 ELSE 0 END,f.due_at,f.id"
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM followups f{where}",
            args,
            serialize_followup,
            parse_pagination(default_page_size=50),
        )

    @app.post("/api/followups")
    @require_auth
    def create_followup():
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Re-check current ownership under the write lock before creating a child record.
            lead = get_visible_lead(conn, lead_id)
            touch_type = enum_value(data.get("type", "Call"), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data.get("dueAt"), "Due date")
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            if current_user()["role"] == "admin":
                agent_id = clean_text(data.get("agentId") or lead["agent_id"], "Assigned agent", max_length=100)
                active_agent(conn, agent_id)
                if agent_id != lead["agent_id"]:
                    raise ApiError("Follow-ups must be assigned to the lead's current owner.", 409)
            else:
                agent_id = current_user()["id"]
            from .appointments import check_followup
            check_followup(conn, agent_id, touch_type, due_at)
            followup_id = make_id("fu")
            now = iso_datetime()
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?,'Pending',NULL,'',?,?)""",
                (followup_id, lead_id, agent_id, touch_type, due_at, note, now),
            )
            record_activity(conn, lead_id, agent_id, "followup_scheduled", f"Scheduled a {touch_type} follow-up with {lead['name']}", at=now)
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(row)), 201

    @app.patch("/api/followups/<followup_id>")
    @require_auth
    def update_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                raise ApiError("A completed follow-up cannot be rescheduled.", 409)
            data = parse_json_object()
            requested_lead_id = clean_text(
                data.get("leadId", row["lead_id"]), "Lead", required=True, max_length=100
            )
            destination_lead = get_visible_lead(conn, requested_lead_id)
            touch_type = enum_value(data.get("type", row["type"]), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data["dueAt"], "Due date") if "dueAt" in data else row["due_at"]
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            from .appointments import check_followup
            check_followup(conn, destination_lead["agent_id"], touch_type, due_at)
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET lead_id=?,agent_id=?,type=?,due_at=?,notes=? WHERE id=?",
                (requested_lead_id, destination_lead["agent_id"], touch_type, due_at, notes, followup_id),
            )
            lead = conn.execute("SELECT name FROM leads WHERE id=?", (requested_lead_id,)).fetchone()
            record_activity(
                conn,
                requested_lead_id,
                current_user()["id"],
                "followup_scheduled",
                f"Updated the {touch_type} follow-up reminder for {lead['name'] if lead else 'lead'}",
                at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up update conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.patch("/api/followups/<followup_id>/complete")
    @require_auth
    def complete_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                conn.commit()
                return jsonify(serialize_followup(row))
            data = parse_json_object()
            outcome = clean_text(data.get("outcome") or "Completed", "Outcome", required=True, max_length=500)
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            customer_response = enum_value(data.get("customerResponse", ""), "Customer response", FOLLOWUP_RESPONSES, default="")
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET status='Completed',completed_at=?,outcome=?,notes=?,customer_response=? WHERE id=?",
                (now, outcome, notes, customer_response, followup_id),
            )
            if customer_response:
                lead_outcome = FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME[customer_response]
                conn.execute(
                    "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=? WHERE id=?",
                    (now, now, lead_outcome, row["lead_id"]),
                )
            else:
                conn.execute("UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1 WHERE id=?", (now, now, row["lead_id"]))
            saved_lead = save_prediction(conn, row["lead_id"])
            record_activity(conn, row["lead_id"], current_user()["id"], "followup_completed", f"Completed a {row['type']} follow-up with {saved_lead['name']}: {outcome}", at=now)
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be completed because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.get("/api/activities")
    @require_auth
    def get_activities():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("(lead_id IN (SELECT id FROM leads WHERE agent_id=?) OR (lead_id IS NULL AND agent_id=?))")
            args.extend([user["id"], user["id"]])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("lead_id=?")
            args.append(lead_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT * FROM activities{where} ORDER BY at DESC,id"
        if "page" in request.args or "pageSize" in request.args:
            default_page_size = 100
            if "pageSize" not in request.args:
                default_page_size = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
            pagination = parse_pagination(default_page_size=default_page_size)
            return list_response(
                conn,
                select_sql,
                f"SELECT COUNT(*) FROM activities{where}",
                args,
                serialize_activity,
                pagination,
            )
        limit = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
        rows = conn.execute(f"{select_sql} LIMIT ?", [*args, limit]).fetchall()
        return jsonify([serialize_activity(row) for row in rows])

    # ------------------------------------------------------------------
    # Phase 1 — pipeline settings (admin-configurable stages)
    # ------------------------------------------------------------------







    # ------------------------------------------------------------------
    # Phase 1 — general tasks (separate from legacy follow-ups)
    # ------------------------------------------------------------------







    # ------------------------------------------------------------------
    # Communications and provider delivery
    # ------------------------------------------------------------------






    # ------------------------------------------------------------------
    # Phase 1 — consent / do-not-contact
    # ------------------------------------------------------------------



    # ------------------------------------------------------------------
    # Phase 1 — tags
    # ------------------------------------------------------------------







    # ------------------------------------------------------------------
    # Phase 1 — campaigns
    # ------------------------------------------------------------------




    # ------------------------------------------------------------------
    # Automation rules and audit history
    # ------------------------------------------------------------------





    # ------------------------------------------------------------------
    # Phase 1 — SLA policies
    # ------------------------------------------------------------------









    @app.post("/api/demo/reset")
    @require_auth
    def reset_demo():
        if not current_app.config["DEMO_RESET_ENABLED"]:
            raise ApiError("Demo reset is disabled. Set ESTATEIQ_DEMO_RESET=1 in a local development environment to enable it.", 404)
        require_admin()
        conn = get_db()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in (
                "lead_events", "notifications", "activities", "payment_idempotency", "payments", "installments",
                "installment_plans", "followups", "deals", "leads", "property_matches",
                # campaigns is seeded with fixed ids and is not cascaded from leads
                # (leads.campaign_id is SET NULL), so it must be cleared explicitly.
                "campaigns",
            ):
                conn.execute(f"DELETE FROM {table}")
            seed_demo_data(
                conn,
                csv_path=Path(current_app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=current_app.config["PASSWORD_ITERATIONS"],
                seed_users=False,
            )
            conn.execute("DELETE FROM lead_events")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return jsonify({"success": True, "message": "Synthetic demo CRM data has been restored."})

    # Startup hook: create/migrate/seed the SQLite schema before serving requests.
    with app.app_context():
        initialize_database(app)
    # Route modules receive the app and register their /api/* endpoints on it.
    from .property_routes import register_property_routes
    from .public_routes import register_public_inquiry_routes
    from .team_routes import register_notification_routes, register_team_routes

    register_property_routes(app)
    register_team_routes(app)
    register_notification_routes(app)
    register_public_inquiry_routes(app)
    register_auth_routes(app)
    register_payment_routes(app)
    register_crm_routes(app)
    register_messaging(app)
    from .auto_messaging import register_auto_messaging
    register_auto_messaging(app)
    from .nurturing import register_nurturing
    register_nurturing(app)
    from .workflows import register_workflows
    register_workflows(app)
    from .scheduling import register_scheduling
    register_scheduling(app)
    from .routing import register_routing
    register_routing(app)
    from .monitoring import register_monitoring
    register_monitoring(app)
    register_replies(app)
    register_work_queue(app)
    from .appointments import register_appointments
    from .knowledge import register_knowledge
    register_appointments(app)
    register_knowledge(app)
    from .calling import register_calls
    register_calls(app)
    from .voice import register_voice
    register_voice(app)
    from .web_voice import register_web_voice
    register_web_voice(app)

    return app


def add_months(value: date, months: int) -> date:
    """Calendar month arithmetic used for installment dates."""
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    import calendar
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)((?<![A-Za-z0-9_])(?:eq_token|token|access_token|reset|code|password|newPassword)=)[^&\s]+"
)


def scrub_log_path(value: str) -> str:
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", value or "")


class RedactingWSGIRequestHandler(WSGIRequestHandler):
    """Keep credentials in query strings out of local request logs."""

    def log_request(self, code: str = "-", size: str = "-") -> None:
        original_path = getattr(self, "path", "")
        original_requestline = getattr(self, "requestline", "")
        try:
            self.path = scrub_log_path(original_path)
            self.requestline = scrub_log_path(original_requestline)
            super().log_request(code, size)
        finally:
            self.path = original_path
            self.requestline = original_requestline


def main() -> None:
    app = create_app()
    host = os.environ.get("ESTATEIQ_API_HOST", "127.0.0.1")
    port = int(os.environ.get("ESTATEIQ_API_PORT", "5000"))
    debug = os.environ.get("ESTATEIQ_FLASK_DEBUG", "0").lower() in {"1", "true", "yes"}
    local_proxy_default = host in {"127.0.0.1", "localhost", "::1"}
    trust_proxy_setting = os.environ.get("ESTATEIQ_TRUST_PROXY", "1" if local_proxy_default else "0")
    app.config["TRUST_PROXY"] = trust_proxy_setting.lower() in {"1", "true", "yes"}
    from .voice_ops import start_worker
    start_worker(app)
    from .timers import start_scheduler
    start_scheduler(app)
    app.run(
        host=host,
        port=port,
        debug=debug,
        use_reloader=False,
        request_handler=RedactingWSGIRequestHandler,
    )


if __name__ == "__main__":
    main()
