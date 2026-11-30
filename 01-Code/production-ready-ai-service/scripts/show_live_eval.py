"""Display the SAVED official live evaluation (results/evals/live-run-1). Nothing is rerun; hashes are checked first."""

import hashlib
import json
from pathlib import Path

D = Path(__file__).resolve().parent.parent / "results" / "evals" / "live-run-1"
ok = all(hashlib.sha256((D / n).read_bytes()).hexdigest() == h for h, n in (ln.split("  ", 1) for ln in (D / "frozen.sha256").read_text().splitlines()))
r = json.loads((D / "report.json").read_text())
print(f"saved run started {json.loads((D / 'run-meta.json').read_text())['started_utc']} | SHA-256 manifest: {'all files unchanged' if ok else 'MISMATCH'}")
for x in r["rows"]:
    print(f"{x['id']}  HTTP {x['http_status']} {x['status']:9} {'correct' if x['correct'] else 'NOT CORRECT':12} {x['provider']}  {x['latency_ms']:7.1f} ms  tokens={x['tokens']}  retries={x['retries']}")
print(f"answer correctness {r['answer_correctness']} (25 answerable) | refusal correctness {r['refusal_correctness']} (5 unanswerable) | overall {r['overall_correctness']}")
print(f"citation validity {r['citation_validity']} | 5xx {r['server_errors']} | p50/p95 {r['latency_ms']['p50']}/{r['latency_ms']['p95']} ms | retries {r['retries']} | fallbacks {r['fallbacks']}")
print(f"tokens {r['tokens_total']} | cost ${r['cost_usd_total']} (${r['cost_per_request_usd']} per request) | failed: {', '.join(r['failed'])}")
