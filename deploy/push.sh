#!/usr/bin/env bash
# Copy the checkout to the VPS and restart ebilbot. Secrets stay in the
# environment of this process and are removed from disk on exit.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
unset GITHUB_TOKEN GH_TOKEN ACTIONS_RUNTIME_TOKEN || true

die() {
  echo "$*" >&2
  exit 1
}

require_secrets() {
  local missing=()
  [[ -n "${VPS_HOST:-}" ]] || missing+=(VPS_HOST)
  [[ -n "${VPS_USER:-}" ]] || missing+=(VPS_USER)
  [[ -n "${VPS_SSH_KEY:-}" ]] || missing+=(VPS_SSH_KEY)
  [[ -n "${VPS_KNOWN_HOSTS:-}" ]] || missing+=(VPS_KNOWN_HOSTS)
  if ((${#missing[@]} > 0)); then
    echo "Missing Actions secrets: ${missing[*]}" >&2
    echo "Add them under Settings, Secrets and variables, Actions. See docs/deploy.md." >&2
    echo "Keep DISCORD_TOKEN in the server .env, not in Actions." >&2
    exit 1
  fi
}

validate() {
  require_secrets
  if [[ ! "$VPS_HOST" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$ ]]; then
    die "VPS_HOST must be a hostname or IPv4 address"
  fi
  if [[ ! "$VPS_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
    die "VPS_USER must be a short lowercase account name"
  fi
  VPS_PORT="${VPS_PORT:-22}"
  if [[ ! "$VPS_PORT" =~ ^[0-9]+$ ]] || ((VPS_PORT < 1 || VPS_PORT > 65535)); then
    die "VPS_PORT must be a TCP port"
  fi
  VPS_APP_DIR="${VPS_APP_DIR:-/opt/ebilbot}"
  if ! APP_DIR=$(APP_DIR="$VPS_APP_DIR" bash "$ROOT/deploy/remote-update.sh" --check-path "$VPS_APP_DIR"); then
    exit 1
  fi
  if [[ "$VPS_SSH_KEY" != *"PRIVATE KEY"* || ${#VPS_SSH_KEY} -lt 40 ]]; then
    die "VPS_SSH_KEY must be the deploy private key"
  fi
  if [[ "$VPS_KNOWN_HOSTS" == *"PRIVATE KEY"* ]]; then
    die "VPS_KNOWN_HOSTS looks like a private key. Use the ssh-keyscan output there."
  fi
  if [[ -z "${VPS_KNOWN_HOSTS//[[:space:]]/}" ]]; then
    die "VPS_KNOWN_HOSTS is empty"
  fi
}

write_secrets() {
  umask 077
  secret_dir=$(mktemp -d)
  printf '%s\n' "$VPS_SSH_KEY" | tr -d '\r' > "$secret_dir/id"
  printf '%s\n' "$VPS_KNOWN_HOSTS" | tr -d '\r' > "$secret_dir/known_hosts"
  chmod 600 "$secret_dir/id" "$secret_dir/known_hosts"
  SSH=(
    ssh
    -i "$secret_dir/id"
    -p "$VPS_PORT"
    -o BatchMode=yes
    -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=$secret_dir/known_hosts"
    -o IdentitiesOnly=yes
    -o ConnectTimeout=20
  )
}

cleanup() {
  if [[ -n "${secret_dir:-}" && -d "$secret_dir" ]]; then
    rm -rf "$secret_dir"
  fi
}
trap cleanup EXIT

remote() {
  "${SSH[@]}" "${VPS_USER}@${VPS_HOST}" "$@"
}

deploy() {
  local quoted_dir
  quoted_dir=$(printf '%q' "$APP_DIR")
  echo "Deploying to ${VPS_USER}@${VPS_HOST}:${VPS_PORT} ${APP_DIR}"
  remote "APP_DIR=${quoted_dir} bash -s -- backup" < "$ROOT/deploy/remote-update.sh"
  rsync -az --delete \
    --exclude '.env' \
    --exclude 'data/' \
    --exclude '.venv/' \
    --exclude '.deno/' \
    --exclude '.java/' \
    --exclude '/lavalink/' \
    --exclude 'youtube-cookies.txt' \
    --exclude '.git/' \
    --exclude '__pycache__/' \
    --exclude '.mypy_cache/' \
    --exclude '.pytest_cache/' \
    --exclude '*.log' \
    --exclude 'deploy/ebilbot.service.rendered' \
    --exclude 'deploy/ebilbot-lavalink.service.rendered' \
    -e "${SSH[*]}" \
    "$ROOT/" "${VPS_USER}@${VPS_HOST}:${APP_DIR}/"
  remote "APP_DIR=${quoted_dir} bash --noprofile --norc ${quoted_dir}/deploy/remote-update.sh apply"
}

mode="${1:-deploy}"
validate
if [[ "$mode" == "--check-only" ]]; then
  echo "VPS settings are present."
  exit 0
fi
if [[ "$mode" != "deploy" ]]; then
  die "usage: push.sh [--check-only]"
fi
write_secrets
deploy
