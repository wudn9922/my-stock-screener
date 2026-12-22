"""Read signed LINE metadata from this workflow's trusted main-branch Actions steps."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timedelta
import hmac
import json
import re

from .scheduled_workflow_guard import LEGACY, PUBLISH, paginate, parse_timestamp

PREFIX = "Daily LINE receipt v2 "
LOOKBACK = timedelta(days=14)
# LINE guarantees retry-key deduplication for 24h from the first request.
# Start at intent creation (before POST) and leave time for an in-flight batch.
REPLAY_WINDOW = timedelta(hours=24, minutes=-2)
MAC_LENGTH = 32
WORKFLOW_PATH = ".github/workflows/schedule.yml"
EVENTS = ("schedule", "workflow_dispatch")
UNVERIFIABLE = ("receipt was invalid or could not be bound to this LINE recipient; if LINE_ACCESS_TOKEN or the "
                "recipient changed, the owner must run this workflow once with only line_receipt_seed")


class ReceiptError(ValueError):
    """No trustworthy proof; its message is a fixed operational reason, never input."""


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()


def recipient_secret(token, repository, account, recipient):
    return hmac.digest(token.encode(), compact(["atlas-daily-line-v2", repository, account, recipient]), "sha256")


def fingerprint(messages, key):
    # One MAC binds the complete ordered message sequence (and thus the batches).
    return hmac.digest(key, b"payload\0" + compact(messages), "sha256").hex()[:MAC_LENGTH]


def seal(record, key):
    payload = urlsafe_b64encode(compact(record)).decode().rstrip("=")
    mac = hmac.digest(key, b"receipt\0" + payload.encode(), "sha256").hex()[:MAC_LENGTH]
    return PREFIX + payload + "." + mac


def unseal(name, key, *, verify=True):
    try:
        payload, tag = name.removeprefix(PREFIX).split(".")
        if not name.startswith(PREFIX) or not re.fullmatch(r"[\w-]{10,280}", payload, flags=re.ASCII):
            raise ValueError
        mac = hmac.digest(key, b"receipt\0" + payload.encode(), "sha256").hex()[:MAC_LENGTH]
        if verify and not hmac.compare_digest(tag, mac):
            raise ValueError
        result = json.loads(urlsafe_b64decode(payload + "=" * ((-len(payload)) % 4)))
        phase, run, attempt, day, dates, created, digest = result
        if (phase not in ("i", "a", "s") or type(run) != int or run < 1 or type(attempt) != int or attempt < 1
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not isinstance(dates, dict)
                or not dates or not set(dates) <= {"TW", "US", "report"}
                or ("report" in dates and len(dates) != 1)
                or any(datetime.strptime(d, "%Y-%m-%d").date().isoformat() != d for d in dates.values())
                or datetime.strptime(day, "%Y-%m-%d").date().isoformat() != day
                or type(created) != int or created < 1
                or (digest != "" if phase == "s" else not re.fullmatch(r"[a-f0-9]{32}", digest))):
            raise ValueError
        return result
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise ReceiptError("receipt was invalid or could not be bound to this LINE recipient") from None


def proof_steps(jobs):
    for job in jobs:
        if job.get("name") == "build":
            yield [step for step in job.get("steps", ()) if step.get("status") == "completed"
                   and step.get("conclusion") == "success"]


def accepted_claim(name):
    """An accepted receipt from an earlier key. Unproven: use it only to refuse or skip a send."""
    try:
        record = unseal(name, b"", verify=False)
    except ReceiptError:
        return None
    return record if record[0] == "a" else None


def read_history(fetch, *, repository, key, now, run_id, attempt, seeding=False):
    """Return the last accepted receipt, the newest unresolved intent after it and superseded acceptances.

    Receipts that do not verify (the LINE token or recipient changed) stop everything
    except the owner's seed, until a seed under the current key is newer than all of them.

    Read exact attempts: a successful build/publish or a pre-v2 generic LINE step
    is not enough. Stop on missing, conflicting or unscoped new-format evidence.
    """
    cutoff = now - LOOKBACK
    start = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
    seen, entries, observations = set(), {}, []
    unverifiable, claims = [], []
    for offset, run in enumerate(paginate(fetch, "actions/workflows/schedule.yml/runs", "workflow_runs",
                                          verify_count=True, branch="main", created=f">={start}")):
        if offset >= 40:
            raise ReceiptError("too many recent runs to verify LINE receipt history")
        if (run.get("head_branch") != "main" or run.get("event") not in EVENTS
                or str(run.get("path", "")).split("@", 1)[0] != WORKFLOW_PATH
                or run.get("repository", {}).get("full_name") != repository
                or run.get("head_repository", {}).get("full_name") != repository):
            raise ReceiptError("LINE receipt source was not the expected main workflow")
        other_id, last_attempt = int(run["id"]), int(run["run_attempt"])
        if last_attempt < 1 or last_attempt > 8:
            raise ReceiptError("LINE receipt attempt range could not be verified")
        if other_id == run_id:
            last_attempt = min(last_attempt, attempt - 1)
        for old in range(last_attempt, 0, -1):
            jobs = paginate(fetch, f"actions/runs/{other_id}/attempts/{old}/jobs", "jobs", verify_count=True)
            for steps in proof_steps(jobs):
                published = any(s.get("name") in (PUBLISH, LEGACY) for s in steps)
                for step in steps:
                    name = step.get("name") or ""
                    if not name.startswith(PREFIX):
                        continue
                    when = parse_timestamp(step["completed_at"])
                    try:
                        record = unseal(name, key)
                    except ReceiptError:
                        if when > now:
                            raise ReceiptError("LINE receipt timing could not be verified") from None
                        unverifiable.append(when)
                        if claim := accepted_claim(name):
                            claims.append(claim)
                        continue
                    phase, source_run, source_attempt, _day, _dates, timestamp, _digest = record
                    if timestamp > int(when.timestamp()) or when > now:
                        raise ReceiptError("LINE receipt timing could not be verified")
                    identity = (source_run, source_attempt)
                    if phase == "s" or (phase == "a" and identity != (other_id, old)):
                        actor = run.get("actor", {}).get("login", "").casefold()
                        trigger = (run.get("triggering_actor") or {}).get("login", actor).casefold()
                        if (run["event"] != "workflow_dispatch"
                                or actor != trigger or actor != repository.split("/")[0].casefold()
                                or (phase == "s" and identity != (other_id, old))):
                            raise ReceiptError("LINE receipt migration or replay was not owner-confirmed")
                    if phase != "s" and (not published or (phase == "i" and identity != (other_id, old))):
                        raise ReceiptError("no successful publication for the LINE receipt")
                    ident = (phase, source_run, source_attempt)
                    if ident in seen:
                        raise ReceiptError("ambiguous duplicate LINE receipt")
                    seen.add(ident)
                    entries[ident] = (when, record)
                    observations.append((when, record))
    if unverifiable:
        # Only evidence after the newest unverifiable receipt counts. Equal
        # one-second step times cannot prove an order, so they do not count.
        boundary = max(unverifiable)
        claims.extend(record for when, record in observations if when <= boundary and record[0] == "a")
        observations = [(when, record) for when, record in observations if when > boundary]
        if not seeding and not any(record[0] == "s" for _, record in observations):
            raise ReceiptError(UNVERIFIABLE)
    sent = []
    for when, record in observations:
        phase, source_run, source_attempt, *_ = record
        if phase == "s":
            sent.append((when, record))
        elif phase == "a":
            origin = entries.get(("i", source_run, source_attempt))
            # A receipt near the historical query boundary can refer to
            # an intent run created just before it. It is too old to use
            # without its plan, but does not invalidate newer proven receipts.
            if origin is None and when < cutoff + timedelta(days=2):
                continue
            if origin is None or origin[0] > when or origin[1][1:] != record[1:]:
                raise ReceiptError("accepted LINE receipt has no matching original intent")
            sent.append((when, record))
    if sum(record[0] == "s" for _, record in sent) > 1:
        raise ReceiptError("ambiguous LINE receipt history")

    def order(entry):
        return entry[0], entry[1][1], entry[1][2]

    newest = max(sent, key=order) if sent else None
    # Only the newest unresolved intent after the last accepted receipt can be
    # retried or serve as the no-resend baseline. Older ones were superseded.
    unresolved = [(when, record) for when, record in observations
                  if record[0] == "i" and ("a", record[1], record[2]) not in seen
                  and (newest is None or order((when, record)) > order(newest))]
    pending = max(unresolved, key=order)[1] if unresolved else None
    return (newest[1] if newest else None), pending, claims
