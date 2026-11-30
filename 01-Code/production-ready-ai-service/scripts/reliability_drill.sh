#!/usr/bin/env bash
# Reliability drills against the running Compose deployment (real providers, injected failures).
#   bash scripts/reliability_drill.sh fallback     # Groq returns 503 -> retries -> Gemini fallback -> breaker OPEN
#   bash scripts/reliability_drill.sh degraded     # Groq and Gemini return 503 -> graceful 503 with sources only
#   bash scripts/reliability_drill.sh restore      # back to normal production mode
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
up() { CHAOS="$1" docker compose -f compose.yaml -f compose.chaos.yaml up -d >/dev/null 2>&1; wait_healthy; }
wait_healthy() { for i in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' production-ai-service-api-1)" = healthy ] && return; sleep 2; done; }
events() { docker compose logs api --no-log-prefix --since "$1" 2>&1 | grep -E '"event": "(llm_retry|llm_fallback|circuit_breaker_transition|all_providers_failed|answer)"' \
  | $PY -c "
import sys, json
for line in sys.stdin:
    e = json.loads(line); k = e['event']
    if k == 'llm_retry': print(f\"  {e['ts'][11:23]} llm_retry        provider={e['provider']} attempt={e['attempt']} HTTP {e['http_status']} -> wait {e['wait_s']}s (backoff+jitter)\")
    elif k == 'llm_fallback': print(f\"  {e['ts'][11:23]} llm_fallback     {e['from_provider']} -> {e['to_provider']} (reason {e['error_kind']})\")
    elif k == 'circuit_breaker_transition': print(f\"  {e['ts'][11:23]} circuit_breaker  {e['provider']}: {e['from_state']} -> {e['to_state']}\")
    elif k == 'all_providers_failed': print(f\"  {e['ts'][11:23]} all_providers_failed category={e['error_category']} errors={e['errors']}\")
    elif k == 'answer': print(f\"  {e['ts'][11:23]} answer           provider={e['provider']} model={e['model']} retries={e['retries']} fallback_used={e['fallback_used']}\")
"; }
ask() { $PY scripts/client.py ask "$1" --client ops-bot | $PY -c "
import sys, json; lines = sys.stdin.read().split('\n', 1); print(' ', lines[0]); b = json.loads(lines[1].rsplit('(client', 1)[0])
if 'error' in b: print('  error:', b['error']['code'], '-', b['error']['message']); print('  degraded:', b.get('degraded', {}).get('mode'), [s['chunk_id'] for s in b.get('degraded', {}).get('sources', [])]); print('  answer field present:', 'answer' in b)
else: print('  status:', b['status'], '| provider:', b['provider'], b['model'], '| reliability:', b['reliability']); print('  answer:', b['answer'][:150])"; }
case "${1:-}" in
  fallback)
    echo "== drill: primary provider (Groq) returns HTTP 503 (CHAOS=groq:503); secondary = real Gemini"; up "groq:503"; T=$(date -u +%FT%TZ)
    for q in "How many days of annual leave do full-time employees get?" "How long is the probation period for new employees?" "How often must passwords be changed?"; do
      echo "-- POST /ask: $q"; ask "$q"; done
    echo "-- structured log events (this drill)"; events "$T"
    echo "-- GET /health providers"; $PY scripts/client.py health | $PY -c "import sys,json; print('  ', json.loads(sys.stdin.read().split('\n',1)[1])['providers'])"
    echo "-- GET /metrics (excerpt)"; $PY scripts/client.py metrics --client ops-bot | grep -E '^(llm_retries_total|llm_fallbacks_total|circuit_breaker_state|llm_calls_total)' | sed 's/^/   /' ;;
  degraded)
    echo "== drill: both providers return HTTP 503 (CHAOS=groq:503,gemini:503)"; up "groq:503,gemini:503"; T=$(date -u +%FT%TZ)
    echo "-- POST /ask"; ask "How many sick days do employees get each year?"
    echo "-- structured log events (this drill)"; events "$T"
    echo "-- GET /metrics (excerpt)"; $PY scripts/client.py metrics --client ops-bot | grep -E '^(degraded_responses_total|http_requests_total\{endpoint="/ask",status="503")' | sed 's/^/   /' ;;
  restore)
    docker compose up -d >/dev/null 2>&1; wait_healthy; echo "restored: normal production deployment"; $PY scripts/client.py health | sed -n '1,4p' ;;
  *) echo "usage: $0 fallback|degraded|restore"; exit 2 ;;
esac
