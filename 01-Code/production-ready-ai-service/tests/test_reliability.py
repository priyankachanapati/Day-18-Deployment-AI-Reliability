"""Reliability controls: retries (backoff + jitter + Retry-After), fallback, circuit breaker, graceful degradation,
timeouts, rate limiting and a chaos test with random provider HTTP 500s. Fake clock/sleep: no real waiting."""

from __future__ import annotations

import asyncio
import random

import pytest

from app.llm.errors import ProviderError
from app.llm.resilience import CLOSED, HALF_OPEN, OPEN, CircuitBreaker, RetryPolicy, call_with_retry
from tests.conftest import KEY, KEY2, FakeClock, FakeSleep, Q, ScriptedProvider, auth, err

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ------------------------------------------------------------------------------------------- backoff + jitter
def test_backoff_is_exponential_and_capped_with_full_jitter():
    p = RetryPolicy(max_attempts=6, base_delay_s=0.5, max_delay_s=4.0, rng=random.Random(1))
    caps = [0.5, 1.0, 2.0, 4.0, 4.0]  # base * 2**(n-1), capped at max_delay
    for attempt, cap in enumerate(caps, start=1):
        samples = [p.backoff(attempt) for _ in range(200)]
        assert 0 <= min(samples) and max(samples) <= cap  # full jitter: uniform(0, cap)
        assert max(samples) > 0.8 * cap  # the range is actually used


def test_jitter_spreads_retries_of_simultaneous_clients():
    waits = {round(RetryPolicy(rng=random.Random(seed)).backoff(3), 4) for seed in range(20)}
    assert len(waits) == 20  # 20 clients failing together would not retry in lock-step


def test_retry_after_is_honoured_and_capped():
    p = RetryPolicy(base_delay_s=0.5, max_delay_s=8, retry_after_cap_s=20, rng=random.Random(0))
    assert p.wait_for(1, err("x", "rate_limited", 429, retry_after=7.0)) >= 7.0
    assert p.wait_for(1, err("x", "rate_limited", 429, retry_after=500.0)) <= 20.0


def test_parse_retry_after_seconds_and_http_date():
    from email.utils import formatdate

    from app.llm.providers import parse_retry_after

    assert parse_retry_after("12") == 12.0 and parse_retry_after(None) is None and parse_retry_after("soon") is None
    assert 29 <= parse_retry_after(formatdate(1_000_030, usegmt=True), now=1_000_000) <= 30


# ------------------------------------------------------------------------------------------- retries
async def test_http_429_is_retried_then_succeeds():
    p = ScriptedProvider("groq", [err("groq", "rate_limited", 429, retry_after=2.0), "ok"])
    sleep, seen = FakeSleep(), []
    r = await call_with_retry(
        lambda: p.complete([{"role": "user", "content": "x"}]),
        RetryPolicy(max_attempts=3),
        None,
        lambda a, e, w: seen.append((a, e.status, w)),
        sleep,
    )
    assert r.text and p.calls == 2 and seen[0][:2] == (1, 429) and sleep.calls[0] >= 2.0  # waited at least Retry-After


async def test_http_500_is_retried_and_exhaustion_reraises():
    p = ScriptedProvider("groq", [err("groq", "server_error", 500)])
    sleep = FakeSleep()
    with pytest.raises(ProviderError) as ei:
        await call_with_retry(
            lambda: p.complete([]), RetryPolicy(max_attempts=3, base_delay_s=1, max_delay_s=8), None, None, sleep
        )
    assert ei.value.status == 500 and p.calls == 3 and len(sleep.calls) == 2  # 3 attempts = 2 waits, then give up


@pytest.mark.parametrize("kind,status", [("bad_request", 400), ("auth", 401), ("not_found", 404)])
async def test_non_retryable_errors_are_not_retried(kind, status):
    p = ScriptedProvider("groq", [err("groq", kind, status)])
    with pytest.raises(ProviderError):
        await call_with_retry(lambda: p.complete([]), RetryPolicy(max_attempts=5), None, None, FakeSleep())
    assert p.calls == 1


def test_retries_are_visible_in_the_response_logs_and_metrics(make_client, capsys):
    p = ScriptedProvider("groq", [err("groq", "rate_limited", 429), err("groq", "server_error", 503), "ok"])
    c = make_client([p])
    b = c.post("/ask", json={"question": Q}, headers=auth()).json()
    assert b["status"] == "answered" and b["reliability"]["attempts"] == 3 and b["reliability"]["retries"] == 2
    out = capsys.readouterr().out
    assert out.count('"event": "llm_retry"') == 2 and '"http_status": 429' in out
    assert 'llm_retries_total{kind="rate_limited",provider="groq"} 1' in c.get("/metrics", headers=auth()).text


