"""Observe opted-in Actions dispatches and successful receipts without inspecting logs or secrets."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.client import HTTPException
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

if __package__:
    from . import scheduled_workflow_guard as guard
else:
    import scheduled_workflow_guard as guard

ARRIVAL = "External scheduled delivery received"
DEADLINE = timedelta(minutes=90)
NOTICE = "External delivery notice accepted"
UPCOMING_NOTICE = "Upcoming events notice accepted"
RUN_LIMIT = 8
ATTEMPT_BUDGET = 18
ACTIVE_RUN = frozenset({"queued", "in_progress", "requested", "waiting", "pending"})
# Only the 11 workflow files (19 cron-job.org entries) explicitly set up or
# queued for cutover are eligible for paging. Data status observes all 16.
EXTERNALLY_EXPECTED = frozenset({
    "daily-watchdog.yml", "data-status.yml", "fundamentals.yml", "generated-squash.yml",
    "margin-temperature.yml", "market-extras.yml", "research-data.yml", "schedule.yml",
    "tw-chips.yml", "universe-full.yml", "warrant-data.yml",
})


# Do not subscribe users to missing-delivery alerts just because a workflow
# supports an external dispatch. The inventory requires an opted-in run first.
OPTIONAL_EXTERNAL = frozenset({"insider-buys-us.yml", "refresh-us-rates.yml", "market-calendar.yml"})


def matured_slots(filename, now, *, track_optional=False):
    # The ability to opt a manual run in is not evidence that anyone set
    # up an external schedule. Still collect receipt metadata in observe().
    if filename not in EXTERNALLY_EXPECTED and not (track_optional and filename in OPTIONAL_EXTERNAL):
        return {}
    cutoff = now - DEADLINE - timedelta(microseconds=1)
    clock = guard.clock_for(filename)
    expected = {}
    for cron in (*guard.SCHEDULES[filename][1], *guard.DISPATCH_SLOTS.get(filename, ())):
        # Native-only collections do not require a cron-job.org receipt.
        if guard.native_only_cron(filename, cron):
            continue
        # One cron may encode multiple independent times, e.g. UTC 17:23
        # *and* 20:23. A single containing_slot(cron) would keep only one.
        schedule = guard.parse_cron(cron)
        calendar = cron.split(maxsplit=2)[2]
        for hour in schedule.hours:
            for minute in schedule.minutes:
                planned = guard.CronClock((f"{minute} {hour} {calendar}",)).containing_slot(cutoff)
                slot = clock.containing_slot(planned)
                aliases = guard.allowed_receipt_slots(filename, slot, cron, "workflow_dispatch")
                expected.setdefault(planned, (slot, set()))[1].update(aliases)
    return expected


def _reported_time(time):
    return time.isoformat() if time else None


def _timestamp(value):
    try:
        return guard.parse_timestamp(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _receipt_slots(jobs, publication, clock, external, created, now):
    by_slot = set()
    final_jobs = publication.receipt_jobs
    prefix = guard.RECEIPT + " "
    for job in jobs:
        if job.get("name") not in final_jobs:
            continue
        for step in job.get("steps", ()):
            name = step.get("name", "")
            completed = _timestamp(step.get("completed_at"))
            if (step.get("status") == "completed" and step.get("conclusion") == "success"
                    and name.startswith(prefix) and completed and completed <= now):
                slot = _timestamp(name[len(prefix):])
                lead = guard.EARLY_DISPATCH if external else timedelta(0)
                if slot and slot <= created + lead and clock.containing_slot(slot) == slot:
                    by_slot.add(slot)
    return {slot for slot in by_slot if publication.present(jobs, slot, receipt_slots={slot}, external=external)}


def _arrived(filename, jobs):
    # Only the known opt-in path may establish arrival. Its first step runs
    # before checkout/API, even if publication was rejected or deduplicated.
    job_name = "build" if filename == "schedule.yml" else "delivery-slot / lookup"
    return any(step.get("status") == "completed" and step.get("conclusion") == "success"
               and step.get("name") in {ARRIVAL, guard.EXTERNAL_OPT_IN}
               for job in jobs if job.get("name") == job_name
               for step in job.get("steps", ()))


def _response(status, missing, dispatched, receipt):
    return {"status": status, "missingSlots": [t.isoformat() for t in sorted(missing)],
            "lastDispatchAt": _reported_time(dispatched), "lastReceiptSlot": _reported_time(receipt)}


def observe(fetch, filename, now, previous=None):
    """Fixture-injectable/read-only; null API evidence must never raise an alarm."""
    publication, clock = guard.POLICIES[filename], guard.clock_for(filename)
    external_clock = guard.clock_for(filename, external=True)
    previous = previous if isinstance(previous, dict) else {}
    dispatched = _timestamp(previous.get("lastDispatchAt"))
    # The pre-monitoring snapshot mixed native and external receipts. Start
    # this optional workflow with external-attempt evidence only.
    receipt = (_timestamp(previous.get("lastReceiptSlot"))
               if filename not in OPTIONAL_EXTERNAL or previous.get("status") != "not_expected" else None)
    dispatch_slots, schedule_receipts = set(), set()
    held_dispatches, held_schedules = set(), set()
    optional = filename in OPTIONAL_EXTERNAL
    request_budget = ATTEMPT_BUDGET
    partial_history, checked_dispatches = False, set()
    try:
        expected = matured_slots(filename, now, track_optional=optional)
        native_clock = guard.CronClock(guard.SCHEDULES[filename][1])
        matured_logical = {slot for slot, _ in expected.values()}
        earliest = min((slot for slot, _ in expected.values()), default=None)
        for event in ("workflow_dispatch", "schedule"):
            external = event == "workflow_dispatch"
            query = urlencode({"branch": "main", "event": event, "per_page": RUN_LIMIT})
            rows = fetch(f"actions/workflows/{filename}/runs?{query}")["workflow_runs"]
            if not isinstance(rows, list):
                raise ValueError("Invalid delivery run listing")
            rows = sorted(((guard.parse_timestamp(row["created_at"]), row) for row in rows
                           if row.get("event") == event and row.get("head_branch") == "main"),
                          key=lambda item: item[0], reverse=True)
            # If old rows were truncated, absence of exact-slot evidence may
            # be a sampling artifact. Do not turn that into a Discord alert.
            if (earliest is not None and len(rows) >= RUN_LIMIT
                    and rows[-1][0] >= earliest - (guard.EARLY_DISPATCH if external else timedelta(0))):
                partial_history = True
            for created, row in rows:
                if created > now:
                    continue  # Keep the snapshot anchored when a new run starts mid-read.
                implied = guard.dispatch_slot(external_clock, created) if external else None
                still_needed = any(
                    slot not in schedule_receipts and not aliases & dispatch_slots
                    and (implied in aliases if external else created >= slot) for slot, aliases in expected.values()
                )
                metadata_needed = ((external and (dispatched is None or created > dispatched))
                                   or (receipt is None or created > receipt))
                if not still_needed and not metadata_needed:
                    continue
                if not request_budget:
                    partial_history |= still_needed
                    continue
                attempts = int(row.get("run_attempt", 1))
                if attempts < 1:
                    raise ValueError("Invalid delivery attempt")
                arrived = False
                for index in range(attempts, 0, -1):
                    if not request_budget:
                        partial_history |= still_needed
                        break
                    request_budget -= 1
                    # Attempt-specific jobs prevent combining an opted-in marker
                    # from one attempt with an unrelated publish from another.
                    path = f"actions/runs/{int(row['id'])}/attempts/{index}/jobs"
                    jobs = list(guard.paginate(fetch, path, "jobs"))
                    if external and _arrived(filename, jobs):
                        arrived = True
                    slots = _receipt_slots(jobs, publication, external_clock if external else clock, external, created, now)
                    if slots:
                        if not optional or external:
                            receipt = max(slots | ({receipt} if receipt else set()))
                        if not external:
                            schedule_receipts.update(slots)
                if arrived:
                    checked_dispatches.add(created)
                    dispatch_slots.add(implied)
                elif external and row.get("status") in ACTIVE_RUN:
                    # Nothing in the runs endpoint identifies the inputs of
                    # a queued manual/opted-in request before its marker runs.
                    held_dispatches.add(implied)
                elif not external and expected and row.get("status") in ACTIVE_RUN:
                    # REST does not expose the original cron expression. Hold
                    # only the latest native slot at creation, never every cron
                    # or a separate external-only slot crossed during the delay.
                    native = native_clock.containing_slot(created)
                    slot = clock.containing_slot(native)
                    if slot in matured_logical and created >= slot:
                        held_schedules.add(slot)
        dispatched = max(checked_dispatches | ({dispatched} if dispatched else set()), default=None)
        if optional and not dispatched:
            status = "unknown" if held_dispatches or partial_history else "not_configured"
            return _response(status, [], None, None)
        if optional and dispatched:
            # Don't flag dates before an external delivery was ever observed.
            first_evidenced_slot = guard.dispatch_slot(external_clock, min(checked_dispatches | {dispatched}))
            expected = {planned: pair for planned, pair in expected.items() if planned >= first_evidenced_slot
                        or pair[0] >= first_evidenced_slot}
        missed = {planned for planned, (slot, aliases) in expected.items()
                  if slot not in schedule_receipts and not aliases & dispatch_slots}
        if not expected:
            return _response("ok" if optional else "not_expected", [], dispatched, receipt)
        if missed and partial_history:
            return _response("unknown", [], dispatched, receipt)
        # A pending run is uncertainty, not a receipt or a confirmed miss.
        # It cannot suppress a different, independently known missed slot.
        confirmed = {planned for planned in missed
                     if expected[planned][0] not in held_schedules and not expected[planned][1] & held_dispatches}
        status = "missing" if confirmed else "unknown" if missed else "ok"
        return _response(status, confirmed, dispatched, receipt)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, HTTPException, RuntimeError):
        return _response("unknown" if filename in EXTERNALLY_EXPECTED | OPTIONAL_EXTERNAL else "not_expected", [],
                         dispatched, receipt)


def observe_expected(fetch, now):
    """Watchdog reads exact current evidence, not yesterday's cached data status."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(lambda filename: (filename, observe(fetch, filename, now)), sorted(EXTERNALLY_EXPECTED)))


