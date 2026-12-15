"""Public customer inquiry intake (separate from sales-agent registration)."""
from __future__ import annotations

from typing import Any

from flask import Flask, jsonify

from ..scoring import MODEL_VERSION
from ..support.constants import EMAIL_PATTERN, PROPERTY_TYPES, PURPOSES, TIMELINES
from ..support.core import (
    ApiError,
    build_lead_values,
    clean_text,
    create_notification,
    enforce_auth_rate_limit,
    enum_value,
    get_db,
    iso_datetime,
    make_id,
    parse_integer,
    parse_json_object,
    phone_lookup_key,
    record_activity,
    save_prediction,
)


def _next_inquiry_owner(conn) -> Any:
    """Round-robin public inquiries across active agents.

    Ordering by the fewest currently open leads keeps new inquiries from
    stacking on one agent while their colleagues have capacity.
    """
    return conn.execute(
        """SELECT u.id,
                  (SELECT COUNT(*) FROM leads l
                    WHERE l.agent_id=u.id AND l.status NOT IN ('Closed Won','Closed Lost')) AS open_leads
           FROM users u
           WHERE u.role='agent' AND u.active=1
           ORDER BY open_leads ASC, u.name COLLATE NOCASE, u.id
           LIMIT 1"""
    ).fetchone()


def register_public_inquiry_routes(app: Flask) -> None:

    @app.post("/api/inquiries")
    def public_inquiry():
        enforce_auth_rate_limit("inquiry")
        data = parse_json_object()

        # Silently accept honeypot submissions without creating a lead; bots get no useful signal.
        if clean_text(data.get("websiteUrl") or data.get("companyWebsite"), "Website URL", max_length=500):
            return jsonify({"success": True, "message": "Your inquiry has been received."}), 201
        if data.get("consent") is not True:
            raise ApiError("Consent is required to submit this inquiry.")

        name = clean_text(data.get("name"), "Name", required=True, max_length=100)
        email = clean_text(data.get("email"), "Email", max_length=254).lower()
        phone = clean_text(data.get("phone"), "Phone number", max_length=40)
        if not email and not phone:
            raise ApiError("Provide a phone number or email address.")
        if email and not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")

        property_type = enum_value(data.get("propertyType", "Apartment"), "Property type", PROPERTY_TYPES, default="Apartment")
        purpose = enum_value(data.get("purpose", "Buy"), "Purpose", PURPOSES, default="Buy")
        timeline = enum_value(data.get("timeline", "1-3 Months"), "Timeline", TIMELINES, default="1-3 Months")
        location = clean_text(data.get("location"), "Location", required=True, max_length=200)

        raw_budget_max = data.get("budgetMax")
        if raw_budget_max is None or raw_budget_max == "":
            raise ApiError("Maximum budget is required.")
        budget_max = parse_integer(raw_budget_max, "Maximum budget", minimum=1, maximum=10**15)
        raw_budget_min = data.get("budgetMin", 0)
        budget_min = parse_integer(raw_budget_min or 0, "Minimum budget", minimum=0, maximum=10**15, default=0)
        if budget_min > budget_max:
            raise ApiError("Minimum budget must be between zero and maximum budget.")

        property_title = clean_text(data.get("propertyTitle"), "Property title", max_length=200) or f"{property_type} · {location}"
        lead_values = build_lead_values(
            {
                "name": name,
                "email": email,
                "phone": phone,
                "source": "Website",
                "propertyType": property_type,
                "propertyTitle": property_title,
                "location": location,
                "budgetMin": budget_min,
                "budgetMax": budget_max,
                "purpose": purpose,
                "timeline": timeline,
                "status": "New",
                "notes": clean_text(data.get("notes"), "Notes", max_length=4000),
                "requiredSize": data.get("requiredSize"),
                "requiredBedrooms": data.get("requiredBedrooms"),
                "financingReadiness": data.get("financingReadiness", "Unknown"),
                "preferredContactTime": data.get("preferredContactTime", ""),
                "outcome": "Pending Response",
            }
        )


        conn = get_db()
        assigned_row = _next_inquiry_owner(conn)
        if assigned_row is None:
            assigned_row = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1 ORDER BY name LIMIT 1").fetchone()
        if assigned_row is None:
            raise ApiError("No active workspace user is available for this inquiry.", 503)

        lead_id = make_id("lead")
        now = iso_datetime()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO leads
                   (id,name,email,phone,source,property_type,property_title,location,budget_min,budget_max,purpose,timeline,status,
                    temperature,score,probability,factors_json,model_version,agent_id,notes,created_at,updated_at,last_contact_at,followups_done,
                    required_size,required_bedrooms,financing_readiness,preferred_contact_time,outcome,phone_key)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    lead_id, lead_values["name"], lead_values["email"], lead_values["phone"], lead_values["source"],
                    lead_values["property_type"], lead_values["property_title"], lead_values["location"], lead_values["budget_min"],
                    lead_values["budget_max"], lead_values["purpose"], lead_values["timeline"], lead_values["status"],
                    "Cold", 0, 0.0, "[]", MODEL_VERSION, assigned_row["id"], lead_values["notes"], now, now, None, 0, lead_values["required_size"],
                    lead_values["required_bedrooms"], lead_values["financing_readiness"], lead_values["preferred_contact_time"],
                    lead_values["outcome"], phone_lookup_key(lead_values["phone"]),
                ),
            )
            save_prediction(conn, lead_id)
            record_activity(conn, lead_id, assigned_row["id"], "lead_created", f"Public inquiry added lead {lead_values['name']}", at=now)
            create_notification(conn, assigned_row["id"], lead_id, "inquiry", "New customer inquiry", lead_values["name"], notification_id=f"inquiry_{lead_id}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        return jsonify({"success": True, "id": lead_id, "message": "Your inquiry has been received."}), 201
