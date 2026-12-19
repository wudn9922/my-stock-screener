#!/usr/bin/env python3
"""Tell a workflow_run follower whether its upstream daily report published.

A delayed GitHub cron of the daily report can start after the external
delivery already published that slot; the guard then skips publication but the
run still concludes successfully. Followers chained on that run would rebuild
the same session again (and Yahoo may serve an older last bar by then), so they
continue only when the exact upstream attempt really published.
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
    "Full-Market Universe": (
        "Publish owned outputs to generated and durable records to main",
        "Commit and Push changes",
    ),
    "Financial Statement History": (
        "Publish owned outputs to generated and durable records to main",
        "Commit and Push changes",
    ),
    "Daily Stock Screener": (
        "Publish owned outputs to generated and durable records to main",
        "Commit and Push changes",
    ),
}


def published(jobs, steps):
    wanted = set(steps)
    return any(step.get("name") in wanted and step.get("conclusion") == "success"
               for job in jobs for step in job.get("steps") or ())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", required=True, choices=sorted(PUBLISHERS))
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--attempt", required=True, type=int)
    parser.add_argument("--require-verification", action="store_true")
    args = parser.parse_args(argv)
    try:
        fetch = github_request(os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
        jobs = list(paginate(fetch, f"actions/runs/{args.run_id}/attempts/{args.attempt}/jobs", "jobs"))
        result = published(jobs, PUBLISHERS[args.workflow])
    except Exception as error:
        if args.require_verification:
            print(f"::error::Cannot verify upstream publication ({type(error).__name__}).")
            return 1
        # Existing daily-report followers retain their previous fallback.
        print(f"::warning::Cannot read upstream publication ({type(error).__name__}); continuing.")
        result = True
    if not result:
        print(f"{args.workflow} run {args.run_id} attempt {args.attempt} skipped publication; nothing new to follow.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"published={str(result).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
