#!/usr/bin/env python3
"""Read Actions for proof that the current automatic delivery slot was published."""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if __package__:
    from .workflow_cadence import RESEARCH_BTC_ONLY_CRON, RESEARCH_SEC_ONLY_CRON, SCHEDULES, parse_cron
else:
    from workflow_cadence import RESEARCH_BTC_ONLY_CRON, RESEARCH_SEC_ONLY_CRON, SCHEDULES, parse_cron

UTC = timezone.utc
EARLY_DISPATCH = timedelta(minutes=3)
RECEIPT = "Scheduled delivery receipt"
EXTERNAL_OPT_IN = "External scheduled delivery opt-in"
SATURDAY = "schedule-us-saturday.yml"
SATURDAY_PUSH = "Publish Saturday US report and theme rotation"
WARRANT_PUBLISH_STEP = "Publish the warrant-owned files"
WARRANT_HELD_STEP = "Warrant catalogue held (official source unavailable)"


class SaturdayUnverified(RuntimeError):
    """Do not retry writes until an operator has reconciled both branches."""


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
    # Prior versions may have published in a different job. Historical receipts
    # still guard a late or rerun contender in the same slot.
    historical_alternatives: tuple[tuple[tuple[str, str], ...], ...] = ()

    @property
    def receipt_jobs(self):
        return {recipe[-1][0] for recipe in (*self.alternatives, *self.historical_alternatives)}

    def present(self, jobs, since, *, receipt_slots, external=False):
        evidence = (*self.alternatives, *self.historical_alternatives)
        attempts = {}
        opted_in = set()
        receipt_jobs = {}
        prefix = RECEIPT + " "
        lead = EARLY_DISPATCH if external else timedelta(0)
        for job in jobs:
            if job.get("status") != "completed" or (self.healthy_jobs and job.get("conclusion") != "success"):
                continue
            attempt = job.get("run_attempt", 1)
            steps = attempts.setdefault(attempt, set())
            job_name = job.get("name")
            for step in job.get("steps", ()):
                name = step.get("name", "")
                named_receipt = name == RECEIPT or name.startswith(prefix)
                if named_receipt:
                    receipt_jobs.setdefault(attempt, set()).add(job_name)
                if step.get("status") != "completed" or step.get("conclusion") != "success":
                    continue
                stamp = step.get("completed_at")
                if stamp and (completed := parse_timestamp(stamp)) >= since - lead:
                    if name == EXTERNAL_OPT_IN:
                        opted_in.add(attempt)
                    if named_receipt:
                        # The job's final receipt is authoritative. A newer,
                        # skipped, or slotless receipt is not proof of this slot.
                        if not name[len(prefix):].strip():
                            continue
                        receipt_slot = parse_timestamp(name[len(prefix):])
                        if receipt_slot not in receipt_slots or completed < receipt_slot - lead:
                            continue
                        name = RECEIPT
                    steps.add((job_name, name))
        if external:
            # A final receipt asserts the whole recipe. Earlier releases allowed
            # manual MA/MOPS runs to produce a receipt with the same name; only
            # the new explicit opt-in marker may validate a dispatch receipt.
            return any(attempt in opted_in and (alternative[-1][0], RECEIPT) in steps
                       for attempt, steps in attempts.items() for alternative in evidence)
        # Keep old scheduled publications as evidence only if the same final
        # job did not have a receipt step. Otherwise never fall back to its
        # generic publish step after a wrong-slot or skipped receipt.
        return any(set(alternative) <= steps
                   and (alternative[-1][0] not in receipt_jobs.get(attempt, ())
                        or (alternative[-1][0], RECEIPT) in steps)
                   for attempt, steps in attempts.items() for alternative in evidence)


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
POLICIES = {
    # Old scheduled runs may still prove their publication steps. A dispatch
    # always needs the final receipt and its explicit opt-in marker.
    "breadth-calibration.yml": proof("calibrate", "Publish owned outputs to generated", "Commit and push calibrated files"),
    "conservative-pe-ai.yml": Publication(((
        ("refresh", "Publish completed reports even after a partial failure"),
        ("refresh", "Publish mechanical stress separately from AI"),
        ("refresh", RECEIPT),
    ),), healthy_jobs=True),
    "conservative-pe-free-fill.yml": proof("fill", RECEIPT),
    "daily-watchdog.yml": proof("check", RECEIPT),
    "startup-failure-watchdog.yml": proof("scan", RECEIPT),
    "data-status.yml": proof("build", RECEIPT),
    "dependency-audit.yml": proof("audit", "Audit Python requirements and production npm dependencies"),
    "fundamentals.yml": proof("build", RECEIPT),
    "generated-squash.yml": proof("squash", "Replace generated history with exactly the same current tree"),
    "ma-recommendations.yml": Publication(
        ((("publish", RECEIPT),),),
        historical_alternatives=((("build", RECEIPT),),),
    ),
    "insider-buys-us.yml": proof("collect", "Publish only the US insider report"),
    "margin-temperature.yml": proof("update", "Commit updated snapshots"),
    "market-calendar.yml": proof("calendar", "Publish only the calendar owner"),
    "market-extras.yml": proof("refresh", RECEIPT),
    "research-data.yml": Publication((
        (("publish", RECEIPT),),
        (("publish-recollection", RECEIPT),),
    ), healthy_jobs=True),
    "refresh-us-rates.yml": proof("refresh", PUBLISH, "Commit updated US Treasury reports"),
    "schedule.yml": DAILY_PUBLICATION,
    SATURDAY: proof("build", RECEIPT),
    # Its legacy publisher can succeed after a failed/empty chips build.
    "tw-chips.yml": proof("build", RECEIPT),
    "universe-full.yml": Publication((
        (("build", PUBLISH), ("archive", "Verify, append and push only kline-archive"),
         ("archive", "Merge archive correction events into the existing main journal")),
        (("build", LEGACY), ("archive", "Verify, append and push only kline-archive"),
         ("archive", "Merge archive correction events into the existing main journal")),
    ), healthy_jobs=True),
    "warrant-data.yml": proof("refresh", WARRANT_PUBLISH_STEP),
}

