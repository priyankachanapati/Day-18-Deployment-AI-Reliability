"""Provider chain with retries, circuit breakers and controlled fallback.

complete(): for each provider in LLM_PROVIDERS order (each tried at most once per request - no loops):
    breaker OPEN                      -> skip (fallback event "circuit_open")
    call with retries (resilience.py) -> success: return, recording provider/model/attempts/fallback
    bad_request                       -> stop: NonRetryableRequestError (the same request would fail everywhere)
    other eligible failure            -> fallback event, try the next provider
    nothing left                      -> AllProvidersFailed (the API turns this into a graceful 503)

stream(): the same selection, but retries and fallback happen only until the first chunk has been produced. After
text has reached the client a failure ends the stream with an error event (switching provider mid-answer would
produce a mixed, duplicated answer).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

from .errors import AllProvidersFailed, NonRetryableRequestError, ProviderError
from .providers import LLMResult, StreamChunk
from .resilience import CircuitBreaker, RetryPolicy, call_with_retry

log = logging.getLogger("app.llm")


@dataclass
class CallRecord:
    """Everything that happened while serving one request (for the response, logs, metrics and spans)."""

    provider: str | None = None
    model: str | None = None
    attempts: int = 0
    retries: list[dict] = field(default_factory=list)
    fallbacks: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)

    @property
    def fallback_used(self) -> bool:
        return bool(self.fallbacks) and self.provider is not None


class LLMRouter:
    def __init__(
        self,
        providers: list,
        breakers: dict[str, CircuitBreaker],
        policy: RetryPolicy,
        metrics=None,
        sleep: Callable[[float], Awaitable] = asyncio.sleep,
    ):
        self.providers, self.breakers, self.policy, self.metrics, self._sleep = providers, breakers, policy, metrics, sleep

    def _on_retry(self, rec: CallRecord, provider: str):
        def cb(attempt: int, error: ProviderError, wait_s: float) -> None:
            rec.retries.append(
                {"provider": provider, "attempt": attempt, "kind": error.kind, "status": error.status, "wait_s": round(wait_s, 3)}
            )
            log.warning(
                "llm_retry",
                extra={
                    "event": "llm_retry",
                    "provider": provider,
                    "attempt": attempt,
                    "error_kind": error.kind,
                    "http_status": error.status,
                    "wait_s": round(wait_s, 3),
                },
            )
            if self.metrics:
                self.metrics.inc("llm_retries_total", provider=provider, kind=error.kind)

        return cb

    def _fallback(self, rec: CallRecord, provider: str, error: ProviderError, next_provider: str | None) -> None:
        rec.errors.append({"provider": provider, "kind": error.kind, "status": error.status})
        if next_provider is None:
            return
        rec.fallbacks.append({"from": provider, "to": next_provider, "reason": error.kind, "status": error.status})
        log.warning(
            "llm_fallback",
            extra={
                "event": "llm_fallback",
                "from_provider": provider,
                "to_provider": next_provider,
                "error_kind": error.kind,
                "http_status": error.status,
            },
        )
        if self.metrics:
            self.metrics.inc("llm_fallbacks_total", from_provider=provider, to_provider=next_provider, reason=error.kind)

    async def complete(self, messages: list[dict], rec: CallRecord) -> LLMResult:
        errors: list[ProviderError] = []
        for i, p in enumerate(self.providers):
            nxt = self.providers[i + 1].name if i + 1 < len(self.providers) else None
            breaker = self.breakers[p.name]
            calls = 0

            async def one_call(p=p):
                nonlocal calls
                calls += 1
                return await p.complete(messages)

            try:
                result = await call_with_retry(one_call, self.policy, breaker, self._on_retry(rec, p.name), self._sleep)
            except ProviderError as exc:
                rec.attempts += calls
                if self.metrics:
                    self.metrics.inc("llm_calls_total", provider=p.name, outcome=exc.kind)
                if not exc.fallback_eligible:
                    raise NonRetryableRequestError(exc) from None
                errors.append(exc)
                self._fallback(rec, p.name, exc, nxt)
                continue
            rec.attempts += calls
            rec.provider, rec.model = result.provider, result.model
            if self.metrics:
                self.metrics.inc("llm_calls_total", provider=p.name, outcome="ok")
            return result
        raise AllProvidersFailed(errors)

    async def open_stream(self, messages: list[dict], rec: CallRecord) -> tuple[StreamChunk, AsyncIterator[StreamChunk]]:
        """Select a provider and return (first chunk, rest of the stream). Fallback only before the first chunk."""
        errors: list[ProviderError] = []
        for i, p in enumerate(self.providers):
            nxt = self.providers[i + 1].name if i + 1 < len(self.providers) else None
            breaker = self.breakers[p.name]
            holder: dict = {}

            async def start(p=p, holder=holder):
                it = p.stream(messages).__aiter__()
                holder["iter"] = it
                first = await it.__anext__()  # HTTP errors surface here, before anything is sent to the client
                return first

            calls = 0

            async def counted(start=start):
                nonlocal calls
                calls += 1
                return await start()

            try:
                first = await call_with_retry(counted, self.policy, breaker, self._on_retry(rec, p.name), self._sleep)
            except StopAsyncIteration:
                first = StreamChunk()
            except ProviderError as exc:
                rec.attempts += calls
                if self.metrics:
                    self.metrics.inc("llm_calls_total", provider=p.name, outcome=exc.kind)
                if not exc.fallback_eligible:
                    raise NonRetryableRequestError(exc) from None
                errors.append(exc)
                self._fallback(rec, p.name, exc, nxt)
                continue
            rec.attempts += calls
            rec.provider, rec.model = p.name, p.model
            if self.metrics:
                self.metrics.inc("llm_calls_total", provider=p.name, outcome="ok")
            return first, holder["iter"]
        raise AllProvidersFailed(errors)
