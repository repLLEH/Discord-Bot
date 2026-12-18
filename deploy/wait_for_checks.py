"""Wait until the CI, Python, and Security workflows succeed for this commit."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

NEEDED = ("CI", "Python", "Security")
ACCEPTED_EVENTS = {"push", "workflow_dispatch"}


def classify(
    runs: list[dict[str, object]],
    needed: tuple[str, ...] = NEEDED,
) -> tuple[str, list[str]]:
    """Return ``ok``, ``wait``, or ``fail`` and the workflow names involved.

    Pull-request runs are ignored. A newer run of the same workflow replaces
    an older one. A completed run that is not a success fails the gate even
    when another required workflow is still pending.
    """

    latest: dict[str, dict[str, object]] = {}
    for run in runs:
        name = run.get("name")
        if not isinstance(name, str) or name not in needed:
            continue
        event = run.get("event")
        if event not in ACCEPTED_EVENTS:
            continue
        previous = latest.get(name)
        created = str(run.get("created_at", ""))
        if previous is None or created >= str(previous.get("created_at", "")):
            latest[name] = run

    failed: list[str] = []
    pending: list[str] = []
    for name in needed:
        run = latest.get(name)
        if run is None or run.get("status") != "completed":
            pending.append(name)
            continue
        if run.get("conclusion") != "success":
            failed.append(name)
    if failed:
        return "fail", failed
    if pending:
        return "wait", pending
    return "ok", []


def _fetch_runs(repository: str, sha: str, token: str) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    for page in range(1, 6):
        url = (
            f"https://api.github.com/repos/{repository}/actions/runs"
            f"?head_sha={sha}&per_page=100&page={page}"
        )
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "ebilbot-deploy",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
        batch = payload.get("workflow_runs", [])
        if not isinstance(batch, list):
            raise RuntimeError("GitHub Actions API returned an unexpected payload")
        runs.extend(item for item in batch if isinstance(item, dict))
        if len(batch) < 100:
            break
    return runs


def main() -> None:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    sha = os.environ.get("GITHUB_SHA", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    if not repository or not sha or not token:
        print("GITHUB_REPOSITORY, GITHUB_SHA, and GITHUB_TOKEN are required.", file=sys.stderr)
        raise SystemExit(1)
    timeout = int(os.environ.get("CHECK_TIMEOUT_SECONDS", "1500"))
    interval = int(os.environ.get("CHECK_INTERVAL_SECONDS", "20"))
    deadline = time.monotonic() + timeout
    while True:
        try:
            runs = _fetch_runs(repository, sha, token)
        except urllib.error.HTTPError as exc:
            print(f"GitHub Actions API returned HTTP {exc.code}.", file=sys.stderr)
            raise SystemExit(1) from exc
        decision, names = classify(runs)
        if decision == "ok":
            print("CI, Python, and Security succeeded.")
            return
        if decision == "fail":
            print(
                "Not deploying. These workflows did not succeed: " + ", ".join(names),
                file=sys.stderr,
            )
            raise SystemExit(1)
        if time.monotonic() >= deadline:
            print(
                "Timed out waiting for: " + ", ".join(names),
                file=sys.stderr,
            )
            raise SystemExit(1)
        print("Waiting for: " + ", ".join(names))
        time.sleep(interval)


if __name__ == "__main__":
    main()
