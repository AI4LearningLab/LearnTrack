#!/usr/bin/env bash
# Use one persistent project name across code releases; secrets live outside checkout.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LT_ENV_FILE="${LT_ENV_FILE:-$HOME/.config/learntrack/pilot.env}"
[[ -f "$LT_ENV_FILE" ]] || { echo "Missing config: $LT_ENV_FILE" >&2; exit 1; }
if [[ -z "${LT_RELEASE:-}" ]]; then
  LT_RELEASE="$(git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo local)"
  export LT_RELEASE
fi
exec docker compose --project-directory "$ROOT" -f "$ROOT/compose.azure.yaml" --env-file "$LT_ENV_FILE" "$@"
