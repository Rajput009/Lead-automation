"""Phase 5.7 — Automatic lead qualification, explainable routing, workload balancing & review queue."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import jsonify, request

from .app import (
    ApiError,
    ModelUnavailableError,
    active_agent,
    build_lead_values,
    clean_text,
    create_notification,
    find_duplicate_lead,
    insert_lead_record,
    iso_datetime,
    make_id,
    parse_integer,
    parse_json_object,
    record_activity,
    serialize_lead,
)
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .messaging import transaction


def _ensure_policy(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM routing_policies WHERE id='default'").fetchone()
    if row is None:
        now = iso_datetime()
        conn.execute(
            """INSERT OR IGNORE INTO routing_policies
               (id,auto_assign_enabled,high_value_threshold,active_conversation_window_hours,
                require_language_match,require_location_match,updated_at)
               VALUES ('default',1,20000000,24,0,0,?)""",
            (now,),
        )
        row = conn.execute("SELECT * FROM routing_policies WHERE id='default'").fetchone()
    return row


def serialize_policy(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "autoAssignEnabled": bool(row["auto_assign_enabled"]),
        "highValueThreshold": int(row["high_value_threshold"]),
        "activeConversationWindowHours": int(row["active_conversation_window_hours"]),
        "requireLanguageMatch": bool(row["require_language_match"]),
        "requireLocationMatch": bool(row["require_location_match"]),
        "updatedAt": row["updated_at"],
    }


def _profile_for(conn: sqlite3.Connection, agent_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM agent_routing_profiles WHERE agent_id=?", (agent_id,)).fetchone()
    if row is None:
        return {
            "isAvailable": True,
            "isSenior": False,
            "maxActiveLeads": 25,
            "languages": ["English", "Urdu"],
            "locations": [],
            "minBudget": 0,
            "maxBudget": None,
            "updatedAt": "",
        }
    return {
        "isAvailable": bool(row["is_available"]),
        "isSenior": bool(row["is_senior"]),
        "maxActiveLeads": int(row["max_active_leads"]),
        "languages": json.loads(row["languages_json"] or "[]"),
        "locations": json.loads(row["locations_json"] or "[]"),
        "minBudget": int(row["min_budget"]),
        "maxBudget": int(row["max_budget"]) if row["max_budget"] is not None else None,
        "updatedAt": row["updated_at"],
    }


def active_lead_count(conn: sqlite3.Connection, agent_id: str) -> int:
    return int(
        conn.execute(
            """SELECT COUNT(*) FROM leads l
               WHERE l.agent_id=?
                 AND NOT EXISTS (SELECT 1 FROM pipeline_stages s WHERE s.name=l.status AND (s.is_won=1 OR s.is_lost=1))""",
            (agent_id,),
        ).fetchone()[0]
    )


def qualify_lead(lead_data: dict[str, Any], policy: sqlite3.Row) -> dict[str, Any]:
    """Deterministic lead qualification using score, budget, timeline, readiness & outcome."""
    base_score = int(lead_data.get("score") or 50)
    budget_max = int(lead_data.get("budget_max") or lead_data.get("budgetMax") or 0)
    threshold = int(policy["high_value_threshold"])
    timeline = str(lead_data.get("timeline") or "")
    readiness = str(lead_data.get("financing_readiness") or lead_data.get("financingReadiness") or "")
    outcome = str(lead_data.get("outcome") or "")

    points = base_score
    reasons: list[str] = [f"ML/base score {base_score}"]
    is_high_value = budget_max >= threshold and threshold > 0
    if is_high_value:
        points += 15
        reasons.append(f"High-value budget PKR {budget_max:,} >= {threshold:,}")
    if timeline in ("Immediate", "1-3 Months"):
        points += 10
        reasons.append(f"Near-term timeline ({timeline})")
    if readiness in ("Cash Ready", "Pre-Approved"):
        points += 10
        reasons.append(f"Financing ready ({readiness})")
    if outcome == "Interested":
        points += 10
        reasons.append("Customer marked Interested")

    final_score = max(0, min(100, points))
    if is_high_value or final_score >= 85:
        tier = "Premium"
    elif final_score >= 65:
        tier = "Qualified"
    elif final_score >= 40:
        tier = "Warm"
    else:
        tier = "Low"
    return {
        "tier": tier,
        "score": final_score,
        "isHighValue": is_high_value,
        "reasons": reasons,
    }


def has_active_conversation(conn: sqlite3.Connection, lead_id: str, window_hours: int) -> bool:
    """Return True when the lead has recent two-way comms, a live call, or active nurturing."""
    cutoff = iso_datetime(datetime.now(timezone.utc) - timedelta(hours=window_hours))
    recent_comm = conn.execute(
        """SELECT 1 FROM communications
           WHERE lead_id=? AND direction IN ('Inbound','Outbound')
             AND status IN ('Received','Sent','Delivered','Logged')
             AND occurred_at>=? LIMIT 1""",
        (lead_id, cutoff),
    ).fetchone()
    if recent_comm:
        return True
    live_call = conn.execute(
        "SELECT 1 FROM voice_calls WHERE lead_id=? AND finished_at IS NULL LIMIT 1",
        (lead_id,),
    ).fetchone()
    if live_call:
        return True
    active_nurture = conn.execute(
        "SELECT 1 FROM nurture_enrollments WHERE lead_id=? AND status='Active' LIMIT 1",
        (lead_id,),
    ).fetchone()
    return bool(active_nurture)


def evaluate_candidates(
    conn: sqlite3.Connection,
    lead_data: dict[str, Any],
    policy: sqlite3.Row,
    *,
    exclude_agent_id: str | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    """Score all agents for a lead and return ``(winner, candidates, explanation)``."""
    qual = qualify_lead(lead_data, policy)
    budget = int(lead_data.get("budget_max") or lead_data.get("budgetMax") or 0)
    location = str(lead_data.get("location") or "").strip().lower()
    language = str(lead_data.get("preferred_language") or lead_data.get("preferredLanguage") or "").strip().lower()
    req_lang = bool(policy["require_language_match"]) and bool(language)
    req_loc = bool(policy["require_location_match"]) and bool(location)

    agents = conn.execute("SELECT id, name, email, active FROM users WHERE role='agent' ORDER BY name, id").fetchall()
    candidates: list[dict[str, Any]] = []
    eligible: list[dict[str, Any]] = []

    for agent in agents:
        aid = agent["id"]
        prof = _profile_for(conn, aid)
        load = active_lead_count(conn, aid)
        reject_reasons: list[str] = []
        fit_reasons: list[str] = []
        rank_score = 0

        if not agent["active"]:
            reject_reasons.append("inactive")
        if exclude_agent_id and aid == exclude_agent_id:
            reject_reasons.append("excluded_current_owner")
        if not prof["isAvailable"]:
            reject_reasons.append("unavailable")
        if load >= prof["maxActiveLeads"]:
            reject_reasons.append(f"at_capacity({load}/{prof['maxActiveLeads']})")

        if budget > 0:
            if budget < prof["minBudget"] or (prof["maxBudget"] is not None and budget > prof["maxBudget"]):
                reject_reasons.append("budget_mismatch")
            elif prof["minBudget"] > 0 or prof["maxBudget"] is not None:
                rank_score += 20
                fit_reasons.append("budget_specialized")

        langs = {l.lower() for l in prof["languages"]}
        if language:
            if language in langs:
                rank_score += 40
                fit_reasons.append(f"language:{language}")
            elif req_lang:
                reject_reasons.append("language_mismatch")

        locs = {l.lower() for l in prof["locations"]}
        if location and locs:
            if any(loc in location or location in loc for loc in locs):
                rank_score += 30
                fit_reasons.append(f"location:{location}")
            elif req_loc:
                reject_reasons.append("location_mismatch")
        elif req_loc:
            reject_reasons.append("location_mismatch")

        if qual["isHighValue"] or qual["tier"] == "Premium":
            if prof["isSenior"]:
                rank_score += 100
                fit_reasons.append("senior_premium")

        # Balance load: fewer active leads earn a higher score.
        cap = max(prof["maxActiveLeads"], 1)
        load_bonus = round((1.0 - min(load, cap) / cap) * 25, 2)
        rank_score += load_bonus

        entry = {
            "agentId": aid,
            "agentName": agent["name"],
            "eligible": not reject_reasons,
            "isSenior": prof["isSenior"],
            "activeLeads": load,
            "maxActiveLeads": prof["maxActiveLeads"],
            "rankScore": rank_score,
            "fitReasons": fit_reasons,
            "rejectReasons": reject_reasons,
        }
        candidates.append(entry)
        if not reject_reasons:
            eligible.append(entry)

    if not eligible:
        return None, candidates, "No eligible active agent with capacity matches the routing policy."

    # Sort: highest rank_score, then lowest active load, then agentId for determinism.
    eligible.sort(key=lambda c: (-c["rankScore"], c["activeLeads"], c["agentId"]))
    winner = eligible[0]
    parts = [f"Assigned to {winner['agentName']} ({qual['tier']} tier, score {winner['rankScore']})"]
    if winner["fitReasons"]:
        parts.append("matches: " + ", ".join(winner["fitReasons"]))
    parts.append(f"load {winner['activeLeads']}/{winner['maxActiveLeads']}")
    return winner, candidates, " · ".join(parts)


def _record_decision(
    conn: sqlite3.Connection,
    *,
    lead_id: str | None,
    assigned_agent_id: str | None,
    previous_agent_id: str | None,
    qual: dict[str, Any],
    decision: str,
    explanation: str,
    candidates: list[dict[str, Any]],
    actor_id: str | None,
    now: str,
) -> dict[str, Any]:
    did = make_id("rdec")
    conn.execute(
        """INSERT INTO routing_decisions
           (id,lead_id,assigned_agent_id,previous_agent_id,qualification_tier,qualification_score,
            qualification_reasons_json,decision,explanation,candidates_json,created_by,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            did, lead_id, assigned_agent_id, previous_agent_id, qual["tier"], qual["score"],
            json.dumps(qual["reasons"], ensure_ascii=False), decision, explanation,
            json.dumps(candidates, ensure_ascii=False), actor_id, now,
        ),
    )
    row = conn.execute("SELECT * FROM routing_decisions WHERE id=?", (did,)).fetchone()
    return serialize_decision(row)


