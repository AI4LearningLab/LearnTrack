#!/usr/bin/env bash
set -euo pipefail
umask 077
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="${1:-$HOME/.config/learntrack/pilot.env}"
if [[ -e "$TARGET" ]]; then echo "Refusing to overwrite existing settings: $TARGET" >&2; exit 1; fi
mkdir -p "$(dirname "$TARGET")"
python3 - "$ROOT/deploy/pilot.env.example" "$TARGET" <<'PY'
import pathlib,re,secrets,sys
source,target=map(pathlib.Path,sys.argv[1:])
data=source.read_text()
for name in ('POSTGRES_PASSWORD','NEO4J_PASSWORD','AUTH_SECRET'):
    data=re.sub(r'^'+name+r'=$',name+'='+secrets.token_hex(32),data,flags=re.M)
with target.open('x') as f: f.write(data)
target.chmod(0o600)
PY
echo "Created private config: $TARGET"
echo "Edit SITE_HOST and your own provider key/model before deployment."
