"""Bounded, read-only grouping of main's scheduler incidents. No raw logs."""
from datetime import timedelta
from urllib.parse import urlencode

if __package__:
    from . import scheduled_workflow_guard as guard
else:
    import scheduled_workflow_guard as guard


# Existing Conservative PE schedules and exceptional notifications are not changed.
TRACKED = {
    file: label for file, (label, _) in guard.SCHEDULES.items()
    if not file.startswith("conservative-pe") and file not in {"daily-watchdog.yml", "startup-failure-watchdog.yml"}
}
CAUSE = {"startup_failure": "啟動失敗／可能是工作流程語法或權限", "failure": "工作失敗", "timed_out": "執行逾時"}
LOOKBACK = timedelta(hours=48)
URL_LIMIT = 100
PAGE_LIMIT = 4


def workflow_health(rows, repository, now):
    if not isinstance(rows, list):
        return {}, set()
    relevant = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0:
            continue
        path = row.get("path")
        head = row.get("head_repository")
        # The filename and repository are verified independently of user titles.
        if (not isinstance(path, str) or not path.startswith(".github/workflows/")
                or row.get("head_branch") != "main" or not isinstance(head, dict)
                or head.get("full_name") != repository or row.get("status") != "completed"):
            continue
        file = path.removeprefix(".github/workflows/").removesuffix("@refs/heads/main")
        verdict = row.get("conclusion")
        event = row.get("event")
        if (file not in TRACKED or event not in {"schedule", "workflow_run", "workflow_dispatch"}
                or verdict not in {*CAUSE, "success"}):
            # Cancellation, skipped runs and manual previews do not prove recovery.
            continue
        if verdict == "success" and event == "workflow_dispatch":
            continue
        try:
            at = guard.parse_timestamp(row["updated_at"])
        except (TypeError, KeyError, ValueError):
            continue
        if not now - LOOKBACK <= at <= now:
            continue
        relevant.setdefault(file, set()).add((at, row["id"], verdict))

    issues, checked = {}, set()
    for file, events in relevant.items():
        key = f"workflow/{file}"
        checked.add(key)
        consecutive = []
        for _, run_id, verdict in sorted(events, reverse=True):
            if verdict == "success":
                break
            consecutive.append((run_id, verdict))
        if consecutive:
            run_id, reason = consecutive[0]
            issues[key] = f"{TRACKED[file]}：{CAUSE[reason]}，已觀測 {len(consecutive)} 次（最新 #{run_id}）"
    return issues, checked


def check(fetch, repository, now):
    rows = {}
    expected = None
    try:
        for page in range(1, PAGE_LIMIT + 1):
            query = urlencode({"branch": "main", "status": "completed",
                               "created": f">={(now-LOOKBACK).isoformat()}", "per_page": URL_LIMIT, "page": page})
            response = fetch(f"actions/runs?{query}")
            batch, size = response["workflow_runs"], response["total_count"]
            if (type(size) is not int or not isinstance(batch, list) or not 0 <= size <= PAGE_LIMIT * URL_LIMIT
                    or (expected is not None and expected != size)):
                return {}, set()
            expected = size
            for row in batch:
                if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] in rows:
                    return {}, set()  # Concurrent list rotation; wait for a complete snapshot.
                rows[row["id"]] = row
            if len(rows) == expected:
                return workflow_health(list(rows.values()), repository, now)
            if len(rows) > expected or not batch:
                return {}, set()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return {}, set()  # Unavailable or truncated metadata can never prove recovery.
