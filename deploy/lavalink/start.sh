#!/usr/bin/env bash
# Start Lavalink with the low-memory JVM budget. Password comes from the bot .env.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ENV_FILE="${LAVALINK_ENV_FILE:-$ROOT/.env}"
WORKDIR="${LAVALINK_DIR:-$ROOT/lavalink}"

read_env_value() {
  local key="$1"
  local file="$2"
  python3 - "$file" "$key" <<'PY'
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

if [[ -z "${LAVALINK_PASSWORD:-}" ]]; then
  LAVALINK_PASSWORD=$(read_env_value LAVALINK_PASSWORD "$ENV_FILE")
fi

if [[ -z "${LAVALINK_PASSWORD:-}" ]]; then
  echo "LAVALINK_PASSWORD is empty. Set it in .env before starting Lavalink." >&2
  exit 1
fi

if [[ -z "${YANDEX_MUSIC_TOKEN:-}" ]]; then
  YANDEX_MUSIC_TOKEN=$(read_env_value YANDEX_MUSIC_TOKEN "$ENV_FILE")
fi

export LAVALINK_SERVER_PASSWORD="$LAVALINK_PASSWORD"
export YANDEX_MUSIC_TOKEN="${YANDEX_MUSIC_TOKEN:-}"
mkdir -p "$WORKDIR/plugins" "$WORKDIR/logs"
if [[ -f "$ROOT/deploy/lavalink/application.yml" ]]; then
  cp "$ROOT/deploy/lavalink/application.yml" "$WORKDIR/application.yml"
fi
cd "$WORKDIR"

if [[ -z "${JAVA_BIN:-}" ]]; then
  if [[ -x "$ROOT/.java/bin/java" ]]; then
    JAVA_BIN="$ROOT/.java/bin/java"
  elif command -v java >/dev/null 2>&1; then
    JAVA_BIN=$(command -v java)
  else
    echo "Java 17 or newer is required to start Lavalink." >&2
    exit 1
  fi
fi
java_output=$("$JAVA_BIN" -version 2>&1) || {
  echo "Java 17 or newer is required to start Lavalink." >&2
  exit 1
}
if [[ "$java_output" =~ version\ \"1\.([0-9]+) ]]; then
  java_major="${BASH_REMATCH[1]}"
elif [[ "$java_output" =~ version\ \"([0-9]+) ]]; then
  java_major="${BASH_REMATCH[1]}"
else
  echo "Java 17 or newer is required to start Lavalink." >&2
  exit 1
fi
if (( java_major < 17 )); then
  echo "Java 17 or newer is required to start Lavalink." >&2
  exit 1
fi
exec "$JAVA_BIN" \
  -Xms64m \
  -Xmx384m \
  -XX:MaxMetaspaceSize=128m \
  -XX:MaxDirectMemorySize=96m \
  -XX:+UseSerialGC \
  -XX:ReservedCodeCacheSize=96m \
  -Xss1m \
  -XX:+ExitOnOutOfMemoryError \
  -jar "$WORKDIR/Lavalink.jar"
