"""LLM providers behind one interface: `complete(messages)` and `stream(messages)`.

* OpenAICompatibleProvider - Groq and Gemini both expose an OpenAI-compatible /chat/completions API, so one client
  handles both (same request/response shape, same streaming format). httpx gives full control over timeouts, status
  codes and the Retry-After header. HTTP errors are classified into ProviderError kinds (errors.py).
* MockProvider - deterministic, extractive: answers with the first sentence of the first retrieved excerpt and its
  citation. Used by CI and the Docker smoke test (no API key). Refused when APP_ENV=production.
* Fault injection (CHAOS_FAIL_PROVIDERS="groq:500,gemini:429", disabled in production) makes a provider fail with the
  given HTTP status before any network call - used to demonstrate retry, fallback, the circuit breaker and graceful
  degradation against the real service.
"""

from __future__ import annotations

import email.utils
import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from .errors import ProviderError, kind_for_status


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    usage: Usage = field(default_factory=Usage)
    latency_ms: float = 0.0
    finish_reason: str | None = None


@dataclass
class StreamChunk:
    text: str = ""
    usage: Usage | None = None
    finish_reason: str | None = None


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    """Retry-After is either delay-seconds or an HTTP-date (RFC 9110 10.2.3)."""
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"\d+(\.\d+)?", value):
        return float(value)
    try:
        dt = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    return max(0.0, dt.timestamp() - (now if now is not None else time.time()))


def _short(text: str, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", text or "")
    text = re.sub(r"(gsk_|AIza|AQ\.|sk-)[A-Za-z0-9_\-]{8,}", "<redacted>", text)  # never echo a key back
    text = re.sub(r"org_[A-Za-z0-9]{6,}", "org_<redacted>", text)
    return text[:n]


class ChaosConfig:
    """CHAOS_FAIL_PROVIDERS="groq:500,gemini:429" -> those providers fail with that status (testing only)."""

    def __init__(self, spec: str | None):
        self.fail: dict[str, int] = {}
        for part in filter(None, (p.strip() for p in (spec or "").split(","))):
            name, _, status = part.partition(":")
            self.fail[name.strip().lower()] = int(status or 500)

    def check(self, provider: str) -> None:
        status = self.fail.get(provider)
        if status is not None:
            raise ProviderError(
                provider,
                kind_for_status(status),
                "fault injected (CHAOS_FAIL_PROVIDERS)",
                status=status,
                retry_after_s=1.0 if status == 429 else None,
            )


class OpenAICompatibleProvider:
    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.AsyncClient,
        extra_body: dict | None = None,
        chaos: ChaosConfig | None = None,
    ):
        self.name, self.model = name, model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        self._client = client
        self._extra = dict(extra_body or {})
        self._chaos = chaos or ChaosConfig(None)

    def _body(self, messages: list[dict], stream: bool) -> dict:
        body = {"model": self.model, "messages": messages, "temperature": 0, **self._extra}
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return body

    def _error_from_response(self, r: httpx.Response, body_text: str) -> ProviderError:
        msg = ""
        try:
            msg = json.loads(body_text).get("error", {}).get("message", "")
        except (ValueError, AttributeError):
            msg = body_text
        return ProviderError(
            self.name,
            kind_for_status(r.status_code),
            _short(msg) or r.reason_phrase,
            status=r.status_code,
            retry_after_s=parse_retry_after(r.headers.get("retry-after")),
        )

    def _transport_error(self, exc: Exception) -> ProviderError:
        if isinstance(exc, httpx.TimeoutException):
            return ProviderError(self.name, "timeout", type(exc).__name__)
        return ProviderError(self.name, "connection", type(exc).__name__)

    async def complete(self, messages: list[dict]) -> LLMResult:
        self._chaos.check(self.name)
        t0 = time.perf_counter()
        try:
            r = await self._client.post(self._url, headers=self._headers, json=self._body(messages, stream=False))
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from None
        if r.status_code >= 400:
            raise self._error_from_response(r, r.text)
        try:
            data = r.json()
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
            u = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError):
            raise ProviderError(self.name, "protocol", "unexpected response shape", status=r.status_code) from None
        return LLMResult(
            text=text,
            provider=self.name,
            model=data.get("model", self.model),
            usage=Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)),
            latency_ms=(time.perf_counter() - t0) * 1000,
            finish_reason=choice.get("finish_reason"),
        )

    async def stream(self, messages: list[dict]) -> AsyncIterator[StreamChunk]:
        """Server-sent events from the provider -> StreamChunk objects. HTTP errors are raised before the first chunk."""
        self._chaos.check(self.name)
        try:
            async with self._client.stream("POST", self._url, headers=self._headers, json=self._body(messages, True)) as r:
                if r.status_code >= 400:
                    raise self._error_from_response(r, (await r.aread()).decode("utf-8", "replace"))
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        data = json.loads(payload)
                    except ValueError:
                        raise ProviderError(self.name, "protocol", "malformed stream event") from None
                    u = data.get("usage") or (data.get("x_groq") or {}).get("usage")
                    usage = Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)) if u else None
                    for choice in data.get("choices") or []:
                        delta = (choice.get("delta") or {}).get("content") or ""
                        if delta or choice.get("finish_reason"):
                            yield StreamChunk(text=delta, finish_reason=choice.get("finish_reason"))
                    if usage:
                        yield StreamChunk(usage=usage)
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from None


EXCERPT = re.compile(
    r"\[Excerpt \d+\] policy_id: (?P<pid>\S+) \| chunk_id: (?P<cid>\S+) \|[^\n]*\n(?P<text>.+?)(?:\n\n---|\n</context>)", re.S
)


class MockProvider:
    """Deterministic extractive answers for CI and the Docker smoke test (never used in production)."""

    def __init__(self, name: str = "mock", model: str = "mock-extractive-v1", chaos: ChaosConfig | None = None):
        self.name, self.model = name, model
        self._chaos = chaos or ChaosConfig(None)

    def _answer(self, messages: list[dict]) -> str:
        from src.generation import REFUSAL_MESSAGE

        m = EXCERPT.search(messages[-1]["content"])
        if not m:
            return REFUSAL_MESSAGE
        body = re.sub(r"^#+ .*$", "", m["text"], flags=re.M)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if len(s.strip()) > 20]
        first = sentences[0].rstrip(".") if sentences else body.strip()[:200]
        return f"{first}. [Source: {m['pid']}, Chunk: {m['cid']}]"

    async def complete(self, messages: list[dict]) -> LLMResult:
        self._chaos.check(self.name)
        text = self._answer(messages)
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.model,
            usage=Usage(sum(len(x["content"]) // 4 for x in messages), len(text) // 4),
            latency_ms=1.0,
            finish_reason="stop",
        )

    async def stream(self, messages: list[dict]) -> AsyncIterator[StreamChunk]:
        self._chaos.check(self.name)
        text = self._answer(messages)
        for word in re.findall(r"\S+\s*", text):
            yield StreamChunk(text=word)
        yield StreamChunk(finish_reason="stop", usage=Usage(sum(len(x["content"]) // 4 for x in messages), len(text) // 4))
