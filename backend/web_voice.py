"""Issue temporary browser voice credentials without sending CRM fields."""
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import jsonify, request

from .app import ApiError, get_visible_lead
from .auth_routes import require_auth
from .calling import gate
from .db import get_db

CONFIG = {
    "retell": ("RETELL_API_KEY", "RETELL_AGENT_ID"),
    "elevenlabs": ("ELEVENLABS_API_KEY", "ELEVENLABS_AGENT_ID"),
    "openai": ("OPENAI_REALTIME_API_KEY",),
}


def settings(provider):
    return [os.getenv(name, "").strip() for name in CONFIG[provider]]


def issue(provider, key, agent=None):
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    if provider == "retell":
        url = "https://api.retellai.com/v2/create-web-call"
        body = {"agent_id": agent}
        field = "access_token"
    elif provider == "elevenlabs":
        url = "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url?"
        url += urlencode({"agent_id": agent})
        headers = {"xi-api-key": key}
        body = None
        field = "signed_url"
    else:
        url = "https://api.openai.com/v1/realtime/client_secrets"
        body = {"session": {
            "type": "realtime", "model": "gpt-realtime",
            "instructions": (
                "Introduce yourself as EstateIQ’s AI assistant in a practice call. "
                "Ask permission to continue. Ask one question at a time about location, "
                "budget and viewing preferences. Match English or Urdu. Respect refusals "
                "and human requests. Never promise pricing, availability or bookings. "
                "Summarize for staff review and say goodbye."
            ),
            "audio": {"input": {"transcription": {"model": "gpt-4o-mini-transcribe"}}},
        }}
        field = "value"
    request = Request(url, json.dumps(body).encode() if body else None, headers)
    try:
        with urlopen(request, timeout=12) as response:
            credential = json.load(response)[field]
        if isinstance(credential, str) and credential.strip():
            return credential
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise ApiError("Voice session unavailable. Check provider settings and quota.", 502)


def register_web_voice(app):
    path = "/api/leads/<lead_id>/web-voice"

    @app.get(path)
    @require_auth
    def web_voice_options(lead_id):
        get_visible_lead(get_db(), lead_id)
        return jsonify({name: all(settings(name)) for name in CONFIG})

    @app.post(path + "/<provider>")
    @require_auth
    def web_voice_start(lead_id, provider):
        if request.headers.get("Origin") and not (
            request.headers.get("Authorization") or request.headers.get("X-EstateIQ-Token")
        ):
            raise ApiError("An authenticated request header is required.", 403)
        conn = get_db()
        gate(conn, get_visible_lead(conn, lead_id))
        if provider not in CONFIG or not all(settings(provider)):
            raise ApiError("Voice provider is not configured.", 503)
        response = jsonify(credential=issue(provider, *settings(provider)))
        response.headers["Cache-Control"] = "no-store"
        return response
