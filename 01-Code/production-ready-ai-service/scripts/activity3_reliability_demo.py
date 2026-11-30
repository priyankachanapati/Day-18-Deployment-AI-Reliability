"""Activity 3 practical output: every reliability control, on the service's real modules with SIMULATED provider failures.

    .venv/bin/python scripts/activity3_reliability_demo.py      (no API key, no network, fake clock: no real waiting)

1 simulated HTTP 429 -> retry with Retry-After   2 exponential backoff + jitter   3 chaos: HTTP 500s -> fallback
4 circuit breaker CLOSED -> OPEN -> HALF_OPEN -> CLOSED   5 per-user rate limit
"""

import asyncio
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "vendor" / "rag"), str(ROOT / "vendor" / "day17")]

from app.llm.errors import AllProvidersFailed, ProviderError  # noqa: E402
from app.llm.providers import LLMResult, Usage  # noqa: E402
from app.llm.resilience import CircuitBreaker, RetryPolicy, call_with_retry  # noqa: E402
from app.llm.router import CallRecord, LLMRouter  # noqa: E402
from app.security import ApiError, RateLimiter  # noqa: E402


class Clock:
    t = 0.0

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.t += s


class Provider:
    def __init__(self, name, fail):
        self.name, self.model, self.fail, self.calls = name, f"{name}-model", fail, 0

    async def complete(self, messages):
        self.calls += 1
        e = self.fail(self.calls)
        if e:
            raise e
        return LLMResult("ok", self.name, self.model, Usage(10, 2))


def err(name, kind, status, retry_after=None):
    return ProviderError(name, kind, "simulated", status, retry_after)


def show_retry(a, e, w):
    print(f"   retry log: attempt {a} failed with HTTP {e.status} ({e.kind}) -> wait {w:.2f}s")


async def main():
    clock, policy = Clock(), RetryPolicy(3, 0.5, 8.0, 20.0, random.Random(18))
    print("== 1. simulated HTTP 429 with Retry-After: 2, then success")
    p = Provider("groq", lambda n: err("groq", "rate_limited", 429, 2.0) if n == 1 else None)
    r = await call_with_retry(lambda: p.complete([]), policy, None, show_retry, clock.sleep)
    print(f"   result: {r.text!r} after {p.calls} calls, simulated wait {clock.t:.2f}s (>= Retry-After)")

    print("== 2. exponential backoff with full jitter: wait = random(0, min(max_delay, base * 2^(attempt-1)))")
    for a in range(1, 6):
        print(f"   attempt {a}: cap {min(8.0, 0.5 * 2 ** (a - 1)):.1f}s, five clients wait {[round(policy.backoff(a), 2) for _ in range(5)]}")

    print("== 3. chaos: primary returns HTTP 500 with probability 0.5, 200 requests, secondary healthy")
    rng = random.Random(500)
    g, m = Provider("groq", lambda n: err("groq", "server_error", 500) if rng.random() < 0.5 else None), Provider("gemini", lambda n: None)
    br = {x.name: CircuitBreaker(x.name, 5, 30, 1, clock) for x in (g, m)}
    router, served, failed, retries = LLMRouter([g, m], br, policy, None, clock.sleep), {"groq": 0, "gemini": 0}, 0, 0
    import logging

    logging.disable(logging.CRITICAL)
    for _ in range(200):
        rec = CallRecord()
        clock.t += 1
        try:
            served[(await router.complete([], rec)).provider] += 1
        except AllProvidersFailed:
            failed += 1
        retries += len(rec.retries)
    print(f"   200 requests: served {served}, failed {failed}, retries {retries}, primary calls {g.calls}")

    print("== 4. circuit breaker (threshold 3, recovery 30 s)")
    c = CircuitBreaker("groq", 3, 30, 1, clock, lambda n, o, s: print(f"   t={clock.t:7.1f}s  {n}: {o} -> {s}"))
    down = True
    q = Provider("groq", lambda n: err("groq", "server_error", 500) if down else None)
    one = RetryPolicy(1)
    for _ in range(5):
        try:
            await call_with_retry(lambda: q.complete([]), one, c)
        except ProviderError as e:
            print(f"   t={clock.t:7.1f}s  request -> {e.kind}; provider calls so far {q.calls}")
    clock.t += 31
    down = False
    await call_with_retry(lambda: q.complete([]), one, c)
    print(f"   provider recovered: state {c.state}, provider calls {q.calls}")

    print("== 5. per-user rate limit (burst 3, 60/min)")
    lim = RateLimiter(60, 3, clock)
    for user in ("alice", "alice", "alice", "alice", "bob"):
        try:
            print(f"   {user}: allowed, remaining {lim.check(user)['X-RateLimit-Remaining']}")
        except ApiError as e:
            print(f"   {user}: HTTP {e.status} {e.code}, Retry-After {e.headers['Retry-After']}s")


asyncio.run(main())
