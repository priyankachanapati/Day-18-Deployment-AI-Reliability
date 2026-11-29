"""Provider errors, classified once so retry, fallback and the circuit breaker share the same rules.

kind              typical cause                         retry?  fallback to next provider?  counts for breaker?
rate_limited      HTTP 429                              yes     yes                         yes
server_error      HTTP 500/502/503/504                  yes     yes                         yes
timeout           connect/read timeout                  yes     yes                         yes
connection        DNS/TCP/TLS failure                   yes     yes                         yes
auth              HTTP 401/403 (our provider key)       no      yes (provider-specific)     yes
not_found         HTTP 404 (model removed/renamed)      no      yes                         yes
bad_request       HTTP 400/422 (request content)        no      no  (same request fails     no
                                                                    everywhere: no loop)
circuit_open      breaker refused the call              no      yes                         -
"""

from __future__ import annotations

from dataclasses import dataclass

RETRYABLE = {"rate_limited", "server_error", "timeout", "connection"}
FALLBACK_ELIGIBLE = RETRYABLE | {"auth", "not_found", "circuit_open", "protocol"}
BREAKER_COUNTED = RETRYABLE | {"auth", "not_found", "protocol"}


@dataclass
class ProviderError(Exception):
    provider: str
    kind: str
    message: str
    status: int | None = None
    retry_after_s: float | None = None

    def __str__(self) -> str:  # never contains secrets: messages are built from status codes and short texts
        s = f" HTTP {self.status}" if self.status else ""
        return f"{self.provider}: {self.kind}{s}: {self.message}"

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE

    @property
    def fallback_eligible(self) -> bool:
        return self.kind in FALLBACK_ELIGIBLE


def kind_for_status(status: int) -> str:
    if status == 429:
        return "rate_limited"
    if status in (500, 502, 503, 504):
        return "server_error"
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "not_found"
    if 400 <= status < 500:
        return "bad_request"
    return "server_error"


class AllProvidersFailed(Exception):
    def __init__(self, errors: list[ProviderError]):
        self.errors = errors
        super().__init__("; ".join(str(e) for e in errors) or "no provider available")

    @property
    def category(self) -> str:
        kinds = {e.kind for e in self.errors}
        return kinds.pop() if len(kinds) == 1 else "mixed"


class NonRetryableRequestError(Exception):
    """The provider rejected the request itself (bad_request): no retry, no fallback."""

    def __init__(self, error: ProviderError):
        self.error = error
        super().__init__(str(error))
