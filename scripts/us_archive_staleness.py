"""Read-only audit of the checked-out US archive against active listings and recent signals."""

from bisect import bisect_right
from collections import Counter
from datetime import date, timedelta
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.kline_instruments import url_path
from scripts.market_holds import ARCHIVE_REASONS, retired_guard_recheck, revision_cooling, revision_detail

THRESHOLD = 3
NY = ZoneInfo("America/New_York")
JOURNAL_REASONS = {
    "nonpositive-or-nonfinite-price",
    "nonpositive-or-nonfinite-price; alpaca:no-bar",
}


def completed_sessions(start, now):
    """Exchange sessions strictly after start; allow the collector’s 30-minute settlement margin."""
    from exchange_calendars import get_calendar
    from exchange_calendars.errors import CalendarError

    end = now.astimezone(NY).date()
    try:
        calendar = get_calendar("XNYS", start=start - timedelta(days=8), end=end + timedelta(days=8))
        return [
            d.date().isoformat()
            for d in calendar.sessions_in_range(start, end)
            if d.date() > start and calendar.session_close(d).to_pydatetime() + timedelta(minutes=30) <= now
        ]
    except CalendarError as exc:
        raise ValueError("US session calendar unavailable") from exc


def recent_scan_members(report_dir, now):
    """A report can still select a stock which has disappeared from Nasdaq's current list."""
    today = now.astimezone(NY).date()
    days = completed_sessions(today - timedelta(days=45), now)[-21:]
    root = Path(report_dir) / "signal-ledger"
    members = set()
    present = 0
    for day in days:
        shards = [(kind, root / f"US-{day}-{kind}.json") for kind in ("daily-scan-v1", "daily-scan-v2")]
        present_shards = [(kind, path) for kind, path in shards if path.is_file()]
        if not present_shards:
            continue
        if len(present_shards) != 1:
            raise ValueError("two scan versions for one US trading session")
        kind, path = present_shards[0]
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(doc, dict)
            or doc.get("version") != 1
            or doc.get("market") != "US"
            or doc.get("triggerDate") != day
            or doc.get("signalType") != kind
            or not isinstance(doc.get("rows"), list)
        ):
            raise ValueError("invalid recent US scan shard")
        for row in doc["rows"]:
            if (
                not isinstance(row, list)
                or not row
                or not isinstance(row[0], str)
                or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,15}", row[0])
            ):
                raise ValueError("invalid recent US scan row")
            members.add(row[0])
        present += 1
    return members, present, len(days)


def inspect(archive_dir, roster, entries, journal, now, scan_members=()):
    index = Path(archive_dir) / "index"
    if not index.is_dir() or not roster:
        raise ValueError("archive index or active US roster unavailable")
    last = {}
    unknown = []
    for symbol in sorted(set(roster) | set(scan_members)):
        try:
            doc = json.loads((index / (url_path(symbol) + ".json")).read_text(encoding="utf-8"))
            day = date.fromisoformat(doc["lastDate"])
            if doc["symbol"] != symbol or doc["market"] != "us" or day > now.astimezone(NY).date():
                raise ValueError("invalid archive index")
            last[symbol] = day
        except (OSError, KeyError, TypeError, ValueError):
            unknown.append(symbol)
    if not last:
        return [], unknown
    # A bounded ten-year sample keeps unusually old indexes cheap while reporting exactness.
    local_day = now.astimezone(NY).date()
    start = max(min(last.values()), local_day - timedelta(days=3650))
    sessions = completed_sessions(start, now)
    # Events are retained in loggedAt order. A later correction on the same day supersedes a rejection.
    active_rejections = {}
    for event in journal.get("events", []):
        if not isinstance(event, dict):
            continue
        s, d, why = event.get("symbol"), event.get("date"), event.get("reason")
        if (
            isinstance(s, str)
            and s in last
            and isinstance(d, str)
            and last[s].isoformat() < d <= local_day.isoformat()
        ):
            if event.get("status") == "rejected" and isinstance(why, str) and why in JOURNAL_REASONS:
                active_rejections[s, d] = why
            elif event.get("status") in ("corrected", "rejected", "quarantined"):
                active_rejections.pop((s, d), None)
    reasons = {}
    for (s, d), why in active_rejections.items():
        reasons[s] = max(reasons.get(s, ("", "")), (d, why))

    overdue = []
    for s, day in last.items():
        age = len(sessions) - bisect_right(sessions, day.isoformat())
        if age <= THRESHOLD:
            continue
        entry = entries.get(s) or {}
        if entry.get("archiveAdjustmentBlocked") is True:
            code = entry.get("archiveAdjustmentBlockReason")
            reason = code if isinstance(code, str) and code in ARCHIVE_REASONS else "archive-adjustment-blocked"
        else:
            reason = reasons.get(s, ("", "unknown"))[1]
        overdue.append((s, day.isoformat(), age, day < start, reason))
    return sorted(overdue, key=lambda r: (-r[2], r[0])), unknown


