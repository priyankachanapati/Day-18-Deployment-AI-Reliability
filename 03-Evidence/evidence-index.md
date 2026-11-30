# Day 18 – Evidence index

Captured by Claude Code: Terminal shots are one window (`screencapture -l`), cropped to remove the tab bar and empty background; browser shots are headless Chromium. `.txt` files hold the
exact output. **Live** = run at capture time; **saved** = stored result or remote status displayed, no model call. Files 10–16, 20, 40, 41 show release 1.0.0 (2026-11-29); the rest 1.0.1 (2026-11-30).

| # | Requirement (brief §10) | File | Shows | Live / saved |
|---|---|---|---|---|
| – | Architecture | 00-architecture-diagram.png | diagram (drawing, not a run) | – |
| 1 | Swagger UI | 01, 02, 03-swagger-* | overview; `/health` and `/ask` executed (throwaway key, container removed afterwards) | live, real model |
| 2 | Health check | 12-health-check.png | `/health` | live |
| 3 | Authenticated request | 13-authenticated-ask-live.png | full `/ask` response | live, real model |
| 4 | Streaming | 14, 14b | client view; raw SSE frames (end of stream visible, full text in .txt) | live, real model |
| 5 | Authentication failure | 15-authentication-failures.png | missing and invalid key -> 401 | live |
| 6 | Rate limit | 16-rate-limit-429.png | request 7 -> 429 (token refilled during the run, so 6 succeeded) | live, real model |
| 7–9 | Retry, fallback, breaker | 40 (1.0.0), 42 (1.0.1), 44 | injected Groq 503 -> retries -> real Gemini, CLOSED -> OPEN; 44 = full cycle, simulated | live; 44 simulated |
| 10 | Graceful degradation | 41-drill-graceful-degradation.png | both providers 503 -> HTTP 503, sources only | live, injected failures |
| 11 | Image build | 10-docker-image-build.png | build (cached layers) and image | live |
| 12–13 | Container, Compose | 11-docker-compose-startup.png | healthy, non-root, read-only, caps dropped | live |
| – | Clean clone | 20 (8c0ae31, 1.0.0), 22 (1.0.1) | fresh clone, `--no-cache` build, requests, cleanup | live, real model |
| 14 | GitHub Actions | 60-ci-main-green.png, 61-ci-deliberate-regression-red.png | remote runs via `gh` | saved (remote status) |
| – | Tests + lint | 21-pytest-full-suite.png | 79 passed, ruff clean | live |
| 15 | Evaluations | 30b (saved live run 1), 31 | official run; deterministic suite + gate 14/14 | 30b saved; 31 live |
| 16 | Observability | 50, 51, 52-phoenix-* | project, normal trace, retry -> fallback trace | live traces |
| – | Rollback | 43-rollback-drill.png | image, prompt, provider rollback, bad config refused | live, real model |
| 17 | Lifecycle | ../02-Documentation/learning-activities/llmops-lifecycle.png | diagram | – |

Disclosures
- The first capture of the live evaluation (30-live-evaluation-run.png) showed a local client key. It was never committed; all three client keys were rotated (old key -> 401) and 30b shows the saved
  results instead. `30-live-evaluation-run.txt` is the original run output and contains no key.
- 40 shows one useless backoff after the breaker opened (fixed in 1.0.1, see 42). 11 and 20 were captured with the 1.0.0 image.
- A first rollback drill run stopped at step 6 because the script treated the expected refusal as an error; script fixed, 43 is the complete run. 42 and 43 were recaptured in a larger window.