DISPATCH_SLOTS = {
    "schedule.yml": (),  # The external 09:00 UTC start shares the 08:47 UTC slot.
    # Taiwan 01:23 / 04:23 external backfills are independent of each other.
    "fundamentals.yml": ("23 17,20 * * *",),
}

# A deduplication clock for manual delivery requests, not a native schedule
# or an expected periodic heartbeat. Keep before/after receipts comparable.
DISPATCH_ONLY_SLOTS = {
    "conservative-pe-free-fill.yml": ("37 * * * *",),
}


def delivery_crons(workflow):
    if workflow in DISPATCH_ONLY_SLOTS:
        return DISPATCH_ONLY_SLOTS[workflow]
    return SCHEDULES[workflow][1] + DISPATCH_SLOTS.get(workflow, ())


# A one-way backup relationship, not a shared window: the Taiwan 03:37
# Fundamentals cron may yield to that night's verified 04:23 dispatch when
# GitHub queues it too late (run 47465171558). No other run gets this alias.
FUNDAMENTALS_BACKUP_CRON = "37 19 * * *"
FUNDAMENTALS_LATE_DISPATCH = time(20, 23)


def native_only_cron(workflow, cron):
    return (workflow, cron) in {
        ("research-data.yml", RESEARCH_BTC_ONLY_CRON),
        ("research-data.yml", RESEARCH_SEC_ONLY_CRON),
        ("market-extras.yml", "17 9 * * 1-5"),
    }


def clock_for(workflow, *, external=False):
    if workflow == "schedule.yml":
        return DAILY
    if workflow == "ma-recommendations.yml":
        # The 2nd and 3rd are primary/fallback for one monthly shard.
        return CronClock(("0 0 1 * *",))
    crons = delivery_crons(workflow)
    if external:
        crons = tuple(cron for cron in crons if not native_only_cron(workflow, cron))
    return CronClock(crons)


def cron_for_slot(workflow, slot):
    if workflow in DISPATCH_ONLY_SLOTS:
        return ""  # The dedup slot must not masquerade as a native cron.
    return next((cron for cron in SCHEDULES[workflow][1]
                 if slot in parse_cron(cron).times_for(slot.date())), "")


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


def paginate(fetch, path, kind, *, verify_count=False, **query):
    expected = None
    for page in range(1, 11):
        params = urlencode(query | {"page": page, "per_page": 100})
        response = fetch(f"{path}?{params}")
        rows = response[kind]
        if not isinstance(rows, list):
            raise ValueError("Invalid Actions listing")
        if verify_count:
            if page == 1:
                expected = response.get("total_count")
            if (not isinstance(expected, int) or response.get("total_count") != expected
                    or len(rows) != min(100, max(0, expected - 100 * (page - 1)))):
                raise SaturdayUnverified("Incomplete Saturday Actions listing; check prior deliveries before retry.")
        yield from rows
        if len(rows) < 100:
            return
    raise RuntimeError("Actions listing exceeded the guard's pagination limit")


