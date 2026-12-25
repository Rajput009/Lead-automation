"""Review incoming messages and create internal tasks."""
import re
from datetime import timedelta
from decimal import Decimal

from flask import jsonify

from .app import ApiError, get_visible_lead, iso_datetime, make_id, parse_json_object, record_activity, utc_now
from .auth_routes import current_user, require_auth, require_admin
from .app import clean_text, parse_timestamp, serialize_lead, serialize_property
from .crm_routes import require_consent
from .customer_memory import register_memory
from .db import get_db
from .knowledge import excerpts
from .lead_events import process_events, register_worker
from .matching import match_properties, score_property
from .messaging import transaction


def budget_limit(value):
    value = value.replace("کروڑ", "crore").replace("لاکھ", "lakh")
    amount = re.fullmatch(r"(?:PKR\s*)?(\d{1,15}(?:\.\d{1,2})?)\s*(crore|lac|lakh|million)?", value, re.I)
    if not amount:
        return None
    unit = (amount.group(2) or "").lower()
    scale = {"crore": 10000000, "lac": 100000, "lakh": 100000, "million": 1000000}
    return int(Decimal(amount.group(1)) * scale.get(unit, 1))


def recommend(text):
    amount = re.search(r"\b(\d{1,6}(?:\.\d{1,2})?)\s*(crore|lakh|lac|million)\b", text, re.I)
    if not amount:
        amount = re.search(r"\d+(?:\.\d+)?\s*(?:کروڑ|لاکھ)", text)
    if re.search(r"(?:don.t call|do not call|call mat|کال نہ|رابطہ نہ)", text, re.I):
        title, kind = "Review contact restrictions", "General"
    elif re.search(r"شکایت|منیجر|\b(complaint|dispute|manager|negotiate|negotiation|refund|human agent)\b", text, re.I):
        title, kind = "Escalate to a senior agent", "Escalation"
    elif re.search(r"کال کریں|فون کریں|\b(callback|call me|call back|phone me|call kar(?:en|ein|o)?)\b", text, re.I):
        title, kind = "Review callback request", "Call"
    elif re.search(r"دیکھنا|دیکھنے|ملاقات|\b(dekhna|dekhne|visit|viewing|tour|appointment)\b", text, re.I):
        title, kind = "Check viewing availability", "Site Visit"
    elif amount or re.search(r"قیمت|بجٹ|\b(qeemat|keemat|budget|price|cost|options|alternatives)\b", text, re.I):
        title, kind = "Check property options and pricing", "General"
    else:
        title, kind = "Review incoming message", "General"
    return title, kind, amount.group(0) if amount else None


