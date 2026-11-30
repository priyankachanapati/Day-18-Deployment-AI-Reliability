# Production-Ready AI Service (Day 18, AI10)

FastAPI service around the existing Day 12/13 policy RAG assistant (hybrid retrieval, cited answers), hardened for
operation: API keys, rate limits, timeouts, retries, provider fallback, circuit breakers, graceful degradation, SSE
streaming, structured logs, metrics, traces, Docker, CI quality gates. Release **1.0.2**. Deployment verified **locally**
(Docker Compose on Colima); there is no cloud deployment.

## Quick start (clean clone)

```bash
git clone https://github.com/priyankachanapati/Day-18-Deployment-AI-Reliability.git
cd Day-18-Deployment-AI-Reliability/01-Code/production-ready-ai-service
bash scripts/setup_env.sh                 # hidden key entry, generates client keys -> .env (git-ignored)
docker compose up -d --build              # image production-ai-service:1.0.2 on http://localhost:8000
curl localhost:8000/health
```

`ENV_FILE=/abs/path/.env docker compose up -d --build` uses a `.env` stored elsewhere. `scripts/clean_clone_check.sh`
runs this whole sequence from a fresh GitHub clone with `--no-cache`.

## Endpoints

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /health` | none | status, version, prompt version + hash, index size, provider and breaker state; no secrets |
| `POST /ask` | `X-API-Key` | `{"question": "..."}` -> answer, status, citations, sources, provider, usage, cost, reliability, latency |
| `POST /ask/stream` | `X-API-Key` | server-sent events (below) |
| `GET /metrics` | `X-API-Key` (or `METRICS_PUBLIC=true`) | Prometheus text |
| `GET /docs` | none | Swagger UI (Authorize with the key) |

Errors: 401 missing/invalid key, 422 invalid input, 429 rate limit (`Retry-After`), 502 provider rejected the request,
503 all providers failed (sources only, never an invented answer), 504 timeout. Every error has a `request_id`.

**Streaming protocol** (`text/event-stream`): `meta` once, then `token` events (`{"text"}`), then exactly one `done`
(status, citations, usage, cost) or `error`. Failures before the first token are normal HTTP errors and may fall back to the
second provider; after the first token the stream ends with `error`, and the provider is never switched mid-answer. A client
disconnect closes the provider stream. Citations can only be checked at the end: clients must treat tokens as provisional
until `done.status == "answered"`.

## Reliability design

| Control | Implementation | Default (env variable) |
|---|---|---|
| Timeouts | connect / provider call / KB search / whole request / stream idle | 5 / 20 / 5 / 45 / 20 s |
| Retry | Tenacity, full-jitter exponential backoff, `Retry-After` honoured up to a cap, only 429, 5xx, timeout, connection | 3 attempts, base 0.5 s, max 8 s, cap 20 s |
| Fallback | Groq `openai/gpt-oss-120b` -> Gemini `gemini-2.5-flash`, each provider at most once per request | `LLM_PROVIDERS=groq,gemini` |
| Circuit breaker | per provider CLOSED / OPEN / HALF_OPEN | 5 failures, 30 s, 1 trial |
| Rate limit | token bucket per authenticated client (never IP / forwarded headers) | 20/min, burst 5 |
| Degradation | 503 `sources_only` + request id + `Retry-After` | - |

**Release 1.0.1** fixed three defects found by code review after the 1.0.0 drills: a half-open trial cancelled by the request
timeout kept its slot (provider refused forever); one useless backoff after the breaker opened; newer Google keys (`AQ.`) were
not covered by log redaction. Regression tests fail on 1.0.0 and pass on 1.0.1.

**Release 1.0.2** fixed correct answers being withheld: gpt-oss-120b sometimes writes citations in full-width brackets `【...】`, which the reused Day 12 parser
does not accept. The service normalises the bracket shape only; chunk ids are still checked. Same question, 8 calls: 3/8 answered before (1.0.1), 8/8 after. The
live evaluation had not shown this (citation validity 1.0 on 30 questions). Streamed tokens still show the model's original brackets.

## Configuration

All variables are in `.env.example`; they are validated at startup and an invalid value stops the service with a clear list of
problems. Optional non-secret overrides (prompt/model/provider order) go in `release.env` (see RUNBOOK section 5).
`APP_ENV=production` disables the mock provider and fault injection.

## Tests and evaluations (no API key)

```bash
uv sync --frozen --python 3.12
uv run ruff check . && uv run ruff format --check app tests evals
uv run pytest -q                                                   # 60 functions = 81 test cases
uv run python -m evals.run_evals --mode deterministic --out results/ci/evals
uv run python -m evals.gate --deterministic results/ci/evals --live results/evals/live-run-1
uv run python scripts/activity3_reliability_demo.py                # simulated failures, fake clock
bash scripts/container_smoke.sh production-ai-service:1.0.2        # 13 container checks, mock provider
```

**Thresholds** (`evals/thresholds.json`, SHA-256 pre-registered before the live run): retrieval hit@4 >= 0.90, citation
validity 1.0 and 16/16 scenarios in CI (deterministic, so no tolerance); live answer correctness >= 0.80 and refusal >= 0.80
(below the 27/30 of the Day 16 baseline, to allow for run-to-run variation on only 30 questions; the values were hashed before the run, this explanation was written up after it), citation validity >= 0.90, no 5xx, p95 <= 15 s, cost <= $0.002.

**Official live run 1** (release 1.0.0, frozen, re-scored in CI): answers 21/25 (0.84), refusals 5/5, citation validity 1.0,
0 5xx, p50 1063 ms, p95 6012 ms, $0.000206 per request, 14 real Groq 429 retries, 0 fallbacks. Failures: RAG-01 (relevant chunk not
retrieved, refused), RAG-07 (answer omits that ports are blocked), RAG-12 (partial: "submitted after the 30-day deadline" without
the expected "late submission" wording), RAG-20 (two-part question, HR e-mail not retrieved). Nothing was re-scored.

## Observability

JSON logs with `request_id` (no prompts, answers or keys), `/metrics`, and OpenTelemetry traces through the Day 17 telemetry
module (unchanged) to Arize Phoenix: set `OTLP_ENDPOINT=host.docker.internal:4317`, run `phoenix serve`, open
http://localhost:6006, project `day18-production-ai-service`. An incoming W3C `traceparent` is honoured.

## Limitations

- Rate limiter, breakers and metrics are in-process: correct for one worker and one container; scaling out needs a shared store.
- Local deployment only; one live evaluation run of 30 questions on a free tier; Gemini cost is not estimated unless prices are set.
- Injected drills use the fault-injection switch, not real outages. Real 429 retries did occur in the live run.
- A timed-out KB search thread finishes in the background. Health-check and FastAPI framework spans add noise in Phoenix.
