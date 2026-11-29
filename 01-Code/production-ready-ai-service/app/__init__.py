"""Production-ready policy assistant service (Day 18).

The reused, unchanged code lives in vendor/ (checksummed): vendor/rag = Day 12 RAG v1 + Day 13 RAG v2 + the six
policies; vendor/day17 = the Day 17 OpenTelemetry module. Put them on the import path once, here, so the app runs the
same way under pytest, uvicorn, the eval CLI and Docker.
"""

import sys
from pathlib import Path

_VENDOR = Path(__file__).resolve().parent.parent / "vendor"
for _p in (_VENDOR / "rag", _VENDOR / "day17"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
