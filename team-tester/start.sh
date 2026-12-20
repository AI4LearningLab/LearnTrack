#!/usr/bin/env bash
# macOS / Linux: bash start.sh
set -euo pipefail
cd "$(dirname "$0")"
umask 077
[[ -f release.env ]] || { echo "Download the completed tester-kit artifact from GitHub." >&2; exit 1; }
[[ $(docker info --format '{{.OSType}}') == linux ]] || { echo 'Start Docker in Linux-container mode.' >&2; exit 1; }
docker compose version
compose() { docker compose --env-file .env --env-file release.env "$@"; }
if [[ ! -f .env ]]; then
  command -v openssl >/dev/null || { echo "Install openssl first." >&2; exit 1; }
  read -r -p 'Provider [1=Gemini (default), 2=Claude]: ' choice
  case "$choice" in
    ''|1) provider=gemini; key_name=GEMINI_API_KEY; model=GEMINI_MODEL=gemini-3.5-flash-lite; at=0.0; tt=0.3 ;;
    2) provider=anthropic; key_name=ANTHROPIC_API_KEY; model=ANTHROPIC_MODEL=claude-sonnet-5-5; at=; tt= ;;
    *) echo "Choose 1 or 2." >&2; exit 1 ;;
  esac
  read -r -s -p 'Enter your own API key (hidden): ' key; echo
  [[ "$key" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "Empty or unexpected API key format." >&2; exit 1; }
  pg=$(openssl rand -hex 32); neo=$(openssl rand -hex 32); auth=$(openssl rand -hex 32)
  (set -o noclobber; printf '%s\n' "POSTGRES_PASSWORD=$pg" "NEO4J_PASSWORD=$neo" "AUTH_SECRET=$auth" "LT_TEAM_PORT=8081" "LLM_PROVIDER=$provider" "$key_name=$key" "$model" "ANALYZER_TEMPERATURE=$at" "TUTOR_TEMPERATURE=$tt" "LLM_MIN_INTERVAL_SECONDS=6" "PILOT_ACCESS_ENABLED=false" "PILOT_DAILY_TURN_LIMIT=0" "PILOT_REQUIRE_NOTICE=false" "PILOT_INVITE_ONLY=false" "ALLOW_STUDENT_REGISTRATION=true" > .env)
  unset key pg neo auth
  echo "Private .env created. Keep this file; database passwords must not change."
fi
compose pull
compose stop backend
compose up -d --wait --wait-timeout 480 postgres neo4j
compose up --no-deps --force-recreate --exit-code-from init init
compose up -d --no-deps --wait --wait-timeout 480 backend
compose ps -a
port=$(sed -n 's/^LT_TEAM_PORT=//p' .env | tail -n 1)
echo "LearnTrack is ready: http://localhost:${port:-8081}"
