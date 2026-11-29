"""Production-ready policy assistant API (FastAPI).

    GET  /health       liveness/readiness, version, prompt version, provider + circuit-breaker state (no auth, no secrets)
    POST /ask          answer a question (X-API-Key, rate limited)                      -> AskResponse
    POST /ask/stream   same, streamed as server-sent events (text/event-stream)        -> meta, token..., done | error
    GET  /metrics      Prometheus text metrics (X-API-Key unless METRICS_PUBLIC=true)
    GET  /docs         Swagger UI (Authorize with the X-API-Key header)

Request flow: request ID + trace context (middleware) -> API key -> per-client rate limit -> knowledge-base search
(tool timeout) -> versioned prompt -> provider chain (retries with backoff + jitter, circuit breakers, fallback) ->
citation validation -> response. Everything inside one overall request timeout. Failures map to clear HTTP errors;
when every provider fails the API returns 503 with the retrieved sources only - it never invents an answer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

import httpx
import telemetry as tm
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from opentelemetry import propagate
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import APP_VERSION, Settings
from .llm.errors import AllProvidersFailed, NonRetryableRequestError, ProviderError
from .llm.providers import ChaosConfig, LLMResult, MockProvider, OpenAICompatibleProvider, Usage
from .llm.resilience import STATE_VALUE, CircuitBreaker, RetryPolicy
from .llm.router import CallRecord, LLMRouter
from .observability import Metrics, request_id_var, setup_logging
from .prompts import prompt_hash
from .rag import NO_CONTEXT, RagAssistant, RetrievalTimeout
from .schemas import AskRequest, AskResponse, ErrorResponse, HealthResponse
from .security import API_KEY_HEADER, ApiError, Authenticator, Client, RateLimiter

log = logging.getLogger("app")
RID = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")
tm.PROJECT_NAME = "day18-production-ai-service"  # Phoenix project (Day 17 module, configured, not edited)


# --------------------------------------------------------------------------------------------- traced provider
class TracedProvider:
    """Wraps a provider: one LLM span per call attempt with model, tokens, cost, latency and status."""

    def __init__(self, inner, price_in: float | None, price_out: float | None, metrics: Metrics):
        self.inner, self.name, self.model = inner, inner.name, inner.model
        self.price_in, self.price_out, self.metrics = price_in, price_out, metrics

    def cost(self, u: Usage) -> float | None:
        if self.price_in is None or self.price_out is None:
            return None
        return (u.prompt_tokens * self.price_in + u.completion_tokens * self.price_out) / 1_000_000

    def account(self, u: Usage) -> None:
        self.metrics.inc("llm_tokens_total", u.prompt_tokens, provider=self.name, direction="input")
        self.metrics.inc("llm_tokens_total", u.completion_tokens, provider=self.name, direction="output")
        c = self.cost(u)
        if c is not None:
            self.metrics.inc("llm_cost_usd_total", c, provider=self.name)

    async def complete(self, messages: list[dict]) -> LLMResult:
        with tm.tracer().start_as_current_span(f"llm.chat {self.model}") as span:
            span.set_attribute("openinference.span.kind", tm.LLM)
            span.set_attribute("llm.provider", self.name)
            span.set_attribute("llm.model_name", self.model)
            try:
                r = await self.inner.complete(messages)
            except ProviderError as exc:
                span.set_attribute("error.kind", exc.kind)
                if exc.status:
                    span.set_attribute("http.status_code", exc.status)
                tm.mark_error(span, str(exc))
                raise
            c = self.cost(r.usage)
            from types import SimpleNamespace

            cost = SimpleNamespace(prompt_usd=0.0, completion_usd=0.0, total_usd=c) if c is not None else None
            span.set_attributes(
                tm.llm_attributes(
                    model=r.model,
                    provider=self.name,
                    invocation={"temperature": 0},
                    prompt_tokens=r.usage.prompt_tokens,
                    completion_tokens=r.usage.completion_tokens,
                    cost=cost,
                )
            )
            span.set_attribute("llm.latency_ms", round(r.latency_ms, 1))
            self.account(r.usage)
            return r

    def stream(self, messages: list[dict]):
        return self.inner.stream(messages)


# --------------------------------------------------------------------------------------------- service container
class Service:
    def __init__(
        self,
        settings: Settings,
        providers=None,
        rag: RagAssistant | None = None,
        clock=time.monotonic,
        sleep=asyncio.sleep,
        http_client: httpx.AsyncClient | None = None,
    ):
        self.settings, self.metrics, self.started = settings, Metrics(), time.time()
        self.auth = Authenticator(settings.service_api_keys)
        self.limiter = RateLimiter(settings.rate_limit_per_minute, settings.rate_limit_burst, clock)
        self.rag = rag or RagAssistant(settings.index_dir)
        import os

        chaos = ChaosConfig(None if settings.app_env == "production" else os.environ.get("CHAOS_FAIL_PROVIDERS"))
        self.http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm_timeout_s, connect=settings.llm_connect_timeout_s)
        )
        if providers is None:
            providers = []
            for p in settings.providers:
                inner = (
                    MockProvider(p.name, p.model, chaos)
                    if p.name == "mock"
                    else OpenAICompatibleProvider(
                        p.name, p.base_url, p.api_key.get_secret_value(), p.model, self.http, p.extra_body, chaos
                    )
                )
                providers.append(TracedProvider(inner, p.price_in, p.price_out, self.metrics))
        self.providers = providers
        self.breakers = {
            p.name: CircuitBreaker(
                p.name,
                settings.cb_failure_threshold,
                settings.cb_recovery_timeout_s,
                settings.cb_half_open_max_calls,
                clock,
                self._on_transition,
            )
            for p in providers
        }
        for name in self.breakers:
            self.metrics.set("circuit_breaker_state", 0, provider=name)
        self.router = LLMRouter(
            providers,
            self.breakers,
            RetryPolicy(
                settings.retry_max_attempts, settings.retry_base_delay_s, settings.retry_max_delay_s, settings.retry_after_cap_s
            ),
            self.metrics,
            sleep,
        )

    def _on_transition(self, name: str, old: str, new: str) -> None:
        self.metrics.set("circuit_breaker_state", STATE_VALUE[new], provider=name)
        self.metrics.inc("circuit_breaker_transitions_total", provider=name, to_state=new)
        level = logging.WARNING if new != "CLOSED" else logging.INFO
        log.log(
            level,
            "circuit_breaker_transition",
            extra={"event": "circuit_breaker_transition", "provider": name, "from_state": old, "to_state": new},
        )

    def cost_of(self, provider_name: str | None, usage: Usage) -> float | None:
        for p in self.providers:
            if p.name == provider_name and hasattr(p, "cost"):
                return p.cost(usage)
        return None


# --------------------------------------------------------------------------------------------- ASGI middleware
class RequestContextMiddleware:
    """Request ID, trace context, root span, access log and metrics for every request - including streamed bodies."""

    def __init__(self, app, service_getter):
        self.app, self.get_service = app, service_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        rid = headers.get("x-request-id", "")
        rid = rid if RID.match(rid) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = rid
        token = request_id_var.set(rid)
        status, t0 = {"code": 500}, time.perf_counter()
        endpoint = f"{scope['method']} {scope['path']}"
        ctx = propagate.extract(headers)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        with tm.tracer().start_as_current_span(endpoint, context=ctx) as span:
            span.set_attribute("openinference.span.kind", tm.CHAIN)
            span.set_attribute("http.request_id", rid)
            span.set_attribute("http.route", scope["path"])
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                dur = time.perf_counter() - t0
                span.set_attribute("http.status_code", status["code"])
                if status["code"] >= 500:
                    tm.mark_error(span, f"HTTP {status['code']}")
                svc = self.get_service()
                route = scope["path"] if scope["path"] in ("/ask", "/ask/stream", "/health", "/metrics") else "other"
                if svc:
                    svc.metrics.inc("http_requests_total", endpoint=route, status=str(status["code"]))
                    svc.metrics.observe("http_request_duration_seconds", dur, endpoint=route)
                if route != "/health":
                    log.info(
                        "request",
                        extra={
                            "event": "request",
                            "endpoint": endpoint,
                            "http_status": status["code"],
                            "duration_ms": round(dur * 1000, 1),
                            "client_id": scope.get("state", {}).get("client_id"),
                        },
                    )
                request_id_var.reset(token)


# --------------------------------------------------------------------------------------------- app factory
def create_app(settings: Settings | None = None, **service_kwargs) -> FastAPI:
    holder: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or Settings.from_env()
        setup_logging(s.log_level)
        tm.setup_tracing("production-ai-service", otlp_endpoint=s.otlp_endpoint or "")
        svc = Service(s, **service_kwargs)
        t0 = time.perf_counter()
        if not svc.rag.ready:
            await asyncio.to_thread(svc.rag.load)
        log.info(
            "startup",
            extra={
                "event": "startup",
                "version": APP_VERSION,
                "config": s.public_summary(),
                "index_chunks": svc.rag.chunk_count,
                "index_build_ms": round((time.perf_counter() - t0) * 1000),
            },
        )
        holder["svc"] = svc
        app.state.service = svc
        yield
        await svc.http.aclose()
        tm.flush()

    app = FastAPI(
        title="Brightlake Policy Assistant API",
        version=APP_VERSION,
        description="Day 18 production-ready AI service: the Day 12/13 policy RAG assistant behind authentication, "
        "rate limiting, timeouts, retries with backoff and jitter, provider fallback, circuit breakers, graceful "
        "degradation, structured logs, metrics and tracing. Authorize with your X-API-Key.",
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware, service_getter=lambda: holder.get("svc"))

    def svc_of(request: Request) -> Service:
        return request.app.state.service

    def error(request: Request, status: int, code: str, message: str, headers=None, degraded=None) -> JSONResponse:
        body = ErrorResponse(request_id=request.state.request_id, error={"code": code, "message": message}, degraded=degraded)
        return JSONResponse(body.model_dump(exclude_none=True), status_code=status, headers=headers)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        svc = svc_of(request)
        if exc.status == 429:
            svc.metrics.inc("rate_limited_total")
            log.warning("rate_limited", extra={"event": "rate_limited", "client_id": getattr(request.state, "client_id", None)})
        elif exc.status == 401:
            svc.metrics.inc("auth_failures_total", reason=exc.code)
            log.warning("auth_failed", extra={"event": "auth_failed", "reason": exc.code})
        return error(request, exc.status, exc.code, exc.message, exc.headers, exc.degraded)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        def where(loc):
            parts = [str(x) for x in loc[1:] if not isinstance(x, int)]
            return ".".join(parts) or "body"

        problems = "; ".join(f"{where(e['loc'])}: {e['msg']}" for e in exc.errors())
        return error(request, 422, "invalid_request", problems[:500])

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return error(request, exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # never leak a stack trace or internals
        log.error(
            "unhandled_error",
            extra={
                "event": "unhandled_error",
                "error_type": type(exc).__name__,
                "request_id": getattr(request.state, "request_id", "-"),
            },
        )
        return error(request, 500, "internal_error", "Unexpected server error. Quote the request_id when reporting it.")

    async def require_client(request: Request, api_key: str | None = Depends(API_KEY_HEADER)) -> Client:
        svc = svc_of(request)
        client = svc.auth.authenticate(api_key)
        request.state.client_id = client.client_id
        request.scope.setdefault("state", {})["client_id"] = client.client_id
        request.state.rate_headers = svc.limiter.check(client.client_id)
        return client

    # ------------------------------------------------------------------------------------------- endpoints
    @app.get("/health", response_model=HealthResponse, tags=["operations"])
    async def health(request: Request):
        svc = svc_of(request)
        states = {n: b.state for n, b in svc.breakers.items()}
        status = "starting" if not svc.rag.ready else ("degraded" if all(v == "OPEN" for v in states.values()) else "ok")
        configured = {p.name: (p.name == "mock" or p.api_key is not None) for p in svc.settings.providers}
        return HealthResponse(
            status=status,
            version=APP_VERSION,
            prompt_version=svc.settings.prompt_version,
            prompt_hash=prompt_hash(svc.settings.prompt_version),
            uptime_s=round(time.time() - svc.started, 1),
            knowledge_base={"ready": svc.rag.ready, "chunks": svc.rag.chunk_count, "retrieval": "hybrid (dense + BM25, RRF)"},
            providers=[
                {"name": p.name, "model": p.model, "configured": configured.get(p.name, True), "circuit_state": states[p.name]}
                for p in svc.providers
            ],
        )

    @app.get("/metrics", response_class=PlainTextResponse, tags=["operations"])
    async def metrics(request: Request, api_key: str | None = Depends(API_KEY_HEADER)):
        svc = svc_of(request)
        if not svc.settings.metrics_public:
            svc.auth.authenticate(api_key)
        return PlainTextResponse(svc.metrics.render(), media_type="text/plain; version=0.0.4")

    async def prepare(request: Request, body: AskRequest):
        """Shared part of /ask and /ask/stream: retrieval with the tool timeout."""
        svc = svc_of(request)
        if len(body.question) > svc.settings.max_question_chars:
            raise ApiError(422, "invalid_request", f"question is longer than {svc.settings.max_question_chars} characters")
        with tm.tracer().start_as_current_span("retrieval.search_kb hybrid") as span:
            span.set_attribute("openinference.span.kind", tm.RETRIEVER)
            span.set_attribute("input.length", len(body.question))
            try:
                retrieval = await svc.rag.retrieve(body.question, svc.settings.retrieval_timeout_s)
            except RetrievalTimeout as exc:
                svc.metrics.inc("timeouts_total", stage="retrieval")
                log.warning("timeout", extra={"event": "timeout", "stage": "retrieval"})
                tm.mark_error(span, "retrieval timeout")
                raise ApiError(504, "tool_timeout", "The knowledge-base search timed out. Please retry.") from exc
            span.set_attribute("retrieval.documents.count", len(retrieval.context))
            span.set_attribute("retrieval.answer_found_in_kb", retrieval.gate_passes)
            for i, c in enumerate(retrieval.context):
                span.set_attribute(f"retrieval.documents.{i}.document.id", c.chunk_id)
                span.set_attribute(f"retrieval.documents.{i}.document.score", round(c.similarity, 4))
        return retrieval

    def degraded_error(svc: Service, exc: AllProvidersFailed, retrieval) -> ApiError:
        svc.metrics.inc("degraded_responses_total", category=exc.category)
        log.error(
            "all_providers_failed",
            extra={
                "event": "all_providers_failed",
                "error_category": exc.category,
                "errors": [{"provider": e.provider, "kind": e.kind, "status": e.status} for e in exc.errors],
            },
        )
        return ApiError(
            503,
            "llm_unavailable",
            "The AI assistant is temporarily unavailable (all language-model providers failed). No answer was "
            "generated. The policy sections below matched your question; please retry later.",
            {"Retry-After": "30"},
            degraded={"mode": "sources_only", "sources": RagAssistant.sources(retrieval) if retrieval else []},
        )

    def reliability(rec: CallRecord) -> dict:
        path = [f["from"] for f in rec.fallbacks] + ([rec.provider] if rec.provider else [])
        return {"attempts": rec.attempts, "retries": len(rec.retries), "fallback_used": rec.fallback_used, "fallback_path": path}

    @app.post(
        "/ask",
        response_model=AskResponse,
        tags=["assistant"],
        responses={
            401: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            504: {"model": ErrorResponse},
        },
    )
    async def ask(body: AskRequest, request: Request, client: Client = Depends(require_client)):
        svc, t0, rec, retrieval = svc_of(request), time.perf_counter(), CallRecord(), None
        s = svc.settings
        try:
            async with asyncio.timeout(s.request_timeout_s):
                retrieval = await prepare(request, body)
                if not retrieval.gate_passes:
                    fin, result = NO_CONTEXT, None
                else:
                    result = await svc.router.complete(svc.rag.messages(body.question, retrieval, s.prompt_version), rec)
                    fin = svc.rag.finalise(result.text, retrieval)
        except TimeoutError:
            svc.metrics.inc("timeouts_total", stage="request")
            log.warning("timeout", extra={"event": "timeout", "stage": "request", "limit_s": s.request_timeout_s})
            raise ApiError(
                504, "request_timeout", f"The request took longer than {s.request_timeout_s:.0f}s and was stopped."
            ) from None
        except AllProvidersFailed as exc:
            raise degraded_error(svc, exc, retrieval) from None
        except NonRetryableRequestError as exc:
            log.error(
                "provider_rejected_request",
                extra={"event": "provider_rejected_request", "provider": exc.error.provider, "http_status": exc.error.status},
            )
            raise ApiError(502, "provider_rejected_request", "The language-model provider rejected the request.") from None
        usage = result.usage if result else Usage()
        cost = svc.cost_of(rec.provider, usage) if result else None
        resp = AskResponse(
            request_id=request.state.request_id,
            answer=fin.answer,
            status=fin.status,
            citations=fin.citations,
            sources=RagAssistant.sources(retrieval),
            provider=rec.provider,
            model=rec.model,
            prompt_version=s.prompt_version,
            usage={
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
            estimated_cost_usd=round(cost, 8) if cost is not None else None,
            reliability=reliability(rec),
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        log.info(
            "answer",
            extra={
                "event": "answer",
                "client_id": client.client_id,
                "status": fin.status,
                "provider": rec.provider,
                "model": rec.model,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "cost_usd": resp.estimated_cost_usd,
                "retries": len(rec.retries),
                "fallback_used": rec.fallback_used,
                "fallback_path": resp.reliability.fallback_path,
                "question_chars": len(body.question),
                "breakers": {n: b.state for n, b in svc.breakers.items()},
            },
        )
        return JSONResponse(resp.model_dump(), headers=request.state.rate_headers)

    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    @app.post(
        "/ask/stream",
        tags=["assistant"],
        response_class=StreamingResponse,
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": 'Server-sent events: `meta` once, then `token` events ({"text": ...}), '
                "then exactly one `done` (status, citations, usage, cost) or `error` ({code, message}).",
            },
            401: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            504: {"model": ErrorResponse},
        },
    )
    async def ask_stream(body: AskRequest, request: Request, client: Client = Depends(require_client)):
        svc, t0, rec, retrieval = svc_of(request), time.perf_counter(), CallRecord(), None
        s, rid = svc.settings, request.state.request_id
        try:  # everything that can fail BEFORE the first byte becomes a normal HTTP error
            async with asyncio.timeout(s.request_timeout_s):
                retrieval = await prepare(request, body)
                if retrieval.gate_passes:
                    first, rest = await svc.router.open_stream(svc.rag.messages(body.question, retrieval, s.prompt_version), rec)
        except TimeoutError:
            svc.metrics.inc("timeouts_total", stage="request")
            raise ApiError(504, "request_timeout", "No model output started within the request timeout.") from None
        except AllProvidersFailed as exc:
            raise degraded_error(svc, exc, retrieval) from None
        except NonRetryableRequestError:
            raise ApiError(502, "provider_rejected_request", "The language-model provider rejected the request.") from None

        meta = {
            "request_id": rid,
            "provider": rec.provider,
            "model": rec.model,
            "prompt_version": s.prompt_version,
            "sources": RagAssistant.sources(retrieval),
            "reliability": reliability(rec),
        }

        async def events():
            state = {"done": False}
            if not retrieval.gate_passes:
                yield sse("meta", meta)
                yield sse("token", {"text": NO_CONTEXT.answer})
                yield sse(
                    "done", {"status": "no_context", "citations": [], "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
                )
                return
            parts, usage = [], Usage()
            provider = next(p for p in svc.providers if p.name == rec.provider)
            with tm.tracer().start_as_current_span(f"llm.stream {rec.model}") as span:
                span.set_attribute("openinference.span.kind", tm.LLM)
                span.set_attribute("llm.provider", rec.provider)
                span.set_attribute("llm.model_name", rec.model)
                try:
                    yield sse("meta", meta)
                    chunk = first
                    deadline = time.monotonic() + s.request_timeout_s
                    while True:
                        if chunk.text:
                            parts.append(chunk.text)
                            yield sse("token", {"text": chunk.text})
                        if chunk.usage:
                            usage = chunk.usage
                        try:
                            remaining = max(0.1, min(s.stream_idle_timeout_s, deadline - time.monotonic()))
                            chunk = await asyncio.wait_for(rest.__anext__(), remaining)
                        except StopAsyncIteration:
                            break
                    fin = svc.rag.finalise("".join(parts), retrieval)
                    cost = svc.cost_of(rec.provider, usage)
                    provider.account(usage) if hasattr(provider, "account") else None
                    span.set_attribute("llm.token_count.prompt", usage.prompt_tokens)
                    span.set_attribute("llm.token_count.completion", usage.completion_tokens)
                    span.set_attribute("llm.token_count.total", usage.total_tokens)
                    if cost is not None:
                        span.set_attribute("llm.cost.total", cost)
                    state["done"] = True
                    yield sse(
                        "done",
                        {
                            "status": fin.status,
                            "citations": fin.citations,
                            "invalid_citations": fin.invalid_citations,
                            "usage": {
                                "prompt_tokens": usage.prompt_tokens,
                                "completion_tokens": usage.completion_tokens,
                                "total_tokens": usage.total_tokens,
                            },
                            "estimated_cost_usd": round(cost, 8) if cost is not None else None,
                            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                        },
                    )
                    log.info(
                        "stream_complete",
                        extra={
                            "event": "stream_complete",
                            "client_id": client.client_id,
                            "status": fin.status,
                            "provider": rec.provider,
                            "model": rec.model,
                            "prompt_tokens": usage.prompt_tokens,
                            "completion_tokens": usage.completion_tokens,
                            "cost_usd": cost,
                            "fallback_used": rec.fallback_used,
                            "retries": len(rec.retries),
                        },
                    )
                except TimeoutError:
                    svc.metrics.inc("timeouts_total", stage="stream")
                    log.warning("timeout", extra={"event": "timeout", "stage": "stream"})
                    tm.mark_error(span, "stream timeout")
                    state["done"] = True
                    yield sse(
                        "error",
                        {
                            "code": "stream_timeout",
                            "message": "The model stopped sending output. The answer is incomplete.",
                            "request_id": rid,
                        },
                    )
                except ProviderError as exc:
                    svc.breakers[exc.provider].record_failure(exc)
                    log.error(
                        "stream_provider_error",
                        extra={
                            "event": "stream_provider_error",
                            "provider": exc.provider,
                            "error_kind": exc.kind,
                            "http_status": exc.status,
                        },
                    )
                    tm.mark_error(span, str(exc))
                    state["done"] = True
                    yield sse(
                        "error",
                        {
                            "code": "llm_stream_failed",
                            "message": "The model failed while streaming; the answer is incomplete. Please retry.",
                            "request_id": rid,
                        },
                    )
                finally:
                    if not state["done"]:  # client went away (Starlette cancels the generator on http.disconnect)
                        svc.metrics.inc("stream_disconnects_total")
                        log.info("client_disconnected", extra={"event": "client_disconnected", "chunks_sent": len(parts)})
                        span.set_attribute("stream.client_disconnected", True)
                    aclose = getattr(rest, "aclose", None)
                    if aclose:
                        try:
                            await aclose()  # stop reading from the provider
                        except Exception:  # noqa: BLE001
                            pass

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", **request.state.rate_headers}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    return app


app = create_app()
