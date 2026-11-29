"""API-key authentication and per-client rate limiting.

Authentication
  Clients send `X-API-Key: <key>`. Keys come from SERVICE_API_KEYS ("client_id:key,..."); the service keeps only their
  SHA-256 digests in memory and compares digests in constant time. Missing key -> 401 (code missing_api_key);
  unknown key -> 401 (code invalid_api_key); both carry `WWW-Authenticate: ApiKey`. Keys are never logged - logs carry
  the client_id only.

Rate limiting
  Token bucket per authenticated client_id (RATE_LIMIT_BURST tokens, refilled at RATE_LIMIT_PER_MINUTE / 60 per s).
  The identity is the API key's client_id, never an IP or a forwarded header, so it cannot be spoofed with
  X-Forwarded-For. Over the limit -> 429 with Retry-After and X-RateLimit-* headers.
  Storage is in-process memory: correct for one Uvicorn worker / one container (the documented deployment). Several
  replicas would each enforce the limit separately; a shared store (e.g. Redis) is needed there - see RUNBOOK.md.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from dataclasses import dataclass

from fastapi import Request
from fastapi.security import APIKeyHeader

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False, description="Client API key (see SERVICE_API_KEYS).")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None, degraded: dict | None = None):
        self.status, self.code, self.message, self.headers, self.degraded = status, code, message, headers or {}, degraded
        super().__init__(message)


@dataclass(frozen=True)
class Client:
    client_id: str


def _digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


class Authenticator:
    def __init__(self, keys: dict):  # client_id -> SecretStr
        self._digests = [(cid, _digest(k.get_secret_value())) for cid, k in keys.items()]

    def authenticate(self, presented: str | None) -> Client:
        if not presented:
            raise ApiError(
                401, "missing_api_key", "Missing API key: send it in the X-API-Key header.", {"WWW-Authenticate": "ApiKey"}
            )
        d = _digest(presented)
        match = None
        for cid, known in self._digests:  # compare against every key (no early exit -> no timing signal)
            if hmac.compare_digest(d, known):
                match = cid
        if match is None:
            raise ApiError(401, "invalid_api_key", "Invalid API key.", {"WWW-Authenticate": "ApiKey"})
        return Client(match)


class RateLimiter:
    def __init__(self, per_minute: int, burst: int, clock=time.monotonic):
        self.rate = per_minute / 60.0
        self.burst = burst
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # client -> (tokens, last refill time)
        self._lock = threading.Lock()

    def check(self, client_id: str) -> dict:
        """Consume one token or raise 429. Returns rate-limit headers for the response."""
        with self._lock:
            now = self._clock()
            tokens, last = self._buckets.get(client_id, (float(self.burst), now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens < 1.0:
                retry = math.ceil((1.0 - tokens) / self.rate)
                self._buckets[client_id] = (tokens, now)
                raise ApiError(
                    429,
                    "rate_limited",
                    f"Rate limit exceeded for this API key. Retry in {retry}s.",
                    {"Retry-After": str(retry), "X-RateLimit-Limit": str(self.burst), "X-RateLimit-Remaining": "0"},
                )
            tokens -= 1.0
            self._buckets[client_id] = (tokens, now)
            return {"X-RateLimit-Limit": str(self.burst), "X-RateLimit-Remaining": str(int(tokens))}


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")
