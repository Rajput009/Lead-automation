"""Property inventory, matching, recommendations, and Deal/Booking routes."""
from __future__ import annotations

import sqlite3
from typing import Any

from flask import Flask, jsonify, request

from .matching import match_properties
from .scoring import ModelUnavailableError

LEAD_STATUSES = {"New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost"}
DEAL_STAGES = {"Negotiation", "Booking", "Closed Won", "Closed Lost"}
CONFLICTING_PROPERTY_DEAL_STAGES = ("Negotiation", "Booking", "Closed Won")


def resolve_lead_stage(conn: sqlite3.Connection, deal_stage: str) -> str | None:
    """Map a Deal stage onto the configurable lead pipeline.

    Exact active stage name wins; otherwise Closed Won / Closed Lost fall
    back to the active won/lost-marked stage. Returns None when nothing
    matches so the write is skipped instead of smuggling a foreign name
    (e.g. "Booking" or "Closed Won") into leads.status.
    """
    row = conn.execute(
        "SELECT name FROM pipeline_stages WHERE is_active=1 AND name=?", (deal_stage,)
    ).fetchone()
    if row is not None:
        return row["name"]
    if deal_stage == "Closed Won":
        row = conn.execute(
            "SELECT name FROM pipeline_stages WHERE is_active=1 AND is_won=1 ORDER BY position LIMIT 1"
        ).fetchone()
    elif deal_stage == "Closed Lost":
        row = conn.execute(
            "SELECT name FROM pipeline_stages WHERE is_active=1 AND is_lost=1 ORDER BY position LIMIT 1"
        ).fetchone()
    else:
        row = None
    return row["name"] if row is not None else None


def apply_deal_stage(conn: sqlite3.Connection, existing_deal: sqlite3.Row | dict, stage: str, *, now: str) -> None:
    """Synchronize Deal + property + lead state, rechecking conflicts under a write transaction."""
    from .app import ApiError

    deal_id = existing_deal["id"]
    lead_id = existing_deal["lead_id"]
    property_id = existing_deal["property_id"]

    if stage in CONFLICTING_PROPERTY_DEAL_STAGES:
        placeholders = ",".join("?" for _ in CONFLICTING_PROPERTY_DEAL_STAGES)
        conflict = conn.execute(
            f"""SELECT 1 FROM deals WHERE property_id=? AND id<>? AND stage IN ({placeholders})""",
            (property_id, deal_id, *CONFLICTING_PROPERTY_DEAL_STAGES),
        ).fetchone()
        if conflict:
            raise ApiError("This property already has another active deal.", 409)

    lead_stage = resolve_lead_stage(conn, stage)
    if lead_stage is not None:
        conn.execute("UPDATE leads SET status=?,updated_at=? WHERE id=?", (lead_stage, now, lead_id))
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