def dispatch_slot(clock, when):
    # Only an explicit external dispatch gets the small early-arrival window.
    return clock.containing_slot(when + EARLY_DISPATCH)


def delivery_slot(fetch, clock, run_id, event_schedule=None, *, opted_in_dispatch=False):
    current = fetch(f"actions/runs/{run_id}")
    when = parse_timestamp(current["created_at"])
    # A delayed cron expression can cross a different expression's slot.
    # Use its own clock when GitHub provides it; receipt steps persist that
    # decision for later readers of the REST API.
    if event_schedule and isinstance(clock, CronClock) and event_schedule in clock.crons:
        clock = CronClock((event_schedule,))
    return dispatch_slot(clock, when) if opted_in_dispatch else clock.containing_slot(when)


def allowed_receipt_slots(workflow, slot, event_schedule, prior_event):
    if (workflow == "fundamentals.yml" and event_schedule == FUNDAMENTALS_BACKUP_CRON
            and prior_event == "workflow_dispatch"
            and slot in parse_cron(FUNDAMENTALS_BACKUP_CRON).times_for(slot.date())):
        return {slot, datetime.combine(slot.date(), FUNDAMENTALS_LATE_DISPATCH, tzinfo=UTC)}
    return {slot}


def saturday_uncertain(run, jobs):
    # publish daily writes main and generated separately. Even failure or
    # cancellation can follow a push. A manual preview never runs this step.
    for job in jobs:
        if job.get("name") != "build":
            continue
        if job.get("conclusion") == "skipped":
            return False
        for step in job.get("steps", ()):
            if step.get("name") == SATURDAY_PUSH:
                return step.get("conclusion") != "skipped"
    # No step evidence: fail closed on production runs, but don't let a
    # preview or a legacy maintenance run suppress a scheduled delivery.
    return run["event"] == "schedule" or run.get("display_title") == "Saturday US publication"


DAILY_RECOVERY = "Retry retained daily market"


def retained_in_slot(report, slot):
    """Only the current day's proven partial publication, never an older rejection."""
    published = parse_timestamp(report["generatedAt"])
    # Opted-in dispatch can arrive three minutes early. At the late end,
    # a different real slot must never authorize a repair of this one.
    if not (slot - EARLY_DISPATCH <= published and DAILY.containing_slot(max(slot, published)) == slot):
        return None
    updates = report.get("marketUpdates", {})
    if not isinstance(updates, dict):
        raise ValueError("Invalid daily market status")
    held = [m for m in ("TW", "US") if updates.get(m, {}).get("status") == "retained"]
    if not held:
        return None
    if len(held) != 1 or updates[held[0]].get("asOf") != report["scanCoverage"][held[0]]["asOf"]:
        raise ValueError("Unverified retained market")
    return held[0]


def published_daily_report(fetch, branch):
    item = fetch(f"contents/docs/report/latest.json?ref={branch}")
    if item.get("type") != "file" or item.get("size", 0) > 8 * 1024 * 1024:
        raise ValueError("Invalid published daily report")
    if item.get("encoding") == "none":  # Contents API omits inline files above 1 MiB.
        sha = item.get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Missing published daily blob")
        item = fetch(f"git/blobs/{sha}")
    if item.get("encoding") != "base64":
        raise ValueError("Invalid published daily blob")
    return json.loads(base64.b64decode(item["content"]))