def serialize_decision(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "leadId": row["lead_id"],
        "assignedAgentId": row["assigned_agent_id"],
        "previousAgentId": row["previous_agent_id"],
        "qualificationTier": row["qualification_tier"],
        "qualificationScore": int(row["qualification_score"]),
        "qualificationReasons": json.loads(row["qualification_reasons_json"] or "[]"),
        "decision": row["decision"],
        "explanation": row["explanation"],
        "candidates": json.loads(row["candidates_json"] or "[]"),
        "createdBy": row["created_by"],
        "createdAt": row["created_at"],
    }


def _enqueue_review(conn: sqlite3.Connection, lead_id: str, reason: str, tier: str, *, now: str) -> None:
    conn.execute(
        """INSERT INTO routing_review_queue(id,lead_id,reason,qualification_tier,status,resolved_by,resolved_at,created_at)
           VALUES (?,?,?,?,'Open',NULL,NULL,?)
           ON CONFLICT(lead_id) DO UPDATE SET reason=excluded.reason, qualification_tier=excluded.qualification_tier,
               status='Open', resolved_by=NULL, resolved_at=NULL, created_at=excluded.created_at""",
        (make_id("rrev"), lead_id, reason, tier, now),
    )
    admins = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1").fetchall()
    for admin in admins:
        create_notification(
            conn, admin["id"], lead_id, "routing_review",
            "Lead requires manual routing review", reason,
            notification_id=f"rrev_{lead_id}_{admin['id']}",
        )


