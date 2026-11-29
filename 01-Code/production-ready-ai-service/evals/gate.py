"""CI quality gate: evaluation thresholds -> exit code 1 on any violation.

    python -m evals.gate --deterministic results/evals/ci [--live results/evals/live-run-1]

deterministic  the suite just run in CI (scripted providers): RAG retrieval hit@4, citation validity, scenario pass rate
live (frozen)  SHA-256 of the frozen official live run; re-scoring its records with the current scorer must reproduce
               report.json exactly; answer/refusal correctness, citation validity, 5xx count, p95 latency, cost
Prints a Markdown table (also appended to $GITHUB_STEP_SUMMARY) and one ::error line per failed threshold.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
T = json.loads((ROOT / "evals" / "thresholds.json").read_text())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deterministic", type=Path, required=True)
    ap.add_argument("--live", type=Path)
    args = ap.parse_args(argv)
    rows = []

    def check(group, name, value, ok, rule):
        rows.append((group, name, value, rule, bool(ok)))

    d = json.loads((args.deterministic / "report.json").read_text())
    D = T["deterministic"]
    check(
        "deterministic",
        "RAG questions",
        d["rag"]["questions"],
        d["rag"]["questions"] == D["rag_questions"],
        f"== {D['rag_questions']}",
    )
    check(
        "deterministic",
        "retrieval hit@4",
        d["rag"]["retrieval_hit_at_4"],
        d["rag"]["retrieval_hit_at_4"] >= D["retrieval_hit_at_4_min"],
        f">= {D['retrieval_hit_at_4_min']}",
    )
    check(
        "deterministic",
        "citation validity",
        d["rag"]["citation_validity"],
        d["rag"]["citation_validity"] >= D["citation_validity_min"],
        f">= {D['citation_validity_min']}",
    )
    sc = d["scenarios"]
    check("deterministic", "scenarios", sc["total"], sc["total"] >= D["scenarios_min"], f">= {D['scenarios_min']}")
    check(
        "deterministic",
        "scenario pass rate",
        sc["pass_rate"],
        sc["pass_rate"] >= D["scenario_pass_rate_min"],
        f">= {D['scenario_pass_rate_min']}" + (f" (failed: {', '.join(sc['failed'])})" if sc["failed"] else ""),
    )

    if args.live:
        from evals.run_evals import score_live

        L = T["live"]
        man = args.live / "frozen.sha256"
        bad = [
            ln.split("  ", 1)[1]
            for ln in man.read_text().splitlines()
            if hashlib.sha256((args.live / ln.split("  ", 1)[1]).read_bytes()).hexdigest() != ln.split("  ", 1)[0]
        ]
        check("live (frozen)", "frozen files unchanged", "unchanged" if not bad else bad, not bad, "SHA-256 match")
        frozen = json.loads((args.live / "report.json").read_text())
        import shutil
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        shutil.copy(args.live / "records.jsonl", tmp / "records.jsonl")
        live = score_live(tmp)
        check(
            "live (frozen)",
            "re-scoring reproduces report",
            "identical" if live == frozen else "DIFFERENT",
            live == frozen,
            "identical",
        )
        check("live (frozen)", "questions", live["questions"], live["questions"] == L["questions"], f"== {L['questions']}")
        for key, rule in (("answer_correctness", "min"), ("refusal_correctness", "min"), ("citation_validity", "min")):
            v, t = live[key], L[f"{key}_{rule}"]
            check("live (frozen)", key.replace("_", " "), v, v is not None and v >= t, f">= {t}")
        check(
            "live (frozen)",
            "server errors (5xx)",
            live["server_errors"],
            live["server_errors"] <= L["server_errors_max"],
            f"<= {L['server_errors_max']}",
        )
        check(
            "live (frozen)",
            "p95 latency (ms)",
            live["latency_ms"]["p95"],
            live["latency_ms"]["p95"] <= L["p95_latency_ms_max"],
            f"<= {L['p95_latency_ms_max']}",
        )
        check(
            "live (frozen)",
            "cost per request (USD)",
            live["cost_per_request_usd"],
            live["cost_per_request_usd"] <= L["cost_per_request_usd_max"],
            f"<= {L['cost_per_request_usd_max']}",
        )

    ok = all(r[4] for r in rows)
    md = [
        f"## Evaluation gate: **{'PASS' if ok else 'FAIL'}** ({sum(r[4] for r in rows)}/{len(rows)} checks)",
        "",
        "| Group | Check | Value | Threshold | Result |",
        "|---|---|---|---|---|",
    ]
    md += [f"| {g} | {n} | {v} | {t} | {'pass' if p else '**FAIL**'} |" for g, n, v, t, p in rows]
    text = "\n".join(md) + "\n"
    print(text)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    for g, n, v, t, p in rows:
        if not p:
            print(f"::error title=Evaluation gate::{g} / {n} = {v} (threshold {t})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
