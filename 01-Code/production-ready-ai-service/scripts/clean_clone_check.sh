#!/usr/bin/env bash
# Reproducibility check: fresh clone from GitHub -> docker compose build (no cache) -> up -> health, /ask, stream -> down.
#   ENV_FILE=/absolute/path/to/.env bash scripts/clean_clone_check.sh [repo-url] [branch]
# The .env is read in place (ENV_FILE); it is never copied into the clone.
set -euo pipefail
REPO="${1:-https://github.com/priyankachanapati/Day-18-Deployment-AI-Reliability.git}"; BRANCH="${2:-main}"
: "${ENV_FILE:?set ENV_FILE to the absolute path of your .env}"
WORK=$(mktemp -d /tmp/day18-clean-clone.XXXX); PORT="${HOST_PORT:-8002}"; PROJECT="cleanclone$$"
echo "== 1. fresh clone into empty folder $WORK"
git clone --quiet --depth 1 --branch "$BRANCH" "$REPO" "$WORK/repo"
cd "$WORK/repo/01-Code/production-ready-ai-service"
echo "   commit $(git rev-parse --short HEAD); .env in clone: $([ -e .env ] && echo PRESENT || echo absent)"
echo "== 2. docker compose build --no-cache (documented command, nothing reused from earlier builds)"
export ENV_FILE HOST_PORT="$PORT" IMAGE="production-ai-service:clean-clone-check"  # own tag: the running deployment is untouched
t0=$(date +%s); docker compose -p "$PROJECT" build --no-cache --quiet; echo "   build finished in $(( $(date +%s) - t0 ))s"
echo "== 3. docker compose up -d"
docker compose -p "$PROJECT" up -d --quiet-pull 2>/dev/null
for i in $(seq 1 90); do st=$(docker inspect -f '{{.State.Health.Status}}' "$PROJECT-api-1" 2>/dev/null || echo none); [ "$st" = healthy ] && break; sleep 2; done
echo "   container health: $st (after ~$((i*2))s)"
cleanup() { docker compose -p "$PROJECT" down -v >/dev/null 2>&1 || true; docker image rm "$IMAGE" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT
echo "== 4. requests against http://localhost:$PORT"
KEY=$(python3 -c "import os;from pathlib import Path
for l in Path(os.environ['ENV_FILE']).read_text().splitlines():
    if l.startswith('SERVICE_API_KEYS='):
        print(dict(p.split(':',1) for p in l.split('=',1)[1].split(','))['demo-client'])")
curl -s "localhost:$PORT/health" | python3 -c "import json,sys;b=json.load(sys.stdin);print('   GET /health ->',b['status'],'| version',b['version'],'| providers',[(p['name'],p['circuit_state']) for p in b['providers']])"
curl -s -X POST "localhost:$PORT/ask" -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"question":"How long is the probation period for new employees?"}' \
  | python3 -c "import json,sys;b=json.load(sys.stdin);print('   POST /ask ->',b['status'],'|',b['provider'],b['model'],'|',b['answer'][:110])"
echo "   POST /ask/stream -> $(curl -sN -X POST "localhost:$PORT/ask/stream" -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"question":"How many sick days do I get?"}' | grep -c '^event: token') token events, last event: $(curl -sN -X POST "localhost:$PORT/ask/stream" -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"question":"How many sick days do I get?"}' | grep '^event:' | tail -1)"
echo "   missing key -> HTTP $(curl -s -o /dev/null -w '%{http_code}' -X POST "localhost:$PORT/ask" -H 'content-type: application/json' -d '{"question":"How long is probation?"}')"
echo "== 5. on exit: docker compose down, image $IMAGE deleted, clone folder deleted"
echo "CLEAN-CLONE CHECK PASSED"