def transfer_lead_ownership(
    conn: sqlite3.Connection,
    lead_id: str,
    old_agent_id: str,
    new_agent_id: str,
    actor_id: str | None,
    reason: str,
    *,
    now: str | None = None,
) -> None:
    """Transfer lead + all child records cleanly so the previous agent loses access."""
    from .appointments import check_transfer
    from .nurturing import reassign_for_lead

    active_agent(conn, new_agent_id)
    check_transfer(conn, lead_id, new_agent_id)
    at = now or iso_datetime()
    conn.execute("UPDATE leads SET agent_id=?, updated_at=? WHERE id=?", (new_agent_id, at, lead_id))
    conn.execute("UPDATE followups SET agent_id=? WHERE lead_id=?", (new_agent_id, lead_id))
    conn.execute("UPDATE tasks SET agent_id=? WHERE lead_id=?", (new_agent_id, lead_id))
    conn.execute("UPDATE installment_plans SET agent_id=? WHERE lead_id=?", (new_agent_id, lead_id))
    conn.execute("UPDATE deals SET agent_id=? WHERE lead_id=?", (new_agent_id, lead_id))
    conn.execute(
        "UPDATE auto_message_queue SET agent_id=? WHERE lead_id=? AND status IN ('PendingApproval','Queued','Deferred')",
        (new_agent_id, lead_id),
    )
    conn.execute(
        "UPDATE scheduling_requests SET agent_id=?, updated_at=? WHERE lead_id=? AND status IN ('PendingClarification','SlotsOffered')",
        (new_agent_id, at, lead_id),
    )
    reassign_for_lead(conn, lead_id, new_agent_id, at=at)
    record_activity(
        conn, lead_id, actor_id, "lead_reassigned",
        f"Lead transferred from {old_agent_id} to {new_agent_id} · {reason}", at=at,
    )


