#!/usr/bin/env bash
# Execute on the Azure VM from a CI-green, reviewed checkout.
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LT_ENV_FILE="${LT_ENV_FILE:-$HOME/.config/learntrack/pilot.env}"
HOST="$(python3 "$ROOT/deploy/check-config.py" "$LT_ENV_FILE")"
export LT_RELEASE="${LT_RELEASE:-$(git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo local)}"
STATE="$HOME/.local/state/learntrack"
mkdir -p "$STATE/backups"
# Prevent concurrent releases on this VM.
exec 9>"$STATE/release.lock"
flock -n 9 || { echo "Another release is running"; exit 1; }
compose() { bash "$ROOT/deploy/compose.sh" "$@"; }
compose config --quiet
# Build before stopping the old service. Tag per commit; do not prune old images.
compose build init
# Back up the authoritative database (including pilot quotas and invite claims).
# Stop consumers first so no student mutations race a release backup.
compose up -d --wait --wait-timeout 420 postgres neo4j
compose stop caddy backend
compose --profile research stop worker
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$STATE/backups/pre-${LT_RELEASE}-$STAMP.dump"
compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$BACKUP.tmp"
[[ -s "$BACKUP.tmp" ]] || { echo "Empty backup"; exit 1; }
compose exec -T postgres pg_restore --list < "$BACKUP.tmp" >/dev/null
mv "$BACKUP.tmp" "$BACKUP"
# Run the actual one-shot service and only start the backend if its exit code is zero.
compose up --no-deps --force-recreate --exit-code-from init init
compose up -d --no-deps --wait --wait-timeout 420 backend
compose up -d --no-deps --force-recreate caddy
# Confirm actual TLS + app readiness. Caddy can need time for certificate provisioning.
success=false
for i in $(seq 1 30); do
  if curl --fail --silent --show-error --max-time 10 "https://$HOST/api/v1/health/ready" >/dev/null && curl --fail --silent --max-time 10 "https://$HOST/" -o "$STATE/landing-smoke.html" && grep -q 'LearnTrack' "$STATE/landing-smoke.html"; then success=true; break; fi
  sleep 5
done
if [[ "$success" != true ]]; then
  echo "Public HTTPS smoke check failed; inspect compose logs. Previous database backup: $BACKUP" >&2
  exit 1
fi
printf '%s\n' "$LT_RELEASE" > "$STATE/current-release"
echo "Deployment ready: https://$HOST"
echo "Release $LT_RELEASE. Private backup: $BACKUP"
