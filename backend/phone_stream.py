"""Twilio bidirectional PCMU to OpenAI Realtime, without recording audio."""
import json
import queue
import secrets
import threading

from flask import request
from flask_sock import Sock
from websocket import create_connection, WebSocketException

from .messaging import transaction
from .app import ApiError
from .phone_reviews import recap
from .phone_ai import control, detail, valid
from .web_voice import settings

TOOLS = {"transfer": "Connect the caller to a person on request",
         "opt_out": "Stop future contact immediately on opt out",
         "end": "End the call on refusal or after saying goodbye"}


def relay(ws, upstream, stream, save_recap=None):
    events = queue.Queue()
    done = threading.Event()

    def receive():
        try:
            while not done.is_set():
                message = json.loads(upstream.recv())
                event = message["type"]
                if event == "response.output_audio.delta":
                    ws.send(json.dumps(dict(event="media", streamSid=stream, media={"payload": message["delta"]})))
                elif event == "input_audio_buffer.speech_started":
                    ws.send(json.dumps(dict(event="clear", streamSid=stream)))
                elif event == "response.function_call_arguments.done" and message["name"] == "recap":
                    events.put(message)
                elif event == "response.function_call_arguments.done" and message["name"] in TOOLS:
                    events.put(message["name"])
                    return
                elif event == "error":
                    return
        except (OSError, ValueError, KeyError, WebSocketException, ConnectionError):
            pass
        finally:
            events.put("transfer")

    fmt = {"type": "audio/pcmu"}
    session = dict(type="realtime", audio={"input": {"format": fmt}, "output": {"format": fmt}},
                   instructions="Introduce yourself as EstateIQ AI. Match English or Urdu. Ask for a preferred "
                   "viewing time for staff review. Never confirm a booking or price. Use transfer for human "
                   "requests, opt_out to stop contact, end for refusal. Never ask for sensitive data. "
                   "Silently call recap after learning a preference and before ending or transferring. "
                   "Never delay an opt-out. Only report stated facts. Suggest one internal task, "
                   "or an empty title if none is needed.",
                   tools=[dict(type="function", name=name, description=description,
                               parameters={"type": "object", "properties": {}})
                          for name, description in TOOLS.items()])
    session["tools"].append(dict(type="function", name="recap", description="Save a brief factual staff summary",
        parameters={"type":"object", "properties":{
            "summary":{"type":"string", "maxLength":1500}, "title":{"type":"string", "maxLength":200},
            "kind":{"type":"string", "enum":["Call","Site Visit","General","Escalation"]}},
            "required":["summary","title","kind"]}))
    upstream.send(json.dumps(dict(type="session.update", session=session)))
    upstream.send(json.dumps(dict(type="response.create")))
    threading.Thread(target=receive, daemon=True).start()
    try:
        while True:
            try:
                event = events.get_nowait()
                if isinstance(event, str):
                    return event
                try:
                    args = json.loads(event["arguments"])
                    if not isinstance(args, dict) or not save_recap:
                        raise ValueError()
                    save_recap(args)
                    result = "Saved"
                except (ApiError, TypeError, ValueError, KeyError):
                    result = "Unable to save"
                upstream.send(json.dumps(dict(type="conversation.item.create", item=dict(
                    type="function_call_output", call_id=event["call_id"], output=result))))
                upstream.send(json.dumps(dict(type="response.create")))
            except queue.Empty:
                pass
            raw = ws.receive(timeout=0.2)
            if raw is None:
                continue
            item = json.loads(raw)
            if item["event"] == "stop":
                return None
            if item["event"] == "media":
                upstream.send(json.dumps(dict(type="input_audio_buffer.append", audio=item["media"]["payload"])))
    finally:
        done.set()


def register_stream(app, voice):
    sock = Sock(app)

    @sock.route("/api/webhooks/voice/<cid>/media")
    def stream(ws, cid):
        url = voice.url(cid, "media")
        signature = request.headers.get("X-Twilio-Signature", "")
        if not any(voice.verify(u, {}, signature) for u in (url, url.replace("https:", "wss:"))):
            return
        if json.loads(ws.receive(timeout=5) or "{}").get("event") != "connected":
            return
        start = json.loads(ws.receive(timeout=5) or "{}").get("start", {})
        token = start.get("customParameters", {}).get("session", "")
        with transaction() as conn:
            row = detail(conn, cid)
            if (not row or row["provider"] != "openai" or row["state"] != "AI session"
                    or row["finished_at"] or row["stream_started"] or not valid(conn, row)
                    or start.get("accountSid") != voice.account or start.get("callSid") != row["parent_sid"]
                    or not secrets.compare_digest(token, row["capability"])):
                return
            conn.execute("UPDATE phone_ai SET stream_started=1 WHERE call_id=?", (cid,))
        try:
            upstream = create_connection("wss://api.openai.com/v1/realtime?model=gpt-realtime",
                                         header=["Authorization: Bearer " + settings("openai")[0]], timeout=15)
            try:
                action = relay(ws, upstream, start["streamSid"], lambda data: recap(cid, token, data))
            finally:
                upstream.close(timeout=1)
        except (WebSocketException, OSError):
            action = "transfer"
        if action:
            control(voice, cid, action, token=token)
