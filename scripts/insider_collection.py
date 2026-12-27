"""Resume a paced SEC Form 4 bootstrap using only validated, immutable local receipts."""
from __future__ import annotations

from datetime import date, timedelta
import json
import re

if __package__:
    from .insider_form4 import aggregate
    from .research_io import stamp, write
else:
    from insider_form4 import aggregate
    from research_io import stamp, write

PROGRESS = "insider-buys-us-progress.json"
FIRST_DAYS = 20
# SEC calendar notices: these observed closures are not NYSE trading holidays
# or missing index files. Keep them explicit, never guess from an absent file.
EDGAR_SPECIAL_CLOSURES = frozenset({
    date(2025, 12, 24), date(2025, 12, 26),  # SEC December 22, 2025 announcement
    date(2026, 12, 24),                     # SEC December 15, 2026 announcement
})


def expected_index_days(start, end):
    from pandas.tseries.holiday import USFederalHolidayCalendar

    holidays = set(USFederalHolidayCalendar().holidays(start=start, end=end).date) | EDGAR_SPECIAL_CLOSURES
    return {day for i in range((end - start).days + 1)
            if (day := start + timedelta(days=i)).weekday() < 5 and day not in holidays}


def resume_point(report, indices):
    # The generated progress sidecar is independent of the existing Actions SQLite
    # cache version/schema. The pointer changes ordering only, never proves coverage.
    try:
        state = json.loads(report.with_name(PROGRESS).read_text())
        day, accession = state["nextIndexDate"], state.get("nextAccession")
        if (state.get("state") == "collecting" and date.fromisoformat(day) in indices
                and (accession is None or re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession))):
            return day, accession
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def working_order(indices, previous, cursor):
    # Build a useful recent window first. Preserve the normal full-report update
    # order and guardrails once the bootstrap is over.
    if indices and (not previous or (previous.get("coverage") or {}).get("partialWindow")):
        if len(indices) >= FIRST_DAYS:
            indices = list(reversed(indices))
    if cursor:
        indices = sorted(indices, key=lambda row: row[0].isoformat() != cursor[0])
    return indices


def verified_day(db, day):
    """Return complete originals+amendments, or only verified amendments for a hole.
    An unchecked index/amendment is a barrier: it might reverse any older purchase.
    A missing original never silently counts as a verified (or zero-filings) day.
    """
    key = day.isoformat()
    if not db.execute("SELECT 1 FROM day_index WHERE day = ?", (key,)).fetchone():
        return None, None
    docs, amendments, missing_original = {}, {}, False
    for accession, filed, form, raw in db.execute("""
        SELECT e.key, e.value ->> 'filed', e.value ->> 'form', f.payload
        FROM day_index d, json_each(d.records) e
        LEFT JOIN filing f ON f.accession = e.key WHERE d.day = ?
    """, (key,)):
        doc = json.loads(raw) if raw else None
        if not doc:
            if form != "4":
                return None, None
            missing_original = True
            continue
        if (doc["accession"] != accession or doc["filed"] != filed or
                bool(doc["original"]) != (form == "4/A")):
            return None, None
        docs[accession] = doc
        if form == "4/A":
            amendments[accession] = doc
    return (None if missing_original else docs), amendments


