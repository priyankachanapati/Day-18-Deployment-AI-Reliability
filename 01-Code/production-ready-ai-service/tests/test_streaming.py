"""POST /ask/stream: server-sent events, failures before/after the first token, idle timeout, client disconnect."""

from __future__ import annotations

import asyncio
import json

from tests.conftest import KEY, Q, ScriptedProvider, auth, err, sse_events


def stream(c, question=Q, key=None):
    with c.stream("POST", "/ask/stream", json={"question": question}, headers=auth(key or KEY)) as r:
        return r.status_code, r.headers, "".join(r.iter_text())


def test_stream_emits_meta_tokens_and_done_in_order(make_client):
    status, headers, text = stream(make_client([ScriptedProvider("groq")]))
    ev = sse_events(text)
    names = [n for n, _ in ev]
    assert status == 200 and headers["content-type"].startswith("text/event-stream") and headers["cache-control"] == "no-cache"
    assert names[0] == "meta" and names[-1] == "done" and names.count("token") >= 5  # word-by-word chunks, really streamed
    meta, done = ev[0][1], ev[-1][1]
    assert (
        meta["provider"] == "groq"
        and meta["sources"][0]["policy_id"] == "HR-001"
        and meta["request_id"] == headers["x-request-id"]
    )
    streamed = "".join(d["text"] for n, d in ev if n == "token")
    assert "[Source: HR-001" in streamed and done["status"] == "answered" and done["citations"][0]["policy_id"] == "HR-001"


def test_failure_before_first_token_falls_back_transparently(make_client):
    a, b = ScriptedProvider("groq", [err("groq", "server_error", 503)]), ScriptedProvider("gemini")
    status, _, text = stream(make_client([a, b], RETRY_MAX_ATTEMPTS=2))
    ev = sse_events(text)
    assert status == 200 and ev[0][1]["provider"] == "gemini" and ev[0][1]["reliability"]["fallback_path"] == ["groq", "gemini"]
    assert ev[-1][0] == "done" and a.calls == 2


def test_failure_after_tokens_ends_with_an_error_event_not_a_crash(make_client):
    a, b = ScriptedProvider("groq", [("stream-fail", 3)]), ScriptedProvider("gemini")
    status, _, text = stream(make_client([a, b]))
    ev = sse_events(text)
    assert status == 200 and [n for n, _ in ev].count("token") == 3 and ev[-1][0] == "error"
    assert ev[-1][1]["code"] == "llm_stream_failed" and b.calls == 0  # no mid-answer provider switch (no mixed answer)


def test_stalled_stream_hits_the_idle_timeout(make_client):
    status, _, text = stream(make_client([ScriptedProvider("groq", [("stall", 2)])], STREAM_IDLE_TIMEOUT_S=0.3))
    ev = sse_events(text)
    assert status == 200 and ev[-1] == ("error", ev[-1][1]) and ev[-1][1]["code"] == "stream_timeout"


def test_all_providers_failing_before_streaming_is_a_503_json_error(make_client):
    a, b = ScriptedProvider("groq", [err("groq", "server_error", 500)]), ScriptedProvider("gemini", [err("gemini", "timeout")])
    status, headers, text = stream(make_client([a, b]))
    body = json.loads(text)
    assert status == 503 and headers["content-type"].startswith("application/json")
    assert body["error"]["code"] == "llm_unavailable" and body["degraded"]["sources"]


def test_stream_requires_authentication(make_client):
    status, _, text = stream(make_client(), key="nope-" + "x" * 30)
    assert status == 401 and json.loads(text)["error"]["code"] == "invalid_api_key"


def test_out_of_scope_question_streams_the_refusal_without_a_model_call(make_client):
    p = ScriptedProvider("groq")
    status, _, text = stream(make_client([p]), "What is the boiling point of tungsten?")
    ev = sse_events(text)
    assert status == 200 and ev[-1][1]["status"] == "no_context" and p.calls == 0


def test_client_disconnect_stops_the_provider_stream(make_client):
    """Drive the ASGI app directly: the client disconnects after the first body chunk."""
    p = ScriptedProvider("groq", [("stall", 1)])  # sends one chunk then waits forever (a long generation)
    c = make_client([p])
    app = c.app
    body = json.dumps({"question": Q}).encode()

    async def run():
        disconnect = asyncio.Event()
        sent = []
        first_request = True

        async def receive():
            nonlocal first_request
            if first_request:
                first_request = False
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                disconnect.set()  # client goes away after the first streamed bytes

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/ask/stream",
            "raw_path": b"/ask/stream",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json"), (b"x-api-key", KEY.encode()), (b"host", b"test")],
            "client": ("127.0.0.1", 5000),
            "server": ("test", 80),
            "state": {},
            "app": app,
        }
        await asyncio.wait_for(app(scope, receive, send), 5)
        return sent

    sent = asyncio.run(run())
    assert sent[0]["status"] == 200 and p.closed == 1  # provider stream closed instead of running on
    assert "stream_disconnects_total 1" in c.get("/metrics", headers=auth()).text