def register_property_routes(app: Flask) -> None:
    # Imports are local to avoid a module cycle: backend.app registers this extension at startup.
    from .app import (
        ApiError,
        PROPERTY_TYPES,
        PROPERTY_STATUSES,
        PURPOSES,
        clean_text,
        create_notification,
        current_user,
        enum_value,
        get_db,
        get_visible_lead,
        iso_datetime,
        lead_matching_response,
        make_id,
        parse_integer,
        parse_json_object,
        property_values,
        record_activity,
        require_admin,
        require_auth,
        save_prediction,
        serialize_deal,
        serialize_property,
    )

    @app.get("/api/properties")
    @require_auth
    def list_properties():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        status = request.args.get("status", "").strip()
        property_type = request.args.get("propertyType", "").strip()
        purpose = request.args.get("purpose", "").strip()
        search = request.args.get("q", request.args.get("search", "")).strip()
        if status:
            clauses.append("status=?")
            args.append(enum_value(status, "Property status", PROPERTY_STATUSES))
        if property_type:
            clauses.append("property_type=?")
            args.append(enum_value(property_type, "Property type", PROPERTY_TYPES))
        if purpose:
            clauses.append("purpose=?")
            args.append(enum_value(purpose, "Purpose", PURPOSES))
        if search:
            pattern = f"%{search}%"
            clauses.append("(title LIKE ? OR location LIKE ? OR property_type LIKE ? OR features_json LIKE ?)")
            args.extend([pattern, pattern, pattern, pattern])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(f"SELECT * FROM properties{where} ORDER BY title COLLATE NOCASE,id", args).fetchall()
        return jsonify([serialize_property(row) for row in rows])

    @app.post("/api/properties")
    @require_auth
    def create_property():
        require_admin()
        data = parse_json_object()
        values = property_values(data)
        conn = get_db()
        property_id = make_id("property")
        now = iso_datetime()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO properties
                   (id,title,location,property_type,purpose,price,size,size_unit,bedrooms,features_json,status,image_url,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    property_id, values["title"], values["location"], values["property_type"], values["purpose"], values["price"],
                    values["size"], values["size_unit"], values["bedrooms"], values["features_json"], values["status"],
                    values["image_url"], now, now,
                ),
            )
            record_activity(conn, None, current_user()["id"], "property_created", f"Added property {values['title']}", at=now)
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The property could not be saved because it conflicts with existing data.", 409) from None
        saved = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
        return jsonify(serialize_property(saved)), 201

    @app.get("/api/properties/<property_id>")
    @require_auth
    def get_property(property_id: str):
        row = get_db().execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
        if row is None:
            raise ApiError("Property not found.", 404)
        return jsonify(serialize_property(row))

    @app.patch("/api/properties/<property_id>")
    @require_auth
    def update_property(property_id: str):
        require_admin()
        conn = get_db()
        try:
            # Read + merge + validate + write under one write lock to avoid lost concurrent updates.
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
            if existing is None:
                raise ApiError("Property not found.", 404)
            data = parse_json_object()
            values = property_values(data, existing=serialize_property(existing))
            conn.execute(
                """UPDATE properties SET title=?,location=?,property_type=?,purpose=?,price=?,size=?,size_unit=?,bedrooms=?,
                   features_json=?,status=?,image_url=?,updated_at=? WHERE id=?""",
                (
                    values["title"], values["location"], values["property_type"], values["purpose"], values["price"], values["size"],
                    values["size_unit"], values["bedrooms"], values["features_json"], values["status"], values["image_url"],
                    iso_datetime(), property_id,
                ),
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The property update conflicts with existing data.", 409) from None
        saved = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
        return jsonify(serialize_property(saved))

    @app.delete("/api/properties/<property_id>")
    @require_auth
    def delete_property(property_id: str):
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
            if existing is None:
                raise ApiError("Property not found.", 404)
            if conn.execute("SELECT 1 FROM deals WHERE property_id=?", (property_id,)).fetchone():
                raise ApiError("A property linked to a deal cannot be deleted; mark it Sold or Closed Lost instead.", 409)
            if conn.execute("SELECT 1 FROM installment_plans WHERE property_id=?", (property_id,)).fetchone():
                raise ApiError("A property with payment history cannot be deleted.", 409)
            conn.execute("DELETE FROM properties WHERE id=?", (property_id,))
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The property is linked to another record and cannot be deleted.", 409) from None
        return jsonify({"success": True})

    @app.get("/api/matching-summary")
    @require_auth
    def matching_summary():
        from .app import persist_property_matches, serialize_lead, serialize_property

        conn = get_db()
        user = current_user()
        counts = {"exact_match": 0, "alternatives": 0, "no_match": 0, "error": 0}
        scope = "" if user["role"] == "admin" else " WHERE agent_id=?"
        scope_args = [] if user["role"] == "admin" else [user["id"]]
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead_rows = conn.execute(
                f"SELECT * FROM leads{scope} ORDER BY created_at DESC,id LIMIT 50",
                scope_args,
            ).fetchall()
            if not lead_rows:
                conn.commit()
                return jsonify(counts)

            property_rows = conn.execute(
                "SELECT * FROM properties WHERE status='Available' ORDER BY title COLLATE NOCASE"
            ).fetchall()
            properties = [serialize_property(row) for row in property_rows]
            for lead in lead_rows:
                result = match_properties(serialize_lead(lead), properties, limit=1)
                status = result.get("status") or "error"
                counts[status] = counts.get(status, 0) + 1
                persist_property_matches(conn, lead["id"], result)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.Error:
            conn.rollback()
            raise
        return jsonify(counts)

    @app.get("/api/leads/<lead_id>/matches")
    @require_auth
    def get_lead_matches(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        limit = parse_integer(request.args.get("limit", 5), "limit", minimum=1, maximum=50, default=5)
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = lead_matching_response(conn, lead_id, limit=limit)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(result)

    @app.post("/api/leads/<lead_id>/matches/refresh")
    @require_auth
    def refresh_lead_matches(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        limit = parse_integer(request.args.get("limit", 5), "limit", minimum=1, maximum=50, default=5)
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = lead_matching_response(conn, lead_id, limit=limit)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(result)

    @app.post("/api/leads/<lead_id>/matches/<property_id>/select")
    @require_auth
    def select_matching_property(lead_id: str, property_id: str):
        conn = get_db()
        data = parse_json_object() if request.data else {}
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            prop = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
            if prop is None or prop["status"] != "Available":
                raise ApiError("Choose an available property.", 409)
            deal_id = create_deal_record(
                conn,
                lead=lead,
                property_id=property_id,
                agreed_price=data.get("agreedPrice", prop["price"]),
                booking_amount=data.get("bookingAmount", 0),
                notes=data.get("notes", ""),
                current_user_id=current_user()["id"],
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("This property or lead already has a conflicting booking.", 409) from None
        saved = conn.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
        return jsonify(serialize_deal(saved)), 201

    @app.post("/api/deals")
    @require_auth
    def create_deal():
        conn = get_db()
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        property_id = clean_text(data.get("propertyId"), "Property", required=True, max_length=100)
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            prop = conn.execute("SELECT * FROM properties WHERE id=?", (property_id,)).fetchone()
            if prop is None:
                raise ApiError("Property not found.", 404)
            if prop["status"] != "Available":
                raise ApiError("Choose an available property.", 409)
            deal_id = create_deal_record(
                conn,
                lead=lead,
                property_id=property_id,
                agreed_price=data.get("agreedPrice", prop["price"]),
                booking_amount=data.get("bookingAmount", 0),
                notes=data.get("notes", ""),
                current_user_id=current_user()["id"],
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("This property or lead already has a conflicting booking.", 409) from None
        saved = conn.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
        return jsonify(serialize_deal(saved)), 201

    @app.get("/api/deals")
    @require_auth
    def list_deals():
        conn = get_db()
        if current_user()["role"] == "admin":
            rows = conn.execute("SELECT * FROM deals ORDER BY created_at DESC,id").fetchall()
        else:
            rows = conn.execute("SELECT * FROM deals WHERE agent_id=? ORDER BY created_at DESC,id", (current_user()["id"],)).fetchall()
        return jsonify([serialize_deal(row) for row in rows])

    @app.patch("/api/deals/<deal_id>")
    @require_auth
    def update_deal(deal_id: str):
        conn = get_db()
        data = parse_json_object()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
            if existing is None or (current_user()["role"] != "admin" and existing["agent_id"] != current_user()["id"]):
                raise ApiError("Deal not found.", 404)
            stage = enum_value(data.get("stage", existing["stage"]), "Deal stage", DEAL_STAGES, default=existing["stage"])
            agreed_price = parse_integer(data.get("agreedPrice", existing["agreed_price"]), "Agreed price", minimum=0, maximum=10**15, default=existing["agreed_price"])
            booking_amount = parse_integer(data.get("bookingAmount", existing["booking_amount"]), "Booking amount", minimum=0, maximum=10**15, default=existing["booking_amount"])
            if booking_amount > agreed_price:
                raise ApiError("Booking amount cannot exceed agreed price.")
            notes = clean_text(data.get("notes", existing["notes"]), "Notes", max_length=2000)
            now = iso_datetime()
            conn.execute(
                "UPDATE deals SET stage=?,agreed_price=?,booking_amount=?,notes=?,updated_at=? WHERE id=?",
                (stage, agreed_price, booking_amount, notes, now, deal_id),
            )
            apply_deal_stage(conn, existing, stage, now=now)
            save_prediction(conn, existing["lead_id"])
            record_activity(conn, existing["lead_id"], current_user()["id"], "deal_updated", f"Deal stage updated to {stage}", at=now)
            create_notification(
                conn, existing["agent_id"], existing["lead_id"], "deal", "Deal updated", f"Stage changed to {stage}",
                notification_id=f"deal_updated_{deal_id}_{stage}",
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The deal update conflicts with existing data.", 409) from None
        saved = conn.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
        return jsonify(serialize_deal(saved))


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
    from .app import ApiError, clean_text, create_notification, iso_datetime, make_id, parse_integer, record_activity, save_prediction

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
    booking_stage = resolve_lead_stage(conn, "Booking")
    if booking_stage is not None:
        conn.execute("UPDATE leads SET status=?,updated_at=? WHERE id=?", (booking_stage, now, lead["id"]))
    save_prediction(conn, lead["id"])
    record_activity(conn, lead["id"], current_user_id, "deal_created", f"Created Booking for {prop['title']}", at=now)
    create_notification(
        conn, lead["agent_id"], lead["id"], "deal", "Property booking created", prop["title"],
        notification_id=f"deal_created_{deal_id}",
    )
    return deal_id
