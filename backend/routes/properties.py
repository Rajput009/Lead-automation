"""Property inventory, matching, recommendations, and Deal/Booking routes."""
from __future__ import annotations

import sqlite3
from typing import Any

from flask import Flask, jsonify, request
import json

from ..matching import build_match_response, match_properties
from ..scoring import ModelUnavailableError
from ..support.constants import PROPERTY_STATUSES, PROPERTY_TYPES, PURPOSES
from ..services.deals import (
    CONFLICTING_PROPERTY_DEAL_STAGES,
    DEAL_STAGES,
    apply_deal_stage,
    create_deal_record,
)
from ..support.core import (
    ApiError,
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
    persist_property_matches,
    property_values,
    record_activity,
    require_admin,
    require_auth,
    save_prediction,
    serialize_deal,
    serialize_lead,
    serialize_property,
)


def _available_properties(conn) -> list[Any]:
    return conn.execute("SELECT * FROM properties WHERE status='Available' ORDER BY title COLLATE NOCASE").fetchall()


def _stored_matches(conn, lead_id: str, rows: list[Any]) -> dict[str, Any]:
    """Rebuild the match response from persisted ``property_matches`` rows."""
    properties = {
        row["id"]: serialize_property(row)
        for row in conn.execute("SELECT * FROM properties WHERE status='Available'").fetchall()
    }
    matches = []
    for row in rows:
        prop = properties.get(row["property_id"])
        if prop is None:
            continue
        matches.append(
            {
                "propertyId": row["property_id"],
                "property": prop,
                "matchScore": row["match_score"],
                "matchingReasons": json.loads(row["matching_reasons_json"] or "[]"),
                "unmetRequirements": json.loads(row["unmet_requirements_json"] or "[]"),
                "matchType": row["match_type"],
            }
        )
    exact_items = [item for item in matches if item["matchType"] != "alternative"]
    alternative_items = [item for item in matches if item["matchType"] == "alternative"]
    status = "exact_match" if exact_items else "alternatives" if alternative_items else "no_match"
    result = build_match_response(status, items=exact_items, alternatives=alternative_items)
    result["generatedAt"] = rows[0]["generated_at"]
    return result




def register_property_routes(app: Flask) -> None:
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

        conn = get_db()
        user = current_user()
        counts = {"exact_match": 0, "alternatives": 0, "no_match": 0, "error": 0}
        scope = "" if user["role"] == "admin" else " WHERE agent_id=?"
        scope_args = [] if user["role"] == "admin" else [user["id"]]
        # Read-only summary: compute in memory and never write from a GET.
        lead_rows = conn.execute(
            f"SELECT * FROM leads{scope} ORDER BY created_at DESC,id LIMIT 50",
            scope_args,
        ).fetchall()
        if not lead_rows:
            return jsonify(counts)
        lead_ids = [row["id"] for row in lead_rows]
        persisted = conn.execute(
            f"SELECT lead_id,COUNT(*) AS n FROM property_matches "
            f"WHERE lead_id IN ({','.join('?' for _ in lead_ids)}) GROUP BY lead_id",
            lead_ids,
        ).fetchall()
        stored = {row["lead_id"]: int(row["n"]) for row in persisted}
        if stored:
            for lead_id in lead_ids:
                key = "exact_match" if stored.get(lead_id) else "no_match"
                counts[key] = counts.get(key, 0) + 1
            return jsonify(counts)
        properties = [serialize_property(row) for row in _available_properties(conn)]
        for lead in lead_rows:
            result = match_properties(serialize_lead(lead), properties, limit=1)
            status = result.get("status") or "error"
            counts[status] = counts.get(status, 0) + 1
        return jsonify(counts)

    @app.get("/api/leads/<lead_id>/matches")
    @require_auth
    def get_lead_matches(lead_id: str):
        """Return matches, using the last persisted result when one exists.

        A GET must not write: computing and persisting matches here would make
        the request non-idempotent (and take a write lock on every page view).
        Clients that want fresh results call the POST /matches/refresh endpoint.
        """
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        limit = parse_integer(request.args.get("limit", 5), "limit", minimum=1, maximum=50, default=5)
        persisted = conn.execute(
            "SELECT * FROM property_matches WHERE lead_id=? ORDER BY match_score DESC,property_id LIMIT ?",
            (lead_id, limit),
        ).fetchall()
        if persisted:
            return jsonify(_stored_matches(conn, lead_id, persisted))
        result = match_properties(
            serialize_lead(lead),
            [serialize_property(row) for row in _available_properties(conn)],
            limit=limit,
        )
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
