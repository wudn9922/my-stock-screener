"""Age of observed K-line adjustment blocks (not source freshness or a retry policy)."""

from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re

if __package__:
    from . import market_holds
else:
    import market_holds


BLOCKED_AT = "archiveAdjustmentBlockedAt"
FIELD = "archiveBlockAge"
# The ordinary 1–2 day retry cooldown does not itself need operator attention.
# Alert only after the fourth completed session after the first observed block.
THRESHOLD_SESSIONS = 3
SAMPLE_LIMIT = 5
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,23}")
REASON = "awaiting-safe-archive-adjustment"
CALENDARS = {"TW": ("XTAI", "Asia/Taipei"), "US": ("XNYS", "America/New_York")}


def stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")


def parsed_stamp(value):
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value)
        return instant if instant.tzinfo is not None else None
    except ValueError:
        return None


def overdue_entries(entries, market, now, closed_dates=(), *, threshold=THRESHOLD_SESSIONS):
    """Count completed exchange sessions strictly after the first observed failure."""
    valid, unknown = [], 0
    for symbol, entry in entries.items():
        if not entry.get("archiveAdjustmentBlocked"):
            continue
        started = parsed_stamp(entry.get(BLOCKED_AT))
        if started is None or started > now:
            unknown += 1
        else:
            valid.append((symbol, started))
    closes = []
    if valid:
        name, zone = CALENDARS[market]
        tz = ZoneInfo(zone)
        begin = min(started.astimezone(tz).date() for _, started in valid)
        end = now.astimezone(tz).date()
        try:
            from exchange_calendars import get_calendar
            from exchange_calendars.errors import CalendarError
        except ImportError:
            return [], unknown + len(valid)
        try:
            calendar = get_calendar(name, start=begin - timedelta(days=7), end=end + timedelta(days=7))
            for day in calendar.sessions_in_range(begin, end):
                if day.date().isoformat() not in closed_dates:
                    close = calendar.session_close(day).to_pydatetime()
                    if close <= now:
                        closes.append(close)
        except (CalendarError, ValueError):
            # An unavailable or out-of-range calendar isn't proof the market never traded.
            unknown += len(valid)
            valid = []
    overdue = [(len(closes) - bisect_right(closes, started), symbol, started) for symbol, started in valid]
    overdue = sorted((item for item in overdue if item[0] > threshold),
                     key=lambda item: (-item[0], item[1]))
    return overdue, unknown


def retry_date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return None


def hold_detail(symbol, age, started, entry):
    reason = entry.get("archiveAdjustmentBlockReason")
    if not isinstance(reason, str) or reason not in market_holds.ARCHIVE_REASONS:
        reason = REASON
    return {"symbol": symbol, "blockedSince": stamp(started), "overdueSessions": age,
            "reason": reason, "retryAfter": retry_date(entry.get("retryAfter")),
            **({"detail": market_holds.revision_detail(entry)} if reason == "us-source-revision" else {})}


def measure(entries, market, now, closed_dates=()):
    aged, unknown = overdue_entries(entries, market, now, closed_dates, threshold=-1)
    overdue = [item for item in aged if item[0] > THRESHOLD_SESSIONS]
    samples = [{"symbol": symbol, "blockedSince": stamp(started), "overdueSessions": age, "reason": REASON}
               for age, symbol, started in overdue if SYMBOL.fullmatch(symbol)][:SAMPLE_LIMIT]
    return {"version": 1, "observedAt": stamp(now), "thresholdSessions": THRESHOLD_SESSIONS,
            "holds": [hold_detail(sym, age, start, entries[sym]) for age, sym, start in aged
                      if SYMBOL.fullmatch(sym)],
            "overdueCount": len(overdue), "unknownAgeCount": unknown, "samples": samples,
            "heldCount": len(aged) + unknown, "maxKnownSessions": aged[0][0] if aged else None, "overFiveSessions": sum(a > 5 for a, _, _ in aged)}


def validated(markets, market):
    """Read only the public numeric counters and explicitly allowed diagnostic fields."""
    if not isinstance(markets, dict) or not isinstance(markets.get(market), dict):
        return None
    age = markets[market].get(FIELD)
    if not isinstance(age, dict) or age.get("version") != 1:
        return None
    observed = parsed_stamp(age.get("observedAt"))
    keys = ("thresholdSessions", "overdueCount", "unknownAgeCount")
    if observed is None or any(type(age.get(key)) is not int or age[key] < 0 for key in keys):
        return None
    raw = age.get("samples")
    if not isinstance(raw, list):
        return None
    samples = []
    for sample in raw:
        if not isinstance(sample, dict):
            continue
        symbol, elapsed = sample.get("symbol"), sample.get("overdueSessions")
        started = parsed_stamp(sample.get("blockedSince"))
        if (isinstance(symbol, str) and SYMBOL.fullmatch(symbol) and started and started <= observed
                and type(elapsed) is int and elapsed > age["thresholdSessions"]):
            samples.append({"symbol": symbol, "overdueSessions": elapsed, "blockedSince": stamp(started), "reason": REASON})
        if len(samples) >= SAMPLE_LIMIT:
            break
    metrics = {}
    holds = age.get("holds")
    if isinstance(holds, list):
        metrics["holds"] = []
        for item in holds:
            if not isinstance(item, dict):
                continue
            sym, elapsed = item.get("symbol"), item.get("overdueSessions")
            start = parsed_stamp(item.get("blockedSince"))
            if (isinstance(sym, str) and SYMBOL.fullmatch(sym) and start and start <= observed
                    and type(elapsed) is int and elapsed >= 0):
                clean = hold_detail(sym, elapsed, start, {"archiveAdjustmentBlockReason": item.get("reason"),
                                                         "retryAfter": item.get("retryAfter")})
                detail = item.get("detail")
                if "detail" in clean and isinstance(detail, str) and detail in market_holds.US_REVISION_DETAILS:
                    clean["detail"] = detail
                metrics["holds"].append(clean)
    maximum, five = age.get("maxKnownSessions"), age.get("overFiveSessions")
    if (type(five) is int and 0 <= five <= age["overdueCount"] and (
            (maximum is None and not age["overdueCount"]) or
            (type(maximum) is int and maximum >= 0 and (maximum > 5) == bool(five)
             and (maximum > age["thresholdSessions"]) == bool(age["overdueCount"])
             and all(s["overdueSessions"] <= maximum for s in samples)))):
        total = age.get("heldCount")
        if type(total) is int and age["overdueCount"] + age["unknownAgeCount"] <= total <= 1_000_000 and (
                maximum is None) == (total == age["unknownAgeCount"]):
            metrics.update(heldCount=total, maxKnownSessions=maximum, overFiveSessions=five)
    return {"version": 1, "observedAt": stamp(observed), "samples": samples, **{key: age[key] for key in keys}, **metrics}


def markdown(ages):
    lines = ["### 永久 K 線封存：調整阻擋已持續的交易日", ""]
    for market, age in sorted(ages.items()):
        lines.append(f"- {market}：超過 {age['thresholdSessions']} 個交易日 "
                     f"{age['overdueCount']} 檔；開始時間無法判定 {age['unknownAgeCount']} 檔")
        for sample in age["samples"]:
            lines.append(f"  - {sample['symbol']}：{sample['overdueSessions']} 個交易日（等待可安全回補的日 K 證據）")
    return "\n".join(lines) + "\n"
