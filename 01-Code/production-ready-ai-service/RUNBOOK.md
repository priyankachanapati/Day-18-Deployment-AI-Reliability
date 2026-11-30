# Runbook - Production AI Service

Owner: service on-call. Thresholds below are **initial operational thresholds**, not measured production SLOs: the only
measurements so far are 30 live questions and local drills (see README).

## 1. Startup
1. `bash scripts/setup_env.sh` (or copy `.env.example`); never commit `.env`.
2. `docker compose build` then `docker compose up -d`.
3. Verify: `docker compose ps` shows `healthy`; `curl localhost:8000/health` -> `status: ok`, expected `version` and `prompt_version`,
   all breakers `CLOSED`; `python scripts/client.py ask "How long is the probation period?"` -> `answered`.
4. Invalid configuration: the container exits; read the reason with `docker compose logs api | grep -i config`.

## 2. Dashboards and signals
- Metrics: `python scripts/client.py metrics`. Logs: `docker compose logs api --no-log-prefix | grep '"event": "llm_fallback"'`.
- One request: take `request_id` from the response, grep it in the logs; in Phoenix filter `http.request_id`.

## 3. Alerts (initial thresholds)

| Alert | Signal | Warning | Critical | First action |
|---|---|---|---|---|
| Error rate | `http_requests_total{status=~"5.."}` / all, 5 min | > 2 % | > 5 % | 4.1 |
| HTTP 429 spike | `rate_limited_total` / requests, 5 min | > 10 % | > 30 % | 4.3 |
| Provider 5xx | `llm_retries_total{kind="server_error"}`, 5 min | > 5 | > 20 | 4.1 |
| p95 latency | `http_request_duration_seconds` for `/ask`, 10 min | > 10 s | > 15 s (eval gate limit) | 4.4 |
| Cost per request | `llm_cost_usd_total` / answered requests, 1 h | > $0.0005 (about 2.4x measured) | > $0.002 (eval gate limit) | 4.7 |
| Breaker open | `circuit_breaker_state == 2` | 1 provider > 1 min | all providers | 4.1 / 4.2 |
| Repeated fallbacks | `llm_fallbacks_total`, 10 min | > 5 % of requests | > 25 % | 4.1 |
| Health failing | Docker HEALTHCHECK / `GET /health` | 1 failure | 3 in a row | 4.5 |
| Degraded answers | `degraded_responses_total` | any | > 5 in 5 min | 4.2 |

## 4. Incident response
1. **Primary provider outage** - symptoms: `llm_fallback` logs, groq breaker OPEN, answers from Gemini. Confirm on the provider status page. No
   user action needed while the fallback works; if it lasts, put Gemini first (5.4). Recovery is automatic (HALF_OPEN trial every 30 s).
2. **Secondary (or both) outage** - symptoms: `all_providers_failed`, HTTP 503 `llm_unavailable` with sources only. Announce degraded mode,
   check keys (401 from the provider = `auth` kind) and quota, then wait for the breakers or add a provider.
3. **Rate-limit exhaustion** - *ours* (`rate_limited`, `client_id` in the log): contact the client or raise `RATE_LIMIT_*`. *Provider's* (`llm_retry` with
   HTTP 429): retries and fallback absorb it; check the daily quota, reduce traffic or upgrade the tier.
4. **Increased latency** - compare retrieval and LLM spans in Phoenix; look for `llm_retry` waits (the p95 of live run 1 came from Groq 429
   waits). Lower `RETRY_MAX_ATTEMPTS` or `LLM_TIMEOUT_S` so the fallback starts earlier.
5. **Container crash / restart loop** - `docker compose ps -a`, `docker inspect -f '{{.State.ExitCode}} {{.State.OOMKilled}}' production-ai-service-api-1`,
   logs. Exit 137 + OOMKilled: raise `mem_limit`. Configuration error: fix `.env`. Otherwise roll back (5.2).
6. **Authentication failures** - client 401: `auth_failed` reason `missing_api_key` or `invalid_api_key`; verify the client's key entry. Many invalid keys from
   unknown callers: possible guessing, restrict network access. Provider 401: rotate the provider key (section 6).
7. **Unexpected cost increase** - check tokens per request (`llm_tokens_total`), prompt version (`/health`), clients by `client_id` in `answer` logs; roll back
   the last prompt/model change (5.3 / 5.4); lower that client's access by removing its key.

8. **Many withheld answers** (`status: rejected_invalid_citations` in `answer` logs) - reproduce with `/ask/stream` and read the tokens; check for a new citation format from the model
   (the cause of release 1.0.2) or a prompt/model change; roll that back (5.3 / 5.4).

Every incident: note time, `request_id`s, versions from `/health`, actions; write a short post-incident note.

## 5. Rollback (exercised by `scripts/rollback_drill.sh`, evidence 43)
1. **Application**: `git checkout <known-good commit or tag>`, then `docker compose up -d --build`. Prefer 5.2 when the image still exists.
2. **Docker image**: `IMAGE=production-ai-service:1.0.1 docker compose up -d --no-build`. Keep the last two images; never re-tag a released version.
3. **Prompt**: prompts are versioned in `app/prompts.py`. Put `PROMPT_VERSION=policy-qa-v1` in `release.env`, `docker compose up -d`. `policy-qa-v2-candidate` is not
   evaluated and exists only for this procedure.
4. **Model / provider**: `GROQ_MODEL=`, `GEMINI_MODEL=`, `LLM_PROVIDERS=gemini,groq` in `release.env`, `docker compose up -d`.
5. **Verify recovery**: `/health` shows the expected version, prompt hash (`policy-qa-v1` = `ba836e8bc516`) and models; one authenticated `/ask` is `answered`; breakers CLOSED;
   error rate back to normal for 10 min. Then re-run the evaluation gate before rolling forward again.

Known-good set: image 1.0.2 (1.0.1 withholds some correct answers, 1.0.0 also has a half-open defect: use them only for short rollbacks), prompt `policy-qa-v1`, Groq `openai/gpt-oss-120b`, Gemini `gemini-2.5-flash`.

## 6. Security
- **Secrets**: only in `.env` (mode 600, git- and docker-ignored). Never put a key on a command line that is echoed or captured. Rotation: replace the value in `.env`,
  `docker compose up -d --force-recreate`, check the old key gets 401, revoke provider keys at the provider. (Done for the client keys on 2026-11-30 after one appeared in a local,
  unpublished screenshot.)
- **Authentication**: `X-API-Key`, at least 24 characters, SHA-256 digests in memory, constant-time comparison, one key per client.
- **Rate limiting**: per client; single process only. Several replicas need Redis or a gateway limit.
- **Logs**: no prompts, answers or keys; redaction is the last line of defence; no stack traces to clients.
- **Container**: non-root, read-only root, all capabilities dropped, no-new-privileges, memory limit, no secrets in the image. Put TLS in front (reverse proxy) before any
  non-local use.
- **Dependencies**: locked in `uv.lock`, installed with `uv sync --frozen`; update on purpose, run the full CI, scan the image (not automated yet).
- **Errors**: fixed messages + `request_id`; details only in logs.
