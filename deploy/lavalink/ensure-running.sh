#!/usr/bin/env bash
# Restart Lavalink if the local node is down. Used after SSH deploy and from cron.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ENV_FILE="${LAVALINK_ENV_FILE:-$ROOT/.env}"
WORKDIR="${LAVALINK_DIR:-$ROOT/lavalink}"
START="$ROOT/deploy/lavalink/start.sh"
PIDFILE="$WORKDIR/lavalink.pid"
LOG="$WORKDIR/logs/lavalink.out"

read_env_value() {
  local key="$1"
  python3 - "$ENV_FILE" "$key" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
wanted = sys.argv[2]
if not path.is_file():
    raise SystemExit(0)
for line in path.read_text(encoding="utf-8").splitlines():
    if not line or line.startswith("#") or "=" not in line:
        continue
    name, value = line.split("=", 1)
    if name == wanted:
        print(value.strip().strip("'\""))
        break
PY
}

host="${LAVALINK_HOST:-$(read_env_value LAVALINK_HOST)}"
port="${LAVALINK_PORT:-$(read_env_value LAVALINK_PORT)}"
password="${LAVALINK_PASSWORD:-$(read_env_value LAVALINK_PASSWORD)}"
host="${host:-127.0.0.1}"
port="${port:-2333}"

mkdir -p "$WORKDIR/logs"

if [[ -n "$password" ]] && curl -fsS -o /dev/null -H "Authorization: ${password}" "http://${host}:${port}/version"; then
  exit 0
fi

if [[ -f "$PIDFILE" ]]; then
  pid=$(cat "$PIDFILE" || true)
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    exit 0
  fi
fi

if command -v setsid >/dev/null 2>&1; then
  setsid "$START" </dev/null >>"$LOG" 2>&1 &
else
  nohup "$START" </dev/null >>"$LOG" 2>&1 &
fi
echo $! > "$PIDFILE"
