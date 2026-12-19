#!/usr/bin/env bash
# Creates the initial 25 codes once; do not commit/share the whole private CSV.
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="${1:-$HOME/.config/learntrack/tester-codes.csv}"
[[ ! -e "$TARGET" ]] || { echo "Refusing to overwrite $TARGET" >&2; exit 1; }
mkdir -p "$(dirname "$TARGET")"
TMP="$(mktemp "$(dirname "$TARGET")/.tester-codes.XXXXXX")"
# If database issuance succeeded but validation/copying fails, preserve any
# output privately rather than discarding the only plaintext copy.
cleanup() {
  if [[ -s "$TMP" && ! -e "$TARGET" ]]; then
    echo "Issuance output preserved privately at $TMP; inspect it before retrying." >&2
  elif [[ -s "$TMP" && -e "$TARGET" && ! "$TMP" -ef "$TARGET" ]]; then
    echo "Concurrent target exists; private output preserved at $TMP." >&2
  else
    rm -f "$TMP"
  fi
}
trap cleanup EXIT
bash "$ROOT/deploy/compose.sh" exec -T backend python -m app.product.invites > "$TMP"
python3 - "$TMP" <<'PY'
import csv,re,sys,uuid
with open(sys.argv[1]) as f: rows=list(csv.DictReader(f))
assert len(rows)==25 and len({x['tester_code'] for x in rows})==25
for row in rows:
    uuid.UUID(row['invite_id'])
    assert re.fullmatch(r'LT-[A-F0-9]{32}',row['tester_code'])
PY
# Atomic, no-overwrite local file creation. Do not display the codes on stdout.
ln "$TMP" "$TARGET"
chmod 600 "$TARGET"
echo "25 one-time codes saved privately to $TARGET"
