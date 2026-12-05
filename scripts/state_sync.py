"""Periodically commit state.json while the continuous bot is running.

GitHub Actions only exposes the workspace to the dashboard through the
repository, so a long-running job must push snapshots instead of waiting for
the final cleanup step.  This process is intentionally best-effort: a failed
push is retried on the next interval and never stops the trading loop.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=os.environ.get("GITHUB_WORKSPACE") or os.getcwd(),
        text=True,
        capture_output=True,
    )


def _log(message: str) -> None:
    print(f"state-sync: {message}", flush=True)


def main() -> int:
    root = os.environ.get("GITHUB_WORKSPACE") or os.getcwd()
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    interval = max(60, int(os.environ.get("STATE_SYNC_INTERVAL", "300")))
    os.chdir(root)
    _run("git", "config", "user.name", "flipper-bot")
    _run("git", "config", "user.email", "flipper-bot@users.noreply.github.com")
    _log(f"started root={root} branch={branch} interval={interval}s")

    while True:
        time.sleep(interval)
        _run("git", "add", "state.json")
        if _run("git", "diff", "--cached", "--quiet").returncode == 0:
            continue

        commit = _run(
            "git", "commit", "-m", "chore: live state sync [skip ci]"
        )
        if commit.returncode != 0:
            _log(f"commit skipped: {commit.stderr.strip()[:160]}")
            continue

        pushed = False
        for attempt in range(1, 4):
            push = _run("git", "push", "origin", f"HEAD:{branch}")
            if push.returncode == 0:
                pushed = True
                break
            _log(f"push attempt {attempt} failed: {push.stderr.strip()[:160]}")
            pull = _run(
                "git", "pull", "--rebase", "--autostash", "origin", branch
            )
            if pull.returncode != 0:
                _run("git", "rebase", "--abort")
                _log(f"pull/rebase failed: {pull.stderr.strip()[:160]}")
            time.sleep(5)

        if pushed:
            _log("state pushed")
        else:
            _log("state push deferred to next interval")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
    except Exception as exc:  # pragma: no cover - runner diagnostics
        print(f"state-sync fatal: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
