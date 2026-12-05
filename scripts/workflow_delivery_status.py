"""Observe opted-in Actions dispatches and successful receipts without inspecting logs or secrets."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlencode

if __package__:
    from . import scheduled_workflow_guard as guard
else:
    import scheduled_workflow_guard as guard

ARRIVAL = "External scheduled delivery received"
DEADLINE = timedelta(minutes=90)
NOTICE = "External delivery notice accepted"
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


def matured_slots(filename, now):
    # Check each recurring expression's most recent matured occurrence; an
    # afternoon success must not hide an independent missed morning recipe.
    cutoff = now - DEADLINE - timedelta(microseconds=1)
    clock = guard.clock_for(filename)
    return {
        planned: (clock.containing_slot(planned),
                  guard.allowed_receipt_slots(filename, clock.containing_slot(planned), cron, "workflow_dispatch"))
        for cron in guard.SCHEDULES[filename][1]
        for planned in (guard.CronClock((cron,)).containing_slot(cutoff),)
    }


def _reported_time(time):
    return time.isoformat() if time else None


def _timestamp(value):
    try:
        return guard.parse_timestamp(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _receipt_slots(jobs, publication, clock, external, created, now):
    by_slot = set()
    final_jobs = {recipe[-1][0] for recipe in publication.alternatives}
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
    expected = matured_slots(filename, now)
    earliest = min(slot for slot, _ in expected.values())
    previous = previous if isinstance(previous, dict) else {}
    dispatched, receipt = _timestamp(previous.get("lastDispatchAt")), _timestamp(previous.get("lastReceiptSlot"))
    dispatch_slots, held_slots, schedule_receipts = set(), set(), set()
    request_budget = ATTEMPT_BUDGET
    partial_history, checked_dispatches = False, set()
    try:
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
            lower = earliest - (guard.EARLY_DISPATCH if external else timedelta(0))
            if len(rows) >= RUN_LIMIT and rows[-1][0] >= lower:
                partial_history = True
            for created, row in rows:
                if created > now:
                    continue  # Keep the snapshot anchored when a new run starts mid-read.
                implied = guard.dispatch_slot(clock, created) if external else None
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
                    slots = _receipt_slots(jobs, publication, clock, external, created, now)
                    if slots:
                        receipt = max(slots | ({receipt} if receipt else set()))
                        if not external:
                            schedule_receipts.update(slots)
                if arrived:
                    checked_dispatches.add(created)
                    dispatch_slots.add(implied)
                elif external and row.get("status") in ACTIVE_RUN:
                    # Nothing in the runs endpoint identifies the inputs of
                    # a queued manual/opted-in request before its marker runs.
                    held_slots.add(implied)
        dispatched = max(checked_dispatches | ({dispatched} if dispatched else set()), default=None)
        missed = {planned for planned, (slot, aliases) in expected.items()
                  if slot not in schedule_receipts and not aliases & dispatch_slots}
        uncertain = any(expected[planned][1] & held_slots for planned in missed)
        if missed and (partial_history or uncertain):
            return _response("unknown", [], dispatched, receipt)
        return _response("missing" if missed else "ok", missed, dispatched, receipt)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return _response("unknown", [], dispatched, receipt)


def observe_expected(fetch, now):
    """Watchdog reads exact current evidence, not yesterday's cached data status."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(lambda filename: (filename, observe(fetch, filename, now)), sorted(EXTERNALLY_EXPECTED)))


def notice_already_accepted(fetch, day, *, run_id=0, run_attempt=1):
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
                if any(step.get("name") == f"{NOTICE} {day}" and step.get("status") == "completed"
                       and step.get("conclusion") == "success"
                       for job in jobs if job.get("name") == "check" for step in job.get("steps", ())):
                    return True
            if attempts > 3:
                return None
        # Histories are normally one run per day. At the page limit there
        # may have been unusually many runs today; avoid a duplicate.
        return None if len(rows) >= RUN_LIMIT else False
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None
