"""Read-only audit of the checked-out archive against the active US listing, not the screener output."""
from bisect import bisect_right
from datetime import date, timedelta
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.kline_instruments import url_path
from scripts.us_dividend_archive import completed_sessions

THRESHOLD = 3
JOURNAL_REASONS = {"nonpositive-or-nonfinite-price": "invalid-price",
                   "nonpositive-or-nonfinite-price; alpaca:no-bar": "invalid-price-and-no-alpaca-bar"}


def recent_scan_members(report_dir, now):
    """A report can still select a stock which has disappeared from Nasdaq's current list."""
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    days = completed_sessions(today - timedelta(days=45), now)[-21:]
    root = Path(report_dir) / "signal-ledger"
    members = set()
    present = 0
    for day in days:
        path = root / f"US-{day}-daily-scan-v1.json"
        if not path.is_file():
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (doc.get("version") != 1 or doc.get("market") != "US" or doc.get("triggerDate") != day
                or doc.get("signalType") != "daily-scan-v1" or not isinstance(doc.get("rows"), list)):
            raise ValueError("invalid recent US scan shard")
        for row in doc["rows"]:
            if not isinstance(row, list) or not row or not isinstance(row[0], str) or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,15}", row[0]):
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
            if doc["symbol"] != symbol or doc["market"] != "us" or day > now.astimezone(ZoneInfo("America/New_York")).date():
                raise ValueError("invalid archive index")
            last[symbol] = day
        except (OSError, KeyError, TypeError, ValueError):
            unknown.append(symbol)
    if not last:
        return [], unknown
    # A bounded ten-year sample keeps unusually old indexes cheap while reporting exactness.
    local_day = now.astimezone(ZoneInfo("America/New_York")).date()
    start = max(min(last.values()), local_day - timedelta(days=3650))
    sessions = completed_sessions(start, now)
    reasons = {}
    for event in journal.get("events", []):
        s, d, why = event.get("symbol"), event.get("date"), event.get("reason")
        if (s in last and isinstance(d, str) and last[s].isoformat() < d <= local_day.isoformat()
                and event.get("status") == "rejected" and why in JOURNAL_REASONS):
            reasons[s] = max(reasons.get(s, ("", False, "")),
                             (d, why.endswith("alpaca:no-bar"), JOURNAL_REASONS[why]))
    overdue = []
    for s, day in last.items():
        age = len(sessions) - bisect_right(sessions, day.isoformat())
        if age > THRESHOLD:
            reason = ("archive-adjustment-blocked" if entries.get(s, {}).get("archiveAdjustmentBlocked")
                      else reasons.get(s, ("", False, "outside-current-list" if s not in roster else "unknown"))[2])
            overdue.append((s, day.isoformat(), age, day < start, reason))
    return sorted(overdue, key=lambda r: (-r[2], r[0])), unknown


def report(archive_dir, roster, entries, journal, now, log, report_dir):
    try:
        members, present, total = recent_scan_members(report_dir, now)
        if present != total:
            log(f"Archive freshness: recent daily-scan evidence available for {present}/{total} XNYS sessions")
    except (OSError, TypeError, ValueError):
        members = set()
        log("Archive freshness: daily-scan evidence unavailable; inspecting listed symbols")
    overdue, unknown = inspect(archive_dir, roster, entries, journal, now, members)
    if overdue:
        log(f"::warning::{len(overdue)} listed/recent-signal US archives stale >{THRESHOLD} completed XNYS sessions at checkout")
    for symbol, last, age, lower_bound, reason in overdue:
        log(f"archive_stale symbol={symbol} lastDate={last} sessions={'≥' if lower_bound else ''}{age} reason={reason}")
    if unknown:
        log(f"Archive lastDate unavailable ({len(unknown)} monitored US symbols): {','.join(unknown)}")
    return len(overdue)
