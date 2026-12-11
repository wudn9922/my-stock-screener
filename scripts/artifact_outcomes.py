"""Allowlisted public reports of this run's artifact production, not freshness."""
from datetime import datetime, timedelta
import json

DIGEST_OUTCOMES = {
    "updated": None,
    "unchanged": None,
    "kept": frozenset({"invalid-input", "write-failed"}),
    "refused": frozenset({"invalid-input", "write-failed"}),
}
MAX_RECEIPT_AGE = timedelta(minutes=15)  # Data status job budget.


def utc_timestamp(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Timestamp required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() != timedelta():
        raise ValueError("UTC timestamp required")
    return parsed


def read_digest_outcome(path, now):
    """Only forward recognized fields from a recent, same-job receipt."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        status = raw["status"]
        if status not in DIGEST_OUTCOMES or type(raw["version"]) is not int or raw["version"] != 1:
            return None
        checked = utc_timestamp(raw["checkedAt"])
        if not now - MAX_RECEIPT_AGE <= checked <= now:
            return None
        generated = raw["artifactGeneratedAt"]
        reason = raw["reason"]
        if status == "refused":
            if generated is not None:
                return None
        elif utc_timestamp(generated) > checked:
            return None
        allowed_reasons = DIGEST_OUTCOMES[status]
        if allowed_reasons is None and reason is not None:
            return None
        if allowed_reasons is not None and reason not in allowed_reasons:
            return None
        return dict(status=status, checkedAt=raw["checkedAt"], artifactGeneratedAt=generated, reason=reason)
    except (OSError, ValueError, KeyError, TypeError):
        return None