def handle_agent_unavailable(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    actor_id: str | None = None,
    reason: str = "Agent unavailable",
    force_deactivated: bool = False,
) -> dict[str, Any]:
    """Reassign open leads away from an unavailable/deactivated agent; escalate unassignable ones."""
    now = iso_datetime()
    policy = _ensure_policy(conn)
    conn.execute(
        """INSERT INTO agent_routing_profiles(agent_id,is_available,updated_at) VALUES (?,0,?)
           ON CONFLICT(agent_id) DO UPDATE SET is_available=0, updated_at=excluded.updated_at""",
        (agent_id, now),
    )
    leads = conn.execute(
        """SELECT * FROM leads l
           WHERE l.agent_id=?
             AND NOT EXISTS (SELECT 1 FROM pipeline_stages s WHERE s.name=l.status AND (s.is_won=1 OR s.is_lost=1))""",
        (agent_id,),
    ).fetchall()
    reassigned = review_queued = protected = 0
    details: list[dict[str, Any]] = []
    for lead in leads:
        qual = qualify_lead(dict(lead), policy)
        if not force_deactivated and has_active_conversation(conn, lead["id"], int(policy["active_conversation_window_hours"])):
            protected += 1
            _record_decision(
                conn, lead_id=lead["id"], assigned_agent_id=agent_id, previous_agent_id=agent_id,
                qual=qual, decision="ConversationProtected",
                explanation="Active conversation protected from conflicting reassignment.",
                candidates=[], actor_id=actor_id, now=now,
            )
            details.append({"leadId": lead["id"], "status": "ConversationProtected"})
            continue

        winner, candidates, expl = evaluate_candidates(conn, dict(lead), policy, exclude_agent_id=agent_id)
        if winner is None:
            review_queued += 1
            _enqueue_review(conn, lead["id"], f"{reason}: {expl}", qual["tier"], now=now)
            _record_decision(
                conn, lead_id=lead["id"], assigned_agent_id=None, previous_agent_id=agent_id,
                qual=qual, decision="ReviewQueue", explanation=expl, candidates=candidates,
                actor_id=actor_id, now=now,
            )
            details.append({"leadId": lead["id"], "status": "ReviewQueue", "reason": expl})
            continue
        try:
            transfer_lead_ownership(conn, lead["id"], agent_id, winner["agentId"], actor_id, reason, now=now)
            reassigned += 1
            _record_decision(
                conn, lead_id=lead["id"], assigned_agent_id=winner["agentId"], previous_agent_id=agent_id,
                qual=qual, decision="Reassigned", explanation=expl, candidates=candidates,
                actor_id=actor_id, now=now,
            )
            details.append({"leadId": lead["id"], "status": "Reassigned", "agentId": winner["agentId"]})
        except ApiError as exc:
            review_queued += 1
            _enqueue_review(conn, lead["id"], f"{reason}: {exc.message}", qual["tier"], now=now)
            _record_decision(
                conn, lead_id=lead["id"], assigned_agent_id=None, previous_agent_id=agent_id,
                qual=qual, decision="ReviewQueue", explanation=exc.message, candidates=candidates,
                actor_id=actor_id, now=now,
            )
            details.append({"leadId": lead["id"], "status": "ReviewQueue", "reason": exc.message})

    return {
        "agentId": agent_id,
        "reassigned": reassigned,
        "reviewQueued": review_queued,
        "conversationProtected": protected,
        "details": details,
    }


