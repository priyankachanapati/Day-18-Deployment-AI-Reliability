"""Shared test fixtures: scripted providers, a fake clock/sleep, one prebuilt knowledge-base index, app factory.
No test calls a real LLM provider or needs an API key."""

from __future__ import annotations

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.errors import ProviderError
from app.llm.providers import LLMResult, MockProvider, Usage
from app.main import create_app
from app.rag import RagAssistant

KEY = "test-key-" + "a" * 24
KEY2 = "test-key-" + "b" * 24
Q = "How many days of annual leave do full-time employees get?"

os.environ.pop("CHAOS_FAIL_PROVIDERS", None)
os.environ.pop("OTLP_ENDPOINT", None)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class FakeSleep:
    def __init__(self, clock: FakeClock | None = None):
        self.calls: list[float] = []
        self.clock = clock

    async def __call__(self, s: float) -> None:
        self.calls.append(s)
        if self.clock:
            self.clock.advance(s)


class ScriptedProvider:
    """Each call consumes the next outcome: "ok", "cite-bad", a ProviderError, ("slow", seconds) or ("stream-fail", n)."""

    def __init__(self, name: str, outcomes=None, model: str | None = None):
        self.name, self.model = name, model or f"{name}-model"
        self.outcomes = list(outcomes or ["ok"])
        self.calls = 0
        self.closed = 0
        self._mock = MockProvider(name, self.model)

    def _next(self):
        self.calls += 1
        return self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]

    async def complete(self, messages):
        o = self._next()
        if isinstance(o, ProviderError):
            raise o
        if isinstance(o, tuple) and o[0] == "slow":
            await asyncio.sleep(o[1])
        if o == "cite-bad":
            return LLMResult("Employees get 99 days. [Source: XX-999, Chunk: XX-999-CH01]", self.name, self.model, Usage(100, 10))
        r = await self._mock.complete(messages)
        r.provider, r.model, r.usage = self.name, self.model, Usage(1000, 50)
        return r

    def stream(self, messages):
        o = self._next()
        outer = self

        async def gen():
            try:
                if isinstance(o, ProviderError):
                    raise o
                if isinstance(o, tuple) and o[0] == "slow":
                    await asyncio.sleep(o[1])
                n = 0
                async for ch in outer._mock.stream(messages):
                    if isinstance(o, tuple) and o[0] == "stream-fail" and n >= o[1]:
                        raise ProviderError(outer.name, "server_error", "connection reset mid-stream", status=502)
                    if isinstance(o, tuple) and o[0] == "stall" and n >= o[1]:
                        await asyncio.sleep(3600)
                    n += 1
                    yield ch
            finally:
                outer.closed += 1

        return gen()


def err(provider: str, kind: str, status: int | None = None, retry_after: float | None = None) -> ProviderError:
    return ProviderError(provider, kind, f"simulated {kind}", status=status, retry_after_s=retry_after)


def make_settings(**over) -> Settings:
    env = {
        "SERVICE_API_KEYS": f"alice:{KEY},bob:{KEY2}",
        "LLM_PROVIDERS": "mock",
        "APP_ENV": "test",
        "RETRY_BASE_DELAY_S": "0.5",
        "RETRY_MAX_DELAY_S": "8",
        "RATE_LIMIT_PER_MINUTE": "600",
        "RATE_LIMIT_BURST": "100",
    }
    env.update({k: str(v) for k, v in over.items()})
    return Settings.from_env(env)


@pytest.fixture(scope="session")
def rag() -> RagAssistant:
    r = RagAssistant()
    r.load()
    return r


@pytest.fixture
def make_client(rag):
    """make_client(providers=[...], settings_overrides..., clock=..., sleep=...) -> TestClient (entered)."""
    opened = []

    def factory(providers=None, clock=None, sleep=None, **over):
        s = make_settings(**over)
        kwargs = {"rag": rag, "providers": providers or [ScriptedProvider("primary")], "sleep": sleep or FakeSleep()}
        if clock:
            kwargs["clock"] = clock
        c = TestClient(create_app(s, **kwargs))
        c.__enter__()
        opened.append(c)
        return c

    yield factory
    for c in opened:
        c.__exit__(None, None, None)


def auth(key: str = KEY) -> dict:
    return {"X-API-Key": key}


def sse_events(text: str) -> list[tuple[str, dict]]:
    import json

    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out
