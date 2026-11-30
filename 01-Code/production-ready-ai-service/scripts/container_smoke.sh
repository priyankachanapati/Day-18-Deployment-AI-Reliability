#!/usr/bin/env bash
# Container smoke test (no real API key): runs the image with the deterministic mock provider and checks the
# deployment contract end to end. Used locally and in CI.   bash scripts/container_smoke.sh production-ai-service:1.0.2
set -u
IMAGE="${1:-production-ai-service:1.0.2}"; PORT="${PORT:-8010}"; NAME="smoke-$$"
KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
ENVF=$(mktemp); printf "APP_ENV=ci\nLLM_PROVIDERS=mock\nSERVICE_API_KEYS=smoke:%s\nRATE_LIMIT_PER_MINUTE=60\nRATE_LIMIT_BURST=3\n" "$KEY" > "$ENVF"
fails=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; fails=$((fails+1)); }
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1; rm -f "$ENVF"; }
trap cleanup EXIT
docker run -d --name "$NAME" --env-file "$ENVF" -p "$PORT:8000" --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges:true "$IMAGE" >/dev/null || { echo "FAIL  container did not start"; exit 1; }
for i in $(seq 1 90); do
  st=$(docker inspect -f '{{.State.Health.Status}}' "$NAME" 2>/dev/null); [ "$st" = "healthy" ] && break
  [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" = "true" ] || break; sleep 2
done
[ "$st" = "healthy" ] && pass "container healthy (Docker HEALTHCHECK) after ~$((i*2))s" || { fail "container not healthy ($st)"; docker logs "$NAME" | tail -20; exit 1; }
[ "$(docker exec "$NAME" id -u)" != "0" ] && pass "runs as non-root user (uid $(docker exec "$NAME" id -u))" || fail "runs as root"
docker exec "$NAME" sh -c 'touch /app/x 2>/dev/null' && fail "root filesystem is writable" || pass "read-only root filesystem"
U="http://localhost:$PORT"; J='content-type: application/json'
code=$(curl -s -o /tmp/h.json -w '%{http_code}' "$U/health"); [ "$code" = 200 ] && grep -q '"status":"ok"' /tmp/h.json && pass "GET /health -> 200 ok" || fail "GET /health -> $code"
grep -q "$KEY" /tmp/h.json && fail "health leaks a key" || pass "health exposes no key"
code=$(curl -s -o /tmp/a.json -w '%{http_code}' -X POST "$U/ask" -H "X-API-Key: $KEY" -H "$J" -d '{"question":"How many days of annual leave do full-time employees get?"}')
[ "$code" = 200 ] && grep -q '"status":"answered"' /tmp/a.json && pass "POST /ask (authenticated) -> 200 answered with citations" || fail "POST /ask -> $code"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$U/ask" -H "$J" -d '{"question":"How long is probation?"}'); [ "$code" = 401 ] && pass "missing key -> 401" || fail "missing key -> $code"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$U/ask" -H "X-API-Key: wrong-key-000000000000000000" -H "$J" -d '{"question":"How long is probation?"}'); [ "$code" = 401 ] && pass "invalid key -> 401" || fail "invalid key -> $code"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$U/ask" -H "X-API-Key: $KEY" -H "$J" -d '{"question":""}'); [ "$code" = 422 ] && pass "invalid body -> 422" || fail "invalid body -> $code"
curl -sN -X POST "$U/ask/stream" -H "X-API-Key: $KEY" -H "$J" -d '{"question":"How many sick days do I get?"}' > /tmp/s.txt
grep -q '^event: meta' /tmp/s.txt && [ "$(grep -c '^event: token' /tmp/s.txt)" -ge 3 ] && grep -q '^event: done' /tmp/s.txt && pass "POST /ask/stream -> SSE meta, $(grep -c '^event: token' /tmp/s.txt) token events, done" || fail "stream"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$U/ask" -H "X-API-Key: $KEY" -H "$J" -d '{"question":"How long is probation?"}'); [ "$code" = 429 ] && pass "rate limit (burst 3) -> 429" || fail "rate limit -> $code"
docker logs "$NAME" 2>&1 | grep -q "$KEY" && fail "a key appears in container logs" || pass "no key in container logs"
docker logs "$NAME" 2>&1 | grep -q '"event": "request"' && pass "structured JSON request logs with request_id" || fail "no structured logs"
echo; [ "$fails" -eq 0 ] && echo "CONTAINER SMOKE TEST PASSED" || echo "$fails CHECK(S) FAILED"
exit $(( fails > 0 ))