def report(archive_dir, roster, entries, journal, now, log, report_dir, *, observation=None, recovery=None):
    present, total = 0, 21
    try:
        members, present, total = recent_scan_members(report_dir, now)
        if present != total:
            log(f"Archive freshness: recent daily-scan evidence available for {present}/{total} XNYS sessions")
    except (OSError, TypeError, ValueError):
        members = set()
        log("Archive freshness: daily-scan evidence unavailable; inspecting listed symbols")
    overdue, unknown = inspect(archive_dir, roster, entries, journal, now, members)
    if observation is not None:
        revisioned = {s: entries.get(s) or {} for s, *_, reason in overdue if reason == "us-source-revision"}
        today = now.date().isoformat()
        listed_revision = {s: e for s, e in revisioned.items() if s in roster}
        observation.update({
            "version": 1, "observedAt": now.isoformat(), "count": len(overdue),
            "reasonCounts": dict(sorted(Counter(r[4] for r in overdue).items())),
            "signalOnly": sum(symbol not in roster for symbol, *_ in overdue),
            "unknownIndex": len(unknown), "scanSessions": present,
            "sourceRevision": {
                "reasonCounts": dict(sorted(Counter(revision_detail(e) for e in revisioned.values()).items())),
                "cooldown": sum(revision_cooling(e, today) for e in listed_revision.values()),
                "due": sum(not e.get("retryAfter") or (isinstance(e["retryAfter"], str)
                           and e["retryAfter"] <= today) for e in listed_revision.values()),
                "legacyEligible": sum(retired_guard_recheck(e, today) for e in listed_revision.values()),
            },
        })
    if recovery is not None:
        recovery.update((symbol, day) for symbol, day, *_ in overdue if symbol in roster)
    if overdue:
        log(
            f"::warning::{len(overdue)} listed/recent-signal US archives stale >{THRESHOLD} completed XNYS sessions at checkout"
        )
    for symbol, last, age, lower_bound, reason in overdue:
        cache = entries.get(symbol) or {}
        # Never print private error strings. A journal rejection is historical
        # evidence, not a diagnosis of today's market price or listing status.
        phase = ("recent-signal-only" if symbol not in roster else
                 "adjustment-held" if cache.get("archiveAdjustmentBlocked") else
                 "cooldown" if str(cache.get("retryAfter") or "") > now.date().isoformat() else
                 "cache-ahead" if str(cache.get("last") or "") > last else
                 "no-cache" if not cache.get("last") else "recheck")
        log(
            f"archive_stale symbol={symbol} lastDate={last} sessions={'≥' if lower_bound else ''}{age} reason={reason} listed={symbol in roster} state={phase}"
        )
    if unknown:
        log(f"Archive lastDate unavailable ({len(unknown)} monitored US symbols): {','.join(unknown)}")
    return len(overdue)
