"""Public proof of a retained monthly-revenue artifact, not a new publication."""
from datetime import timezone
from hashlib import sha256
import json
import re

if __package__:
    from .artifact_outcomes import utc_timestamp
else:
    from artifact_outcomes import utc_timestamp

OUTCOME = "tw-monthly-revenue-status.json"
ARTIFACT = "tw-monthly-revenue.json"
HELD_REASONS = {"tpex-read-interrupted", "tpex-rate-limit"}
MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


def kept_receipt(body, snapshot, checked, reason):
    return {"version": 1, "status": "kept", "reason": reason,
            "checkedAt": checked.astimezone(timezone.utc).isoformat(),
            "month": snapshot["asOf"], "artifactGeneratedAt": snapshot["generatedAt"],
            "artifactSha256": sha256(body).hexdigest()}


def verified_hold(report_dir, now):
    try:
        note = json.loads((report_dir / OUTCOME).read_text(encoding="utf-8"))
        checked = utc_timestamp(note["checkedAt"])
        generated = utc_timestamp(note["artifactGeneratedAt"])
        month = note["month"]
        if (type(note["version"]) is not int or note["version"] != 1 or note["status"] != "kept"
                or note["reason"] not in HELD_REASONS or not MONTH.fullmatch(month)
                or not generated <= checked <= now):
            return None
        body = (report_dir / ARTIFACT).read_bytes()
        if sha256(body).hexdigest() != note["artifactSha256"]:
            return None
        data = json.loads(body)
        if data["asOf"] != month or data["generatedAt"] != note["artifactGeneratedAt"]:
            return None
        return {"month": month, "generatedAt": data["generatedAt"], "checkedAt": note["checkedAt"]}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def previous_calendar_month(now, *, tz=timezone.utc):
    year, month = now.astimezone(tz).year, now.astimezone(tz).month
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"
