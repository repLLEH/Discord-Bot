#!/usr/bin/env bash
# Start Lavalink with the low-memory JVM budget. Password comes from the bot .env.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ENV_FILE="${LAVALINK_ENV_FILE:-$ROOT/.env}"
WORKDIR="${LAVALINK_DIR:-$ROOT/lavalink}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

if [[ -z "${LAVALINK_PASSWORD:-}" ]]; then
  echo "LAVALINK_PASSWORD is empty. Set it in .env before starting Lavalink." >&2
  exit 1
fi

export LAVALINK_SERVER_PASSWORD="$LAVALINK_PASSWORD"
mkdir -p "$WORKDIR/plugins" "$WORKDIR/logs"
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
  -Xms32m \
  -Xmx192m \
  -XX:MaxMetaspaceSize=80m \
  -XX:MaxDirectMemorySize=48m \
  -XX:+UseSerialGC \
  -XX:ReservedCodeCacheSize=48m \
  -Xss256k \
  -XX:+ExitOnOutOfMemoryError \
  -jar "$WORKDIR/Lavalink.jar"
