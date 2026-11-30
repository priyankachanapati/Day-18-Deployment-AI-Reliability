#!/usr/bin/env bash
# Rollback drill against the local Compose deployment: every step is verified through GET /health (RUNBOOK.md section 5).
#   bash scripts/rollback_drill.sh [old-tag] [new-tag]       default: 1.0.0 1.0.1   (both images must exist locally)
set -euo pipefail
cd "$(dirname "$0")/.."
OLD="${1:-1.0.0}"; NEW="${2:-1.0.1}"; IMG=production-ai-service; PY=.venv/bin/python
for t in "$OLD" "$NEW"; do docker image inspect "$IMG:$t" >/dev/null 2>&1 || { echo "image $IMG:$t not found"; exit 1; }; done
REL=$(mktemp /tmp/day18-release.XXXX); trap 'rm -f "$REL"' EXIT
deploy() {  # $1 = image tag, remaining args = VAR=value lines of the release override file (non-secret)
  local tag="$1"; shift; : > "$REL"; for kv in "$@"; do echo "$kv" >> "$REL"; done
  IMAGE="$IMG:$tag" RELEASE_ENV="$REL" docker compose up -d --no-build >/dev/null 2>&1
  for i in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' production-ai-service-api-1)" = healthy ] && return 0; sleep 2; done
  echo "NOT HEALTHY"; return 1; }
state() { $PY scripts/client.py health | $PY -c "
import sys, json; b = json.loads(sys.stdin.read().split('\n', 1)[1])
print('   /health ->', b['status'], '| version', b['version'], '| prompt', b['prompt_version'], b['prompt_hash'], '| models', [p['model'] for p in b['providers']])"
  echo "   running image: $(docker inspect -f '{{.Config.Image}}' production-ai-service-api-1)"; }
expect() { $PY scripts/client.py health | grep -q "\"$1\": \"$2\"" && echo "   PASS  $1 = $2" || { echo "   FAIL  expected $1 = $2"; exit 1; }; }
echo "== 0. current release $NEW";                         deploy $NEW; state; expect version "$NEW"
echo "== 1. image rollback -> $OLD";                       deploy $OLD; state; expect version "$OLD"
echo "== 2. roll forward -> $NEW";                         deploy $NEW; state; expect version "$NEW"
echo "== 3. prompt change -> policy-qa-v2-candidate";      deploy $NEW PROMPT_VERSION=policy-qa-v2-candidate; state; expect prompt_version policy-qa-v2-candidate
echo "== 4. prompt rollback -> policy-qa-v1";              deploy $NEW PROMPT_VERSION=policy-qa-v1; state; expect prompt_version policy-qa-v1
echo "== 5. provider rollback: Gemini first, then back";   deploy $NEW LLM_PROVIDERS=gemini,groq; state; deploy $NEW LLM_PROVIDERS=groq,gemini; state
echo "== 6. bad configuration never goes live: PROMPT_VERSION=v9"
if out=$(docker compose run --rm --no-deps -e PROMPT_VERSION=v9 api 2>&1); then echo "   FAIL  started with an unknown prompt version"; exit 1; fi
echo "   refused to start (exit code not 0): $(echo "$out" | grep -oE "PROMPT_VERSION 'v9' is not a known prompt version[^\"]*" | head -1 | cut -c1-120)"
echo "== 7. recovery check: authenticated /ask"
deploy $NEW; state
$PY scripts/client.py ask "How long is the probation period for new employees?" --client ops-bot | grep -E '^HTTP|"(answer|status|provider|prompt_version)"' | sed 's/^/   /'
echo "ROLLBACK DRILL PASSED"