# ------------------------------------------------------------------------------------------- fallback
def test_fallback_to_secondary_provider_after_retries_are_exhausted(make_client):
    primary = ScriptedProvider("groq", [err("groq", "server_error", 500)])
    secondary = ScriptedProvider("gemini", ["ok"])
    b = make_client([primary, secondary], RETRY_MAX_ATTEMPTS=3).post("/ask", json={"question": Q}, headers=auth()).json()
    assert b["status"] == "answered" and b["provider"] == "gemini" and primary.calls == 3 and secondary.calls == 1
    assert b["reliability"]["fallback_used"] and b["reliability"]["fallback_path"] == ["groq", "gemini"]


def test_auth_error_at_provider_falls_back_without_retrying(make_client):
    primary, secondary = ScriptedProvider("groq", [err("groq", "auth", 401)]), ScriptedProvider("gemini")
    b = make_client([primary, secondary]).post("/ask", json={"question": Q}, headers=auth()).json()
    assert b["provider"] == "gemini" and primary.calls == 1


def test_bad_request_stops_the_chain_no_fallback_loop(make_client):
    primary, secondary = ScriptedProvider("groq", [err("groq", "bad_request", 400)]), ScriptedProvider("gemini")
    r = make_client([primary, secondary]).post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 502 and r.json()["error"]["code"] == "provider_rejected_request"
    assert primary.calls == 1 and secondary.calls == 0


def test_each_provider_is_tried_at_most_once_per_request(make_client):
    a, b_ = ScriptedProvider("groq", [err("groq", "timeout")]), ScriptedProvider("gemini", [err("gemini", "server_error", 503)])
    make_client([a, b_], RETRY_MAX_ATTEMPTS=2).post("/ask", json={"question": Q}, headers=auth())
    assert a.calls == 2 and b_.calls == 2  # max_attempts each, no second round


# ------------------------------------------------------------------------------------------- circuit breaker
def test_circuit_breaker_closed_open_half_open_closed():
    clock, transitions = FakeClock(), []
    cb = CircuitBreaker(
        "groq", failure_threshold=3, recovery_timeout_s=30, clock=clock, on_transition=lambda n, a, b: transitions.append((a, b))
    )
    e = err("groq", "server_error", 500)
    for _ in range(2):
        cb.before_call()
        cb.record_failure(e)
    assert cb.state == CLOSED
    cb.before_call()
    cb.record_failure(e)
    assert cb.state == OPEN
    with pytest.raises(ProviderError) as ei:
        cb.before_call()
    assert ei.value.kind == "circuit_open"
    clock.advance(29.9)
    assert cb.state == OPEN
    clock.advance(0.2)
    assert cb.state == HALF_OPEN
    cb.before_call()  # the single trial call
    with pytest.raises(ProviderError):
        cb.before_call()  # concurrent calls are refused while the trial runs
    cb.record_success()
    assert cb.state == CLOSED and cb.consecutive_failures == 0
    assert transitions == [(CLOSED, OPEN), (OPEN, HALF_OPEN), (HALF_OPEN, CLOSED)]


def test_failed_trial_reopens_the_breaker():
    clock = FakeClock()
    cb = CircuitBreaker("groq", failure_threshold=1, recovery_timeout_s=10, clock=clock)
    cb.record_failure(err("groq", "timeout"))
    clock.advance(10)
    assert cb.state == HALF_OPEN
    cb.before_call()
    cb.record_failure(err("groq", "timeout"))
    assert cb.state == OPEN
    clock.advance(9)
    assert cb.state == OPEN  # a new recovery timeout started


def test_client_errors_do_not_trip_the_breaker():
    cb = CircuitBreaker("groq", failure_threshold=1)
    cb.record_failure(err("groq", "bad_request", 400))
    assert cb.state == CLOSED


