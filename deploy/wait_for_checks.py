"""Wait until the CI, Python, and Security workflows succeed for this commit."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse

NEEDED = ("CI", "Python", "Security")
ACCEPTED_EVENTS = {"push", "workflow_dispatch"}
_API_HOST = "api.github.com"
_REPOSITORY = re.compile(r"\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_SHA = re.compile(r"\A[0-9a-fA-F]{40}\Z")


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


def actions_runs_request(repository: str, sha: str, page: int) -> tuple[str, str]:
    """Return the GitHub API host and path for one page of workflow runs.

    The host is a constant. ``repository`` and ``sha`` are checked before they
    are placed in the path, so the request cannot switch to ``file://`` or
    another host.
    """

    if page < 1 or page > 5:
        raise ValueError("page is out of range")
    if _REPOSITORY.fullmatch(repository) is None or _SHA.fullmatch(sha) is None:
        raise ValueError("GITHUB_REPOSITORY or GITHUB_SHA is not safe to put in a URL")
    owner, name = repository.split("/", 1)
    path = "/repos/{owner}/{name}/actions/runs".format(
        owner=urllib.parse.quote(owner, safe=""),
        name=urllib.parse.quote(name, safe=""),
    )
    query = urllib.parse.urlencode(
        [("head_sha", sha), ("per_page", "100"), ("page", str(page))]
    )
    return _API_HOST, f"{path}?{query}"


def _fetch_runs(repository: str, sha: str, token: str) -> list[dict[str, object]]:
    # Imported here so pytest can load the classifier without this package.
    # The deploy workflow installs requests==2.34.2 before it runs this script.
    import requests

    runs: list[dict[str, object]] = []
    for page in range(1, 6):
        host, target = actions_runs_request(repository, sha, page)
        if host != _API_HOST or not target.startswith("/repos/"):
            raise ValueError("refusing to call a URL outside the GitHub API")
        try:
            response = requests.get(
                "https://api.github.com" + target,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "ebilbot-deploy",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=30,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise OSError("GitHub Actions request failed") from exc
        if response.status_code != 200:
            print(f"GitHub Actions API returned HTTP {response.status_code}.", file=sys.stderr)
            raise SystemExit(1)
        payload = response.json()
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
        except (OSError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
            print(
                f"GitHub Actions API request failed: {exc.__class__.__name__}.",
                file=sys.stderr,
            )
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
