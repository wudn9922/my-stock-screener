#!/usr/bin/env python3
"""Read Actions for proof that the current automatic delivery slot was published."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

UTC = timezone.utc


def parse_timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Missing Actions timestamp offset")
    return stamp.astimezone(UTC)


@dataclass(frozen=True)
class WeeklyClock:
    utc_time: time
    weekdays: frozenset[int]  # Python: Monday = 0, Sunday = 6.

    def containing_slot(self, when: datetime) -> datetime:
        day = when.astimezone(UTC).date()
        for days_ago in range(8):
            stamp = datetime.combine(day - timedelta(days=days_ago), self.utc_time, tzinfo=UTC)
            if stamp.weekday() in self.weekdays and stamp <= when:
                return stamp
        raise ValueError("Delivery clock has no scheduled slot")


@dataclass(frozen=True)
class Publication:
    # Separate alternatives are intentional: one owner may publish either in
    # generated mode or legacy mode. All job/step pairs inside an alternative
    # must succeed in the same attempt for multi-output owners.
    alternatives: tuple[tuple[tuple[str, str], ...], ...]

    def present(self, jobs, since):
        attempts = {}
        for job in jobs:
            if job.get("status") != "completed":
                continue
            steps = attempts.setdefault(job.get("run_attempt", 1), set())
            for step in job.get("steps", ()):
                if step.get("status") != "completed" or step.get("conclusion") != "success":
                    continue
                stamp = step.get("completed_at")
                if stamp and parse_timestamp(stamp) >= since:
                    steps.add((job.get("name"), step.get("name")))
        return any(set(alternative) <= steps for steps in attempts.values() for alternative in self.alternatives)


# The backup's 08:47 UTC and cron-job.org's 09:00 UTC belong to the same
# delivery slot. Midnight (in either timezone) is not a slot boundary.
DAILY = WeeklyClock(time(8, 47), frozenset({6, 0, 1, 2, 3, 4}))
DAILY_PUBLICATION = Publication((
    (("build", "Publish owned outputs to generated and durable records to main"),),
    (("build", "Commit and Push changes"),),
))


def github_request(repository, token):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid Actions repository")
    if not token:
        raise ValueError("Actions read token is missing")

    def fetch(path):
        req = Request(f"https://api.github.com/repos/{repository}/{path}", headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        with urlopen(req, timeout=15) as response:
            return json.load(response)

    return fetch


def paginate(fetch, path, kind, **query):
    for page in range(1, 11):
        params = urlencode(query | {"page": page, "per_page": 100})
        rows = fetch(f"{path}?{params}")[kind]
        if not isinstance(rows, list):
            raise ValueError("Invalid Actions listing")
        yield from rows
        if len(rows) < 100:
            return
    raise RuntimeError("Actions listing exceeded the guard's pagination limit")


def published_run(fetch, workflow, clock, publication, run_id, run_attempt):
    current = fetch(f"actions/runs/{run_id}")
    slot = clock.containing_slot(parse_timestamp(current["created_at"]))
    # Do not rely on which global concurrency contender was enqueued first.
    # This includes later slots: a late, older delivery cannot replace a
    # newer one that acquired the workflow lock and finished first.
    for run in paginate(fetch, f"actions/workflows/{workflow}/runs", "workflow_runs",
                        branch="main", created=f">={slot.isoformat()}"):
        if (run.get("head_branch") != "main" or run.get("event") not in {"schedule", "workflow_dispatch"}
                or run.get("status") not in {"completed", "in_progress"}
                or parse_timestamp(run["created_at"]) < slot):
            continue
        other_id = int(run["id"])
        if other_id == run_id:
            # The currently running attempt cannot be its own confirmation.
            for attempt in range(1, run_attempt):
                path = f"actions/runs/{other_id}/attempts/{attempt}/jobs"
                if publication.present(paginate(fetch, path, "jobs"), slot):
                    return slot, other_id
            continue
        # Include a successful producer from an earlier attempt even when a
        # later retry or notification failed. Skipped publish steps don't count.
        path = f"actions/runs/{other_id}/jobs"
        if publication.present(paginate(fetch, path, "jobs", filter="all"), slot):
            return slot, other_id
    return slot, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=("schedule.yml",))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    result = None
    if args.force or os.environ.get("GITHUB_REF") != "refs/heads/main":
        print("Scheduled delivery guard is bypassed for explicit maintenance or another branch.")
    else:
        try:
            fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
            slot, result = published_run(fetch, args.workflow, DAILY, DAILY_PUBLICATION,
                                         int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]))
        except Exception as error:
            # This is an operational failure, not successful publication. Do
            # not risk replacing newer output when the read API is unavailable.
            raise SystemExit(f"Cannot verify scheduled publication ({type(error).__name__}).") from None
        if result is None:
            print(f"Delivery slot {slot.isoformat()}: no earlier publication confirmed.")
        else:
            print(f"Delivery slot {slot.isoformat()}: publication confirmed by Actions run {result}.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"skip={str(result is not None).lower()}\n")


if __name__ == "__main__":
    main()
