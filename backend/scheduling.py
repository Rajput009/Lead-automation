"""Phase 5.6 — Autonomous appointment scheduling, reminders, no-show recovery & calendar sync.

Extends Phase 3.7 ``appointments`` with:
- Deterministic appointment-intent & timezone-aware natural-language date/time parsing
- Ambiguity detection that requests clarification instead of guessing
- Agent + property + block + follow-up conflict checks
- Explicit, idempotent confirmation (never books without confirmation)
- Rescheduling & cancellation syncing linked requests, reminders and calendar events
- Pluggable Google Calendar / Outlook provider sync where CRM stays authoritative
- No-show recovery (task + reschedule slot suggestions)
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app, jsonify, request

from .app import (
    ApiError,
    clean_text,
    create_notification,
    get_visible_lead,
    iso_datetime,
    make_id,
    parse_integer,
    parse_json_object,
    record_activity,
)
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .messaging import transaction

DEFAULT_TIMEZONE = "Asia/Karachi"
DEFAULT_DURATION_MIN = 60
WORK_START_HOUR = 9
WORK_END_HOUR = 19
DEFAULT_REMINDER_OFFSETS = (1440, 120)  # 24h and 2h before start

_INTENT_RE = re.compile(
    r"\b(visit|viewing|view|schedule|book|appointment|meeting|tour|meet|site\s+visit|"
    r"milna|dekhna|visit\s+karna|available\s+(?:tomorrow|today|on|at))\b",
    re.I,
)
_AMBIGUOUS_PHRASES_RE = re.compile(
    r"\b(sometime|maybe|either|possibly|next\s+week|next\s+month|this\s+week|asap|"
    r"whenever|later|soon|morning|afternoon|evening|weekend)\b",
    re.I,
)
_ISO_DT_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2})(?:[T\s]+(?:at\s+)?)(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
    re.I,
)
_ISO_DATE_ONLY_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
_WEEKDAY_RE = re.compile(
    r"\b(?:(next|this|on)\s+)?(monday|mon|tuesday|tues|tue|wednesday|wed|"
    r"thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun)\b",
    re.I,
)
_TIME_RE = re.compile(
    r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
    re.I,
)
_DAY_OR_RE = re.compile(
    r"\b(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+or\s+"
    r"(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)


def _zone(name: str | None) -> tuple[str, ZoneInfo]:
    tz_name = clean_text(name or DEFAULT_TIMEZONE, "Timezone", max_length=64) or DEFAULT_TIMEZONE
    try:
        return tz_name, ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        raise ApiError(f"Unsupported timezone: {tz_name}") from None


def _parse_now(now: datetime | str | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _normalize_hour(hour: int, minute: int, meridiem: str | None) -> tuple[int, int]:
    if not (0 <= minute <= 59):
        raise ValueError("Invalid minute")
    if meridiem:
        m = meridiem.lower()
        if not (1 <= hour <= 12):
            raise ValueError("Invalid 12-hour value")
        if m == "pm" and hour != 12:
            hour += 12
        elif m == "am" and hour == 12:
            hour = 0
    else:
        if not (0 <= hour <= 23):
            raise ValueError("Invalid hour")
        # Real-estate appointments spoken as "tomorrow at 4" mean 16:00 local time.
        if 1 <= hour <= 7:
            hour += 12
    return hour, minute


def _format_local(dt_utc: datetime, tz: ZoneInfo, tz_name: str) -> str:
    local = dt_utc.astimezone(tz)
    return local.strftime("%a, %d %b %Y %I:%M %p") + f" ({tz_name})"


def parse_appointment_request(
    text: str,
    *,
    now: datetime | str | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
    duration_minutes: int = DEFAULT_DURATION_MIN,
) -> dict[str, Any]:
    """Parse customer text into an appointment intent + resolved UTC slot or clarification prompt."""
    tz_name, tz = _zone(tz_name)
    now_utc = _parse_now(now)
    now_local = now_utc.astimezone(tz)
    raw = (text or "").strip()
    is_intent = bool(_INTENT_RE.search(raw))

    def _ambiguous(reason: str, target_date: str | None = None) -> dict[str, Any]:
        return {
            "isAppointmentRequest": True,
            "ambiguous": True,
            "timezone": tz_name,
            "startsAt": None,
            "endsAt": None,
            "localLabel": "",
            "targetDate": target_date,
            "clarificationPrompt": reason,
        }

    # Explicit ISO datetime e.g. "2026-12-28 16:00" or "2026-12-28 at 4pm"
    iso_m = _ISO_DT_RE.search(raw)
    if iso_m:
        try:
            y, mo, d = map(int, iso_m.group(1).split("-"))
            h, mi = _normalize_hour(int(iso_m.group(2)), int(iso_m.group(3) or 0), iso_m.group(4))
            local_dt = datetime(y, mo, d, h, mi, tzinfo=tz)
            start_utc = local_dt.astimezone(timezone.utc)
            end_utc = start_utc + timedelta(minutes=duration_minutes)
            if start_utc <= now_utc:
                return _ambiguous("That time has already passed. Please choose a future date and time.")
            return {
                "isAppointmentRequest": True,
                "ambiguous": False,
                "timezone": tz_name,
                "startsAt": iso_datetime(start_utc),
                "endsAt": iso_datetime(end_utc),
                "localLabel": _format_local(start_utc, tz, tz_name),
                "targetDate": local_dt.date().isoformat(),
                "clarificationPrompt": "",
            }
        except ValueError:
            return _ambiguous("I could not understand that date and time. Please share a date and hour (e.g. tomorrow at 4pm).")

    # Multiple alternative days ("Friday or Saturday") are always ambiguous.
    if _DAY_OR_RE.search(raw):
        return _ambiguous("Which day works better for you, and what exact time?")

    # Identify target date (today / tomorrow / weekday / ISO date-only).
    target_date = None
    cleaned_for_time = raw
    date_only = _ISO_DATE_ONLY_RE.search(raw)
    if date_only:
        try:
            target_date = datetime.strptime(date_only.group(1), "%Y-%m-%d").date()
            cleaned_for_time = raw[:date_only.start()] + " " + raw[date_only.end():]
        except ValueError:
            return _ambiguous("That date is invalid. Please share a valid date and time.")
    elif re.search(r"\btomorrow\b", raw, re.I):
        target_date = (now_local + timedelta(days=1)).date()
        cleaned_for_time = re.sub(r"\btomorrow\b", " ", raw, flags=re.I)
    elif re.search(r"\btoday\b", raw, re.I):
        target_date = now_local.date()
        cleaned_for_time = re.sub(r"\btoday\b", " ", raw, flags=re.I)
    else:
        wm = _WEEKDAY_RE.search(raw)
        if wm:
            modifier = (wm.group(1) or "").lower()
            wd = _WEEKDAYS[wm.group(2).lower()]
            delta = (wd - now_local.weekday()) % 7
            if modifier == "next":
                delta = delta + 7 if delta < 7 else delta
                if delta == 0:
                    delta = 7
            elif delta == 0:
                delta = 7
            target_date = (now_local + timedelta(days=delta)).date()
            cleaned_for_time = raw[:wm.start()] + " " + raw[wm.end():]

    if not is_intent and target_date is None:
        return {
            "isAppointmentRequest": False,
            "ambiguous": False,
            "timezone": tz_name,
            "startsAt": None,
            "endsAt": None,
            "localLabel": "",
            "targetDate": None,
            "clarificationPrompt": "",
        }

    # Check explicit ambiguity markers when no exact time is given.
    time_candidates = [
        m for m in _TIME_RE.finditer(cleaned_for_time)
        if not (m.group(1).isdigit() and int(m.group(1)) > 23)
    ]
    # Avoid treating numbers like "5 marla" or "20 million" as hours.
    valid_time_match = None
    for m in time_candidates:
        after = cleaned_for_time[m.end():m.end() + 12].strip().lower()
        before = cleaned_for_time[max(0, m.start() - 6):m.start()].lower()
        if any(after.startswith(unit) for unit in ("marla", "kanal", "sq", "bed", "crore", "lac", "lakh", "million", "m ", "k ", "days", "weeks")):
            continue
        if m.group(3) or m.group(2) or "at " in before or target_date is not None:
            valid_time_match = m
            break

    if _AMBIGUOUS_PHRASES_RE.search(raw) and not (target_date and valid_time_match):
        return _ambiguous(
            "Please confirm an exact date and time (for example, 'tomorrow at 4pm').",
            target_date=target_date.isoformat() if target_date else None,
        )
    if target_date is None:
        return _ambiguous("Which date would you like to schedule the visit for, and at what time?")
    if valid_time_match is None:
        return _ambiguous(
            f"What time on {target_date.isoformat()} works best for you?",
            target_date=target_date.isoformat(),
        )

    try:
        h, mi = _normalize_hour(
            int(valid_time_match.group(1)),
            int(valid_time_match.group(2) or 0),
            valid_time_match.group(3),
        )
    except ValueError:
        return _ambiguous("Please share a valid hour (for example, 4pm or 11:30am).", target_date=target_date.isoformat())

    local_dt = datetime(target_date.year, target_date.month, target_date.day, h, mi, tzinfo=tz)
    start_utc = local_dt.astimezone(timezone.utc)
    if start_utc <= now_utc:
        return _ambiguous("That time has already passed. Please choose a future time.", target_date=target_date.isoformat())
    end_utc = start_utc + timedelta(minutes=duration_minutes)
    return {
        "isAppointmentRequest": True,
        "ambiguous": False,
        "timezone": tz_name,
        "startsAt": iso_datetime(start_utc),
        "endsAt": iso_datetime(end_utc),
        "localLabel": _format_local(start_utc, tz, tz_name),
        "targetDate": target_date.isoformat(),
        "clarificationPrompt": "",
    }


# ---------------------------------------------------------------------------
# Availability & slot generation
# ---------------------------------------------------------------------------

def _slot_is_free(
    conn: sqlite3.Connection,
    agent_id: str,
    property_id: str | None,
    start_iso: str,
    end_iso: str,
    exclude_id: str = "",
) -> bool:
    from .appointments import conflict, property_conflict

    if conflict(conn, agent_id, start_iso, end_iso, exclude_id):
        return False
    if property_id and property_conflict(conn, property_id, start_iso, end_iso, exclude_id):
        return False
    return True


def suggest_slots(
    conn: sqlite3.Connection,
    lead: sqlite3.Row,
    *,
    property_id: str | None = None,
    target_date: str | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
    minutes: int = DEFAULT_DURATION_MIN,
    count: int = 3,
    now: datetime | str | None = None,
    preferred_start: str | None = None,
) -> list[dict[str, str]]:
    """Return up to ``count`` free slots checking agent, property, blocks, and follow-ups."""
    tz_name, tz = _zone(tz_name)
    now_utc = _parse_now(now)
    slots: list[dict[str, str]] = []
    seen: set[str] = set()

    if preferred_start:
        dt = _parse_now(preferred_start)
        s_iso = iso_datetime(dt)
        e_iso = iso_datetime(dt + timedelta(minutes=minutes))
        if dt > now_utc and _slot_is_free(conn, lead["agent_id"], property_id, s_iso, e_iso):
            slots.append({
                "id": f"slot_{len(slots) + 1}",
                "startsAt": s_iso,
                "endsAt": e_iso,
                "localLabel": _format_local(dt, tz, tz_name),
            })
            seen.add(s_iso)

    if target_date:
        try:
            start_day = datetime.strptime(target_date, "%Y-%m-%d").date()
        except ValueError:
            raise ApiError("targetDate must be YYYY-MM-DD.") from None
    else:
        start_day = (now_utc.astimezone(tz) + timedelta(days=1)).date()

    candidate_hours = (10, 12, 14, 16, 17, 18)
    for day_offset in range(0, 7):
        if len(slots) >= count:
            break
        day = start_day + timedelta(days=day_offset)
        for hour in candidate_hours:
            if len(slots) >= count:
                break
            if hour < WORK_START_HOUR or hour >= WORK_END_HOUR:
                continue
            local_dt = datetime(day.year, day.month, day.day, hour, 0, tzinfo=tz)
            dt_utc = local_dt.astimezone(timezone.utc)
            if dt_utc <= now_utc + timedelta(minutes=15):
                continue
            s_iso = iso_datetime(dt_utc)
            if s_iso in seen:
                continue
            e_iso = iso_datetime(dt_utc + timedelta(minutes=minutes))
            if _slot_is_free(conn, lead["agent_id"], property_id, s_iso, e_iso):
                slots.append({
                    "id": f"slot_{len(slots) + 1}",
                    "startsAt": s_iso,
                    "endsAt": e_iso,
                    "localLabel": _format_local(dt_utc, tz, tz_name),
                })
                seen.add(s_iso)
    return slots


# ---------------------------------------------------------------------------
# Calendar sync (CRM stays authoritative on provider errors)
# ---------------------------------------------------------------------------

def _sync_calendar(
    conn: sqlite3.Connection,
    appointment_id: str,
    action: str,
    payload: dict[str, Any],
    *,
    existing_event_id: str = "",
) -> tuple[str, str]:
    adapter = current_app.config.get("CALENDAR_ADAPTER")
    now = iso_datetime()
    if adapter is None:
        conn.execute(
            """INSERT INTO calendar_sync_events(id,appointment_id,provider,action,external_event_id,status,error,created_at)
               VALUES (?,?,'none',?,?,'Skipped','No calendar provider configured',?)""",
            (make_id("csync"), appointment_id, action, existing_event_id, now),
        )
        conn.execute("UPDATE appointments SET calendar_status='Skipped' WHERE id=?", (appointment_id,))
        return "Skipped", existing_event_id

    provider = getattr(adapter, "provider", "google")
    try:
        if action == "create":
            ext_id = str(adapter.create_event(payload) or "")
        elif action == "update":
            ext_id = str(adapter.update_event(existing_event_id, payload) or existing_event_id)
        else:
            adapter.cancel_event(existing_event_id, payload)
            ext_id = existing_event_id
        conn.execute(
            """INSERT INTO calendar_sync_events(id,appointment_id,provider,action,external_event_id,status,error,created_at)
               VALUES (?,?,?,?,?,'Synced','',?)""",
            (make_id("csync"), appointment_id, provider, action, ext_id, now),
        )
        conn.execute(
            "UPDATE appointments SET external_event_id=?,calendar_status='Synced' WHERE id=?",
            (ext_id, appointment_id),
        )
        return "Synced", ext_id
    except Exception as exc:
        err = f"{type(exc).__name__}: {str(exc)[:180]}"
        conn.execute(
            """INSERT INTO calendar_sync_events(id,appointment_id,provider,action,external_event_id,status,error,created_at)
               VALUES (?,?,?,?,?,'Failed',?,?)""",
            (make_id("csync"), appointment_id, provider, action, existing_event_id, err, now),
        )
        conn.execute("UPDATE appointments SET calendar_status='Failed' WHERE id=?", (appointment_id,))
        if payload.get("agentId"):
            create_notification(
                conn,
                payload["agentId"],
                payload.get("leadId"),
                "calendar_sync",
                "Calendar sync failed — CRM appointment preserved",
                f"{provider} {action} failed: {err}",
            )
        return "Failed", existing_event_id


# ---------------------------------------------------------------------------
# Reminders & lifecycle side-effects
# ---------------------------------------------------------------------------

def _schedule_reminders(
    conn: sqlite3.Connection,
    appointment_id: str,
    lead: sqlite3.Row,
    starts_at: str,
    *,
    now: datetime | str | None = None,
    offsets: tuple[int, ...] = DEFAULT_REMINDER_OFFSETS,
) -> int:
    start_dt = _parse_now(starts_at)
    now_dt = _parse_now(now)
    now_iso = iso_datetime(now_dt)
    channel = lead["preferred_channel"] if lead["preferred_channel"] in ("WhatsApp", "SMS", "Email") else "WhatsApp"
    created = 0
    for offset in offsets:
        remind_dt = start_dt - timedelta(minutes=offset)
        if remind_dt <= now_dt:
            continue
        conn.execute(
            """INSERT OR REPLACE INTO appointment_reminders
               (id,appointment_id,lead_id,offset_minutes,remind_at,channel,status,communication_id,sent_at,created_at)
               VALUES (?,?,?,?,?,?,'Pending',NULL,NULL,?)""",
            (make_id("rem"), appointment_id, lead["id"], offset, iso_datetime(remind_dt), channel, now_iso),
        )
        created += 1
    return created


def _cancel_appointment_reminders(conn: sqlite3.Connection, appointment_id: str) -> None:
    """Cancel pending and queued reminders and discard any unsent Draft reminder communications."""
    queued_comms = conn.execute(
        """SELECT communication_id FROM appointment_reminders
           WHERE appointment_id=? AND status IN ('Pending','Queued') AND communication_id IS NOT NULL""",
        (appointment_id,),
    ).fetchall()
    conn.execute(
        "UPDATE appointment_reminders SET status='Cancelled' WHERE appointment_id=? AND status IN ('Pending','Queued')",
        (appointment_id,),
    )
    for row in queued_comms:
        conn.execute(
            "DELETE FROM communications WHERE id=? AND status='Draft' AND queued_at IS NULL",
            (row["communication_id"],),
        )


def cancel_appointment_side_effects(conn: sqlite3.Connection, visit: sqlite3.Row, lead: sqlite3.Row, *, reason: str = "") -> None:
    """Cancel pending/queued reminders, update linked scheduling requests, and sync calendar."""
    _cancel_appointment_reminders(conn, visit["id"])
    conn.execute(
        "UPDATE scheduling_requests SET status='Cancelled', updated_at=? WHERE appointment_id=? AND status='Confirmed'",
        (iso_datetime(), visit["id"]),
    )
    _sync_calendar(
        conn,
        visit["id"],
        "cancel",
        {"appointmentId": visit["id"], "leadId": lead["id"], "agentId": lead["agent_id"], "reason": reason},
        existing_event_id=visit["external_event_id"] if "external_event_id" in visit.keys() else "",
    )


def reschedule_appointment_side_effects(
    conn: sqlite3.Connection,
    visit: sqlite3.Row,
    lead: sqlite3.Row,
    new_start: str,
    new_end: str,
    *,
    now: datetime | str | None = None,
) -> None:
    """Rebuild reminders, update linked scheduling request slot metadata, and sync calendar."""
    _cancel_appointment_reminders(conn, visit["id"])
    _schedule_reminders(conn, visit["id"], lead, new_start, now=now)
    now_iso = iso_datetime(_parse_now(now))
    linked = conn.execute(
        "SELECT * FROM scheduling_requests WHERE appointment_id=?",
        (visit["id"],),
    ).fetchall()
    for req in linked:
        tz_name, tz = _zone(req["timezone"])
        slot = {
            "id": "rescheduled",
            "startsAt": new_start,
            "endsAt": new_end,
            "localLabel": _format_local(_parse_now(new_start), tz, tz_name),
        }
        conn.execute(
            """UPDATE scheduling_requests
               SET offered_slots_json=?, selected_slot_id='rescheduled', updated_at=?
               WHERE id=?""",
            (json.dumps([slot]), now_iso, req["id"]),
        )
    _sync_calendar(
        conn,
        visit["id"],
        "update",
        {
            "appointmentId": visit["id"],
            "leadId": lead["id"],
            "agentId": lead["agent_id"],
            "startsAt": new_start,
            "endsAt": new_end,
            "title": f"Site visit — {lead['name']}",
        },
        existing_event_id=visit["external_event_id"] if "external_event_id" in visit.keys() else "",
    )


def process_due_reminders(conn: sqlite3.Connection, *, now: datetime | str | None = None) -> dict[str, int]:
    """Process due appointment reminders by creating Draft/Note entries (respecting DNC)."""
    from .monitoring import is_subsystem_paused
    if is_subsystem_paused(conn, "scheduling"):
        return {"sent": 0, "cancelled": 0, "paused": True}
    now_dt = _parse_now(now)
    now_iso = iso_datetime(now_dt)
    due = conn.execute(
        """SELECT r.*, a.starts_at, a.status AS appt_status, a.timezone,
                  l.name AS lead_name, l.agent_id, l.do_not_contact
           FROM appointment_reminders r
           JOIN appointments a ON a.id=r.appointment_id
           JOIN leads l ON l.id=r.lead_id
           WHERE r.status='Pending' AND r.remind_at<=?
           ORDER BY r.remind_at""",
        (now_iso,),
    ).fetchall()
    sent = queued = cancelled = 0
    for rem in due:
        if rem["appt_status"] != "Scheduled" or rem["do_not_contact"]:
            conn.execute("UPDATE appointment_reminders SET status='Cancelled' WHERE id=?", (rem["id"],))
            cancelled += 1
            continue
        tz_name, tz = _zone(rem["timezone"])
        label = _format_local(_parse_now(rem["starts_at"]), tz, tz_name)
        hours = round(rem["offset_minutes"] / 60, 1)
        body = f"Reminder: your site visit is scheduled for {label} (in ~{hours:g}h)."
        comm_id = make_id("comm")
        conn.execute(
            """INSERT INTO communications
               (id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
               VALUES (?,?,?,?,'Outbound','Draft','Appointment reminder',?,?,?,?)""",
            (comm_id, rem["lead_id"], rem["agent_id"], rem["channel"], body, now_iso, now_iso, now_iso),
        )
        # Never mark a reminder 'Sent' while its communication is still an unsent Draft.
        conn.execute(
            "UPDATE appointment_reminders SET status='Queued', communication_id=?, sent_at=NULL WHERE id=?",
            (comm_id, rem["id"]),
        )
        record_activity(conn, rem["lead_id"], rem["agent_id"], "appointment_reminder", f"Reminder drafted for {label}", at=now_iso)
        queued += 1
    return {"sent": sent, "queued": queued, "cancelled": cancelled}


# ---------------------------------------------------------------------------
# Serialization & inbound message hook
# ---------------------------------------------------------------------------

def serialize_request(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    reminders = []
    sync_events = []
    if row["appointment_id"]:
        reminders = [
            {
                "id": r["id"],
                "offsetMinutes": int(r["offset_minutes"]),
                "remindAt": r["remind_at"],
                "channel": r["channel"],
                "status": r["status"],
                "sentAt": r["sent_at"],
            }
            for r in conn.execute(
                "SELECT * FROM appointment_reminders WHERE appointment_id=? ORDER BY remind_at",
                (row["appointment_id"],),
            ).fetchall()
        ]
        sync_events = [
            {
                "id": s["id"],
                "provider": s["provider"],
                "action": s["action"],
                "externalEventId": s["external_event_id"],
                "status": s["status"],
                "error": s["error"],
                "createdAt": s["created_at"],
            }
            for s in conn.execute(
                "SELECT * FROM calendar_sync_events WHERE appointment_id=? ORDER BY created_at DESC",
                (row["appointment_id"],),
            ).fetchall()
        ]
    return {
        "id": row["id"],
        "leadId": row["lead_id"],
        "agentId": row["agent_id"],
        "propertyId": row["property_id"],
        "status": row["status"],
        "sourceMessageId": row["source_message_id"],
        "requestedText": row["requested_text"],
        "timezone": row["timezone"],
        "durationMinutes": int(row["duration_minutes"]),
        "clarificationPrompt": row["clarification_prompt"],
        "offeredSlots": json.loads(row["offered_slots_json"] or "[]"),
        "selectedSlotId": row["selected_slot_id"],
        "appointmentId": row["appointment_id"],
        "idempotencyKey": row["idempotency_key"],
        "confirmationReceivedAt": row["confirmation_received_at"],
        "reminders": reminders,
        "calendarSync": sync_events,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _create_request_row(
    conn: sqlite3.Connection,
    lead: sqlite3.Row,
    *,
    text: str,
    tz_name: str = DEFAULT_TIMEZONE,
    property_id: str | None = None,
    duration_minutes: int = DEFAULT_DURATION_MIN,
    source_message_id: str = "",
    now: datetime | str | None = None,
) -> sqlite3.Row | None:
    parsed = parse_appointment_request(text, now=now, tz_name=tz_name, duration_minutes=duration_minutes)
    if not parsed["isAppointmentRequest"]:
        return None
    if lead["do_not_contact"]:
        return None
    now_iso = iso_datetime(_parse_now(now))
    if parsed["ambiguous"]:
        status = "PendingClarification"
        prompt = parsed["clarificationPrompt"]
        slots = suggest_slots(
            conn, lead, property_id=property_id, target_date=parsed["targetDate"],
            tz_name=parsed["timezone"], minutes=duration_minutes, count=3, now=now,
        )
    else:
        status = "SlotsOffered"
        prompt = ""
        slots = suggest_slots(
            conn, lead, property_id=property_id, target_date=parsed["targetDate"],
            tz_name=parsed["timezone"], minutes=duration_minutes, count=3, now=now,
            preferred_start=parsed["startsAt"],
        )
        # Ensure requested slot didn't collide; if it did, tell the user clearly.
        if not any(s["startsAt"] == parsed["startsAt"] for s in slots):
            prompt = "The requested slot is unavailable. Please choose one of the offered alternatives."
    req_id = make_id("sreq")
    conn.execute(
        """INSERT INTO scheduling_requests
           (id,lead_id,agent_id,property_id,status,source_message_id,requested_text,timezone,
            duration_minutes,clarification_prompt,offered_slots_json,selected_slot_id,
            appointment_id,idempotency_key,confirmation_received_at,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,'',NULL,NULL,NULL,?,?)""",
        (
            req_id, lead["id"], lead["agent_id"], property_id, status, source_message_id,
            text[:500], parsed["timezone"], duration_minutes, prompt,
            json.dumps(slots, ensure_ascii=False), now_iso, now_iso,
        ),
    )
    record_activity(
        conn, lead["id"], lead["agent_id"], "scheduling_request",
        f"Appointment request detected ({status})", at=now_iso,
    )
    return conn.execute("SELECT * FROM scheduling_requests WHERE id=?", (req_id,)).fetchone()


def maybe_handle_inbound_scheduling(
    conn: sqlite3.Connection,
    lead: sqlite3.Row,
    body: str,
    message_id: str,
    *,
    now: datetime | str | None = None,
) -> dict[str, Any] | None:
    """Detect inbound appointment requests and offer slots without auto-booking."""
    if conn.execute("SELECT 1 FROM pipeline_stages WHERE name=? AND (is_won OR is_lost)", (lead["status"],)).fetchone():
        return None
    row = _create_request_row(conn, lead, text=body, source_message_id=message_id, now=now)
    return serialize_request(conn, row) if row else None


# ---------------------------------------------------------------------------
# Confirmation & booking (explicit, serialized, idempotent)
# ---------------------------------------------------------------------------

def confirm_scheduling_request(
    conn: sqlite3.Connection,
    lead: sqlite3.Row,
    req_row: sqlite3.Row,
    *,
    slot_id: str,
    confirmed: bool,
    idempotency_key: str | None = None,
    actor_id: str | None = None,
    now: datetime | str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Confirm a slot inside an active transaction. Returns ``(payload, created)``."""
    if not confirmed:
        raise ApiError("Explicit customer confirmation is required before booking.", 400)

    # Idempotency check 1: idempotency keys must belong to the same lead and scheduling request.
    if idempotency_key:
        existing_key = conn.execute(
            "SELECT * FROM scheduling_requests WHERE idempotency_key=?",
            (idempotency_key,),
        ).fetchone()
        if existing_key:
            if existing_key["lead_id"] != lead["id"] or existing_key["id"] != req_row["id"]:
                raise ApiError(
                    "Idempotency key is already in use for a different lead or scheduling request.",
                    409,
                )
            if existing_key["appointment_id"]:
                return serialize_request(conn, existing_key), False

    # Idempotency check 2: request already confirmed.
    if req_row["status"] == "Confirmed" and req_row["appointment_id"]:
        return serialize_request(conn, req_row), False
    if req_row["status"] not in ("SlotsOffered", "PendingClarification"):
        raise ApiError(f"Cannot confirm a request in status '{req_row['status']}'.", 409)

    if lead["do_not_contact"] or conn.execute(
        "SELECT 1 FROM pipeline_stages WHERE name=? AND (is_won OR is_lost)",
        (lead["status"],),
    ).fetchone():
        raise ApiError("This lead is closed or marked Do Not Contact.", 403)

    slots = json.loads(req_row["offered_slots_json"] or "[]")
    chosen = next((s for s in slots if s.get("id") == slot_id), None)
    if not chosen:
        raise ApiError("Selected slot was not found in this request.", 404)

    now_dt = _parse_now(now)
    now_iso = iso_datetime(now_dt)
    starts_at, ends_at = chosen["startsAt"], chosen["endsAt"]
    if starts_at <= now_iso:
        raise ApiError("Selected slot is in the past. Please request fresh slots.", 409)

    prop_id = req_row["property_id"]
    if prop_id and not conn.execute("SELECT 1 FROM properties WHERE id=? AND status='Available'", (prop_id,)).fetchone():
        raise ApiError("This property is no longer available.", 409)

    if not _slot_is_free(conn, lead["agent_id"], prop_id, starts_at, ends_at):
        raise ApiError("This slot is no longer available. Choose another time.", 409)

    visit_id = make_id("visit")
    conn.execute(
        """INSERT INTO appointments
           (id,lead_id,property_id,starts_at,ends_at,status,revision,outcome,created_at,
            timezone,source,external_event_id,calendar_status,no_show_at)
           VALUES (?,?,?,?,?,'Scheduled',1,'',?,?,'autonomous','','Skipped',NULL)""",
        (visit_id, lead["id"], prop_id, starts_at, ends_at, now_iso, req_row["timezone"]),
    )
    _schedule_reminders(conn, visit_id, lead, starts_at, now=now_dt)
    conn.execute(
        """UPDATE scheduling_requests
           SET status='Confirmed', selected_slot_id=?, appointment_id=?,
               idempotency_key=COALESCE(?, idempotency_key), confirmation_received_at=?, updated_at=?
           WHERE id=?""",
        (slot_id, visit_id, idempotency_key, now_iso, now_iso, req_row["id"]),
    )
    _sync_calendar(
        conn,
        visit_id,
        "create",
        {
            "appointmentId": visit_id,
            "leadId": lead["id"],
            "agentId": lead["agent_id"],
            "propertyId": prop_id,
            "startsAt": starts_at,
            "endsAt": ends_at,
            "timezone": req_row["timezone"],
            "title": f"Site visit — {lead['name']}",
        },
    )
    record_activity(
        conn, lead["id"], actor_id or lead["agent_id"], "appointment",
        f"Confirmed autonomous site visit ({chosen.get('localLabel', starts_at)})", at=now_iso,
    )
    updated = conn.execute("SELECT * FROM scheduling_requests WHERE id=?", (req_row["id"],)).fetchone()
    return serialize_request(conn, updated), True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def register_scheduling(app) -> None:
    @app.post("/api/leads/<lead_id>/scheduling/parse")
    @require_auth
    def parse_route(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        data = parse_json_object()
        text = clean_text(data.get("text"), "Message text", required=True, max_length=1000)
        tz_name = data.get("timezone") or DEFAULT_TIMEZONE
        duration = parse_integer(data.get("durationMinutes", DEFAULT_DURATION_MIN), "Duration", minimum=15, maximum=480)
        prop_id = clean_text(data.get("propertyId"), "Property") or None
        parsed = parse_appointment_request(text, now=data.get("now"), tz_name=tz_name, duration_minutes=duration)
        if parsed["isAppointmentRequest"]:
            parsed["suggestedSlots"] = suggest_slots(
                conn, lead, property_id=prop_id, target_date=parsed["targetDate"],
                tz_name=parsed["timezone"], minutes=duration, count=3, now=data.get("now"),
                preferred_start=parsed["startsAt"],
            )
        else:
            parsed["suggestedSlots"] = []
        return jsonify(parsed)

    @app.get("/api/leads/<lead_id>/scheduling/slots")
    @require_auth
    def slots_route(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        tz_name = request.args.get("timezone") or DEFAULT_TIMEZONE
        target_date = request.args.get("date") or None
        prop_id = clean_text(request.args.get("propertyId"), "Property") or None
        minutes = parse_integer(request.args.get("minutes", DEFAULT_DURATION_MIN), "Duration", minimum=15, maximum=480)
        count = parse_integer(request.args.get("count", 3), "Count", minimum=1, maximum=10)
        return jsonify(suggest_slots(conn, lead, property_id=prop_id, target_date=target_date, tz_name=tz_name, minutes=minutes, count=count))

    @app.get("/api/leads/<lead_id>/scheduling/requests")
    @require_auth
    def list_requests_route(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        rows = conn.execute(
            "SELECT * FROM scheduling_requests WHERE lead_id=? ORDER BY created_at DESC",
            (lead["id"],),
        ).fetchall()
        return jsonify([serialize_request(conn, r) for r in rows])

    @app.post("/api/leads/<lead_id>/scheduling/requests")
    @require_auth
    def create_request_route(lead_id):
        data = parse_json_object()
        text = clean_text(data.get("text"), "Message text", required=True, max_length=1000)
        tz_name = data.get("timezone") or DEFAULT_TIMEZONE
        duration = parse_integer(data.get("durationMinutes", DEFAULT_DURATION_MIN), "Duration", minimum=15, maximum=480)
        prop_id = clean_text(data.get("propertyId"), "Property") or None
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            if prop_id and not conn.execute("SELECT 1 FROM properties WHERE id=?", (prop_id,)).fetchone():
                raise ApiError("Property not found.", 404)
            if lead["do_not_contact"]:
                raise ApiError("This lead is marked Do Not Contact.", 403)
            row = _create_request_row(
                conn, lead, text=text, tz_name=tz_name, property_id=prop_id,
                duration_minutes=duration, now=data.get("now"),
            )
            if not row:
                raise ApiError("No appointment request detected in this message.", 400)
            return jsonify(serialize_request(conn, row)), 201

    @app.post("/api/leads/<lead_id>/scheduling/requests/<req_id>/confirm")
    @require_auth
    def confirm_request_route(lead_id, req_id):
        data = parse_json_object()
        slot_id = clean_text(data.get("slotId"), "Slot ID", required=True, max_length=64)
        confirmed = data.get("confirmed") is True
        idem_key = clean_text(data.get("idempotencyKey"), "Idempotency key", max_length=120) or None
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            req_row = conn.execute(
                "SELECT * FROM scheduling_requests WHERE id=? AND lead_id=?",
                (req_id, lead_id),
            ).fetchone()
            if not req_row:
                raise ApiError("Scheduling request not found.", 404)
            payload, created = confirm_scheduling_request(
                conn, lead, req_row, slot_id=slot_id, confirmed=confirmed,
                idempotency_key=idem_key, actor_id=current_user()["id"], now=data.get("now"),
            )
            return jsonify({**payload, "idempotent": not created}), (201 if created else 200)

    @app.post("/api/leads/<lead_id>/scheduling/requests/<req_id>/cancel")
    @require_auth
    def cancel_request_route(lead_id, req_id):
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            req_row = conn.execute(
                "SELECT * FROM scheduling_requests WHERE id=? AND lead_id=?",
                (req_id, lead_id),
            ).fetchone()
            if not req_row:
                raise ApiError("Scheduling request not found.", 404)
            if req_row["status"] == "Confirmed" and req_row["appointment_id"]:
                visit = conn.execute("SELECT * FROM appointments WHERE id=?", (req_row["appointment_id"],)).fetchone()
                if visit and visit["status"] == "Scheduled":
                    conn.execute(
                        "UPDATE appointments SET status='Cancelled', outcome='Cancelled via scheduling request', revision=revision+1 WHERE id=?",
                        (visit["id"],),
                    )
                    cancel_appointment_side_effects(conn, visit, lead, reason="request_cancelled")
            conn.execute(
                "UPDATE scheduling_requests SET status='Cancelled', updated_at=? WHERE id=?",
                (iso_datetime(), req_id),
            )
            updated = conn.execute("SELECT * FROM scheduling_requests WHERE id=?", (req_id,)).fetchone()
            return jsonify(serialize_request(conn, updated))

    @app.post("/api/leads/<lead_id>/appointments/<visit_id>/no-show")
    @require_auth
    def no_show_route(lead_id, visit_id):
        data = parse_json_object() if request.get_data() else {}
        note = clean_text(data.get("note"), "Note", max_length=300) or "Customer did not attend site visit."
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            visit = conn.execute(
                "SELECT * FROM appointments WHERE id=? AND lead_id=?",
                (visit_id, lead_id),
            ).fetchone()
            if not visit:
                raise ApiError("Appointment not found.", 404)
            if visit["status"] != "Scheduled":
                raise ApiError("Only scheduled appointments can be marked as no-show.", 409)
            now_iso = iso_datetime()
            conn.execute(
                "UPDATE appointments SET status='Cancelled', outcome=?, no_show_at=?, revision=revision+1 WHERE id=?",
                (f"No-show: {note}", now_iso, visit_id),
            )
            conn.execute(
                "UPDATE appointment_reminders SET status='Cancelled' WHERE appointment_id=? AND status='Pending'",
                (visit_id,),
            )
            conn.execute(
                "UPDATE scheduling_requests SET status='NoShow', updated_at=? WHERE appointment_id=?",
                (now_iso, visit_id),
            )
            _sync_calendar(
                conn, visit_id, "cancel",
                {"appointmentId": visit_id, "leadId": lead_id, "agentId": lead["agent_id"], "reason": "no_show"},
                existing_event_id=visit["external_event_id"] or "",
            )
            due_iso = iso_datetime(_parse_now(now_iso) + timedelta(hours=2))
            conn.execute(
                """INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,status,due_at,notes,created_at,updated_at)
                   VALUES (?,?,?,?,'Call','High','Pending',?,?,?,?)""",
                (make_id("task"), lead_id, lead["agent_id"], "No-show recovery call", due_iso, note, now_iso, now_iso),
            )
            recovery_slots = suggest_slots(
                conn, lead, property_id=visit["property_id"],
                tz_name=visit["timezone"] or DEFAULT_TIMEZONE, count=3,
            )
            body = "No-show recovery — suggested reschedule slots:\n" + "\n".join(
                f"- {s['localLabel']}" for s in recovery_slots
            )
            conn.execute(
                """INSERT INTO communications
                   (id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
                   VALUES (?,?,?,'Note','Internal','Logged','No-show recovery',?,?,?,?)""",
                (make_id("comm"), lead_id, lead["agent_id"], body, now_iso, now_iso, now_iso),
            )
            record_activity(conn, lead_id, current_user()["id"], "appointment", "No-show recorded · recovery task created", at=now_iso)
            return jsonify({"appointmentId": visit_id, "status": "NoShow", "suggestedSlots": recovery_slots})

    @app.get("/api/scheduling/reminders")
    @require_auth
    def list_reminders_route():
        require_admin()
        conn = get_db()
        rows = conn.execute(
            """SELECT r.*, l.name AS lead_name, a.starts_at
               FROM appointment_reminders r
               JOIN leads l ON l.id=r.lead_id
               JOIN appointments a ON a.id=r.appointment_id
               ORDER BY r.remind_at DESC LIMIT 200"""
        ).fetchall()
        return jsonify([
            {
                "id": r["id"],
                "appointmentId": r["appointment_id"],
                "leadId": r["lead_id"],
                "leadName": r["lead_name"],
                "startsAt": r["starts_at"],
                "offsetMinutes": int(r["offset_minutes"]),
                "remindAt": r["remind_at"],
                "channel": r["channel"],
                "status": r["status"],
                "sentAt": r["sent_at"],
            }
            for r in rows
        ])

    @app.post("/api/scheduling/reminders/process")
    @require_auth
    def process_reminders_route():
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        with transaction() as conn:
            return jsonify(process_due_reminders(conn, now=data.get("now")))