def published_run(fetch, workflow, clock, publication, run_id, run_attempt, event_schedule=None,
                  *, opted_in_dispatch=False, daily_repairs=None):
    slot = delivery_slot(fetch, clock, run_id, event_schedule, opted_in_dispatch=opted_in_dispatch)
    saturday = workflow == SATURDAY
    uncertain = None
    published_by = None
    events = {"schedule", "workflow_dispatch"}
    created_since = (slot - EARLY_DISPATCH).strftime("%Y-%m-%dT%H:%M:%SZ")
    # A later contender may have acquired the workflow lock first.
    for run in paginate(fetch, f"actions/workflows/{workflow}/runs", "workflow_runs",
                        verify_count=saturday, branch="main", created=f">={created_since}"):
        if (run.get("head_branch") != "main" or run.get("event") not in events
                or run.get("status") not in {"completed", "in_progress"}):
            continue
        external = run["event"] == "workflow_dispatch"
        lead = EARLY_DISPATCH if external else timedelta(0)
        if parse_timestamp(run["created_at"]) < slot - lead:
            continue
        if saturday and clock.containing_slot(parse_timestamp(run["created_at"]) + lead) != slot:
            continue
        receipt_slots = allowed_receipt_slots(workflow, slot, event_schedule, run["event"])
        other_id = int(run["id"])
        attempts = int(run.get("run_attempt", 1))
        if other_id == run_id:
            attempts = run_attempt - 1
        # The specific-attempt endpoint is important for a multi-output job:
        # GitHub's generic jobs listing does not guarantee a run_attempt field.
        # Never combine successful steps from different attempts.
        for attempt in range(attempts, 0, -1):
            path = f"actions/runs/{other_id}/attempts/{attempt}/jobs"
            jobs = paginate(fetch, path, "jobs", verify_count=saturday)
            if saturday or daily_repairs is not None:
                jobs = list(jobs)
            if daily_repairs is not None:
                # Even an unsuccessful repair used its one attempt. A deploy,
                # maintainer preview or skipped marker is not evidence.
                for job in jobs:
                    if job.get("name") == "build" and any(
                        step.get("name") == f"{DAILY_RECOVERY} {slot.isoformat()}"
                        and step.get("conclusion") == "success" for step in job.get("steps", ())
                    ):
                        daily_repairs.add(other_id)
            if publication.present(jobs, slot, receipt_slots=receipt_slots, external=external):
                if daily_repairs is None:
                    return slot, other_id
                published_by = published_by or other_id
            if saturday and saturday_uncertain(run, jobs):
                uncertain = other_id, attempt
    if uncertain:
        raise SaturdayUnverified(
            f"Saturday slot {slot.isoformat()}: run {uncertain[0]} attempt {uncertain[1]} "
            "has no verified receipt and a publish cannot be ruled out. "
            "Check main and generated before retry; automatic republish blocked."
        )
    return slot, published_by


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=sorted(POLICIES))
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--delivery", action="store_true", help="Deduplicate an explicitly opted-in dispatch")
    policy.add_argument("--force", action="store_true")
    # Existing Actions attempts can rerun older YAML with this newer checkout.
    # Old manual commands must not mint a slot or a publication receipt.
    policy.add_argument("--record-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    result = slot = retry_market = None
    event_name = os.environ.get("GITHUB_EVENT_NAME")
    on_main = os.environ.get("GITHUB_REF") == "refs/heads/main"
    if args.delivery and (event_name != "workflow_dispatch" or not on_main):
        raise SystemExit("Opted-in scheduled delivery requires main and workflow_dispatch.")
    maintenance = args.force or args.record_only or (event_name == "workflow_dispatch" and not args.delivery)
    if maintenance or not on_main:
        print("Scheduled delivery guard is bypassed for explicit maintenance or another branch.")
    else:
        try:
            fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
            clock = clock_for(args.workflow, external=args.delivery)
            event_schedule = None
            if event_name == "schedule" and os.environ.get("GITHUB_EVENT_PATH"):
                with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as event:
                    event_schedule = json.load(event).get("schedule")
            run_id = int(os.environ["GITHUB_RUN_ID"])
            daily_repairs = set() if args.workflow == "schedule.yml" else None
            slot, result = published_run(fetch, args.workflow, clock, POLICIES[args.workflow],
                                         run_id, int(os.environ["GITHUB_RUN_ATTEMPT"]),
                                         event_schedule=event_schedule, opted_in_dispatch=args.delivery, daily_repairs=daily_repairs)
            if result is not None and daily_repairs == set():
                branch = "generated" if os.environ.get("GENERATED_BRANCH_MODE") == "1" else "main"
                retry_market = retained_in_slot(published_daily_report(fetch, branch), slot)
                if retry_market:
                    print(f"{retry_market} retained in published slot {slot.isoformat()}; retry this market once.")
                    result = None
        except SaturdayUnverified as error:
            raise SystemExit(str(error)) from None
        except Exception as error:
            # This is an operational failure, not successful publication. Do
            # not risk replacing newer output when the read API is unavailable.
            raise SystemExit(f"Cannot verify scheduled publication ({type(error).__name__}).") from None
        if slot is not None:
            if result is None:
                print(f"Delivery slot {slot.isoformat()}: no earlier publication confirmed.")
            else:
                print(f"Delivery slot {slot.isoformat()}: publication confirmed by Actions run {result}.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"skip={str(result is not None).lower()}\n")
        if retry_market:
            output.write(f"retry_market={retry_market}\n")
        if slot is not None:
            output.write(f"slot={slot.isoformat()}\n")
            output.write(f"cron={cron_for_slot(args.workflow, slot)}\n")


if __name__ == "__main__":
    main()
