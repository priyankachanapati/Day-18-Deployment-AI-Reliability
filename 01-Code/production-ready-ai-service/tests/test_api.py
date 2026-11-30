"""API contract: health, /ask, validation, authentication, request IDs, docs, metrics."""

from __future__ import annotations

import pytest

from app.config import APP_VERSION
from app.llm.providers import LLMResult, Usage
from tests.conftest import KEY, Q, ScriptedProvider, auth


def test_health_needs_no_auth_and_reveals_no_secrets(make_client):
    c = make_client()
    r = c.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["version"] == APP_VERSION and body["prompt_version"] == "policy-qa-v1"
    assert body["knowledge_base"] == {"ready": True, "chunks": 22, "retrieval": "hybrid (dense + BM25, RRF)"}
    assert body["providers"][0]["circuit_state"] == "CLOSED"
    assert KEY not in r.text and "api_key" not in r.text.lower()


def test_valid_request_returns_structured_grounded_answer(make_client):
    c = make_client()
    r = c.post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "answered" and b["citations"] and b["citations"][0]["policy_id"] == "HR-001"
    assert b["sources"][0]["policy_id"] == "HR-001" and b["provider"] == "primary" and b["prompt_version"] == "policy-qa-v1"
    assert b["usage"]["total_tokens"] == 1050 and b["reliability"] == {
        "attempts": 1,
        "retries": 0,
        "fallback_used": False,
        "fallback_path": ["primary"],
    }
    assert r.headers["x-request-id"] == b["request_id"] and "x-ratelimit-remaining" in r.headers


@pytest.mark.parametrize(
    "payload,needle",
    [
        ({}, "question"),
        ({"question": ""}, "question"),
        ({"question": "x" * 1001}, "question"),
        ({"question": "valid question?", "admin": True}, "admin"),
        ({"question": "\x00\x01  "}, "question"),
        ("not json", "body"),
    ],
)
def test_invalid_input_is_rejected_with_422_and_request_id(make_client, payload, needle):
    c = make_client()
    r = (
        c.post("/ask", json=payload, headers=auth())
        if not isinstance(payload, str)
        else c.post("/ask", content=payload, headers={**auth(), "content-type": "application/json"})
    )
    assert r.status_code == 422
    b = r.json()
    assert b["error"]["code"] == "invalid_request" and needle in b["error"]["message"] and b["request_id"]


def test_missing_api_key_is_401_with_www_authenticate(make_client):
    r = make_client().post("/ask", json={"question": Q})
    assert r.status_code == 401 and r.json()["error"]["code"] == "missing_api_key"
    assert r.headers["www-authenticate"] == "ApiKey"


def test_invalid_api_key_is_401_and_provider_is_never_called(make_client):
    p = ScriptedProvider("primary")
    r = make_client([p]).post("/ask", json={"question": Q}, headers=auth("wrong-key-" + "z" * 30))
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key" and p.calls == 0


def test_question_outside_the_knowledge_base_does_not_call_the_model(make_client):
    p = ScriptedProvider("primary")
    r = make_client([p]).post("/ask", json={"question": "What is the capital of Mongolia and its population?"}, headers=auth())
    b = r.json()
    assert r.status_code == 200 and b["status"] == "no_context" and b["provider"] is None and p.calls == 0
    assert b["answer"].startswith("The policy documents do not contain enough information")


def test_answer_with_invalid_citation_is_withheld(make_client):
    r = make_client([ScriptedProvider("primary", ["cite-bad"])]).post("/ask", json={"question": Q}, headers=auth())
    b = r.json()
    assert (
        b["status"] == "rejected_invalid_citations" and b["answer"].startswith("Answer withheld") and "99 days" not in b["answer"]
    )


def test_client_request_id_is_echoed_when_well_formed(make_client):
    c = make_client()
    assert c.get("/health", headers={"X-Request-ID": "trace-abc-123456"}).headers["x-request-id"] == "trace-abc-123456"
    assert c.get("/health", headers={"X-Request-ID": "bad id with spaces"}).headers["x-request-id"] != "bad id with spaces"


def test_swagger_ui_and_openapi_document_the_api(make_client):
    c = make_client()
    assert c.get("/docs").status_code == 200 and "swagger-ui" in c.get("/docs").text.lower()
    spec = c.get("/openapi.json").json()
    assert {"/ask", "/ask/stream", "/health", "/metrics"} <= set(spec["paths"])
    assert spec["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"
    assert "AskRequest" in spec["components"]["schemas"] and "AskResponse" in spec["components"]["schemas"]


def test_metrics_require_a_key_and_count_requests(make_client):
    c = make_client()
    c.post("/ask", json={"question": Q}, headers=auth())
    assert c.get("/metrics").status_code == 401
    text = c.get("/metrics", headers=auth()).text
    assert 'http_requests_total{endpoint="/ask",status="200"} 1' in text
    assert 'llm_calls_total{outcome="ok",provider="primary"} 1' in text and "http_request_duration_seconds_bucket" in text


def test_unexpected_errors_return_500_without_internals(make_client, monkeypatch):
    from fastapi.testclient import TestClient

    started = make_client()
    c = TestClient(started.app, raise_server_exceptions=False)  # the response a real client would get
    svc = started.app.state.service

    async def boom(*a, **k):
        raise RuntimeError("secret internal detail /etc/passwd")

    monkeypatch.setattr(svc.router, "complete", boom)
    r = c.post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error"
    assert "secret internal detail" not in r.text and "Traceback" not in r.text and r.json()["request_id"]


@pytest.mark.parametrize(
    "chunk,status",
    [("HR-001-CH01", "answered"), ("XX-999-CH01", "rejected_invalid_citations")],
)
def test_fullwidth_citation_brackets_are_accepted_but_ids_are_still_checked(make_client, chunk, status):
    """1.0.1 withheld correct answers whose citations used the model's full-width brackets."""
    provider = ScriptedProvider("primary")

    async def complete(messages):
        return LLMResult(f"Employees get 20 days【Source: {chunk[:6]}, Chunk: {chunk}】.", "primary", "m", Usage(10, 5))

    provider.complete = complete
    c = make_client([provider])
    b = c.post("/ask", json={"question": Q}, headers=auth()).json()
    assert b["status"] == status