def reviews(conn, lead_id=None, message_id=None):
    user = current_user()
    query = """WITH items AS (
        SELECT c.id,c.lead_id,c.channel,c.subject,c.body,c.occurred_at,
               r.revision,r.decision,r.task_id,r.snoozed_until,r.action,
               'message' AS kind,c.id AS source_id
        FROM message_reviews r JOIN communications c ON c.id=r.message_id
        WHERE c.direction='Inbound' AND c.channel IN ('SMS','Email','WhatsApp')
          AND (trim(c.subject)<>'' OR trim(c.body)<>'')
        UNION ALL
        SELECT id,lead_id,'CRM','','',created_at,revision,decision,task_id,snoozed_until,
               action,kind,source_id FROM lead_events WHERE processed_at IS NOT NULL
    )
    SELECT c.*, l.name,l.agent_id,l.priority,l.do_not_contact,
           coalesce(p.is_won OR p.is_lost,0) AS closed
    FROM items c JOIN leads l ON l.id=c.lead_id LEFT JOIN pipeline_stages p ON p.name=l.status
    WHERE 1=1"""
    params = []
    if user["role"] != "admin":
        query += " AND l.agent_id=?"
        params.append(user["id"])
    if lead_id:
        query += " AND l.id=?"
        params.append(lead_id)
    else:
        query += " AND c.decision IS NULL AND l.do_not_contact=0 AND NOT coalesce(p.is_won OR p.is_lost,0)"
        query += " AND (c.snoozed_until IS NULL OR c.snoozed_until<=?)"
        params.append(iso_datetime())
    if message_id:
        query += " AND c.id=?"
        params.append(message_id)
    items = []
    for row in conn.execute(query, params):
        kind = row["kind"]
        amount = None
        body = row["body"]
        if kind == "message":
            title, task_type, amount = recommend(row["subject"] + " " + body)
        elif kind == "new":
            title, task_type = "Review new lead requirements", "General"
        elif kind == "overdue":
            followup = conn.execute("SELECT * FROM followups WHERE id=?", (row["source_id"],)).fetchone()
            if not followup or followup["status"] != "Pending" or followup["due_at"] >= iso_datetime():
                continue
            title, task_type = "Resolve overdue follow-up", followup["type"]
            body = followup["notes"]
        else:
            prop = conn.execute("SELECT * FROM properties WHERE id=? AND status='Available'",
                                (row["source_id"],)).fetchone()
            lead = conn.execute("SELECT * FROM leads WHERE id=?", (row["lead_id"],)).fetchone()
            if not prop or score_property(serialize_lead(lead), serialize_property(prop))["unmetRequirements"]:
                continue
            title, task_type = "Review matching property", "General"
            body = prop["title"]
        existing = conn.execute("""SELECT title FROM tasks WHERE lead_id=? AND type=?
                                   AND status IN ('Pending','InProgress') LIMIT 1""",
                                (row["lead_id"], task_type)).fetchone()
        rank = {"Urgent": 40, "High": 30, "Normal": 20, "Low": 10}[row["priority"]]
        rank += 8 if kind == "overdue" or task_type == "Escalation" else 4 if task_type == "Call" else 0
        if existing:
            rank -= 5
        if kind == "match":
            rank += 3
        if amount and conn.execute("""SELECT 1 FROM customer_facts WHERE lead_id=? AND field='Budget'
                                     AND superseded_at IS NULL""", (row["lead_id"],)).fetchone():
            rank += 2
        items.append(dict(id=row["id"], leadId=row["lead_id"], name=row["name"], agentId=row["agent_id"],
                          priority=row["priority"], channel=row["channel"], kind=kind, at=row["occurred_at"],
                          subject=row["subject"], body=body, title=title, taskType=task_type,
                          amount=amount, revision=row["revision"], decision=row["decision"], action=row["action"],
                          snoozedUntil=row["snoozed_until"], existingTask=existing["title"] if existing else None,
                          taskId=row["task_id"], blocked=bool(row["do_not_contact"] or row["closed"]), rank=rank))
    yield from sorted(items, key=lambda item: (item["rank"], item["at"], item["id"]), reverse=True)


