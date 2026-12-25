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

JAVA_BIN="${JAVA_BIN:-java}"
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
