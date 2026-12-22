"""Installment plan, payment, and receipt endpoints.

Ownership guards: every plan/installment/payment lookup is scoped through
``get_visible_plan`` (admin sees all; agents only their own leads' plans).
``record_payment`` runs inside ONE ``BEGIN IMMEDIATE`` transaction — the
``idempotencyKey``/``Idempotency-Key`` replay check, payment + installment
update, and receipt emission are atomic (replay returns 200 with
``Idempotent-Replay: true``; a used key with a different body is a 409).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import date, datetime
from typing import Any

from flask import jsonify, request

from .app import (
    ApiError,
    FREQUENCIES,
    PAKISTAN_TZ,
    PAYMENT_METHODS,
    PLAN_ELIGIBLE_STATUSES,
    add_months,
    clean_text,
    create_notification,
    enum_value,
    get_visible_lead,
    iso_datetime,
    list_response,
    make_id,
    parse_date,
    parse_integer,
    parse_json_object,
    parse_pagination,
    record_activity,
    serialize_installment,
    serialize_payment,
    serialize_plan,
    utc_now,
)
from .auth_routes import current_user, require_auth
from .db import get_db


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


def register_payment_routes(app) -> None:
    """Register plan/installment/payment endpoints on the app."""
    @app.get("/api/installments/plans")
    @require_auth
    def get_plans():
        conn = get_db()
        if current_user()["role"] == "admin":
            select_sql = "SELECT p.* FROM installment_plans p ORDER BY p.created_at DESC,p.id"
            count_sql = "SELECT COUNT(*) FROM installment_plans p"
            args: list[Any] = []
        else:
            select_sql = """SELECT p.* FROM installment_plans p JOIN leads l ON l.id=p.lead_id
                            WHERE p.agent_id=? AND l.agent_id=? ORDER BY p.created_at DESC,p.id"""
            count_sql = """SELECT COUNT(*) FROM installment_plans p JOIN leads l ON l.id=p.lead_id
                           WHERE p.agent_id=? AND l.agent_id=?"""
            args = [current_user()["id"], current_user()["id"]]
        return list_response(conn, select_sql, count_sql, args, serialize_plan, parse_pagination(default_page_size=50))

    @app.post("/api/installments/plans")
    @require_auth
    def create_plan():
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
            lead = get_visible_lead(conn, lead_id)
            if lead["status"] not in PLAN_ELIGIBLE_STATUSES:
                allowed = ", ".join(sorted(PLAN_ELIGIBLE_STATUSES))
                raise ApiError(f"Installment plans are only available for leads in these stages: {allowed}.", 409)
            total = parse_integer(data.get("totalAmount"), "Plan value", minimum=1, maximum=10**15)
            down_payment = parse_integer(data.get("downPayment", 0), "Down payment", minimum=0, maximum=10**15, default=0)
            count = parse_integer(data.get("installmentsCount"), "Installments", minimum=1, maximum=60)
            frequency = enum_value(data.get("frequency", "Monthly"), "Frequency", FREQUENCIES)
            start_date = parse_date(data.get("startDate"), "Start date")
            if down_payment >= total:
                raise ApiError("Down payment must be less than plan value.")
            if conn.execute("SELECT 1 FROM installment_plans WHERE lead_id=?", (lead_id,)).fetchone():
                raise ApiError("This lead already has an installment plan.", 409)
            plan_id = make_id("plan")
            now = iso_datetime()
            deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            property_id = deal["property_id"] if deal is not None else None
            property_title = lead["property_title"]
            if property_id:
                linked_property = conn.execute("SELECT title FROM properties WHERE id=?", (property_id,)).fetchone()
                if linked_property is not None:
                    property_title = linked_property["title"]
            conn.execute(
                """INSERT INTO installment_plans
                   (id,lead_id,agent_id,property_title,property_id,deal_id,total_amount,down_payment,installments_count,frequency,start_date,status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,'Active',?)""",
                (
                    plan_id, lead_id, lead["agent_id"], property_title, property_id,
                    deal["id"] if deal is not None else None, total, down_payment, count, frequency, start_date, now,
                ),
            )
            first_due = date.fromisoformat(start_date)
            if down_payment > 0:
                conn.execute(
                    "INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date) VALUES (?,?,?,?,?,0,'Pending',NULL)",
                    (f"{plan_id}_i0", plan_id, 0, first_due.isoformat(), down_payment),
                )
            financed = total - down_payment
            regular = financed // count
            month_interval = 3 if frequency == "Quarterly" else 1
            for number in range(1, count + 1):
                due_date = add_months(first_due, number * month_interval)
                amount = financed - regular * (count - 1) if number == count else regular
                if amount <= 0:
                    raise ApiError("Plan value is too small for the selected number of installments.")
                conn.execute(
                    "INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date) VALUES (?,?,?,?,?,0,'Pending',NULL)",
                    (f"{plan_id}_i{number}", plan_id, number, due_date.isoformat(), amount),
                )
            record_activity(conn, lead_id, lead["agent_id"], "plan_created", f"Created a {count} {frequency.lower()} installment plan for {lead['name']}", at=now)
            conn.commit()
            saved = conn.execute("SELECT * FROM installment_plans WHERE id=?", (plan_id,)).fetchone()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The installment plan could not be created because it conflicts with existing data.", 409) from None
        return jsonify(serialize_plan(saved)), 201

    @app.get("/api/installments")
    @require_auth
    def get_installments():
        conn = get_db()
        plan_id = request.args.get("planId", "").strip()
        clauses: list[str] = []
        args: list[Any] = []
        if current_user()["role"] == "admin":
            if plan_id:
                get_visible_plan(conn, plan_id)
                clauses.append("i.plan_id=?")
                args.append(plan_id)
        else:
            clauses.extend(["p.agent_id=?", "l.agent_id=?"])
            args.extend([current_user()["id"], current_user()["id"]])
            if plan_id:
                get_visible_plan(conn, plan_id)
                clauses.append("i.plan_id=?")
                args.append(plan_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        from_sql = " FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id"
        select_sql = f"SELECT i.*{from_sql}{where} ORDER BY i.due_date,i.number,i.id"
        count_sql = f"SELECT COUNT(*){from_sql}{where}"
        return list_response(
            conn,
            select_sql,
            count_sql,
            args,
            serialize_installment,
            parse_pagination(default_page_size=50),
        )

    @app.get("/api/payments")
    @require_auth
    def get_payments():
        conn = get_db()
        if current_user()["role"] == "admin":
            select_sql = "SELECT * FROM payments ORDER BY date DESC,created_at DESC,id"
            count_sql = "SELECT COUNT(*) FROM payments"
            args: list[Any] = []
        else:
            from_sql = """ FROM payments
                         JOIN installment_plans p ON p.id=payments.plan_id
                         JOIN leads l ON l.id=p.lead_id"""
            scope = " WHERE p.agent_id=? AND l.agent_id=?"
            select_sql = f"SELECT payments.*{from_sql}{scope} ORDER BY payments.date DESC,payments.created_at DESC,payments.id"
            count_sql = f"SELECT COUNT(*){from_sql}{scope}"
            args = [current_user()["id"], current_user()["id"]]
        return list_response(
            conn,
            select_sql,
            count_sql,
            args,
            serialize_payment,
            parse_pagination(default_page_size=50),
        )

    @app.post("/api/payments")
    @require_auth
    def record_payment():
        data = parse_json_object()
        idempotency_key = request.headers.get("Idempotency-Key", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key):
            raise ApiError("A valid Idempotency-Key header (1–128 letters, numbers, dots, underscores, colons or hyphens) is required.")
        installment_id = clean_text(data.get("installmentId"), "Installment", required=True, max_length=100)
        amount = parse_integer(data.get("amount"), "Payment amount", minimum=1, maximum=10**15)
        method = enum_value(data.get("method", "Bank Transfer"), "Payment method", PAYMENT_METHODS)
        reference = clean_text(data.get("reference"), "Payment reference", max_length=120)
        request_fingerprint = json.dumps(
            {"installmentId": installment_id, "amount": amount, "method": method, "reference": reference},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        request_hash = hashlib.sha256(request_fingerprint.encode("utf-8")).hexdigest()
        conn = get_db()
        user_id = current_user()["id"]
        try:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT request_hash,response_json FROM payment_idempotency WHERE user_id=? AND idempotency_key=?",
                (user_id, idempotency_key),
            ).fetchone()
            if prior is not None:
                if prior["request_hash"] != request_hash:
                    raise ApiError("This Idempotency-Key was already used for a different payment request.", 409)
                saved_response = json.loads(prior["response_json"])
                # Authorization can change after a transfer; never replay a response to a former owner.
                get_visible_plan(conn, saved_response["plan"]["id"])
                conn.commit()
                response = jsonify(saved_response)
                response.headers["Idempotent-Replay"] = "true"
                return response, 200

            installment = conn.execute("SELECT * FROM installments WHERE id=?", (installment_id,)).fetchone()
            if installment is None:
                raise ApiError("Installment not found.", 404)
            plan = get_visible_plan(conn, installment["plan_id"])
            outstanding = int(installment["amount"]) - int(installment["paid_amount"])
            if outstanding <= 0:
                raise ApiError("This installment is already fully paid.", 409)
            if amount > outstanding:
                raise ApiError(f"Payment amount cannot exceed the remaining balance of PKR {outstanding:,}.")
            now = utc_now()
            now_text = iso_datetime(now)
            payment_date = datetime.now(PAKISTAN_TZ).date().isoformat()
            paid_amount = int(installment["paid_amount"]) + amount
            status = "Paid" if paid_amount == int(installment["amount"]) else "Partial"
            receipt_no = f"RCP-{now.year}-{uuid.uuid4().hex[:8].upper()}"
            payment_id = make_id("pay")
            conn.execute(
                "UPDATE installments SET paid_amount=?,status=?,paid_date=? WHERE id=?",
                (paid_amount, status, payment_date, installment_id),
            )
            conn.execute(
                """INSERT INTO payments
                   (id,installment_id,plan_id,lead_id,property_id,deal_id,amount,date,method,reference,receipt_no,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    payment_id, installment_id, plan["id"], plan["lead_id"], plan["property_id"], plan["deal_id"],
                    amount, payment_date, method, reference, receipt_no, now_text,
                ),
            )
            siblings = conn.execute("SELECT status FROM installments WHERE plan_id=?", (plan["id"],)).fetchall()
            if siblings and all(item["status"] == "Paid" for item in siblings):
                conn.execute("UPDATE installment_plans SET status='Completed' WHERE id=?", (plan["id"],))
            lead = conn.execute("SELECT name FROM leads WHERE id=?", (plan["lead_id"],)).fetchone()
            record_activity(conn, plan["lead_id"], plan["agent_id"], "payment_received", f"Payment of PKR {amount:,} received from {lead['name'] if lead else 'client'} · {receipt_no}", at=now_text)
            create_notification(
                conn, plan["agent_id"], plan["lead_id"], "payment", "Payment received",
                f"Payment of PKR {amount:,} · {receipt_no}", notification_id=f"payment_received_{payment_id}",
            )
            payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
            saved_installment = conn.execute("SELECT * FROM installments WHERE id=?", (installment_id,)).fetchone()
            saved_plan = conn.execute("SELECT * FROM installment_plans WHERE id=?", (plan["id"],)).fetchone()
            saved_response = {
                "payment": serialize_payment(payment),
                "installment": serialize_installment(saved_installment),
                "plan": serialize_plan(saved_plan),
            }
            conn.execute(
                """INSERT INTO payment_idempotency (user_id,idempotency_key,request_hash,response_json,created_at)
                   VALUES (?,?,?,?,?)""",
                (user_id, idempotency_key, request_hash, json.dumps(saved_response, ensure_ascii=False, separators=(",", ":")), now_text),
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The payment request conflicts with an existing record.", 409) from None
        return jsonify(saved_response), 201
