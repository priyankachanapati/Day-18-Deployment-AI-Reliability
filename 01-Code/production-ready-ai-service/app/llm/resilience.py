"""Circuit breaker and retry policy.

CircuitBreaker (one per provider)
  CLOSED     calls pass; each counted failure increments a consecutive-failure counter; a success resets it.
             failure_threshold consecutive failures -> OPEN.
  OPEN       calls are refused immediately (no request reaches the unhealthy provider) until recovery_timeout_s has
             passed since the breaker opened -> HALF_OPEN.
  HALF_OPEN  at most half_open_max_calls trial calls are let through. A success -> CLOSED (counter reset);
             a failure -> OPEN again (a new recovery timeout starts). Further calls while the trial runs are refused.
  The clock is injectable so state transitions are tested without sleeping.

Retry policy (tenacity)
  Only ProviderError with a retryable kind (429, 5xx, timeout, connection) is retried; at most max_attempts calls.
  Wait before attempt n+1 = max(capped Retry-After, full-jitter backoff), where
      full-jitter backoff = uniform(0, min(max_delay, base * 2**(n-1)))           (exponential backoff + random jitter)
  and Retry-After is honoured up to retry_after_cap_s. Every retry is reported to a callback (logs, metrics, spans).
"""

from __future__ import annotations

import asyncio
import random
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from tenacity import AsyncRetrying, RetryCallState, retry_if_exception, stop_after_attempt

from .errors import BREAKER_COUNTED, ProviderError

CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"
STATE_VALUE = {CLOSED: 0, HALF_OPEN: 1, OPEN: 2}


class CircuitOpenError(ProviderError):
    def __init__(self, provider: str, retry_in_s: float):
        super().__init__(provider, "circuit_open", f"circuit breaker OPEN, next trial in {retry_in_s:.1f}s")


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout_s: float = 30.0,
        half_open_max_calls: int = 1,
        clock: Callable[[], float] = time.monotonic,
        on_transition: Callable[[str, str, str], None] | None = None,
    ):
        self.name = name
        self.failure_threshold, self.recovery_timeout_s = failure_threshold, recovery_timeout_s
        self.half_open_max_calls = half_open_max_calls
        self._clock, self._on_transition = clock, on_transition
        self._state, self._failures, self._opened_at, self._half_open_in_flight = CLOSED, 0, 0.0, 0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            self._maybe_half_open()
            return self._state

    @property
    def consecutive_failures(self) -> int:
        return self._failures

    def _set(self, new: str) -> None:
        old, self._state = self._state, new
        if old != new and self._on_transition:
            self._on_transition(self.name, old, new)

    def _maybe_half_open(self) -> None:
        if self._state == OPEN and self._clock() - self._opened_at >= self.recovery_timeout_s:
            self._half_open_in_flight = 0
            self._set(HALF_OPEN)

    def before_call(self) -> None:
        """Raise CircuitOpenError if the call must not reach the provider."""
        with self._lock:
            self._maybe_half_open()
            if self._state == OPEN:
                raise CircuitOpenError(self.name, self.recovery_timeout_s - (self._clock() - self._opened_at))
            if self._state == HALF_OPEN:
                if self._half_open_in_flight >= self.half_open_max_calls:
                    raise CircuitOpenError(self.name, 0.0)
                self._half_open_in_flight += 1

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            if self._state == HALF_OPEN:
                self._half_open_in_flight = 0
            self._set(CLOSED)

    def record_aborted(self) -> None:
        """The call ended without a verdict (cancelled by the request timeout, empty stream). A HALF_OPEN trial that
        never finished must not keep its slot - the breaker would stay HALF_OPEN and refuse every later call - so it
        goes back to OPEN and tries again after the recovery timeout. In CLOSED state nothing is counted."""
        with self._lock:
            if self._state == HALF_OPEN:
                self._opened_at = self._clock()
                self._half_open_in_flight = 0
                self._set(OPEN)

    def record_failure(self, error: ProviderError) -> None:
        if error.kind not in BREAKER_COUNTED:  # e.g. bad_request is the caller's fault, not provider health
            with self._lock:
                if self._state == HALF_OPEN:
                    self._half_open_in_flight = max(0, self._half_open_in_flight - 1)
            return
        with self._lock:
            self._failures += 1
            if self._state == HALF_OPEN or self._failures >= self.failure_threshold:
                self._opened_at = self._clock()
                self._half_open_in_flight = 0
                self._set(OPEN)


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 8.0
    retry_after_cap_s: float = 20.0
    rng: random.Random | None = None

    def backoff(self, attempt: int) -> float:
        """Full-jitter exponential backoff for the wait after `attempt` (1-based) failed."""
        cap = min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
        return (self.rng or random).uniform(0, cap)

    def wait_for(self, attempt: int, error: BaseException | None) -> float:
        delay = self.backoff(attempt)
        ra = getattr(error, "retry_after_s", None)
        if ra is not None:
            delay = max(delay, min(ra, self.retry_after_cap_s))
        return delay


async def call_with_retry(
    fn: Callable[[], Awaitable],
    policy: RetryPolicy,
    breaker: CircuitBreaker | None = None,
    on_retry: Callable[[int, ProviderError, float], None] | None = None,
    sleep: Callable[[float], Awaitable] = asyncio.sleep,
):
    """Run fn with the breaker check before every attempt and retries for transient ProviderErrors."""

    async def attempt():
        if breaker:
            breaker.before_call()  # CircuitOpenError is not retryable -> stops immediately
        try:
            result = await fn()
        except ProviderError as exc:
            if breaker:
                breaker.record_failure(exc)
            raise
        except BaseException:  # cancellation (request timeout), StopAsyncIteration (empty stream), unexpected errors
            if breaker:
                breaker.record_aborted()
            raise
        if breaker:
            breaker.record_success()
        return result

    def wait(rs: RetryCallState) -> float:
        return policy.wait_for(rs.attempt_number, rs.outcome.exception() if rs.outcome else None)

    def before_sleep(rs: RetryCallState) -> None:
        if on_retry:
            on_retry(rs.attempt_number, rs.outcome.exception(), rs.next_action.sleep if rs.next_action else 0.0)

    retrying = AsyncRetrying(
        stop=stop_after_attempt(policy.max_attempts),
        wait=wait,
        # no point waiting and retrying once this failure has opened the breaker: fall back immediately
        retry=retry_if_exception(
            lambda e: isinstance(e, ProviderError) and e.retryable and not (breaker and breaker.state == OPEN)
        ),
        before_sleep=before_sleep,
        sleep=sleep,
        reraise=True,
    )
    return await retrying(attempt)
