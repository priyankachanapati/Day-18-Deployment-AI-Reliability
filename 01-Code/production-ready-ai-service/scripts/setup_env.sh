#!/usr/bin/env bash
# Create .env from .env.example with your provider keys (typed with hidden input) and freshly generated client keys.
# Nothing secret is printed. Usage (in this folder):  bash scripts/setup_env.sh
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -e .env ]; then echo ".env already exists - not overwriting it (delete it first if you want to recreate it)"; exit 1; fi
read_key() {  # $1 = variable name, $2 = expected prefix, $3 = expected length
  local v
  while true; do
    read -rs -p "Paste $1 (input hidden, Enter to skip): " v; echo
    [ -z "$v" ] && { echo "  $1 skipped"; REPLY=""; return; }
    v="$(printf '%s' "$v" | tr -d '[:space:]')"
    if [ "${#v}" -eq $(( $3 * 2 )) ] && [ "${v:0:$3}" = "${v:$3}" ]; then v="${v:0:$3}"; echo "  (the key was pasted twice - kept one copy)"; fi
    if [ "${v:0:${#2}}" != "$2" ]; then echo "  that does not look like a $1 (expected it to start with $2) - try again"; continue; fi
    [ "${#v}" -ne "$3" ] && echo "  note: length ${#v}, usually $3 - check the key if calls fail"
    REPLY="$v"; return
  done
}
read_key GROQ_API_KEY gsk_ 56; GROQ="$REPLY"
read_key GEMINI_API_KEY AIza 39; GEMINI="$REPLY"
gen() { python3 -c "import secrets; print(secrets.token_urlsafe(32))"; }
umask 077
providers="groq,gemini"; [ -z "$GEMINI" ] && providers="groq"; [ -z "$GROQ" ] && providers="gemini"
sed -e "s|^SERVICE_API_KEYS=.*|SERVICE_API_KEYS=demo-client:$(gen),eval-runner:$(gen),ops-bot:$(gen)|" \
    -e "s|^GROQ_API_KEY=.*|GROQ_API_KEY=${GROQ}|" -e "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=${GEMINI}|" \
    -e "s|^LLM_PROVIDERS=.*|LLM_PROVIDERS=${providers}|" .env.example > .env
chmod 600 .env
echo ".env written (mode 600) with LLM_PROVIDERS=${providers} and 3 generated client keys (demo-client, eval-runner, ops-bot)."