def test_open_breaker_stops_requests_reaching_the_unhealthy_provider(make_client):
    clock = FakeClock()
    primary, secondary = ScriptedProvider("groq", [err("groq", "server_error", 500)]), ScriptedProvider("gemini")
    c = make_client(
        [primary, secondary],
        clock=clock,
        sleep=FakeSleep(clock),
        RETRY_MAX_ATTEMPTS=1,
        CB_FAILURE_THRESHOLD=2,
        CB_RECOVERY_TIMEOUT_S=30,
    )
    for _ in range(2):
        c.post("/ask", json={"question": Q}, headers=auth())
    assert c.get("/health").json()["providers"][0]["circuit_state"] == "OPEN"
    calls = primary.calls
    for _ in range(3):
        b = c.post("/ask", json={"question": Q}, headers=auth()).json()
        assert b["provider"] == "gemini"
    assert primary.calls == calls  # OPEN: no request reached the failing provider
    clock.advance(31)
    primary.outcomes = ["ok"]
    b = c.post("/ask", json={"question": Q}, headers=auth()).json()
    assert b["provider"] == "groq" and c.get("/health").json()["providers"][0]["circuit_state"] == "CLOSED"
    m = c.get("/metrics", headers=auth()).text
    assert 'circuit_breaker_transitions_total{provider="groq",to_state="OPEN"} 1' in m


# ------------------------------------------------------------------------------------------- graceful degradation
def test_all_providers_down_returns_503_with_sources_only(make_client, capsys):
    a, b_ = (
        ScriptedProvider("groq", [err("groq", "server_error", 500)]),
        ScriptedProvider("gemini", [err("gemini", "rate_limited", 429)]),
    )
    r = make_client([a, b_]).post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 503 and r.headers["retry-after"] == "30"
    body = r.json()
    assert body["error"]["code"] == "llm_unavailable" and "No answer was generated" in body["error"]["message"]
    assert body["degraded"]["mode"] == "sources_only" and body["degraded"]["sources"][0]["policy_id"] == "HR-001"
    assert "answer" not in body and body["request_id"] == r.headers["x-request-id"]
    assert "Traceback" not in r.text and KEY not in r.text
    assert '"event": "all_providers_failed"' in capsys.readouterr().out


def test_health_reports_degraded_when_every_breaker_is_open(make_client):
    a = ScriptedProvider("groq", [err("groq", "server_error", 500)])
    c = make_client([a], RETRY_MAX_ATTEMPTS=1, CB_FAILURE_THRESHOLD=1)
    c.post("/ask", json={"question": Q}, headers=auth())
    assert c.get("/health").json()["status"] == "degraded"


# ------------------------------------------------------------------------------------------- timeouts
def test_slow_provider_hits_the_overall_request_timeout(make_client):
    slow = ScriptedProvider("groq", [("slow", 5.0)])
    r = make_client([slow], REQUEST_TIMEOUT_S=0.6, RETRIEVAL_TIMEOUT_S=0.5).post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 504 and r.json()["error"]["code"] == "request_timeout"


def test_slow_knowledge_base_search_hits_the_tool_timeout(make_client, monkeypatch):
    c = make_client(RETRIEVAL_TIMEOUT_S=0.2, REQUEST_TIMEOUT_S=5)
    rag = c.app.state.service.rag
    orig = rag.pipeline.retrieve

    def slow(q):
        import time

        time.sleep(0.6)
        return orig(q)

    monkeypatch.setattr(rag.pipeline, "retrieve", slow)
    r = c.post("/ask", json={"question": Q}, headers=auth())
    assert r.status_code == 504 and r.json()["error"]["code"] == "tool_timeout"
    assert 'timeouts_total{stage="retrieval"} 1' in c.get("/metrics", headers=auth()).text


