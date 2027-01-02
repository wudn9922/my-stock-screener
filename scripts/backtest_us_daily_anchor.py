"""Offline paired US volume-estimate replay; never fetch or publish quotes.

Supply retained, authorized Yahoo v8 native chart responses in an external directory:
<SYMBOL>.5m.json[.gz] and <SYMBOL>.1d.json[.gz] (regular session only).
The snapshot time is a required ISO timestamp. Include separate warm-up dates
before the evaluation start (at least 20 normal sessions); the evaluation itself may
span 60 trading sessions or more. Both models see exactly those 5m buckets completed by
each evaluation time, and the daily-anchor model sees *only* earlier daily totals.
The target daily total is used solely to score errors. Historical Yahoo snapshots
can incorporate later vendor revisions; this is a chronology-safe replay, not proof
of the original point-in-time version of each observation.

Example (from repo root):
  python -m scripts.backtest_us_daily_anchor /external/quotes \
      --retrieved-at 2027-01-02T13:00:00Z --start 2026-11-03 --end 2026-12-31
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

from breakout_alert.volume_forecast import (
    CONFIG,
    HISTORY_DAYS,
    STEP,
    WINDOW,
    classify_day,
    closing_daily_print,
    forecast_volume,
    trading_calendar,
)

# Fixed selection, not chosen after seeing the prediction errors.
STOCKS = (
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "ORCL", "CRM", "INTC", "MU", "ADBE", "QCOM", "JPM", "BAC", "WFC", "GS",
    "C", "V", "MA", "XOM", "CVX", "COP", "UNH", "JNJ", "PFE", "MRK",
    "ABBV", "WMT", "COST", "PG", "KO", "PEP", "MCD", "CAT", "GE", "BA",
)
ETFS = ("SPY", "QQQ", "DIA", "IWM")
INDICES = ("^GSPC", "^IXIC", "^DJI")
CONTROLS = ("^NDX", "^SOX")
TIMES = ("10:30", "13:00", "15:30")
MAX_INT = 2**53 - 1
NY = CONFIG["US"]["timezone"]


def read_snapshot(folder, ticker, interval):
    path = folder / f"{ticker}.{interval}.json"
    if path.is_file():
        opener = open
    else:
        path = folder / f"{ticker}.{interval}.json.gz"
        opener = gzip.open
    with opener(path, "rt", encoding="utf-8") as fp:
        result, = json.load(fp)["chart"]["result"]
    meta = result["meta"]
    expected_type = "INDEX" if ticker.startswith("^") else "ETF" if ticker in (*ETFS, "SOXX") else "EQUITY"
    if (
        meta.get("symbol") != ticker
        or meta.get("currency") != "USD"
        or meta.get("exchangeTimezoneName") != "America/New_York"
        or meta.get("dataGranularity") != interval
        or meta.get("instrumentType") != expected_type
    ):
        raise ValueError("wrong snapshot identity, unit, or interval")
    # Only the native quote column is evidence; ignore adjusted/derived volume elsewhere.
    quote, = result["indicators"]["quote"]
    rows = zip(
        result["timestamp"], quote["open"], quote["high"], quote["low"],
        quote["close"], quote["volume"], strict=True,
    )
    return meta, list(rows)


def good_row(row):
    at, first, high, low, last, volume = row
    return (
        type(at) is int and 0 < at <= 253402300799
        and all(type(v) in (int, float) and math.isfinite(v) for v in (first, high, low, last))
        and 0 < low <= min(first, last) <= max(first, last) <= high
        and type(volume) is int and 0 <= volume <= MAX_INT
    )


def session_rows(rows, calendar, observed):
    """Keep only raw regular buckets. Duplicate timestamps quarantine the session."""
    bars, seen, rejected = defaultdict(list), set(), set()
    for row in rows:
        at = row[0]
        if type(at) is not int or not 0 < at <= observed:
            continue
        day = datetime.fromtimestamp(at, NY).date().isoformat()
        s = calendar["sessions"].get(day)
        if not s or not s["open"] <= at < s["close"] or (at - s["open"]) % STEP:
            continue
        if at in seen:
            rejected.add(day)
        seen.add(at)
        if good_row(row) and at + STEP <= observed:
            bars[day].append((at, row[-1]))
    return {day: sorted(values) for day, values in bars.items() if day not in rejected}


def daily_targets(rows, meta, calendar, observed):
    """Only positively identified completed daily totals; do not accept forming days."""
    totals, seen, rejected = {}, set(), set()
    retrieval_day = datetime.fromtimestamp(observed, NY).date().isoformat()
    for row in rows:
        at = row[0]
        if type(at) is not int or not 0 < at <= observed:
            continue
        # Yahoo daily bars use the UTC date of a market-open or UTC midnight stamp.
        day = datetime.fromtimestamp(at, UTC).date().isoformat()
        if day in seen:
            rejected.add(day)
        seen.add(day)
        s = calendar["sessions"].get(day)
        if (not s or s["close"] > observed or (at != s["open"] and at % 86400 != 0)
                or not good_row(row) or not row[-1]):
            continue
        # Same-session snapshot needs official close evidence instead of assuming a
        # response timestamp after close means Yahoo has already published the total.
        if day == retrieval_day and not closing_daily_print(row[-1], row[-2], s, observed, meta):
            continue
        totals[day] = row[-1]
    return {d: v for d, v in totals.items() if d not in rejected}


def replay_symbol(symbol, folder, calendar, observed, start, end):
    # Both the intraday profile and reference volumes use the SAME ETF for ^SOX.
    ticker = "SOXX" if symbol == "^SOX" else symbol
    _, intraday = read_snapshot(folder, ticker, "5m")
    daily_meta, daily = read_snapshot(folder, ticker, "1d")
    series = session_rows(intraday, calendar, observed)
    targets = daily_targets(daily, daily_meta, calendar, observed)
    counts, output = Counter(), defaultdict(list)
    for day in sorted(d for d in calendar["sessions"] if start <= d <= end):
        s = calendar["sessions"][day]
        if classify_day("US", day, calendar, day in series)[0] != "normal":
            counts["special-session"] += 1
            continue
        if day not in targets:
            counts["missing-verified-daily-target"] += 1
            continue
        prior_days = sorted(d for d in series if d < day)
        # Restrict to the same retained historical horizon as the alert feed.
        prior_days = [d for d in prior_days if d >= (date.fromisoformat(day) - timedelta(days=HISTORY_DAYS)).isoformat()]
        previous = [bar for d in prior_days for bar in series[d]]
        known_daily = {d: v for d, v in targets.items() if d < day}
        if day not in series:
            counts["missing-verified-5m"] += 1
            continue
        for clock in TIMES:
            hour, minute = map(int, clock.split(":"))
            now = int(datetime.combine(date.fromisoformat(day), datetime.min.time(), NY)
                      .replace(hour=hour, minute=minute).timestamp())
            if not s["open"] < now < s["close"] or now > observed:
                counts[f"{clock}:outside-normal-session"] += 1
                continue
            # Only completed buckets; even passing the target day's later 5m rows
            # would hide look-ahead bugs, so remove them before both calls.
            bars = previous + [bar for bar in series[day] if bar[0] + STEP <= now]
            common = {"market": "US", "symbol": ticker if symbol == "^SOX" else symbol,
                      "day": day, "now": now, "bars": bars, "completed_through": now, "calendar": calendar}
            old = forecast_volume(**common)
            new = forecast_volume(**common, daily_totals=known_daily)
            if old.valid_days < WINDOW:
                counts[f"{clock}:20-day-warmup-incomplete"] += 1
                continue
            if any(f.status not in {"ok", "early_noise"} or f.time_key != clock
                   or f.estimated_volume is None for f in (old, new)):
                counts[f"{clock}:no-comparable-estimate"] += 1
                continue
            target = targets[day]
            output[clock].append((day, abs(old.estimated_volume / target - 1) * 100,
                                  abs(new.estimated_volume / target - 1) * 100,
                                  new.daily_calibration is not None))
    return output, dict(counts)


def summary(rows):
    return {
        "pairs": len(rows),
        "symbols": len({r[0] for r in rows}),
        "firstDay": min((r[1] for r in rows), default=None),
        "lastDay": max((r[1] for r in rows), default=None),
        "beforeMedianAbsPctError": median(r[2] for r in rows) if rows else None,
        "afterMedianAbsPctError": median(r[3] for r in rows) if rows else None,
        "dailyAnchorApplied": sum(r[4] for r in rows),
    }


def replay_calendar(start, end):
    # Merge overlapping windows instead of calling only the endpoints: a long
    # evaluation must not silently interpret days in a gap as holidays.
    calendar = {"sessions": {}}
    anchor = start
    while True:
        part = trading_calendar("US", anchor.isoformat())
        if calendar.get("validTo") and part["validFrom"] > calendar["validTo"]:
            raise ValueError("discontinuous replay calendar coverage")
        for day, session in part["sessions"].items():
            if day in calendar["sessions"] and calendar["sessions"][day] != session:
                raise ValueError(f"conflicting replay calendar session: {day}")
            calendar["sessions"][day] = session
        calendar["validFrom"] = min(calendar.get("validFrom", part["validFrom"]), part["validFrom"])
        calendar["validTo"] = max(calendar.get("validTo", part["validTo"]), part["validTo"])
        if anchor == end:
            return calendar
        anchor = min(anchor + timedelta(days=30), end)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--retrieved-at", required=True, type=datetime.fromisoformat)
    args = parser.parse_args()
    if args.retrieved_at.tzinfo is None or args.start > args.end:
        parser.error("a timezone-aware retrieval time and ordered date range are required")
    observed = int(args.retrieved_at.timestamp())
    calendar = replay_calendar(args.start, args.end)
    groups = {"stocks": STOCKS, "etfs": ETFS, "indices": INDICES, "controls": CONTROLS}
    by_group, per_symbol = {}, {}
    for name, tickers in groups.items():
        paired = defaultdict(list)
        for ticker in tickers:
            try:
                output, excluded = replay_symbol(ticker, args.folder, calendar, observed,
                                                 args.start.isoformat(), args.end.isoformat())
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                per_symbol[ticker] = {"unavailable": type(exc).__name__, "reason": str(exc)}
                continue
            for clock, rows in output.items():
                paired[clock].extend((ticker, *row) for row in rows)
            per_symbol[ticker] = {"excluded": excluded, "pairs": {clock: len(output[clock]) for clock in TIMES}}
        by_group[name] = {"requestedSymbols": list(tickers),
                          "times": {clock: summary(paired[clock]) for clock in TIMES}}
    print(json.dumps({
        "retrievedAt": args.retrieved_at.isoformat(), "start": args.start.isoformat(), "end": args.end.isoformat(),
        "unit": "percent", "warmupNormalDays": WINDOW,
        "evaluationTradingSessions": sum(args.start.isoformat() <= day <= args.end.isoformat()
                                          for day in calendar["sessions"]),
        "groups": by_group, "perSymbol": per_symbol,
    }, indent=2))


if __name__ == "__main__":
    main()
