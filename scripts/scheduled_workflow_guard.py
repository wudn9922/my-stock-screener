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

if __package__:
    from .workflow_cadence import SCHEDULES, parse_cron
else:
    from workflow_cadence import SCHEDULES, parse_cron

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
    healthy_jobs: bool = False
    same_slot_only: bool = False

    def present(self, jobs, since):
        attempts = {}
        for job in jobs:
            if job.get("status") != "completed" or (self.healthy_jobs and job.get("conclusion") != "success"):
                continue
            steps = attempts.setdefault(job.get("run_attempt", 1), set())
            for step in job.get("steps", ()):
                if step.get("status") != "completed" or step.get("conclusion") != "success":
                    continue
                stamp = step.get("completed_at")
                if stamp and parse_timestamp(stamp) >= since:
                    name = step.get("name", "")
                    prefix = "Scheduled delivery receipt "
                    if name.startswith(prefix):
                        # Multiple distinct deliveries in one day can be late.
                        # Never infer the *old* slot from when the API queued it.
                        receipt_slot = parse_timestamp(name[len(prefix):])
                        if receipt_slot < since or (self.same_slot_only and receipt_slot != since):
                            continue
                        name = prefix.rstrip()
                    steps.add((job.get("name"), name))
        return any(set(alternative) <= steps for steps in attempts.values() for alternative in self.alternatives)


# The backup's 08:47 UTC and cron-job.org's 09:00 UTC belong to the same
# delivery slot. Midnight (in either timezone) is not a slot boundary.
DAILY = WeeklyClock(time(8, 47), frozenset({6, 0, 1, 2, 3, 4}))
DAILY_PUBLICATION = Publication((
    (("build", "Publish owned outputs to generated and durable records to main"),),
    (("build", "Commit and Push changes"),),
))


@dataclass(frozen=True)
class CronClock:
    crons: tuple[str, ...]

    def containing_slot(self, when: datetime) -> datetime:
        day = when.astimezone(UTC).date()
        for days_ago in range(401):
            candidates = {
                tick for cron in self.crons
                for tick in parse_cron(cron).times_for(day - timedelta(days=days_ago))
                if tick <= when
            }
            if candidates:
                return max(candidates)
        raise ValueError("No configured delivery slot")


def proof(job, *steps, healthy=True):
    return Publication(tuple(((job, step),) for step in steps), healthy_jobs=healthy)


PUBLISH = "Publish owned outputs to generated and durable records to main"
LEGACY = "Commit and Push changes"
RECEIPT = "Scheduled delivery receipt"
POLICIES = {
    # Do not let broad or custom maintenance runs skip a periodic writer. These
    # policies use only scheduled runs except for the two documented external
    # schedulers. Fundamentals credits only a receipt from the default inputs.
    "breadth-calibration.yml": proof("calibrate", "Publish owned outputs to generated", "Commit and push calibrated files"),
    "conservative-pe-ai.yml": Publication(((
        ("refresh", "Publish completed reports even after a partial failure"),
        ("refresh", "Publish mechanical stress separately from AI"),
        ("refresh", RECEIPT),
    ),), healthy_jobs=True),
    "daily-watchdog.yml": proof("check", RECEIPT),
    "data-status.yml": proof("build", RECEIPT),
    "dependency-audit.yml": proof("audit", "Audit Python requirements and production npm dependencies"),
    "fundamentals.yml": proof("build", RECEIPT),
    "generated-squash.yml": proof("squash", "Replace generated history with exactly the same current tree"),
    "ma-recommendations.yml": proof("build", RECEIPT),
    "margin-temperature.yml": proof("update", "Commit updated snapshots"),
    "market-calendar.yml": proof("calendar", "Publish only the calendar owner"),
    "market-extras.yml": proof("refresh", RECEIPT),
    "research-data.yml": Publication((
        (("publish", RECEIPT),),
        (("publish-recollection", RECEIPT),),
    ), healthy_jobs=True, same_slot_only=True),
    "schedule.yml": DAILY_PUBLICATION,
    "tw-chips.yml": proof("build", PUBLISH, LEGACY),
    "universe-full.yml": Publication((
        (("build", PUBLISH), ("archive", "Verify, append and push only kline-archive"),
         ("archive", "Merge archive correction events into the existing main journal")),
        (("build", LEGACY), ("archive", "Verify, append and push only kline-archive"),
         ("archive", "Merge archive correction events into the existing main journal")),
    ), healthy_jobs=True),
    "warrant-data.yml": proof("refresh", "Publish the warrant-owned files"),
}

