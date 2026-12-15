"""Debounce trusted production workflow completions using the published inventory cutoff."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time


TRIGGERS = frozenset({
    "Daily Stock Screener", "Full-Market Universe", "Taiwan Theme Rotation", "Taiwan Chips",
    "Research public data", "US SEC insider purchases", "Refresh nightly market indicators",
})
# Preserve the ancillary producers wired up to these existing triggers.
ANCILLARY = frozenset({"Daily Stock Screener", "Full-Market Universe", "US SEC insider purchases"})


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Expected an Actions timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Expected a timezone-aware Actions timestamp")
    return result.astimezone(timezone.utc)


def refresh_plan(event, repository, now, previous):
    run = event.get("workflow_run") or {}
    name = run.get("name")
    trusted = (event.get("action") == "completed" and run.get("status") == "completed"
               and name in TRIGGERS and run.get("head_branch") == "main"
               and (run.get("head_repository") or {}).get("full_name") == repository
               and (run.get("repository") or {}).get("full_name") == repository
               and run.get("event") not in {"pull_request", "pull_request_target"})
    if not trusted:
        return False, False, 0
    completed = timestamp(run.get("updated_at"))
    if completed > now + timedelta(seconds=5):
        raise ValueError("Workflow completion is in the future")
    minute_end = completed.replace(second=0, microsecond=0) + timedelta(minutes=1)
    try:
        covered = previous.get("version") == 1 and timestamp(previous.get("generatedAt")) >= minute_end
    except (AttributeError, ValueError):
        covered = False
    if covered:
        return False, name in ANCILLARY, 0
    # Wait until the entire trigger minute ended so a second upstream
    # completion during it is also visible to this single status refresh.
    return True, name in ANCILLARY, max(0, (minute_end - now).total_seconds())


def main():
    wait_only = "--wait" in sys.argv
    if os.environ["GITHUB_EVENT_NAME"] == "workflow_run":
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        try:
            previous = json.loads(Path("docs/report/data-status.json").read_text())
        except (OSError, ValueError):
            previous = {}
        refresh, ancillary, seconds = refresh_plan(event, os.environ["GITHUB_REPOSITORY"],
                                                    datetime.now(timezone.utc), previous)
        if wait_only and seconds:
            time.sleep(seconds)
    else:
        refresh = ancillary = True
    if wait_only:
        return
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"refresh={str(refresh).lower()}\nancillary={str(ancillary).lower()}\n")


if __name__ == "__main__":
    main()