def snapshot_progress(db, indices, target):
    """Trading-day denominator: US sessions in the last 30 calendar days.
    Only fully verified daily indexes contribute to the numerator. An unknown
    index/amendment blocks older figures, even if it would get us over the threshold.
    """
    from exchange_calendars import get_calendar

    cutoff = target - timedelta(days=29)
    calendar = get_calendar("XNYS", start=cutoff - timedelta(days=7), end=target + timedelta(days=7))
    sessions = set(calendar.sessions_in_range(cutoff, target).date) & expected_index_days(cutoff, target)
    first, last, through = min(indices), max(indices), None
    expected_days = expected_index_days(first, target)
    docs, complete, eligible = {}, set(), set()
    active = True
    for offset in range((last - first).days + 1):
        day = last - timedelta(days=offset)
        if day not in indices and day not in expected_days:
            continue
        rows, amendments = verified_day(db, day) if day in indices else (None, None)
        if rows is not None:
            complete.add(day)
            if active:
                if through is None:
                    through = day  # A leading unfinished day is never the report date.
                eligible.add(day)
                docs.update(rows)  # Joint filings repeated by EDGAR count once.
        elif through is None:
            # Do not claim the unverified latest day's filings or amendments as
            # data for today; a prior as-of snapshot is allowed only if its own
            # coverage still meets the 30-calendar-day threshold relative to target.
            continue
        elif amendments is None:
            active = False
        elif active:
            # An unverified original cannot reverse older purchases; a 4/A can.
            # Reconcile every verified amendment even on this uncounted day.
            docs.update(amendments)
        if day <= cutoff and not active:
            break
    full_recent, eligible_recent = sessions & complete, sessions & eligible
    total = len(sessions)
    coverage = {"partialWindow": True, "from": min(eligible).isoformat() if eligible else None,
                "through": through.isoformat() if through else None, "targetDate": target.isoformat(),
                "indexDates": sorted(d.isoformat() for d in eligible),
                "coveredTradingDays": len(eligible_recent), "expectedTradingDays": total,
                "coverageRatio": len(eligible_recent) / total if total else 0}
    return docs, coverage, len(full_recent)


def publish_verified_window(db, *, report, indices, expected, previous, symbols, cursor=None, pending_filings=()):
    docs, coverage, counted = snapshot_progress(db, indices, expected)
    write(report.with_name(PROGRESS), {
        "version": 1, "state": "collecting", "targetDate": expected.isoformat(), "generatedAt": stamp(),
        "coveredTradingDays": counted, "expectedTradingDays": coverage["expectedTradingDays"],
        "through": coverage["through"], "nextIndexDate": cursor[0] if cursor else None,
        "nextAccession": cursor[1] if cursor else None,
    })
    # Never replace a healthy baseline with a partial one. A heavy holiday
    # month with <20 trading days must have all of those sessions verified.
    prior_coverage = (previous or {}).get("coverage") or {}
    count, total = coverage["coveredTradingDays"], coverage["expectedTradingDays"]
    if (not total or count < min(FIRST_DAYS, total) or not docs or not coverage["through"]
            or (previous and not prior_coverage.get("partialWindow"))
            or (previous and (previous["asOf"] > coverage["through"] or (
                previous["asOf"] == coverage["through"] and prior_coverage["from"] <= coverage["from"])))):
        return None
    as_of = date.fromisoformat(coverage["through"])
    result = {"version": 1, "source": "SEC Form 4", "sourceUrl": "https://www.sec.gov/Archives/edgar/daily-index/",
              "asOf": as_of.isoformat(), "generatedAt": stamp(), "incomplete": True, "coverage": coverage,
              "stocks": aggregate(list(docs.values()), symbols, as_of)}
    if pending_filings:
        result["pendingFilings"] = pending_filings
    write(report, result)
    return result


def collection_note(progress, published, today):
    if not isinstance(progress, dict) or progress.get("state") not in ("collecting", "awaiting-verification", "pending-filings"):
        return ""
    try:
        target = date.fromisoformat(progress["targetDate"])
        if target > today or (published and target.isoformat() < published.get("asOf", "")):
            return ""
        if progress["state"] == "awaiting-verification":
            return f" 截至 {target:%m/%d} 收集中：本輪預算已用完，尚未核實本期完整索引或更正申報。"
        if progress["state"] == "pending-filings":
            count = progress.get("pendingFilings")
            return (f" 尚有 {count} 份 Form 4 因暫時連線問題待補，下次優先重試。"
                    if type(count) is int and count > 0 else "")
        covered, expected = progress["coveredTradingDays"], progress["expectedTradingDays"]
        if type(covered) is not int or type(expected) is not int or not 0 <= covered <= expected <= 30:
            return ""
        return (f" 截至 {target:%m/%d} 收集中：最近 30 天已涵蓋 {covered}/{expected} 個交易日；"
                "已保留進度，下次接續。")
    except (ValueError, KeyError, TypeError):
        return ""
