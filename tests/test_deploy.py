from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REMOTE = ROOT / "deploy" / "remote-update.sh"
PUSH = ROOT / "deploy" / "push.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"


def run(
    script: Path,
    *args: str,
    env: dict[str, str] | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.pop("APP_DIR", None)
    merged.pop("APP_USER", None)
    merged.pop("APP_GROUP", None)
    if env:
        merged.update(env)
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=ROOT,
        env=merged,
        text=True,
        capture_output=True,
        check=check,
    )


def test_classify_waits_fails_and_ignores_pull_requests() -> None:
    from deploy.wait_for_checks import classify

    runs = [
        {"name": "CI", "event": "push", "status": "completed", "conclusion": "success", "created_at": "1"},
        {"name": "Python", "event": "push", "status": "in_progress", "conclusion": None, "created_at": "1"},
        {"name": "Security", "event": "pull_request", "status": "completed", "conclusion": "failure", "created_at": "9"},
        {"name": "Deploy", "event": "push", "status": "in_progress", "conclusion": None, "created_at": "1"},
    ]
    assert classify(runs) == ("wait", ["Python", "Security"])

    runs[1] = {
        "name": "Python",
        "event": "push",
        "status": "completed",
        "conclusion": "failure",
        "created_at": "2",
    }
    assert classify(runs) == ("fail", ["Python"])

    runs[1] = {
        "name": "Python",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "created_at": "3",
    }
    runs.append(
        {
            "name": "Security",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "created_at": "4",
        }
    )
    assert classify(runs) == ("ok", [])


def test_actions_runs_request_stays_on_the_github_api() -> None:
    from deploy.wait_for_checks import actions_runs_request

    host, target = actions_runs_request("repLLEH/Discord-Bot", "a" * 40, 2)
    assert host == "api.github.com"
    assert target.startswith("/repos/repLLEH/Discord-Bot/actions/runs?")
    assert "head_sha=" + ("a" * 40) in target
    assert "page=2" in target
    assert "://" not in target


def test_actions_runs_request_rejects_a_rewritten_url() -> None:
    from deploy.wait_for_checks import actions_runs_request

    with pytest.raises(ValueError):
        actions_runs_request("file://etc/passwd", "a" * 40, 1)
    with pytest.raises(ValueError):
        actions_runs_request("repLLEH/../Discord-Bot", "a" * 40, 1)
    with pytest.raises(ValueError):
        actions_runs_request("repLLEH/Discord-Bot", "not-a-sha", 1)
    with pytest.raises(ValueError):
        actions_runs_request("repLLEH/Discord-Bot", "a" * 40, 0)


def test_newer_success_replaces_an_older_failure() -> None:
    from deploy.wait_for_checks import classify

    runs = [
        {
            "name": name,
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "created_at": "2",
        }
        for name in ("CI", "Python", "Security")
    ]
    runs.append(
        {
            "name": "CI",
            "event": "push",
            "status": "completed",
            "conclusion": "failure",
            "created_at": "1",
        }
    )
    assert classify(runs) == ("ok", [])


def test_app_dir_rejects_paths_outside_opt_and_srv() -> None:
    assert run(REMOTE, "--check-path", "/opt/ebilbot").returncode == 0
    assert run(REMOTE, "--check-path", "/srv/ebilbot").returncode == 0
    for path in ("/", "/opt", "/home/ebilbot", "/opt/../etc", "ebilbot", "/tmp/ebilbot"):
        result = run(REMOTE, "--check-path", path)
        assert result.returncode != 0, path


def test_render_fills_unit_placeholders() -> None:
    result = run(
        REMOTE,
        "--render",
        env={"APP_DIR": "/opt/ebilbot", "APP_USER": "ebilbot", "APP_GROUP": "ebilbot"},
    )
    assert result.returncode == 0
    assert "User=ebilbot" in result.stdout
    assert "WorkingDirectory=/opt/ebilbot" in result.stdout
    assert "ExecStart=/opt/ebilbot/.venv/bin/python -m ebilbot" in result.stdout
    assert "EnvironmentFile=/opt/ebilbot/.env" in result.stdout
    assert "ReadWritePaths=/opt/ebilbot/data" in result.stdout
    assert "Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" in result.stdout
    assert ".deno" not in result.stdout
    assert "StandardOutput=journal" in result.stdout
    assert "StartLimitIntervalSec=300" in result.stdout
    assert "@APP_" not in result.stdout


