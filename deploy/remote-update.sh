#!/usr/bin/env bash
# Update the bot on the VPS. The GitHub Actions runner calls backup before
# rsync and apply after it. .env and data/ are restored if rsync changes them.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APP_DIR="${APP_DIR:-/opt/ebilbot}"
BACKUP_DIR="${BACKUP_DIR:-${HOME:-}/.ebilbot-deploy-backup}"

die() {
  echo "$*" >&2
  exit 1
}

normalize_app_dir() {
  local dir="${1%/}"
  if [[ -z "$dir" || "$dir" != /* || "$dir" == "/" ]]; then
    die "APP_DIR must be an absolute directory"
  fi
  if [[ "$dir" == *..* || "$dir" == *//* || "$dir" == *" "* ]]; then
    die "APP_DIR is not a safe path"
  fi
  if [[ "${EBI_DEPLOY_ALLOW_ANY_DIR:-}" != "1" ]]; then
    if [[ ! "$dir" =~ ^/(opt|srv)/[A-Za-z0-9._/-]+$ || "$dir" == "/opt" || "$dir" == "/srv" ]]; then
      die "APP_DIR must be a directory under /opt or /srv"
    fi
  fi
  printf '%s\n' "$dir"
}

valid_account() {
  [[ "$1" =~ ^[A-Za-z_][A-Za-z0-9_-]{0,31}$ ]]
}

render_unit() {
  local user="$1"
  local group="$2"
  local dir="$3"
  local line
  valid_account "$user" || die "Service user is not a safe account name"
  valid_account "$group" || die "Service group is not a safe account name"
  while IFS= read -r line || [[ -n "$line" ]]; do
    line=${line//@APP_DIR@/$dir}
    line=${line//@APP_USER@/$user}
    line=${line//@APP_GROUP@/$group}
    printf '%s\n' "$line"
  done < "$SCRIPT_DIR/ebilbot.service"
}

render_lavalink_unit() {
  local user="$1"
  local group="$2"
  local dir="$3"
  local line
  valid_account "$user" || die "Service user is not a safe account name"
  valid_account "$group" || die "Service group is not a safe account name"
  while IFS= read -r line || [[ -n "$line" ]]; do
    line=${line//@APP_DIR@/$dir}
    line=${line//@APP_USER@/$user}
    line=${line//@APP_GROUP@/$group}
    printf '%s\n' "$line"
  done < "$SCRIPT_DIR/ebilbot-lavalink.service"
}

require_home() {
  if [[ -z "${HOME:-}" || "$HOME" == "/" || "$HOME" != /* ]]; then
    die "HOME must be the deploy user's home directory"
  fi
}

refuse_root() {
  if [[ "$(id -u)" -eq 0 ]]; then
    die "Refusing to deploy as root"
  fi
}

backup() {
  refuse_root
  require_home
  APP_DIR=$(normalize_app_dir "$APP_DIR")
  [[ -d "$APP_DIR" && ! -L "$APP_DIR" ]] || die "Create $APP_DIR owned by the deploy user before the first deploy"
  if [[ -L "$APP_DIR/.env" || -L "$APP_DIR/data" ]]; then
    die "Refusing to deploy while .env or data/ is a symlink"
  fi
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
  rm -rf "$BACKUP_DIR/payload"
  mkdir -p "$BACKUP_DIR/payload"
  chmod 700 "$BACKUP_DIR/payload"
  if [[ -f "$APP_DIR/.env" ]]; then
    cp -a "$APP_DIR/.env" "$BACKUP_DIR/payload/.env"
    chmod 600 "$BACKUP_DIR/payload/.env"
    : > "$BACKUP_DIR/payload/.marker-env"
  fi
  if [[ -d "$APP_DIR/data" ]]; then
    cp -a "$APP_DIR/data" "$BACKUP_DIR/payload/data"
    : > "$BACKUP_DIR/payload/.marker-data"
  fi
}

restore_env() {
  cp -a "$BACKUP_DIR/payload/.env" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
}

restore_data() {
  rm -rf "$APP_DIR/data"
  cp -a "$BACKUP_DIR/payload/data" "$APP_DIR/data"
}

preserve_server_state() {
  if [[ -f "$BACKUP_DIR/payload/.marker-env" ]]; then
    if [[ ! -f "$APP_DIR/.env" ]] || ! cmp -s "$BACKUP_DIR/payload/.env" "$APP_DIR/.env"; then
      restore_env
      die "rsync changed .env. Restored the server copy and did not restart."
    fi
  fi
  if [[ -f "$BACKUP_DIR/payload/.marker-data" ]]; then
    if [[ ! -d "$APP_DIR/data" ]] || ! diff -qr "$BACKUP_DIR/payload/data" "$APP_DIR/data" >/dev/null; then
      restore_data
      die "rsync changed data/. Restored the server copy and did not restart."
    fi
  fi
}

install_dependencies() {
  [[ -f "$APP_DIR/requirements.txt" ]] || die "requirements.txt is missing from $APP_DIR"
  if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    die "python3 3.11 or newer is required"
  fi
  if ! python3 -m venv "$APP_DIR/.venv"; then
    die "python3 -m venv failed. Install the python3-venv package."
  fi
  "$APP_DIR/.venv/bin/pip" install --disable-pip-version-check "pip==26.3.1"
  "$APP_DIR/.venv/bin/pip" install --disable-pip-version-check -r "$APP_DIR/requirements.txt"
}

deno_ready() {
  local bin="$1"
  local version major rest minor
  [[ -x "$bin" ]] || return 1
  version=$("$bin" --version 2>/dev/null | awk 'NR==1 {print $2}')
  [[ "$version" =~ ^[0-9]+\.[0-9]+ ]] || return 1
  major=${version%%.*}
  rest=${version#*.}
  minor=${rest%%.*}
  (( major > 2 || (major == 2 && minor >= 3) ))
}

deno_zip_name() {
  local arch
  arch=$(uname -m)
  case "$arch" in
    x86_64|amd64) printf '%s\n' "deno-x86_64-unknown-linux-gnu.zip" ;;
    aarch64|arm64) printf '%s\n' "deno-aarch64-unknown-linux-gnu.zip" ;;
    *) return 1 ;;
  esac
}

extract_deno_zip() {
  local archive="$1"
  local dest="$2"
  mkdir -p "$dest/bin"
  if command -v unzip >/dev/null 2>&1; then
    unzip -o -q "$archive" -d "$dest/bin"
    return
  fi
  python3 - "$archive" "$dest/bin" <<'PY'
import sys
import zipfile
from pathlib import Path

archive = Path(sys.argv[1])
dest = Path(sys.argv[2])
dest.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(archive) as bundle:
    bundle.extract("deno", dest)
binary = dest / "deno"
binary.chmod(0o755)
PY
}

install_deno() {
  local dest="$APP_DIR/.deno"
  local bin="$dest/bin/deno"
  local zip_name archive
  if deno_ready "$bin"; then
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1; then
    echo "curl is not on PATH. Deno was not installed. YouTube playback needs Deno 2.3 or newer." >&2
    return 0
  fi
  mkdir -p "$dest"
  if command -v unzip >/dev/null 2>&1; then
    if curl -fsSL https://deno.land/install.sh | DENO_INSTALL="$dest" sh -s -- -y && deno_ready "$bin"; then
      return 0
    fi
    echo "Deno installer did not leave a usable binary. Trying the release zip." >&2
  else
    echo "unzip is not on PATH. Extracting the Deno release zip with python3." >&2
  fi
  if ! zip_name=$(deno_zip_name); then
    echo "Unsupported CPU for the Deno zip. YouTube playback needs Deno 2.3 or newer." >&2
    return 0
  fi
  archive=$(mktemp)
  if ! curl -fsSL "https://github.com/denoland/deno/releases/latest/download/${zip_name}" -o "$archive"; then
    rm -f "$archive"
    echo "Deno zip download failed. YouTube playback needs Deno 2.3 or newer in $dest/bin." >&2
    return 0
  fi
  if ! extract_deno_zip "$archive" "$dest"; then
    rm -f "$archive"
    echo "Deno zip extract failed. Install unzip or keep python3 available, then redeploy." >&2
    return 0
  fi
  rm -f "$archive"
  if ! deno_ready "$bin"; then
    echo "Deno is missing or older than 2.3 after install. YouTube playback will fail." >&2
  fi
}

ensure_lavalink_password() {
  if grep -Eq '^LAVALINK_PASSWORD=.+' "$APP_DIR/.env"; then
    return 0
  fi
  local password
  password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  if grep -Eq '^LAVALINK_PASSWORD=' "$APP_DIR/.env"; then
    python3 - "$APP_DIR/.env" "$password" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
password = sys.argv[2]
lines = path.read_text(encoding="utf-8").splitlines()
written = False
out = []
for line in lines:
    if line.startswith("LAVALINK_PASSWORD="):
        out.append(f"LAVALINK_PASSWORD={password}")
        written = True
    else:
        out.append(line)
if not written:
    out.append(f"LAVALINK_PASSWORD={password}")
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
  else
    printf '\nLAVALINK_PASSWORD=%s\n' "$password" >> "$APP_DIR/.env"
  fi
  chmod 600 "$APP_DIR/.env"
}

install_lavalink() {
  local dest="$APP_DIR/lavalink"
  local jar="$dest/Lavalink.jar"
  local version="4.3.0"
  mkdir -p "$dest/plugins" "$dest/logs"
  cp "$APP_DIR/deploy/lavalink/application.yml" "$dest/application.yml"
  if [[ -f "$jar" ]] && "$APP_DIR/.venv/bin/python" - "$jar" <<'PY'
import sys
from pathlib import Path
print(Path(sys.argv[1]).stat().st_size)
raise SystemExit(0 if Path(sys.argv[1]).stat().st_size > 1_000_000 else 1)
PY
  then
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1; then
    die "curl is not on PATH. Lavalink.jar cannot be downloaded."
  fi
  if ! command -v java >/dev/null 2>&1; then
    die "java is not on PATH. Install a Java 17+ runtime for Lavalink."
  fi
  if ! curl -fsSL "https://github.com/lavalink-devs/Lavalink/releases/download/${version}/Lavalink.jar" -o "$jar.part"; then
    rm -f "$jar.part"
    die "Lavalink.jar download failed"
  fi
  mv "$jar.part" "$jar"
}

install_service() {
  local rendered="$APP_DIR/deploy/ebilbot.service.rendered"
  local lavalink_rendered="$APP_DIR/deploy/ebilbot-lavalink.service.rendered"
  [[ -f "$rendered" ]] || die "Rendered unit is missing"
  [[ -f "$lavalink_rendered" ]] || die "Rendered Lavalink unit is missing"
  sudo -n /usr/bin/install -m 644 -o root -g root -T "$lavalink_rendered" /etc/systemd/system/ebilbot-lavalink.service
  sudo -n /usr/bin/install -m 644 -o root -g root -T "$rendered" /etc/systemd/system/ebilbot.service
  sudo -n /usr/bin/systemctl daemon-reload
  sudo -n /usr/bin/systemctl enable --now ebilbot-lavalink.service
  sudo -n /usr/bin/systemctl restart ebilbot-lavalink.service
  sudo -n /usr/bin/systemctl enable --now ebilbot.service
  sudo -n /usr/bin/systemctl restart ebilbot.service
  if ! sudo -n /usr/bin/systemctl is-active --quiet ebilbot-lavalink.service; then
    die "ebilbot-lavalink.service is not active. On the server: journalctl -u ebilbot-lavalink.service -n 40 --no-pager"
  fi
  if ! sudo -n /usr/bin/systemctl is-active --quiet ebilbot.service; then
    die "ebilbot.service is not active. On the server: journalctl -u ebilbot.service -n 40 --no-pager"
  fi
}

apply() {
  local user group
  refuse_root
  require_home
  APP_DIR=$(normalize_app_dir "$APP_DIR")
  [[ -d "$APP_DIR" && ! -L "$APP_DIR" ]] || die "APP_DIR does not exist: $APP_DIR"
  if [[ -L "$APP_DIR/.env" || -L "$APP_DIR/data" ]]; then
    die "Refusing to deploy while .env or data/ is a symlink"
  fi
  preserve_server_state
  if [[ ! -f "$APP_DIR/.env" ]]; then
    die "Create $APP_DIR/.env on the server from .env.example. Do not put DISCORD_TOKEN in GitHub Actions."
  fi
  chmod 600 "$APP_DIR/.env"
  mkdir -p "$APP_DIR/data" "$APP_DIR/deploy"
  user="${APP_USER:-$(id -un)}"
  group="${APP_GROUP:-$(id -gn)}"
  render_unit "$user" "$group" "$APP_DIR" > "$APP_DIR/deploy/ebilbot.service.rendered"
  render_lavalink_unit "$user" "$group" "$APP_DIR" > "$APP_DIR/deploy/ebilbot-lavalink.service.rendered"
  ensure_lavalink_password
  if ! command -v java >/dev/null 2>&1; then
    echo "java is not on PATH. Lavalink needs Java 17 or newer." >&2
  fi
  if [[ "${EBI_DEPLOY_SKIP_INSTALL:-}" != "1" ]]; then
    install_dependencies
    install_deno
    install_lavalink
  fi
  if ! deno_ready "$APP_DIR/.deno/bin/deno" && ! command -v deno >/dev/null 2>&1; then
    echo "Deno is not installed. YouTube links and search need Deno 2.3 or newer." >&2
  fi
  if [[ "${EBI_DEPLOY_SKIP_SYSTEMD:-}" == "1" ]]; then
    exit 0
  fi
  install_service
}

mode="${1:-}"
case "$mode" in
  --check-path)
    [[ -n "${2:-}" ]] || die "usage: remote-update.sh --check-path PATH"
    normalize_app_dir "$2"
    ;;
  --render)
    APP_DIR=$(normalize_app_dir "$APP_DIR")
    render_unit "${APP_USER:-$(id -un)}" "${APP_GROUP:-$(id -gn)}" "$APP_DIR"
    ;;
  backup)
    backup
    ;;
  apply)
    apply
    ;;
  *)
    die "usage: remote-update.sh {backup|apply|--check-path PATH|--render}"
    ;;
esac
