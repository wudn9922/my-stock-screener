"""Decide whether a Pages deployment is still needed, without cancelling any run.

Every deployment pins the latest main and generated tips, so of a burst only the newest
run has to deploy. Older ones used to be cancelled by the concurrency group, and each
cancellation is reported by GitHub like a failure (70 on 2026-12-22). Now an older run sees
the newer one and finishes normally, and a newer run waits for a deployment under way.
"""
import argparse
import json
import os
import time
import urllib.request

POLL_SECONDS = 15
WAIT_LIMIT_SECONDS = 2400  # longer than one deployment with its retry
UNFINISHED = frozenset({"in_progress", "queued", "pending", "waiting", "requested"})


def read_runs():
    request = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/"
        "generated-pages.yml/runs?branch=main&per_page=50",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return [(run["id"], run["status"]) for run in json.load(response)["workflow_runs"]]


def superseded(fetch, me, *, hold=0, sleep=time.sleep, clock=time.monotonic):
    """True once a newer run is at work; False when this run should deploy.

    hold: stay at least this long (the pause before a retry) unless a newer run takes over."""
    start, seen, errors = clock(), set(), 0
    while True:
        try:
            runs, errors = fetch(), 0
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors += 1
            print(f"Run list unavailable ({type(error).__name__})", flush=True)
            runs = []
        # A run whose jobs are all skipped is in progress for a moment only, so look twice.
        newer = {run for run, status in runs if run > me and status == "in_progress"}
        if newer & seen:
            print(f"Run {max(newer & seen)} is newer and deploys the latest tips.", flush=True)
            return True
        older = any(run < me and status in UNFINISHED for run, status in runs)
        waited = clock() - start
        # Without the run list the deploy job's own concurrency group still keeps deployments apart.
        if waited >= hold and (waited >= WAIT_LIMIT_SECONDS or errors >= 3 or not (newer or older or errors)):
            return False
        seen = newer
        sleep(POLL_SECONDS)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--hold", type=int, default=0)
    hold = cli.parse_args().hold
    if os.environ.get("CALLED") == "true":
        # Called after a status push: a newer run may have pinned the tips before that push.
        time.sleep(hold)
        result = False
    else:
        result = superseded(read_runs, int(os.environ["GITHUB_RUN_ID"]), hold=hold)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        print(f"superseded={str(result).lower()}", file=stream)


if __name__ == "__main__":
    main()
