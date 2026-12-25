#!/usr/bin/env bash
# Update the bot on the VPS. The GitHub Actions runner calls backup before
# rsync and apply after it. .env and data/ are restored if rsync changes them.
set -euo pipefail

_script_source="${BASH_SOURCE[0]:-}"
if [[ -n "$_script_source" ]]; then
  SCRIPT_DIR=$(cd "$(dirname "$_script_source")" && pwd)
else
  SCRIPT_DIR="${APP_DIR:-/opt/ebilbot}/deploy"
fi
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

data_backup_intact() {
  local backup="$BACKUP_DIR/payload/data"
  local live="$APP_DIR/data"
  local path rel
  [[ -d "$live" && ! -L "$live" ]] || return 1
  # The running bot may rewrite state.json between backup and apply.
  # Fail only if rsync removed the directory or a file that was backed up.
  while IFS= read -r -d '' path; do
    rel=${path#"$backup"/}
    if [[ ! -e "$live/$rel" ]]; then
      return 1
    fi
  done < <(find "$backup" -mindepth 1 -print0)
  return 0
}

preserve_server_state() {
  if [[ -f "$BACKUP_DIR/payload/.marker-env" ]]; then
    if [[ ! -f "$APP_DIR/.env" ]] || ! cmp -s "$BACKUP_DIR/payload/.env" "$APP_DIR/.env"; then
      restore_env
      die "rsync changed .env. Restored the server copy and did not restart."
    fi
  fi
  if [[ -f "$BACKUP_DIR/payload/.marker-data" ]]; then
    if ! data_backup_intact; then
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

java_ready() {
  local bin="$1"
  local output major
  [[ -n "$bin" ]] || return 1
  if [[ "$bin" == /* ]]; then
    [[ -x "$bin" ]] || return 1
  else
    command -v "$bin" >/dev/null 2>&1 || return 1
  fi
  output=$("$bin" -version 2>&1) || return 1
  if [[ "$output" =~ version\ \"1\.([0-9]+) ]]; then
    major="${BASH_REMATCH[1]}"
  elif [[ "$output" =~ version\ \"([0-9]+) ]]; then
    major="${BASH_REMATCH[1]}"
  else
    return 1
  fi
  (( major >= 17 ))
}

find_java() {
  if java_ready "$APP_DIR/.java/bin/java"; then
    printf '%s\n' "$APP_DIR/.java/bin/java"
    return 0
  fi
  if command -v java >/dev/null 2>&1 && java_ready "$(command -v java)"; then
    command -v java
    return 0
  fi
  return 1
}

java_arch() {
  case "$(uname -m)" in
    x86_64|amd64) printf '%s\n' "x64" ;;
    aarch64|arm64) printf '%s\n' "aarch64" ;;
    *) return 1 ;;
  esac
}

install_java() {
  local dest="$APP_DIR/.java"
  local bin="$dest/bin/java"
  local arch url archive tmp extracted
  if find_java >/dev/null; then
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1; then
    die "curl is not on PATH. Java 17 or newer cannot be downloaded."
  fi
  if ! command -v tar >/dev/null 2>&1; then
    die "tar is not on PATH. Java 17 or newer cannot be unpacked."
  fi
  if ! arch=$(java_arch); then
    die "Unsupported CPU for the Java runtime. Lavalink needs Java 17 or newer."
  fi
  url="https://api.adoptium.net/v3/binary/latest/21/ga/linux/${arch}/jre/hotspot/normal/eclipse"
  archive=$(mktemp)
  tmp=$(mktemp -d)
  if ! curl -fsSL "$url" -o "$archive"; then
    rm -rf "$archive" "$tmp"
    die "Java 21 JRE download failed"
  fi
  if ! tar -xzf "$archive" -C "$tmp"; then
    rm -rf "$archive" "$tmp"
    die "Java 21 JRE extract failed"
  fi
  extracted=$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)
  if [[ -z "$extracted" || ! -x "$extracted/bin/java" ]]; then
    rm -rf "$archive" "$tmp"
    die "Java 21 JRE archive did not contain bin/java"
  fi
  rm -rf "$dest"
  mv "$extracted" "$dest"
  rm -rf "$archive" "$tmp"
  java_ready "$bin" || die "Java is missing or older than 17 after install"
}

lavalink_config() {
  if [[ -f "$SCRIPT_DIR/lavalink/application.yml" ]]; then
    printf '%s\n' "$SCRIPT_DIR/lavalink/application.yml"
    return 0
  fi
  if [[ -f "$APP_DIR/deploy/lavalink/application.yml" ]]; then
    printf '%s\n' "$APP_DIR/deploy/lavalink/application.yml"
    return 0
  fi
  return 1
}

install_lavalink() {
  local dest="$APP_DIR/lavalink"
  local jar="$dest/Lavalink.jar"
  local version="4.3.0"
  local config
  mkdir -p "$dest/plugins" "$dest/logs"
  config=$(lavalink_config) || die "Lavalink application.yml is missing from deploy/lavalink"
  cp "$config" "$dest/application.yml"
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
  find_java >/dev/null || die "Java 17 or newer is required for Lavalink."
  if ! curl -fsSL "https://github.com/lavalink-devs/Lavalink/releases/download/${version}/Lavalink.jar" -o "$jar.part"; then
    rm -f "$jar.part"
    die "Lavalink.jar download failed"
  fi
  mv "$jar.part" "$jar"
}

lavalink_env() {
  python3 - "$APP_DIR/.env" <<'PY'
from pathlib import Path
import sys
values = {"LAVALINK_HOST": "127.0.0.1", "LAVALINK_PORT": "2333", "LAVALINK_PASSWORD": ""}
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    if key in values:
        values[key] = value.strip().strip("'\"")
print(values["LAVALINK_HOST"])
print(values["LAVALINK_PORT"])
print(values["LAVALINK_PASSWORD"])
PY
}

stop_user_lavalink() {
  local pidfile="$APP_DIR/lavalink/lavalink.pid"
  local pid=""
  if [[ -f "$pidfile" ]]; then
    pid=$(cat "$pidfile" || true)
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
  fi
  pkill -f "$APP_DIR/lavalink/Lavalink.jar" 2>/dev/null || true
}

start_user_lavalink() {
  mkdir -p "$APP_DIR/lavalink/logs"
  stop_user_lavalink
  "$APP_DIR/deploy/lavalink/ensure-running.sh"
}

wait_lavalink() {
  local host port password _
  {
    read -r host
    read -r port
    read -r password
  } < <(lavalink_env)
  [[ -n "$password" ]] || die "LAVALINK_PASSWORD is empty"
  for _ in $(seq 1 45); do
    if curl -fsS -o /dev/null -H "Authorization: ${password}" "http://${host}:${port}/version"; then
      return 0
    fi
    sleep 1
  done
  die "Lavalink did not become ready on ${host}:${port}"
}

lavalink_cron_lines() {
  printf '%s\n' "@reboot $APP_DIR/deploy/lavalink/ensure-running.sh"
  printf '%s\n' "* * * * * $APP_DIR/deploy/lavalink/ensure-running.sh"
}

clear_lavalink_cron() {
  command -v crontab >/dev/null 2>&1 || return 0
  local current
  current=$(crontab -l 2>/dev/null || true)
  printf '%s\n' "$current" | grep -Fv "$APP_DIR/deploy/lavalink/" | crontab - || true
}

ensure_lavalink_cron() {
  command -v crontab >/dev/null 2>&1 || return 0
  local current line
  current=$(crontab -l 2>/dev/null || true)
  current=$(printf '%s\n' "$current" | grep -Fv "$APP_DIR/deploy/lavalink/" || true)
  while IFS= read -r line; do
    current=$(printf '%s\n%s\n' "$current" "$line")
  done < <(lavalink_cron_lines)
  printf '%s\n' "$current" | crontab -
}

install_service() {
  local rendered="$APP_DIR/deploy/ebilbot.service.rendered"
  local lavalink_rendered="$APP_DIR/deploy/ebilbot-lavalink.service.rendered"
  local lavalink_systemd=0
  [[ -f "$rendered" ]] || die "Rendered unit is missing"
  [[ -f "$lavalink_rendered" ]] || die "Rendered Lavalink unit is missing"
  if sudo -n /usr/bin/install -m 644 -o root -g root -T "$lavalink_rendered" /etc/systemd/system/ebilbot-lavalink.service; then
    lavalink_systemd=1
  else
    echo "sudo cannot install ebilbot-lavalink.service. Starting Lavalink as the deploy user." >&2
  fi
  sudo -n /usr/bin/install -m 644 -o root -g root -T "$rendered" /etc/systemd/system/ebilbot.service
  sudo -n /usr/bin/systemctl daemon-reload
  if (( lavalink_systemd )); then
    stop_user_lavalink
    clear_lavalink_cron
    sudo -n /usr/bin/systemctl enable --now ebilbot-lavalink.service
    sudo -n /usr/bin/systemctl restart ebilbot-lavalink.service
    if ! sudo -n /usr/bin/systemctl is-active --quiet ebilbot-lavalink.service; then
      die "ebilbot-lavalink.service is not active. On the server: journalctl -u ebilbot-lavalink.service -n 40 --no-pager"
    fi
  else
    start_user_lavalink
    ensure_lavalink_cron
  fi
  wait_lavalink
  sudo -n /usr/bin/systemctl enable --now ebilbot.service
  sudo -n /usr/bin/systemctl restart ebilbot.service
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
  if [[ "${EBI_DEPLOY_SKIP_INSTALL:-}" != "1" ]]; then
    install_dependencies
    install_deno
    install_java
    install_lavalink
    if ! find_java >/dev/null; then
      die "Java 17 or newer is required for Lavalink."
    fi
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
