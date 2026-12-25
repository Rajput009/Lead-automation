"""Process internal recommendations from durable CRM events."""
import sqlite3
import time

from .app import iso_datetime, make_id, serialize_lead, serialize_property
from .db import get_db
from .matching import score_property
from .messaging import transaction


def inventory_event(conn, event, now):
    prop = conn.execute("SELECT * FROM properties WHERE id=?", (event["source_id"],)).fetchone()
    if not prop or prop["status"] != "Available":
        return
    listing = serialize_property(prop)
    for lead in conn.execute("SELECT * FROM leads WHERE do_not_contact=0"):
        match = score_property(serialize_lead(lead), listing)
        if match["unmetRequirements"]:
            continue
        conn.execute("""INSERT INTO lead_events(id,lead_id,kind,source_id,created_at,processed_at)
                        SELECT ?,?,'match',?,?,? WHERE NOT EXISTS (
                          SELECT 1 FROM lead_events WHERE lead_id=? AND kind='match' AND source_id=?
                          AND decision IS NULL)""",
                     (make_id("match"), lead["id"], prop["id"], now, now, lead["id"], prop["id"]))


def process_events():
    conn = get_db()
    now = iso_datetime()
    with transaction():
        conn.execute("""INSERT OR IGNORE INTO lead_events(id,lead_id,kind,source_id,created_at,processed_at)
                        SELECT 'overdue_'||id,lead_id,'overdue',id,due_at,?
                        FROM followups WHERE status='Pending' AND due_at<?""", (now, now))
    pending = conn.execute("""SELECT id FROM lead_events WHERE processed_at IS NULL AND attempts<3
                              ORDER BY created_at LIMIT 50""").fetchall()
    for row in pending:
        with transaction():
            event = conn.execute("SELECT * FROM lead_events WHERE id=? AND processed_at IS NULL AND attempts<3",
                                 (row["id"],)).fetchone()
            if not event:
                continue
            conn.execute("SAVEPOINT event_work")
            try:
                if event["kind"] == "inventory":
                    inventory_event(conn, event, now)
                conn.execute("UPDATE lead_events SET processed_at=?,error=NULL WHERE id=?", (now, event["id"]))
                result = "processed"
            except (sqlite3.Error, ValueError, TypeError, KeyError) as error:
                conn.execute("ROLLBACK TO event_work")
                conn.execute("UPDATE lead_events SET attempts=attempts+1,error=? WHERE id=?",
                             (type(error).__name__, event["id"]))
                result = type(error).__name__
            conn.execute("RELEASE event_work")
            conn.execute("INSERT INTO lead_event_runs(event_id,at,result) VALUES(?,?,?)",
                         (event["id"], now, result))


def register_worker(app):
    @app.cli.command("lead-worker")
    def lead_worker():
        """Run due checks and process pending lead events every minute."""
        while True:
            with app.app_context():
                process_events()
            time.sleep(60)
