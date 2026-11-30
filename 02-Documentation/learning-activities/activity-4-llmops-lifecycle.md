# Activity 4 – LLMOps Lifecycle Mapping (capstone AI application)
Video: https://www.youtube.com/watch?v=cvPEiPt7HXo (first 12 minutes). **Video viewing: pending, the learner watches it.**

![LLMOps lifecycle](llmops-lifecycle.png)

Status: **in place** = exists in this repository; **planned** = proposed for the capstone, not built.

| Stage | Tool | Process | Owner / role | Status |
|---|---|---|---|---|
| 1 Data | Markdown policies, Chroma + BM25 index, SHA-256 manifests | Change policy → review → rebuild index → retrieval hit@4 ≥ 0.90 | Data / knowledge owner | in place (6 policies, 22 chunks) |
| 2 Prompt and model versions | `app/prompts.py`, `PROMPT_VERSION`, `GROQ_MODEL`, Git, `uv.lock` | New version = new name + hash; never edit a released prompt | AI engineer | in place |
| 3 Evaluation | pytest, `evals/run_evals.py`, `evals/gate.py`, pre-registered thresholds | Deterministic gate on every push; frozen live run before release | AI engineer; QA reviews labels | in place |
| 4 Deployment | Docker, Compose, GitHub Actions, RUNBOOK | CI green → versioned image → Compose → health check → rollback ready | Platform / DevOps engineer | in place locally; registry and cloud planned |
| 5 Monitoring | JSON logs, `/metrics`, OpenTelemetry → Phoenix | Watch errors, latency, cost, fallbacks; alert → runbook | On-call / SRE | signals in place; alert manager planned |
| 6 Feedback | thumbs up/down + reason, `request_id`, review queue | Weekly triage of bad answers → new eval cases, KB fixes | Product owner + support lead | planned |

The loop closes when reviewed feedback becomes new data (stage 1) and new evaluation cases (stage 3).
