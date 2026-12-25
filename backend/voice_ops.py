"""Read-only provider probes and reconciliation. No worker can originate a call."""
import base64
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from flask import current_app, jsonify

from . import phone_ai
from .app import ApiError, get_visible_lead, iso_datetime, parse_json_object, utc_now
from .auth_routes import current_user, require_auth
from .db import get_db
from .messaging import transaction
from .web_voice import CONFIG, settings


def staff_numbers(source, target):
    staff = os.getenv("ESTATEIQ_VOICE_TEST_NUMBERS", "").split(",")
    return (source in staff and target in staff and
            target in os.getenv("ESTATEIQ_AI_DESTINATIONS", "").split(","))


def fetch(url, headers):
    with urlopen(Request(url, headers=headers), timeout=5) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError()
    return data


def twilio(voice, suffix=""):
    auth = base64.b64encode(f"{voice.account}:{voice.token}".encode()).decode()
    url = f"https://api.twilio.com/2010-04-01/Accounts/{voice.account}{suffix}.json"
    return fetch(url, {"Authorization": "Basic " + auth})


def probe(voice, name):
    try:
        if name == "twilio":
            if not voice:
                return "Not configured"
            account = twilio(voice)
            ok = account.get("sid") == voice.account and account.get("status") == "active"
        else:
            if not all(settings(name)):
                return "Not configured"
            if name not in phone_ai.available():
                return "Phone disabled"
            key, *agents = settings(name)
            headers = {"Authorization": "Bearer " + key}
            if name == "openai":
                ok = fetch("https://api.openai.com/v1/models/gpt-realtime", headers).get("id") == "gpt-realtime"
            else:
                agent = quote(agents[0], safe="")
                if name == "retell":
                    url = "https://api.retellai.com/get-agent/" + agent
                else:
                    headers = {"xi-api-key": key}
                    url = "https://api.elevenlabs.io/v1/convai/agents/" + agent
                ok = fetch(url, headers).get("agent_id") == agents[0]
        return "Available" if ok else "Check configuration"
    except HTTPError as exc:
        return {401:"Access denied", 403:"Access denied", 404:"Not found",
                429:"Rate limited"}.get(exc.code, "Provider error")
    except (OSError, ValueError):
        return "Unavailable"


def health(voice):
    cache = current_app.extensions["voice_ops"]
    with cache["lock"]:
        if time.monotonic() >= cache["expires"]:
            names = ["twilio", *CONFIG]
            with ThreadPoolExecutor(max_workers=4) as pool:
                cache["checks"] = dict(zip(names, pool.map(lambda name: probe(voice, name), names)))
            cache["at"] = iso_datetime()
            cache["expires"] = time.monotonic() + 30
        return dict(providers=cache["checks"], checkedAt=cache["at"])


def ready(voice, provider):
    checks = health(voice)["providers"]
    return checks["twilio"] == checks[provider] == "Available"


def lookup(voice, sid, parent=None):
    from .voice import SID
    if not re.fullmatch(SID, sid):
        raise ValueError()
    result = twilio(voice, "/Calls/" + sid)
    if (result.get("sid") != sid or result.get("account_sid") != voice.account
            or result.get("parent_call_sid") != parent):
        raise ValueError()
    return dict(CallStatus=result["status"], CallDuration=str(result.get("duration") or ""))