def watchdog_notice_receipts(fetch, day, *, run_id=0, run_attempt=1, find=None):
    """Return accepted steps and whether the bounded observation was complete."""
    accepted = set()
    complete = True
    external = f"{NOTICE} {day}"
    upcoming = f"{UPCOMING_NOTICE} {day} "
    # Watchdog is serialized. The API receipt is a second durable check in
    # case the existing cache save failed after the channel accepted delivery.
    start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Asia/Taipei")) - timedelta(days=1)
    # Include a watchdog request delayed into this date, not all historical
    # runs, so normal daily operation never exhausts the notice scan.
    query = urlencode({"branch": "main", "per_page": RUN_LIMIT,
                       "created": f">={start.astimezone(guard.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"})
    try:
        rows = fetch(f"actions/workflows/daily-watchdog.yml/runs?{query}")["workflow_runs"]
        if not isinstance(rows, list):
            raise ValueError("Invalid notice run listing")
        for run in rows:
            if run.get("head_branch") != "main":
                continue
            other_id = int(run["id"])
            attempts = min(run_attempt - 1, int(run.get("run_attempt", 1))) if other_id == run_id else int(
                run.get("run_attempt", 1))
            for attempt in range(attempts, max(0, attempts - 3), -1):
                jobs = guard.paginate(fetch, f"actions/runs/{other_id}/attempts/{attempt}/jobs", "jobs")
                accepted.update(step["name"] for job in jobs if job.get("name") == "check"
                                for step in job.get("steps", ()) if isinstance(step.get("name"), str)
                                and (step["name"] == external or step["name"].startswith(upcoming))
                                and step.get("status") == "completed" and step.get("conclusion") == "success")
                if find and find in accepted:
                    return accepted, False  # The caller only needed this exact positive receipt.
            if attempts > 3:
                complete = False
        # Histories are normally one run per day. At the page limit there
        # may have been unusually many runs today; avoid a duplicate.
        return accepted, complete and len(rows) < RUN_LIMIT
    except (AttributeError, KeyError, TypeError, ValueError, OSError, HTTPException, RuntimeError):
        return accepted, False


def notice_already_accepted(fetch, day, *, run_id=0, run_attempt=1):
    marker = f"{NOTICE} {day}"
    accepted, complete = watchdog_notice_receipts(fetch, day, run_id=run_id, run_attempt=run_attempt, find=marker)
    return True if marker in accepted else False if complete else None
