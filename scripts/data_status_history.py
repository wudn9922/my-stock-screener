"""Rolling public observations, independent of the primary data-status snapshot."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile

FILENAME = "data-status-history.jsonl"
# Use UTC+08:00 consistently with the daily monitoring schedule in Taipei.
TAIPEI = timezone(timedelta(hours=8))
RETENTION_DAYS = 30
STATES = {
    "source": {"ok", "late", "stale", "missing", "retained", "not_applicable"},
    "workflow": {"unknown", "not_due", "late", "completed", "self_check", "queued", "in_progress", "requested",
                 "waiting", "pending", "success", "failure", "cancelled", "skipped",
                 "timed_out", "action_required", "neutral", "startup_failure", "stale"},
}
REASONS = {
    "source": {"within-window", "late-source", "stale-source", "input-unavailable",
               "invalid-input", "future-data", "calendar-unavailable",
               "upstream-retained", "upstream-unavailable", "not-applicable"},
    "workflow": {"runs-unavailable", "no-runs", "run-observed",
                 "schedule-ok", "schedule-late", "schedule-missing", "schedule-unknown", "schedule-not_due"},
}
KEYS = {"observedAt", "kind", "id", "status", "lastSuccessAt", "reasonCode"}


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValueError("Invalid history timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def checked_time(value):
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    return timestamp(value)


def validate(row):
    if not isinstance(row, dict) or row.keys() != KEYS:
        raise ValueError("Invalid history record")
    kind, id_, status, reason = (row[k] for k in ("kind", "id", "status", "reasonCode"))
    if not all(isinstance(v, str) for v in (kind, id_, status, reason)):
        raise ValueError("Invalid history record")
    if kind not in STATES or status not in STATES[kind] or reason not in REASONS[kind] or not re.fullmatch(r"[a-z][a-z0-9.-]{0,79}", id_):
        raise ValueError("Invalid history record")
    checked_time(row["lastSuccessAt"])
    return timestamp(row["observedAt"])


def update(path, now, observations):
    """Append transitions (including re-entry) and trim expiry in one atomic replace."""
    path = Path(path)
    invalid = 0
    try:
        # Recover readable lines even if a write was truncated mid-Unicode sequence.
        prior = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        prior = ""
    rows = []
    today = now.astimezone(TAIPEI).date()
    oldest = today - timedelta(days=RETENTION_DAYS - 1)
    for line in prior.splitlines():
        try:
            row = json.loads(line)
            at = validate(row)
        except (ValueError, OverflowError, RecursionError):
            invalid += 1
            continue
        if at > now:
            # A historical --now replay must not truncate a newer history.
            return invalid
        rows.append((at, row))
    rows.sort(key=lambda item: item[0])
    latest = {(r["kind"], r["id"]): (t, r) for t, r in rows}
    kept = [r for t, r in rows if t.astimezone(TAIPEI).date() >= oldest]
    for item in observations:
        row = dict(item, observedAt=now.astimezone(timezone.utc).isoformat())
        before = latest.get((row["kind"], row["id"]))
        if before:
            previous_at, previous = before
            if previous_at.astimezone(TAIPEI).date() == today and all(
                    previous[key] == row[key] for key in ("status", "reasonCode")):
                continue
            # Neither a failed lookup nor a regressed snapshot invalidates a
            # known success. Compare only values of the same precision.
            observed_success = checked_time(row["lastSuccessAt"])
            previous_success = checked_time(previous["lastSuccessAt"])
            if (observed_success is None or
                    (type(observed_success) is type(previous_success) and observed_success < previous_success)):
                row["lastSuccessAt"] = previous["lastSuccessAt"]
        validate(row)
        kept.append(row)
    body = "".join(json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n" for row in kept)
    if body == prior:
        return invalid
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(body)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return invalid
