"""OpenAI-compatible provider client (mocked HTTP), configuration validation, logging hygiene."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.config import ConfigError, Settings
from app.llm.errors import ProviderError
from app.llm.providers import OpenAICompatibleProvider
from app.observability import JsonFormatter, Metrics, redact
from tests.conftest import KEY, Q, ScriptedProvider, auth

pytestmark = pytest.mark.anyio
SECRET = "gsk_" + "S" * 48


@pytest.fixture
def anyio_backend():
    return "asyncio"


def provider(handler) -> tuple[OpenAICompatibleProvider, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleProvider(
        "groq", "https://api.example/openai/v1", SECRET, "openai/gpt-oss-120b", client, {"reasoning_effort": "low"}
    ), client


async def test_completion_request_and_response_mapping():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"], seen["body"], seen["url"] = req.headers["authorization"], json.loads(req.content), str(req.url)
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "choices": [{"message": {"content": "Hi [x]"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    p, c = provider(handler)
    r = await p.complete([{"role": "user", "content": "q"}])
    await c.aclose()
    assert r.text == "Hi [x]" and r.usage.total_tokens == 15 and r.finish_reason == "stop"
    assert seen["url"].endswith("/chat/completions") and seen["auth"] == f"Bearer {SECRET}"
    assert seen["body"]["temperature"] == 0 and seen["body"]["reasoning_effort"] == "low" and "stream" not in seen["body"]


@pytest.mark.parametrize(
    "status,kind,retryable",
    [
        (429, "rate_limited", True),
        (500, "server_error", True),
        (503, "server_error", True),
        (401, "auth", False),
        (404, "not_found", False),
        (400, "bad_request", False),
    ],
)
async def test_http_errors_are_classified(status, kind, retryable):
    p, c = provider(
        lambda req: httpx.Response(status, headers={"retry-after": "4"}, json={"error": {"message": f"boom {SECRET}"}})
    )
    with pytest.raises(ProviderError) as ei:
        await p.complete([{"role": "user", "content": "q"}])
    await c.aclose()
    e = ei.value
    assert (e.status, e.kind, e.retryable, e.retry_after_s) == (status, kind, retryable, 4.0)
    assert SECRET not in str(e) and "<redacted>" in str(e)  # a provider echoing our key back never reaches logs


async def test_connection_failure_is_retryable():
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    p, c = provider(handler)
    with pytest.raises(ProviderError) as ei:
        await p.complete([])
    await c.aclose()
    assert ei.value.kind == "connection" and ei.value.retryable


async def test_streaming_parses_server_sent_events_with_usage():
    events = [
        {"choices": [{"delta": {"content": "Full-time "}}]},
        {"choices": [{"delta": {"content": "staff get 20 days."}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 7}},
    ]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    p, c = provider(handler)
    chunks = [ch async for ch in p.stream([{"role": "user", "content": "q"}])]
    await c.aclose()
    assert "".join(ch.text for ch in chunks) == "Full-time staff get 20 days."
    assert chunks[-1].usage.total_tokens == 57 and seen["body"]["stream"] is True
    assert seen["body"]["stream_options"] == {"include_usage": True}


async def test_streaming_http_error_is_raised_before_any_chunk():
    p, c = provider(lambda req: httpx.Response(503, json={"error": {"message": "overloaded"}}))
    with pytest.raises(ProviderError) as ei:
        async for _ in p.stream([]):
            pass
    await c.aclose()
    assert ei.value.status == 503


# ------------------------------------------------------------------------------------------- configuration
BASE = {"SERVICE_API_KEYS": "a:" + "k" * 30, "LLM_PROVIDERS": "groq", "GROQ_API_KEY": SECRET}


@pytest.mark.parametrize(
    "over,needle",
    [
        ({"SERVICE_API_KEYS": ""}, "SERVICE_API_KEYS is empty"),
        ({"SERVICE_API_KEYS": "a:short"}, "shorter than 24"),
        ({"GROQ_API_KEY": ""}, "GROQ_API_KEY is required"),
        ({"LLM_PROVIDERS": "groq,openai"}, "unknown provider 'openai'"),
        ({"LLM_PROVIDERS": "mock", "APP_ENV": "production"}, "not allowed when APP_ENV=production"),
        ({"PROMPT_VERSION": "v9"}, "not a known prompt version"),
        ({"RETRY_MAX_ATTEMPTS": "many"}, "must be a number"),
        ({"RETRY_MAX_ATTEMPTS": "0"}, "RETRY_MAX_ATTEMPTS"),
        ({"REQUEST_TIMEOUT_S": "2", "RETRIEVAL_TIMEOUT_S": "5"}, "REQUEST_TIMEOUT_S"),
    ],
)
def test_invalid_configuration_fails_fast_with_a_clear_message(over, needle):
    with pytest.raises(ConfigError) as ei:
        Settings.from_env({**BASE, **over})
    assert needle in str(ei.value)


def test_secrets_never_appear_in_settings_repr_or_public_summary():
    s = Settings.from_env({**BASE, "LLM_PROVIDERS": "groq,gemini", "GEMINI_API_KEY": "AIza" + "G" * 35})
    text = repr(s) + json.dumps(s.public_summary())
    assert SECRET not in text and "AIza" not in text and "k" * 30 not in text
    assert s.provider_names == ["groq", "gemini"] and s.providers[1].base_url.startswith("https://generativelanguage")


# ------------------------------------------------------------------------------------------- logging hygiene
def test_redaction_masks_key_shaped_strings():
    t = redact(f"key {SECRET} bearer Bearer abcdefghijklmnop x-api-key: {KEY} AIza{'A' * 30} AQ.{'B' * 30}")
    assert "B" * 30 not in t  # newer Google key format
    assert SECRET not in t and KEY not in t and "abcdefghijklmnop" not in t and "AIza" + "A" * 30 not in t


def test_json_log_lines_carry_request_id_and_no_secrets(make_client, capsys):
    c = make_client([ScriptedProvider("primary")])
    r = c.post("/ask", json={"question": Q}, headers={**auth(), "X-Request-ID": "req-test-000001"})
    c.post("/ask", json={"question": Q}, headers=auth("wrong-" + "z" * 30))
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    answer = next(x for x in lines if x.get("event") == "answer")
    assert answer["request_id"] == "req-test-000001" == r.headers["x-request-id"]
    assert answer["provider"] == "primary" and answer["prompt_tokens"] == 1000 and answer["question_chars"] == len(Q)
    assert any(x.get("event") == "auth_failed" for x in lines)
    assert KEY not in out and "wrong-" + "z" * 30 not in out and Q not in out  # no keys, no question text


def test_formatter_never_dumps_stack_traces():
    rec = logging.LogRecord("app", logging.ERROR, __file__, 1, "boom", None, (ValueError, ValueError("x"), None))
    out = json.loads(JsonFormatter().format(rec))
    assert out["exc_type"] == "ValueError" and "Traceback" not in json.dumps(out)


def test_metrics_render_prometheus_text():
    m = Metrics()
    m.inc("llm_calls_total", provider="groq", outcome="ok")
    m.observe("http_request_duration_seconds", 0.3, endpoint="/ask")
    text = m.render()
    assert "# TYPE llm_calls_total counter" in text and 'llm_calls_total{outcome="ok",provider="groq"} 1' in text
    assert 'http_request_duration_seconds_bucket{endpoint="/ask",le="0.5"} 1' in text and "_count" in text


def test_prompt_version_is_switched_and_rolled_back_by_one_variable(make_client):
    hashes = {}
    for version in ("policy-qa-v1", "policy-qa-v2-candidate", "policy-qa-v1"):
        b = make_client(PROMPT_VERSION=version).get("/health").json()
        assert b["prompt_version"] == version
        assert hashes.setdefault(version, b["prompt_hash"]) == b["prompt_hash"]
    assert len(set(hashes.values())) == 2
