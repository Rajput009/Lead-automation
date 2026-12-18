"""Deal/Booking domain service.

Property, lead, and deal state must move together: a Booking reserves a unit, a
Closed Won sells it, and a Closed Lost releases it. Keeping those transitions in
one service means the lead route, the property route, and any future job share a
single implementation instead of a route-to-route import.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from ..support.core import (
    ApiError,
    clean_text,
    create_notification,
    iso_datetime,
    make_id,
    parse_integer,
    record_activity,
    save_prediction,
)

DEAL_STAGES = {"Negotiation", "Booking", "Closed Won", "Closed Lost"}
CONFLICTING_PROPERTY_DEAL_STAGES = ("Negotiation", "Booking", "Closed Won")


def apply_deal_stage(conn: sqlite3.Connection, existing_deal: sqlite3.Row | dict, stage: str, *, now: str) -> None:
    """Synchronize Deal + property + lead state, rechecking conflicts under a write transaction."""

    deal_id = existing_deal["id"]
    lead_id = existing_deal["lead_id"]
    property_id = existing_deal["property_id"]
    previous_stage = existing_deal["stage"]

    # A completed sale is terminal: moving it back to the pipeline - or marking
    # it lost - would release inventory while the sale stands. Corrections need
    # an explicit, separate workflow rather than an ordinary stage edit.
    if previous_stage == "Closed Won":
        if stage == "Closed Won":
            return
        raise ApiError(
            "A Closed Won deal is final and cannot move to another stage. "
            "Record a separate correction or create a new deal instead.",
            409,
        )

    if stage in CONFLICTING_PROPERTY_DEAL_STAGES:
        placeholders = ",".join("?" for _ in CONFLICTING_PROPERTY_DEAL_STAGES)
        conflict = conn.execute(
            f"""SELECT 1 FROM deals WHERE property_id=? AND id<>? AND stage IN ({placeholders})""",
            (property_id, deal_id, *CONFLICTING_PROPERTY_DEAL_STAGES),
        ).fetchone()
        if conflict:
            raise ApiError("This property already has another active deal.", 409)

    conn.execute("UPDATE leads SET status=?,updated_at=? WHERE id=?", (stage, now, lead_id))
    if stage == "Closed Won":
        conn.execute("UPDATE properties SET status='Sold',updated_at=? WHERE id=?", (now, property_id))
    elif stage == "Closed Lost":
        other_active = conn.execute(
            """SELECT 1 FROM deals WHERE property_id=? AND id<>? AND stage IN ('Negotiation','Booking','Closed Won')""",
            (property_id, deal_id),
        ).fetchone()
        if not other_active:
            conn.execute("UPDATE properties SET status='Available',updated_at=? WHERE id=?", (now, property_id))
    elif stage in {"Booking", "Negotiation"}:
        conn.execute("UPDATE properties SET status='Reserved',updated_at=? WHERE id=?", (now, property_id))


def create_deal_record(
    conn: sqlite3.Connection,
    *,
    lead: sqlite3.Row,
    property_id: str,
    agreed_price: Any,
    booking_amount: Any = 0,
    notes: Any = "",
    current_user_id: str,
) -> str:
    """Create a Booking and reserve an available property inside an existing transaction."""

    if conn.execute("SELECT 1 FROM deals WHERE lead_id=?", (lead["id"],)).fetchone():
        raise ApiError("This lead already has a deal.", 409)
    prop = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
    if prop is None:
        raise ApiError("Property not found.", 404)
    if prop["status"] != "Available":
        raise ApiError("Choose an available property.", 409)
    conflict = conn.execute(
        "SELECT 1 FROM deals WHERE property_id=? AND stage IN ('Negotiation','Booking','Closed Won')", (property_id,)
    ).fetchone()
    if conflict:
        raise ApiError("This property is already reserved or sold by another deal.", 409)
    agreed = parse_integer(agreed_price, "Agreed price", minimum=0, maximum=10**15, default=0)
    booking = parse_integer(booking_amount, "Booking amount", minimum=0, maximum=10**15, default=0)
    if booking > agreed:
        raise ApiError("Booking amount cannot exceed agreed price.")
    cleaned_notes = clean_text(notes, "Notes", max_length=2000)
    deal_id = make_id("deal")
    now = iso_datetime()
    conn.execute(
        """INSERT INTO deals (id,lead_id,property_id,agent_id,stage,agreed_price,booking_amount,notes,created_at,updated_at)
           VALUES (?,?,?,?,'Booking',?,?,?,?,?)""",
        (deal_id, lead["id"], property_id, lead["agent_id"], agreed, booking, cleaned_notes, now, now),
    )
    conn.execute("UPDATE properties SET status='Reserved',updated_at=? WHERE id=?", (now, property_id))
    conn.execute("UPDATE leads SET status='Booking',updated_at=? WHERE id=?", (now, lead["id"]))
    save_prediction(conn, lead["id"])
    record_activity(conn, lead["id"], current_user_id, "deal_created", f"Created Booking for {prop['title']}", at=now)
    create_notification(
        conn, lead["agent_id"], lead["id"], "deal", "Property booking created", prop["title"],
        notification_id=f"deal_created_{deal_id}",
    )
    return deal_id