DISPATCH_SLOTS = {
    "schedule.yml": (),  # The external 09:00 UTC start shares the 08:47 UTC slot.
    # Taiwan 01:23 / 04:23 are independent backfill opportunities alongside
    # GitHub's Taiwan 03:37 backup, not duplicates of each other.
    "fundamentals.yml": ("23 17,20 * * *",),
    "ma-recommendations.yml": (),  # Only the normal full monthly recipe can emit a receipt.
}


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


def delivery_slot(fetch, clock, run_id, event_schedule=None):
    current = fetch(f"actions/runs/{run_id}")
    when = parse_timestamp(current["created_at"])
    # A delayed cron expression can cross a different expression's slot.
    # Use its own clock when GitHub provides it; receipt steps persist that
    # decision for later readers of the REST API.
    if event_schedule and isinstance(clock, CronClock) and event_schedule in clock.crons:
        clock = CronClock((event_schedule,))
    return clock.containing_slot(when)


def published_run(fetch, workflow, clock, publication, run_id, run_attempt, event_schedule=None):
    slot = delivery_slot(fetch, clock, run_id, event_schedule)
    events = {"schedule", "workflow_dispatch"} if workflow in DISPATCH_SLOTS else {"schedule"}
    created_since = slot.strftime("%Y-%m-%dT%H:%M:%SZ")
    # A later contender may have acquired the workflow lock first.
    for run in paginate(fetch, f"actions/workflows/{workflow}/runs", "workflow_runs",
                        branch="main", created=f">={created_since}"):
        if (run.get("head_branch") != "main" or run.get("event") not in events
                or run.get("status") not in {"completed", "in_progress"}
                or parse_timestamp(run["created_at"]) < slot):
            continue
        other_id = int(run["id"])
        attempts = int(run.get("run_attempt", 1))
        if other_id == run_id:
            attempts = run_attempt - 1
        # The specific-attempt endpoint is important for a multi-output job:
        # GitHub's generic jobs listing does not guarantee a run_attempt field.
        # Never combine successful steps from different attempts.
        for attempt in range(attempts, 0, -1):
            path = f"actions/runs/{other_id}/attempts/{attempt}/jobs"
            if publication.present(paginate(fetch, path, "jobs"), slot):
                return slot, other_id
    return slot, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=sorted(POLICIES))
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--force", action="store_true")
    policy.add_argument("--record-only", action="store_true",
                        help="Assign a slot to a full manual run without ever skipping it")
    args = parser.parse_args()
    result = slot = None
    if args.force or os.environ.get("GITHUB_REF") != "refs/heads/main":
        print("Scheduled delivery guard is bypassed for explicit maintenance or another branch.")
    else:
        try:
            fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
            clock = DAILY if args.workflow == "schedule.yml" else CronClock(
                SCHEDULES[args.workflow][1] + DISPATCH_SLOTS.get(args.workflow, ())
            )
            if args.workflow == "ma-recommendations.yml":
                # The 2nd and 3rd are primary/fallback for one monthly shard.
                clock = CronClock(("0 0 1 * *",))
            event_schedule = None
            if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and os.environ.get("GITHUB_EVENT_PATH"):
                with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as event:
                    event_schedule = json.load(event).get("schedule")
            run_id = int(os.environ["GITHUB_RUN_ID"])
            if args.record_only:
                slot = delivery_slot(fetch, clock, run_id, event_schedule)
            else:
                slot, result = published_run(fetch, args.workflow, clock, POLICIES[args.workflow],
                                             run_id, int(os.environ["GITHUB_RUN_ATTEMPT"]),
                                             event_schedule=event_schedule)
        except Exception as error:
            # This is an operational failure, not successful publication. Do
            # not risk replacing newer output when the read API is unavailable.
            if not args.record_only:
                raise SystemExit(f"Cannot verify scheduled publication ({type(error).__name__}).") from None
            print("Manual execution continues without a scheduled receipt because Actions metadata is unavailable.")
        if slot is not None:
            if result is None:
                print(f"Delivery slot {slot.isoformat()}: no earlier publication confirmed.")
            else:
                print(f"Delivery slot {slot.isoformat()}: publication confirmed by Actions run {result}.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"skip={str(result is not None).lower()}\n")
        if slot is not None:
            output.write(f"slot={slot.isoformat()}\n")


if __name__ == "__main__":
    main()