def _server(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    home = tmp_path / "home"
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    (app / "deploy").mkdir()
    home.mkdir()
    secret = "server-secret-value"
    (app / ".env").write_text(f"DISCORD_TOKEN={secret}\n", encoding="utf-8")
    (app / "data" / "state.json").write_text('{"kept":true}\n', encoding="utf-8")
    env = {
        "HOME": str(home),
        "APP_DIR": str(app),
        "APP_USER": "ebilbot",
        "APP_GROUP": "ebilbot",
        "EBI_DEPLOY_ALLOW_ANY_DIR": "1",
        "EBI_DEPLOY_SKIP_INSTALL": "1",
        "EBI_DEPLOY_SKIP_SYSTEMD": "1",
    }
    return home, app, env


def test_apply_restores_env_and_does_not_print_it(tmp_path: Path) -> None:
    _home, app, env = _server(tmp_path)
    assert run(REMOTE, "backup", env=env).returncode == 0
    (app / ".env").write_text("DISCORD_TOKEN=replaced\n", encoding="utf-8")
    result = run(REMOTE, "apply", env=env)
    assert result.returncode != 0
    assert (app / ".env").read_text(encoding="utf-8") == "DISCORD_TOKEN=server-secret-value\n"
    combined = result.stdout + result.stderr
    assert "server-secret-value" not in combined
    assert "replaced" not in combined


def test_apply_allows_live_bot_to_rewrite_state(tmp_path: Path) -> None:
    _home, app, env = _server(tmp_path)
    assert run(REMOTE, "backup", env=env).returncode == 0
    (app / "data" / "state.json").write_text('{"kept":false,"live":true}\n', encoding="utf-8")
    result = run(REMOTE, "apply", env=env)
    assert result.returncode == 0, result.stderr
    assert (app / "data" / "state.json").read_text(encoding="utf-8") == '{"kept":false,"live":true}\n'


def test_apply_restores_data_when_a_saved_file_disappears(tmp_path: Path) -> None:
    _home, app, env = _server(tmp_path)
    assert run(REMOTE, "backup", env=env).returncode == 0
    (app / "data" / "state.json").unlink()
    result = run(REMOTE, "apply", env=env)
    assert result.returncode != 0
    assert (app / "data" / "state.json").read_text(encoding="utf-8") == '{"kept":true}\n'
    assert "rsync changed data/" in result.stderr


def test_apply_keeps_state_and_renders_unit(tmp_path: Path) -> None:
    _home, app, env = _server(tmp_path)
    assert run(REMOTE, "backup", env=env).returncode == 0
    result = run(REMOTE, "apply", env=env)
    assert result.returncode == 0, result.stderr
    assert (app / "data" / "state.json").read_text(encoding="utf-8") == '{"kept":true}\n'
    rendered = (app / "deploy" / "ebilbot.service.rendered").read_text(encoding="utf-8")
    lavalink = (app / "deploy" / "ebilbot-lavalink.service.rendered").read_text(encoding="utf-8")
    assert f"WorkingDirectory={app}" in rendered
    assert "server-secret-value" not in rendered
    assert "MemoryMax=768M" in lavalink
    assert "-Xmx384m" in (ROOT / "deploy" / "lavalink" / "start.sh").read_text(encoding="utf-8")
    env_text = (app / ".env").read_text(encoding="utf-8")
    assert "LAVALINK_PASSWORD=" in env_text
    assert "server-secret-value" not in env_text.split("LAVALINK_PASSWORD=", 1)[-1]
    assert oct((app / ".env").stat().st_mode & 0o777) == "0o600"


def test_apply_stops_when_env_is_missing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    app = tmp_path / "app"
    home.mkdir()
    app.mkdir()
    result = run(
        REMOTE,
        "apply",
        env={
            "HOME": str(home),
            "APP_DIR": str(app),
            "EBI_DEPLOY_ALLOW_ANY_DIR": "1",
            "EBI_DEPLOY_SKIP_INSTALL": "1",
            "EBI_DEPLOY_SKIP_SYSTEMD": "1",
        },
    )
    assert result.returncode != 0
    assert "DISCORD_TOKEN" in result.stderr
    assert not (app / "deploy" / "ebilbot.service.rendered").exists()


def test_push_check_does_not_connect_or_print_the_key(tmp_path: Path) -> None:
    marker = "PRIVATE" + " KEY"
    key = marker + " " + ("k" * 48)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    called = tmp_path / "ssh-called"
    for name in ("ssh", "rsync"):
        program = bin_dir / name
        program.write_text(
            f"#!/bin/sh\ntouch {called}\nexit 99\n",
            encoding="utf-8",
        )
        program.chmod(0o755)
    env = {
        "HOME": str(tmp_path / "home"),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "VPS_HOST": "203.0.113.10",
        "VPS_USER": "ebilbot",
        "VPS_SSH_KEY": key,
        "VPS_KNOWN_HOSTS": "203.0.113.10 ssh-ed25519 AAAA",
        "VPS_PORT": "",
        "VPS_APP_DIR": "",
    }
    (tmp_path / "home").mkdir()
    result = run(PUSH, "--check-only", env=env)
    assert result.returncode == 0, result.stderr
    assert not called.exists()
    assert key not in result.stdout + result.stderr

    env["VPS_HOST"] = "bad host"
    rejected = run(PUSH, "--check-only", env=env)
    assert rejected.returncode != 0
    assert key not in rejected.stdout + rejected.stderr
    assert not called.exists()


def test_failed_ssh_removes_the_key_and_skips_rsync(tmp_path: Path) -> None:
    marker = "PRIVATE" + " KEY"
    key = marker + " " + ("k" * 48)
    known = "203.0.113.10 ssh-ed25519 " + ("A" * 24)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls"
    key_path_file = tmp_path / "key-path"
    ssh = bin_dir / "ssh"
    ssh.write_text(
        "#!/bin/bash\n"
        f"printf '%s\\n' \"$@\" >> {log}\n"
        f"printf '%s\\n' \"$2\" > {key_path_file}\n"
        "cat >/dev/null\n"
        "exit 1\n",
        encoding="utf-8",
    )
    ssh.chmod(0o755)
    rsync = bin_dir / "rsync"
    rsync.write_text(
        f"#!/bin/sh\nprintf 'rsync\\n' >> {log}\nexit 0\n",
        encoding="utf-8",
    )
    rsync.chmod(0o755)
    (tmp_path / "home").mkdir()
    result = run(
        PUSH,
        env={
            "HOME": str(tmp_path / "home"),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "VPS_HOST": "203.0.113.10",
            "VPS_USER": "ebilbot",
            "VPS_SSH_KEY": key,
            "VPS_KNOWN_HOSTS": known,
        },
    )
    assert result.returncode != 0
    recorded = log.read_text(encoding="utf-8")
    assert "BatchMode=yes" in recorded
    assert "StrictHostKeyChecking=yes" in recorded
    assert "rsync" not in recorded
    assert key not in recorded
    assert known not in recorded
    key_path = Path(key_path_file.read_text(encoding="utf-8").strip())
    assert not key_path.exists()
    assert not key_path.parent.exists()


def test_push_reports_missing_secrets_by_name(tmp_path: Path) -> None:
    marker = "PRIVATE" + " KEY"
    key = marker + " " + ("k" * 48)
    result = run(
        PUSH,
        "--check-only",
        env={
            "HOME": str(tmp_path),
            "VPS_HOST": "",
            "VPS_USER": "ebilbot",
            "VPS_SSH_KEY": key,
            "VPS_KNOWN_HOSTS": "203.0.113.10 ssh-ed25519 AAAA",
        },
    )
    assert result.returncode != 0
    assert "VPS_HOST" in result.stderr
    assert key not in result.stderr


def test_push_rejects_a_private_key_pasted_into_known_hosts(tmp_path: Path) -> None:
    marker = "PRIVATE" + " KEY"
    result = run(
        PUSH,
        "--check-only",
        env={
            "HOME": str(tmp_path),
            "VPS_HOST": "203.0.113.10",
            "VPS_USER": "ebilbot",
            "VPS_SSH_KEY": marker + " " + ("k" * 48),
            "VPS_KNOWN_HOSTS": marker,
        },
    )
    assert result.returncode != 0
    assert "VPS_KNOWN_HOSTS" in result.stderr


def test_deploy_workflow_stays_off_pull_requests_and_bot_secrets() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request:" not in text
    assert "continue-on-error" not in text
    for name in (
        "DISCORD_TOKEN",
        "TWITCH_CLIENT_ID",
        "TWITCH_CLIENT_SECRET",
    ):
        assert name not in text
    for line in text.splitlines():
        if "uses:" not in line:
            continue
        pinned = line.split("uses:", 1)[1]
        assert "@" in pinned
        assert "@v" not in pinned
    push = PUSH.read_text(encoding="utf-8")
    assert "--exclude '.env'" in push
    assert "--exclude 'data/'" in push
    assert "--exclude '.deno/'" in push
    assert "--exclude '.java/'" in push
    assert "--exclude '/lavalink/'" in push
    assert "--exclude 'lavalink/'" not in push
    assert "--exclude 'youtube-cookies.txt'" in push
    assert "--delete-excluded" not in push
    remote = REMOTE.read_text(encoding="utf-8")
    assert "install_deno" not in remote
    assert "deno-x86_64-unknown-linux-gnu.zip" not in remote
    assert "api.adoptium.net/v3/binary/latest/21/ga/linux/" in remote
    assert "install_java" in remote
    assert 'SCRIPT_DIR/lavalink/application.yml' in remote
    assert "start_user_lavalink" in remote
    assert "sudo cannot install ebilbot-lavalink.service" in remote
    assert "wait_lavalink" in remote
    assert "ensure-running.sh" in remote
    assert "* * * * *" in remote


@pytest.mark.parametrize(
    "secret",
    ["VPS_HOST", "VPS_USER", "VPS_SSH_KEY", "VPS_KNOWN_HOSTS"],
)
def test_workflow_passes_connection_secrets_only(secret: str) -> None:
    assert f"secrets.{secret}" in WORKFLOW.read_text(encoding="utf-8")
