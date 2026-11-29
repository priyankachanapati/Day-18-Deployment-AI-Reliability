"""Tiny client for demos and evidence: reads a client key from .env (never printed) and calls the running service.

    python scripts/client.py health
    python scripts/client.py ask "How many days of annual leave do I get?"      [--client demo-client] [--key-override bad]
    python scripts/client.py stream "How long is the probation period?"
    python scripts/client.py burst N "question"                                  (rate-limit demo)
    python scripts/client.py metrics
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("SERVICE_URL", "http://localhost:8000")


def key_for(client_id: str) -> str:
    pairs = dict(p.split(":", 1) for p in dotenv_values(ROOT / ".env").get("SERVICE_API_KEYS", "").split(",") if ":" in p)
    if client_id not in pairs:
        sys.exit(f"client '{client_id}' not in SERVICE_API_KEYS")
    return pairs[client_id]


def show(r: httpx.Response, keys=None) -> None:
    hdr = {k: v for k, v in r.headers.items() if k in ("x-request-id", "retry-after", "x-ratelimit-remaining", "www-authenticate")}
    print(f"HTTP {r.status_code}  {json.dumps(hdr)}")
    body = r.json()
    if keys:
        body = {k: body[k] for k in keys if k in body}
    print(json.dumps(body, indent=2, ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["health", "ask", "stream", "burst", "metrics", "noauth"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--client", default="demo-client")
    ap.add_argument("--key-override", help="send this literal value instead of the real key (auth-failure demo)")
    a = ap.parse_args()
    key = a.key_override if a.key_override is not None else key_for(a.client)
    h = {"X-API-Key": key}
    with httpx.Client(base_url=BASE, timeout=90) as c:
        if a.cmd == "health":
            show(c.get("/health"))
        elif a.cmd == "noauth":
            show(c.post("/ask", json={"question": a.args[0]}))
        elif a.cmd == "ask":
            t0 = time.perf_counter()
            r = c.post("/ask", json={"question": a.args[0]}, headers=h)
            show(r)
            print(f"(client round trip {1000 * (time.perf_counter() - t0):.0f} ms)")
        elif a.cmd == "stream":
            t0, first = time.perf_counter(), None
            with c.stream("POST", "/ask/stream", json={"question": a.args[0]}, headers=h) as r:
                print(f"HTTP {r.status_code}  content-type: {r.headers.get('content-type')}  x-request-id: {r.headers.get('x-request-id')}")
                for line in r.iter_lines():
                    if line.startswith("event:"):
                        ev = line[7:]
                    elif line.startswith("data:"):
                        d = json.loads(line[5:])
                        if ev == "token":
                            first = first or time.perf_counter()
                            print(d["text"], end="", flush=True)
                        elif ev == "meta":
                            print(f"[meta] provider={d['provider']} model={d['model']} prompt={d['prompt_version']} "
                                  f"sources={[s['chunk_id'] for s in d['sources']]}")
                        else:
                            print(f"\n[{ev}] {json.dumps(d)}")
            if first:
                print(f"(time to first token {1000 * (first - t0):.0f} ms, total {1000 * (time.perf_counter() - t0):.0f} ms)")
        elif a.cmd == "burst":
            n, q = int(a.args[0]), a.args[1]
            for i in range(n):
                r = c.post("/ask", json={"question": q}, headers=h)
                extra = r.headers.get("retry-after")
                b = r.json()
                print(f"request {i + 1:2}: HTTP {r.status_code}  remaining={r.headers.get('x-ratelimit-remaining')}  "
                      + (f"retry-after={extra}s  {b['error']['code']}: {b['error']['message']}" if r.status_code != 200 else b["status"]))
        elif a.cmd == "metrics":
            print(c.get("/metrics", headers=h).text)


if __name__ == "__main__":
    main()
