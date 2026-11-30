# Activity 3 – Reliability Engineering
Video: https://www.youtube.com/watch?v=VWKD7LS39uk (first 15 minutes). **Video viewing: pending, the learner watches it.** Notes come from the implementation.

**Key points**
- Retry only what can succeed later (429, 5xx, timeouts). Retrying 400/401 only wastes time.
- Backoff spaces retries; jitter stops many clients retrying at the same moment.
- A breaker stops hitting a sick provider; HALF_OPEN tests recovery with one call. Fallback keeps users served meanwhile.
- If everything fails, degrade honestly: 503 with sources, no invented answer.

| Practical output | Simulated (`scripts/activity3_reliability_demo.py`, evidence 44) | Real service | Tests |
|---|---|---|---|
| Backoff + jitter | section 2 | 40, 42 | test_reliability.py |
| HTTP 429 + retry log | section 1 | 14 real Groq 429 retries in live run 1 (30b) | yes |
| Fallback | section 3 | 40, 42 (Groq 503 injected → real Gemini) | yes |
| Circuit breaker | section 4 (full cycle) | 40, 42 (CLOSED → OPEN) | yes |
| Per-user rate limit | section 5 | 16 | yes |
| Chaos HTTP 500 | section 3: 200 requests, 50 % failures, 0 failed requests | – | yes |

**Finding:** reviewing the 1.0.0 code after the drills exposed a half-open slot leak; fixed in 1.0.1 with a regression test.
**Exercise for the learner:** set the demo's breaker threshold to 10 and explain why primary calls rise.