async def test_provider_http_timeout_is_classified_and_retryable():
    import httpx

    from app.llm.providers import OpenAICompatibleProvider

    def handler(request):
        raise httpx.ReadTimeout("read timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        p = OpenAICompatibleProvider("groq", "https://example.invalid/v1", "gsk_" + "x" * 40, "m", client)
        with pytest.raises(ProviderError) as ei:
            await p.complete([{"role": "user", "content": "hi"}])
    assert ei.value.kind == "timeout" and ei.value.retryable


# ------------------------------------------------------------------------------------------- rate limiting
def test_rate_limit_per_client_with_429_retry_after_and_refill(make_client):
    clock = FakeClock()
    c = make_client(clock=clock, RATE_LIMIT_PER_MINUTE=6, RATE_LIMIT_BURST=2)
    ok = [c.post("/ask", json={"question": Q}, headers=auth()).status_code for _ in range(2)]
    r = c.post("/ask", json={"question": Q}, headers=auth())
    assert ok == [200, 200] and r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    assert r.headers["retry-after"] == "10" and r.headers["x-ratelimit-remaining"] == "0"
    assert c.post("/ask", json={"question": Q}, headers=auth(KEY2)).status_code == 200  # other client unaffected
    clock.advance(10)
    assert c.post("/ask", json={"question": Q}, headers=auth()).status_code == 200  # refilled
    assert "rate_limited_total 1" in c.get("/metrics", headers=auth(KEY2)).text


def test_forwarded_headers_cannot_reset_the_rate_limit(make_client):
    c = make_client(clock=FakeClock(), RATE_LIMIT_PER_MINUTE=1, RATE_LIMIT_BURST=1)
    assert c.post("/ask", json={"question": Q}, headers=auth()).status_code == 200
    spoof = {**auth(), "X-Forwarded-For": "203.0.113.9", "X-Real-IP": "198.51.100.1"}
    assert c.post("/ask", json={"question": Q}, headers=spoof).status_code == 429


def test_rate_limit_applies_to_streaming_too(make_client):
    c = make_client(clock=FakeClock(), RATE_LIMIT_PER_MINUTE=1, RATE_LIMIT_BURST=1)
    assert c.post("/ask", json={"question": Q}, headers=auth()).status_code == 200
    assert c.post("/ask/stream", json={"question": Q}, headers=auth()).status_code == 429


# ------------------------------------------------------------------------------------------- chaos
def test_chaos_random_provider_500s_never_crash_the_service(make_client):
    rng = random.Random(42)
    outcomes = [err("groq", "server_error", 500) if rng.random() < 0.6 else "ok" for _ in range(200)]
    primary, secondary = ScriptedProvider("groq", outcomes + ["ok"]), ScriptedProvider("gemini", ["ok"])
    c = make_client([primary, secondary], RETRY_MAX_ATTEMPTS=2, CB_FAILURE_THRESHOLD=4, CB_RECOVERY_TIMEOUT_S=0.05)
    statuses, providers = [], []
    for _ in range(40):
        r = c.post("/ask", json={"question": Q}, headers=auth())
        statuses.append(r.status_code)
        providers.append(r.json().get("provider"))
    assert set(statuses) == {200}  # 60% primary 500s, every request still answered (retry or fallback)
    assert "gemini" in providers and "groq" in providers
    m = c.get("/metrics", headers=auth()).text
    assert "llm_fallbacks_total" in m and "llm_retries_total" in m


def test_chaos_fault_injection_env_makes_a_provider_fail(monkeypatch):
    from app.llm.providers import ChaosConfig, MockProvider

    chaos = ChaosConfig("groq:500,gemini:429")
    with pytest.raises(ProviderError) as ei:
        asyncio.run(MockProvider("groq", chaos=chaos).complete([{"role": "user", "content": "x"}]))
    assert ei.value.status == 500 and ei.value.kind == "server_error"
    assert ChaosConfig("gemini:429").fail == {"gemini": 429}


# ------------------------------------------------------------------------------------------- regressions (1.0.1)
async def test_cancelled_half_open_trial_does_not_block_the_provider_forever():
    """1.0.0 bug: a trial cancelled by the request timeout kept its slot, so the breaker stayed HALF_OPEN and refused
    every later call."""
    clock = FakeClock()
    b = CircuitBreaker("groq", failure_threshold=1, recovery_timeout_s=30, half_open_max_calls=1, clock=clock)
    b.record_failure(ProviderError("groq", "server_error", "x", 500))
    clock.t += 31

    async def hangs():
        await asyncio.sleep(60)

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(call_with_retry(hangs, RetryPolicy(1), b), 0.02)
    assert b.state == OPEN  # the unfinished trial counts as not recovered ...
    clock.t += 31

    async def ok():
        return "ok"

    assert await call_with_retry(ok, RetryPolicy(1), b) == "ok" and b.state == CLOSED  # ... and recovery still works


async def test_no_backoff_wait_after_the_breaker_opened():
    clock, waits, calls = FakeClock(), [], 0
    b = CircuitBreaker("groq", failure_threshold=2, recovery_timeout_s=30, half_open_max_calls=1, clock=clock)

    async def failing():
        nonlocal calls
        calls += 1
        raise ProviderError("groq", "server_error", "x", 503)

    with pytest.raises(ProviderError):
        await call_with_retry(failing, RetryPolicy(5), b, on_retry=lambda a, e, w: waits.append(w), sleep=FakeSleep(clock))
    assert calls == 2 and len(waits) == 1 and b.state == OPEN  # opened on call 2: no further wait, no further call