def register_work_queue(app):
    register_memory(app)
    register_worker(app)

    @app.get("/api/work-queue")
    @require_auth
    def work_queue():
        process_events()
        return jsonify(list(reviews(get_db())))

    @app.get("/api/work-queue/evaluation")
    @require_auth
    def evaluation():
        from .evaluation import evaluate
        require_admin()
        return jsonify(evaluate(recommend))

    @app.get("/api/work-queue/runs")
    @require_auth
    def runs():
        require_admin()
        rows = get_db().execute("""SELECT e.kind,e.lead_id,e.source_id,e.attempts,e.processed_at,r.at,r.result
                                  FROM lead_event_runs r JOIN lead_events e ON e.id=r.event_id
                                  ORDER BY r.id DESC LIMIT 100""")
        return jsonify([dict(row) for row in rows])

    @app.get("/api/work-queue/metrics")
    @require_auth
    def metrics():
        user = current_user()
        scope = "" if user["role"] == "admin" else " WHERE l.agent_id=?"
        params = () if not scope else (user["id"],)
        query = """SELECT decision,count(*) AS total FROM (
            SELECT r.decision,c.lead_id FROM message_reviews r JOIN communications c ON c.id=r.message_id
            UNION ALL SELECT decision,lead_id FROM lead_events
        ) i JOIN leads l ON l.id=i.lead_id""" + scope + " GROUP BY decision"
        counts = {row["decision"]: row["total"] for row in get_db().execute(query, params)}
        approved, dismissed = counts.get("approved", 0), counts.get("dismissed", 0)
        total = approved + dismissed
        return jsonify(approved=approved, dismissed=dismissed,
                       acceptanceRate=round(100 * approved / total, 1) if total else None)

    @app.get("/api/leads/<lead_id>/intelligence/properties")
    @require_auth
    def properties(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        listings = [serialize_property(row) for row in conn.execute("SELECT * FROM properties WHERE status='Available'")]
        profile = serialize_lead(lead)
        for fact in conn.execute("""SELECT field,value FROM customer_facts WHERE lead_id=?
                                   AND superseded_at IS NULL""", (lead_id,)):
            if fact["field"] == "Location":
                profile["location"] = fact["value"]
            elif fact["field"] == "Property":
                profile["propertyType"] = fact["value"]
            elif fact["field"] == "Budget":
                limit = budget_limit(fact["value"])
                if limit:
                    profile.update(budgetMax=limit, budgetMin=0)
        result = match_properties(profile, listings, limit=3)
        return jsonify([dict(id=m["propertyId"], title=m["propertyTitle"], price=m["property"]["price"],
                             location=m["property"]["location"], updatedAt=m["property"]["updatedAt"],
                             exact=not m["unmetRequirements"], excerpts=excerpts(conn, m["propertyId"]))
                        for m in result["items"] + result["alternatives"]])

    @app.get("/api/leads/<lead_id>/intelligence")
    @require_auth
    def intelligence(lead_id):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        process_events()
        return jsonify(list(reviews(conn, lead_id)))

    @app.post("/api/leads/<lead_id>/intelligence/<message_id>")
    @require_auth
    def decide(lead_id, message_id):
        data = parse_json_object()
        decision = data.get("decision")
        if decision not in ("approved", "dismissed", "snoozed"):
            raise ApiError("Choose approve or dismiss.")
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            item = next(reviews(conn, lead_id, message_id), None)
            if not item or item["revision"] != data.get("revision") or item["decision"]:
                raise ApiError("This recommendation changed. Refresh the lead before reviewing it.", 409)
            if item["blocked"]:
                raise ApiError("This lead is closed or marked Do Not Contact.", 403)
            now = iso_datetime()
            table, key = ("message_reviews", "message_id") if item["kind"] == "message" else ("lead_events", "id")
            actor = current_user()["id"]
            task_id = None
            action = None
            if decision == "snoozed":
                until = iso_datetime(utc_now() + timedelta(hours=24))
                conn.execute(f"UPDATE {table} SET snoozed_until=?,revision=revision+1 WHERE {key}=?",
                             (until, message_id))
            else:
                if decision == "approved":
                    action = data.get("action", "task")
                    task_id = execute_action(conn, lead, item, data, now)
                conn.execute(f"""UPDATE {table} SET decision=?,reviewer_id=?,reviewed_at=?,task_id=?,
                              action=?,snoozed_until=NULL WHERE {key}=?""",
                             (decision, actor, now, task_id, action, message_id))
            record_activity(conn, lead_id, actor, "message_reviewed",
                            f"{item['title']} · {action or decision} · {item['channel']} {message_id}")
        return jsonify(decision=decision, taskId=task_id)


def execute_action(conn, lead, item, data, now):
    action = data.get("action", "task")
    if action == "draft":
        if item["kind"] != "message":
            raise ApiError("Choose an incoming message for a reply.")
        require_consent(conn, lead["id"], item["channel"])
        body = clean_text(data.get("body"), "Draft", required=True, max_length=4000)
        conn.execute("""INSERT INTO communications
            (id,lead_id,agent_id,channel,direction,status,body,occurred_at,created_at,updated_at)
            VALUES (?,?,?,?,'Outbound','Draft',?,?,?,?)""",
            (make_id("comm"), lead["id"], current_user()["id"], item["channel"], body, now, now, now))
        return None
    if action == "followup":
        due = parse_timestamp(data.get("dueAt"), "Due date")
        if due <= now:
            raise ApiError("Choose a future follow-up time.")
        kind = item["taskType"] if item["taskType"] in ("Call", "Site Visit") else "Meeting"
        from .appointments import check_followup
        check_followup(conn, lead["agent_id"], kind, due)
        conn.execute("""INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,notes,created_at)
                        VALUES (?,?,?,?,?,'Pending',?,?)""",
                     (make_id("fu"), lead["id"], lead["agent_id"], kind, due, item["title"], now))
        return None
    if action not in ("task", "escalation"):
        raise ApiError("Choose a supported action.")
    task_id = make_id("task")
    escalation = action == "escalation"
    conn.execute("""INSERT INTO tasks
        (id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (task_id, lead["id"], lead["agent_id"], item["title"], "Escalation" if escalation else item["taskType"],
         "Urgent" if escalation else lead["priority"], iso_datetime(utc_now() + timedelta(hours=24)),
         f"{item['channel']} · {item['id']}", now, now))
    return task_id