def reconcile(voice, cid):
    from .voice import state, progress, TERMINAL
    now = iso_datetime()
    with transaction() as conn:
        row = state(conn, cid)
        if not row or row["finished_at"]:
            return
        cutoff = iso_datetime(utc_now() - timedelta(seconds=15))
        claim = conn.execute("""INSERT INTO voice_checks(call_id,checked_at,result) VALUES (?,?,'Checking')
            ON CONFLICT(call_id) DO UPDATE SET checked_at=excluded.checked_at,result='Checking'
            WHERE checked_at IS NULL OR checked_at<?""", (cid, now, cutoff))
        if not claim.rowcount:
            return
    sid = row["parent_sid"]
    parent = child = None
    message = "Missing call ID · verify in Twilio before retrying"
    if sid:
        try:
            parent = lookup(voice, sid)
            if row["child_sid"]:
                child = lookup(voice, row["child_sid"], sid)
            message = "Carrier checked"
        except (OSError, ValueError, TypeError, KeyError):
            parent = None
            message = "Carrier unavailable · retry pending"
    with transaction() as conn:
        current = state(conn, cid)
        if not current:
            return
        if (parent and not current["finished_at"] and current["parent_sid"] == sid
                and current["child_sid"] == row["child_sid"] and current["state"] == row["state"]):
            ai = phone_ai.detail(conn, cid)
            if ai:
                phone_ai.callback(conn, ai, voice, "status", parent, None)
            elif child and child["CallStatus"] in TERMINAL and current["state"] in (
                    "Dialing lead", "Lead ringing", "In conversation"):
                progress(conn, current, "child", child)
            elif not child or parent["CallStatus"] not in TERMINAL:
                progress(conn, current, "status", parent)
            if state(conn, cid)["finished_at"]:
                message = "Reconciled with Twilio"
        conn.execute("UPDATE voice_checks SET result=? WHERE call_id=? AND checked_at=?", (message, cid, now))


def sweep(voice):
    cutoff = iso_datetime(utc_now() - timedelta(seconds=30))
    rows = get_db().execute("""SELECT v.id FROM voice_calls v LEFT JOIN voice_checks c ON c.call_id=v.id
        WHERE v.finished_at IS NULL AND v.started_at<=? AND (v.parent_sid IS NOT NULL OR c.checked_at IS NULL)
        AND (c.checked_at IS NULL OR c.checked_at<=?) ORDER BY c.checked_at LIMIT 25""", (cutoff, cutoff)).fetchall()
    for row in rows:
        reconcile(voice, row["id"])


def worker(app):
    while True:
        with app.app_context():
            try:
                sweep(app.extensions["voice_ops"]["voice"])
            except Exception:
                app.logger.exception("Voice reconciliation sweep failed")
        time.sleep(30)


def start_worker(app):
    if app.extensions["voice_ops"]["voice"]:
        threading.Thread(target=worker, args=(app,), daemon=True, name="voice-reconciliation").start()


def register(app, voice):
    app.extensions["voice_ops"] = dict(voice=voice, lock=threading.Lock(), expires=0)

    @app.cli.command("voice-worker")
    def voice_worker():
        if not voice:
            raise RuntimeError("Configure Twilio Voice before starting the worker.")
        worker(app)

    @app.get("/api/voice/health")
    @require_auth
    def checks():
        return jsonify(health(voice))

    @app.post("/api/leads/<lead_id>/voice-checks/<cid>")
    @require_auth
    def check_call(lead_id, cid):
        from .voice import state
        conn = get_db()
        get_visible_lead(conn, lead_id)
        row = state(conn, cid)
        if not row or row["lead_id"] != lead_id or row["agent_id"] != current_user()["id"]:
            raise ApiError("Call unavailable.", 403)
        data = parse_json_object()
        if "verdict" in data:
            verdict = data["verdict"]
            if verdict not in ("Audio passed", "Audio failed") or not row["finished_at"]:
                raise ApiError("Finish the test first.", 409)
            if verdict == "Audio passed" and row["state"] not in ("Connected","Transferred","Ended"):
                raise ApiError("No completed conversation to verify.", 409)
            with transaction() as conn:
                changed = conn.execute("""UPDATE voice_checks SET verdict=?,verdict_at=?
                    WHERE call_id=? AND staff_test=1 AND verdict IS NULL""", (verdict, iso_datetime(), cid))
                if not changed.rowcount:
                    raise ApiError("Test unavailable or already reviewed.", 409)
        elif voice:
            reconcile(voice, cid)
        return jsonify(ok=True)
