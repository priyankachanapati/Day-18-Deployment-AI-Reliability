"""Print the key of one client from .env to stdout, for command substitution only:
    EVAL_API_KEY=$(python scripts/client_key.py eval-runner) python -m evals.run_evals --mode live ...
(the value goes straight into the variable; it is never shown)."""

import sys
from pathlib import Path

from dotenv import dotenv_values

pairs = dotenv_values(Path(__file__).resolve().parent.parent / ".env").get("SERVICE_API_KEYS", "")
keys = dict(p.split(":", 1) for p in pairs.split(",") if ":" in p)
if len(sys.argv) != 2 or sys.argv[1] not in keys:
    sys.exit("usage: client_key.py <client_id from SERVICE_API_KEYS>")
print(keys[sys.argv[1]])