def _list_profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    agents = conn.execute("SELECT id, name, email, active FROM users WHERE role='agent' ORDER BY name, id").fetchall()
    out = []
    for a in agents:
        prof = _profile_for(conn, a["id"])
        out.append({
            "agentId": a["id"],
            "name": a["name"],
            "email": a["email"],
            "active": bool(a["active"]),
            "activeLeads": active_lead_count(conn, a["id"]),
            **prof,
        })
    return out


# ---------------------------------------------------------------------------
# Routes (all admin-only)
# ---------------------------------------------------------------------------

def register_routing(app) -> None:
    @app.get("/api/routing/policy")
    @require_auth
    def get_policy():
        require_admin()
        return jsonify(serialize_policy(_ensure_policy(get_db())))

    @app.patch("/api/routing/policy")
    @require_auth
    def update_policy():
        require_admin()
        data = parse_json_object()
        with transaction() as conn:
            cur = _ensure_policy(conn)
            auto_en = data.get("autoAssignEnabled", bool(cur["auto_assign_enabled"]))
            req_lang = data.get("requireLanguageMatch", bool(cur["require_language_match"]))
            req_loc = data.get("requireLocationMatch", bool(cur["require_location_match"]))
            if not all(isinstance(v, bool) for v in (auto_en, req_lang, req_loc)):
                raise ApiError("Boolean flags must be true or false.")
            threshold = parse_integer(
                data.get("highValueThreshold", cur["high_value_threshold"]), "High-value threshold",
                minimum=0, maximum=10_000_000_000,
            )
            window = parse_integer(
                data.get("activeConversationWindowHours", cur["active_conversation_window_hours"]),
                "Conversation window", minimum=1, maximum=720,
            )
            now = iso_datetime()
            conn.execute(
                """UPDATE routing_policies
                   SET auto_assign_enabled=?, high_value_threshold=?, active_conversation_window_hours=?,
                       require_language_match=?, require_location_match=?, updated_at=?
                   WHERE id='default'""",
                (int(auto_en), threshold, window, int(req_lang), int(req_loc), now),
            )
            return jsonify(serialize_policy(_ensure_policy(conn)))

    @app.get("/api/routing/profiles")
    @require_auth
    def list_profiles_route():
        require_admin()
        return jsonify(_list_profiles(get_db()))

    @app.patch("/api/routing/profiles/<agent_id>")
    @require_auth
    def update_profile_route(agent_id: str):
        require_admin()
        data = parse_json_object()
        with transaction() as conn:
            agent = conn.execute("SELECT id, name, email, active FROM users WHERE id=? AND role='agent'", (agent_id,)).fetchone()
            if agent is None:
                raise ApiError("Agent not found.", 404)
            cur = _profile_for(conn, agent_id)
            is_avail = data.get("isAvailable", cur["isAvailable"])
            is_senior = data.get("isSenior", cur["isSenior"])
            if not isinstance(is_avail, bool) or not isinstance(is_senior, bool):
                raise ApiError("isAvailable and isSenior must be booleans.")
            max_leads = parse_integer(data.get("maxActiveLeads", cur["maxActiveLeads"]), "Max active leads", minimum=0, maximum=1000)
            min_budget = parse_integer(data.get("minBudget", cur["minBudget"]), "Min budget", minimum=0, maximum=10_000_000_000)
            raw_max_b = data.get("maxBudget", cur["maxBudget"])
            max_budget = None if raw_max_b in (None, "") else parse_integer(raw_max_b, "Max budget", minimum=0, maximum=10_000_000_000)
            if max_budget is not None and min_budget > max_budget:
                raise ApiError("minBudget must be less than or equal to maxBudget.")

            def _str_list(val: Any, fallback: list[str], label: str) -> list[str]:
                if val is None:
                    return fallback
                if not isinstance(val, list):
                    raise ApiError(f"{label} must be a list of strings.")
                return [clean_text(x, label, required=True, max_length=80) for x in val[:20]]

            languages = _str_list(data.get("languages"), cur["languages"], "Languages")
            locations = _str_list(data.get("locations"), cur["locations"], "Locations")
            now = iso_datetime()
            conn.execute(
                """INSERT INTO agent_routing_profiles
                   (agent_id,is_available,is_senior,max_active_leads,languages_json,locations_json,min_budget,max_budget,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(agent_id) DO UPDATE SET
                       is_available=excluded.is_available, is_senior=excluded.is_senior,
                       max_active_leads=excluded.max_active_leads, languages_json=excluded.languages_json,
                       locations_json=excluded.locations_json, min_budget=excluded.min_budget,
                       max_budget=excluded.max_budget, updated_at=excluded.updated_at""",
                (agent_id, int(is_avail), int(is_senior), max_leads,
                 json.dumps(languages, ensure_ascii=False), json.dumps(locations, ensure_ascii=False),
                 min_budget, max_budget, now),
            )
            prof = _profile_for(conn, agent_id)
            return jsonify({
                "agentId": agent["id"], "name": agent["name"], "email": agent["email"],
                "active": bool(agent["active"]), "activeLeads": active_lead_count(conn, agent_id), **prof,
            })

    @app.post("/api/routing/evaluate")
    @require_auth
    def evaluate_route():
        require_admin()
        data = parse_json_object()
        conn = get_db()
        policy = _ensure_policy(conn)
        if data.get("leadId"):
            row = conn.execute("SELECT * FROM leads WHERE id=?", (data["leadId"],)).fetchone()
            if row is None:
                raise ApiError("Lead not found.", 404)
            lead_data = dict(row)
        else:
            lead_data = data
        qual = qualify_lead(lead_data, policy)
        winner, candidates, expl = evaluate_candidates(conn, lead_data, policy)
        return jsonify({
            "qualification": qual,
            "recommendedAgent": winner,
            "explanation": expl,
            "candidates": candidates,
        })

    @app.post("/api/routing/leads/<lead_id>/assign")
    @require_auth
    def assign_lead_route(lead_id: str):
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        force = data.get("force") is True
        with transaction() as conn:
            from .monitoring import is_subsystem_paused
            if is_subsystem_paused(conn, "routing"):
                raise ApiError("Routing automation is paused. Lift the pause in Automation Monitoring before auto-assigning.", 409)
            lead = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
            if lead is None:
                raise ApiError("Lead not found.", 404)
            policy = _ensure_policy(conn)
            qual = qualify_lead(dict(lead), policy)
            now = iso_datetime()
            owner_row = conn.execute("SELECT active FROM users WHERE id=?", (lead["agent_id"],)).fetchone()
            owner_active = bool(owner_row and owner_row["active"])
            if not force and owner_active and has_active_conversation(conn, lead_id, int(policy["active_conversation_window_hours"])):
                dec = _record_decision(
                    conn, lead_id=lead_id, assigned_agent_id=lead["agent_id"], previous_agent_id=lead["agent_id"],
                    qual=qual, decision="ConversationProtected",
                    explanation="Existing active conversation protected from conflicting reassignment.",
                    candidates=[], actor_id=current_user()["id"], now=now,
                )
                return jsonify({"status": "ConversationProtected", "decision": dec, "lead": serialize_lead(lead)}), 409

            winner, candidates, expl = evaluate_candidates(conn, dict(lead), policy)
            if winner is None:
                _enqueue_review(conn, lead_id, expl, qual["tier"], now=now)
                dec = _record_decision(
                    conn, lead_id=lead_id, assigned_agent_id=None, previous_agent_id=lead["agent_id"],
                    qual=qual, decision="ReviewQueue", explanation=expl, candidates=candidates,
                    actor_id=current_user()["id"], now=now,
                )
                return jsonify({"status": "ReviewQueue", "decision": dec}), 202

            prev = lead["agent_id"]
            if winner["agentId"] != prev:
                transfer_lead_ownership(conn, lead_id, prev, winner["agentId"], current_user()["id"], expl, now=now)
                decision_kind = "Reassigned"
            else:
                decision_kind = "Assigned"
            conn.execute("UPDATE routing_review_queue SET status='Resolved', resolved_by=?, resolved_at=? WHERE lead_id=? AND status='Open'",
                         (current_user()["id"], now, lead_id))
            dec = _record_decision(
                conn, lead_id=lead_id, assigned_agent_id=winner["agentId"], previous_agent_id=prev,
                qual=qual, decision=decision_kind, explanation=expl, candidates=candidates,
                actor_id=current_user()["id"], now=now,
            )
            updated = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
            return jsonify({"status": decision_kind, "decision": dec, "lead": serialize_lead(updated)})

    @app.post("/api/routing/intake")
    @require_auth
    def intake_route():
        require_admin()
        data = parse_json_object()
        with transaction() as conn:
            values = build_lead_values(data, conn=conn)
            policy = _ensure_policy(conn)
            now = iso_datetime()
            qual = qualify_lead(values, policy)
            # Duplicate check MUST run before agent assignment or capacity consumption.
            if not data.get("allowDuplicate"):
                dup = find_duplicate_lead(conn, values)
                if dup:
                    dup_row = conn.execute("SELECT agent_id FROM leads WHERE id=?", (dup["id"],)).fetchone()
                    dup_owner = dup_row["agent_id"] if dup_row else None
                    dec = _record_decision(
                        conn, lead_id=dup["id"], assigned_agent_id=dup_owner, previous_agent_id=dup_owner,
                        qual=qual, decision="DuplicateBlocked",
                        explanation=f"Duplicate lead matched existing record {dup['name']} ({dup['id']}); skipped assignment.",
                        candidates=[], actor_id=current_user()["id"], now=now,
                    )
                    return jsonify({
                        "status": "DuplicateBlocked",
                        "duplicateLeadId": dup["id"],
                        "decision": dec,
                        "message": f"Duplicate lead matched {dup['name']}. Assignment skipped.",
                    }), 409

            from .monitoring import is_subsystem_paused
            if is_subsystem_paused(conn, "routing"):
                admin = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1 ORDER BY name LIMIT 1").fetchone()
                if admin is None:
                    raise ApiError("No active agent or administrator available.", 409)
                saved = insert_lead_record(conn, values, admin["id"])
                _enqueue_review(conn, saved["id"], "Routing automation paused — manual review required.", qual["tier"], now=now)
                dec = _record_decision(
                    conn, lead_id=saved["id"], assigned_agent_id=None, previous_agent_id=None,
                    qual=qual, decision="ReviewQueue", explanation="Routing automation paused — held in review queue.",
                    candidates=[], actor_id=current_user()["id"], now=now,
                )
                return jsonify({"status": "ReviewQueue", "lead": serialize_lead(saved), "decision": dec}), 202

            winner, candidates, expl = evaluate_candidates(conn, values, policy)
            if winner is None:
                # Fallback owner is an active admin so the lead is NEVER silently lost or unassigned.
                admin = conn.execute("SELECT id FROM users WHERE role='admin' AND active=1 ORDER BY name LIMIT 1").fetchone()
                if admin is None:
                    raise ApiError("No active agent or administrator available.", 409)
                try:
                    saved = insert_lead_record(conn, values, admin["id"])
                except ModelUnavailableError:
                    raise
                _enqueue_review(conn, saved["id"], expl, qual["tier"], now=now)
                dec = _record_decision(
                    conn, lead_id=saved["id"], assigned_agent_id=None, previous_agent_id=None,
                    qual=qual, decision="ReviewQueue", explanation=expl, candidates=candidates,
                    actor_id=current_user()["id"], now=now,
                )
                return jsonify({"status": "ReviewQueue", "lead": serialize_lead(saved), "decision": dec}), 202

            try:
                saved = insert_lead_record(conn, values, winner["agentId"])
            except ModelUnavailableError:
                raise
            dec = _record_decision(
                conn, lead_id=saved["id"], assigned_agent_id=winner["agentId"], previous_agent_id=None,
                qual=qual, decision="Assigned", explanation=expl, candidates=candidates,
                actor_id=current_user()["id"], now=now,
            )
            return jsonify({"status": "Assigned", "lead": serialize_lead(saved), "decision": dec}), 201

    @app.get("/api/routing/decisions")
    @require_auth
    def list_decisions_route():
        require_admin()
        conn = get_db()
        clauses: list[str] = []
        params: list[Any] = []
        if request.args.get("leadId"):
            clauses.append("lead_id=?")
            params.append(request.args["leadId"])
        if request.args.get("decision"):
            clauses.append("decision=?")
            params.append(request.args["decision"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM routing_decisions{where} ORDER BY created_at DESC, rowid DESC LIMIT 200",
            params,
        ).fetchall()
        return jsonify([serialize_decision(r) for r in rows])

    @app.get("/api/routing/review-queue")
    @require_auth
    def list_review_queue_route():
        require_admin()
        conn = get_db()
        status = request.args.get("status", "Open")
        clauses = ["q.status=?"] if status else []
        params = [status] if status else []
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(
            f"""SELECT q.*, l.name AS lead_name, l.location, l.budget_max, l.preferred_language
                FROM routing_review_queue q JOIN leads l ON l.id=q.lead_id
                {where} ORDER BY q.created_at DESC""",
            params,
        ).fetchall()
        return jsonify([
            {
                "id": r["id"],
                "leadId": r["lead_id"],
                "leadName": r["lead_name"],
                "location": r["location"],
                "budgetMax": r["budget_max"],
                "preferredLanguage": r["preferred_language"],
                "reason": r["reason"],
                "qualificationTier": r["qualification_tier"],
                "status": r["status"],
                "resolvedBy": r["resolved_by"],
                "resolvedAt": r["resolved_at"],
                "createdAt": r["created_at"],
            }
            for r in rows
        ])

    @app.post("/api/routing/review-queue/<item_id>/resolve")
    @require_auth
    def resolve_review_route(item_id: str):
        require_admin()
        data = parse_json_object()
        agent_id = clean_text(data.get("agentId"), "Agent ID", required=True, max_length=100)
        with transaction() as conn:
            item = conn.execute("SELECT * FROM routing_review_queue WHERE id=?", (item_id,)).fetchone()
            if item is None:
                raise ApiError("Review item not found.", 404)
            lead = conn.execute("SELECT * FROM leads WHERE id=?", (item["lead_id"],)).fetchone()
            if lead is None:
                raise ApiError("Lead not found.", 404)
            now = iso_datetime()
            prev = lead["agent_id"]
            transfer_lead_ownership(conn, lead["id"], prev, agent_id, current_user()["id"], "Manual review assignment", now=now)
            conn.execute(
                "UPDATE routing_review_queue SET status='Resolved', resolved_by=?, resolved_at=? WHERE id=?",
                (current_user()["id"], now, item_id),
            )
            policy = _ensure_policy(conn)
            qual = qualify_lead(dict(lead), policy)
            _record_decision(
                conn, lead_id=lead["id"], assigned_agent_id=agent_id, previous_agent_id=prev,
                qual=qual, decision="Assigned", explanation=f"Manually assigned from review queue to {agent_id}",
                candidates=[], actor_id=current_user()["id"], now=now,
            )
            return jsonify({"id": item_id, "status": "Resolved", "leadId": lead["id"], "agentId": agent_id})

    @app.post("/api/routing/agents/<agent_id>/unavailable")
    @require_auth
    def agent_unavailable_route(agent_id: str):
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        reason = clean_text(data.get("reason"), "Reason", max_length=200) or "Agent marked unavailable"
        force = data.get("force") is True
        with transaction() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='agent'", (agent_id,)).fetchone():
                raise ApiError("Agent not found.", 404)
            result = handle_agent_unavailable(conn, agent_id, actor_id=current_user()["id"], reason=reason, force_deactivated=force)
            return jsonify(result)
