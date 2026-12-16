#!/usr/bin/env python3
"""Tell a workflow_run follower whether its upstream daily report published.

A delayed GitHub cron of the daily report can start after the external
delivery already published that slot; the guard then skips publication but the
run still concludes successfully. Followers chained on that run would rebuild
the same session again (and Yahoo may serve an older last bar by then), so they
continue only when the exact upstream attempt really published.

SLOT_RUNS followers run after each upstream delivery slot whatever its outcome
("Gemini first": the ModelScope fill after Conservative PE AI). They follow a
scheduled or opted-in delivery run whose slot guard let the job run, and a
scheduled run switched off by repository variables, never a manual, comparison
or guard-skipped run. With --idle, a follower's own fallback cron instead checks
that no upstream run is queued or running on main, so the two never overlap.
"""
from __future__ import annotations

import argparse
import os
import sys

if __package__:
    from .scheduled_workflow_guard import github_request, paginate
else:
    from scheduled_workflow_guard import github_request, paginate

PUBLISHERS = {
    "Daily Stock Screener": (
        "Publish owned outputs to generated and durable records to main",
        "Commit and Push changes",
    ),
}


# Upstream workflow name -> (workflow file, the job its delivery slot runs).
SLOT_RUNS = {
    "Conservative PE AI": ("conservative-pe-ai.yml", "refresh"),
}
SLOT_GUARD = "delivery-slot"
ACTIVE = ("queued", "in_progress", "waiting", "requested", "pending")


def slot_ran(event, jobs, job):
    """True when this upstream run is a delivery slot that ran (any outcome) or is switched off."""
    guard = [item.get("conclusion") for item in jobs if (item.get("name") or "").split(" / ")[0] == SLOT_GUARD]
    ran = any(item.get("name") == job and item.get("status") == "completed"
              and item.get("conclusion") not in (None, "skipped") for item in jobs)
    if "success" in guard:
        # Scheduled or opted-in delivery. A skipped job means the slot was already delivered.
        return ran
    # No guard ran: a manual run, or a scheduled run switched off by repository variables
    # (nothing runs first then). A failed guard ran nothing either; the fallback cron covers it.
    return event == "schedule" and not ran and all(value == "skipped" for value in guard)


def idle(fetch, workflow):
    """True when no run of the upstream workflow file is queued or running on main."""
    for status in ACTIVE:
        runs = paginate(fetch, f"actions/workflows/{workflow}/runs", "workflow_runs", branch="main", status=status)
        if any(run.get("head_branch") == "main" and run.get("event") not in ("pull_request", "pull_request_target")
               for run in runs):
            return False
    return True


def published(jobs, steps):
    wanted = set(steps)
    return any(step.get("name") in wanted and step.get("conclusion") == "success"
               for job in jobs for step in job.get("steps") or ())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", required=True, choices=sorted({*PUBLISHERS, *SLOT_RUNS}))
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--attempt", type=int)
    parser.add_argument("--idle", action="store_true", help="a SLOT_RUNS follower's own cron or delivery run: follow only while no upstream run is active")
    args = parser.parse_args(argv)
    if args.workflow in SLOT_RUNS:
        return follow_slot(args)
    if args.idle or args.run_id is None or args.attempt is None:
        parser.error("--run-id and --attempt are required")
    try:
        fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
        jobs = list(paginate(fetch, f"actions/runs/{args.run_id}/attempts/{args.attempt}/jobs", "jobs"))
        result = published(jobs, PUBLISHERS[args.workflow])
    except Exception as error:  # Keep the previous chained behavior when Actions is unreadable.
        print(f"::warning::Cannot read upstream publication ({type(error).__name__}); continuing.")
        result = True
    if not result:
        print(f"{args.workflow} run {args.run_id} attempt {args.attempt} skipped publication; nothing new to follow.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"published={str(result).lower()}\n")
    return 0


def follow_slot(args):
    workflow, job = SLOT_RUNS[args.workflow]
    try:
        fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
        if args.idle:
            result = idle(fetch, workflow)
            note = "no run active" if result else "a run is queued or running; the chained run will follow it"
        else:
            if args.run_id is None or args.attempt is None:
                raise ValueError("Missing upstream run")
            run = fetch(f"actions/runs/{args.run_id}")
            jobs = list(paginate(fetch, f"actions/runs/{args.run_id}/attempts/{args.attempt}/jobs", "jobs"))
            result = slot_ran(run.get("event"), jobs, job)
            note = ("delivery slot ran" if result else
                    "not a delivery slot run (manual, comparison or already delivered); nothing to follow")
    except Exception as error:  # Fail closed: the follower's fallback cron runs later.
        print(f"::warning::Cannot read {args.workflow} runs ({type(error).__name__}); not following.")
        result, note = False, "Actions unreadable"
    print(f"{args.workflow}: {note}.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"follow={str(result).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
