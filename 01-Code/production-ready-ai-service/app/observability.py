"""Structured logging, request correlation, metrics and tracing.

Logs     one JSON object per line on stdout (container-friendly): timestamp, level, logger, message/event, request_id
         (from a contextvar set by the middleware) and event fields (endpoint, status, duration, provider, model,
         tokens, cost, retries, fallbacks, breaker state, error category ...). A redaction filter masks anything that
         looks like a key (gsk_..., AIza..., AQ...., sk-..., Bearer ..., X-API-Key values) as a last line of defence; the
         code never passes keys, prompts or answers to the logger in the first place (questions are logged only as
         their length).
Metrics  in-process counters and a latency histogram, exposed in Prometheus text format at GET /metrics.
Tracing  OpenTelemetry via the Day 17 telemetry module (vendor/day17/telemetry.py, unchanged): spans for the request,
         retrieval, every LLM call (model, tokens, cost) with retry/fallback/breaker attributes; exported over OTLP
         to Arize Phoenix when OTLP_ENDPOINT is set. Incoming W3C `traceparent` headers are honoured.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import threading
import time
from collections import defaultdict

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

SECRET_PATTERNS = [
    re.compile(r"(gsk_|AIza|AQ\.|sk-)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(x-api-key[\"']?\s*[:=]\s*[\"']?)[^\s\"',]{8,}"),
]
STD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


def redact(text: str) -> str:
    for pat in SECRET_PATTERNS:
        text = pat.sub(lambda m: (m.group(1) if m.lastindex else "") + "<redacted>", text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
        }
        for k, v in record.__dict__.items():
            if k not in STD_ATTRS and k not in out and not k.startswith("_"):
                out[k] = v
        if record.exc_info:
            out["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None  # no stack in logs by default
        return redact(json.dumps(out, default=str))


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpcore", "uvicorn.access", "chromadb", "opentelemetry"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ----------------------------------------------------------------------------------------------------- metrics
LATENCY_BUCKETS = (0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 21, 34, 60)


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.counters: dict[tuple, float] = defaultdict(float)
        self.gauges: dict[tuple, float] = {}
        self.hist: dict[tuple, list] = {}
        self.help = {
            "http_requests_total": "HTTP requests by endpoint and status",
            "llm_calls_total": "Provider calls (after retries) by provider and outcome",
            "llm_retries_total": "Retries of transient provider failures",
            "llm_fallbacks_total": "Fallbacks to the next provider",
            "circuit_breaker_state": "0=CLOSED 1=HALF_OPEN 2=OPEN",
            "circuit_breaker_transitions_total": "Circuit breaker state changes",
            "rate_limited_total": "Requests rejected with HTTP 429",
            "auth_failures_total": "Requests rejected with HTTP 401",
            "timeouts_total": "Timeouts by stage",
            "degraded_responses_total": "503 responses after all providers failed",
            "llm_tokens_total": "Tokens by provider and direction",
            "llm_cost_usd_total": "Estimated cost (list price) by provider",
            "stream_disconnects_total": "Streams closed by the client before completion",
            "http_request_duration_seconds": "Request latency",
        }

    @staticmethod
    def _key(name, labels):
        return (name, tuple(sorted(labels.items())))

    def inc(self, name: str, value: float = 1.0, **labels) -> None:
        with self._lock:
            self.counters[self._key(name, labels)] += value

    def set(self, name: str, value: float, **labels) -> None:
        with self._lock:
            self.gauges[self._key(name, labels)] = value

    def observe(self, name: str, seconds: float, **labels) -> None:
        with self._lock:
            h = self.hist.setdefault(self._key(name, labels), [[0] * len(LATENCY_BUCKETS), 0.0, 0])
            for i, b in enumerate(LATENCY_BUCKETS):
                if seconds <= b:
                    h[0][i] += 1
            h[1] += seconds
            h[2] += 1

    def get(self, name: str, **labels) -> float:
        return self.counters.get(self._key(name, labels), 0.0)

    def render(self) -> str:
        def lbl(pairs, extra=()):
            items = list(pairs) + list(extra)
            return "{" + ",".join(f'{k}="{v}"' for k, v in items) + "}" if items else ""

        lines, seen = [], set()
        with self._lock:
            for kind, store in (("counter", self.counters), ("gauge", self.gauges)):
                for (name, labels), v in sorted(store.items()):
                    if name not in seen:
                        lines += [f"# HELP {name} {self.help.get(name, name)}", f"# TYPE {name} {kind}"]
                        seen.add(name)
                    lines.append(f"{name}{lbl(labels)} {v:g}")
            for (name, labels), (buckets, total, count) in sorted(self.hist.items()):
                if name not in seen:
                    lines += [f"# HELP {name} {self.help.get(name, name)}", f"# TYPE {name} histogram"]
                    seen.add(name)
                for b, c in zip(LATENCY_BUCKETS, buckets, strict=True):
                    lines.append(f"{name}_bucket{lbl(labels, [('le', b)])} {c}")
                lines.append(f"{name}_bucket{lbl(labels, [('le', '+Inf')])} {count}")
                lines.append(f"{name}_sum{lbl(labels)} {total:.6f}")
                lines.append(f"{name}_count{lbl(labels)} {count}")
        return "\n".join(lines) + "\n"
