"""Read-only retrospective TW ex-dividend/EMA20 audit. No fetching or price writes.

This diagnostic deliberately uses the cashEvents *as stored* in the supplied
financials snapshot. These are not point-in-time receipt timestamps or official
reference prices. Audit results are never inputs to a live trading decision.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import json
import math
from pathlib import Path
import re

SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?\.(TW|TWO)")
WINDOW = 20
ALPHA = 2 / (WINDOW + 1)
BAND = 0.015


def closes(archive, symbol, end):
    values = []
    directory = archive / "tw" / symbol
    for path in sorted(directory.glob("[0-9][0-9][0-9][0-9].csv")):
        if path.stem > end[:4]:
            break
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                day = row["Date"]
                if day > end:
                    break
                if values and day <= values[-1][0]:
                    raise ValueError(f"{symbol}: duplicate or out-of-order bar {day}")
                price = float(row["Close"])
                if not math.isfinite(price) or price <= 0:
                    raise ValueError(f"{symbol}: invalid close at {day}")
                # A flat zero-volume placeholder is not a traded close. Neither a
                # suspension nor a missing session authorizes forward-filling.
                if date.fromisoformat(day).weekday() >= 5 or row["Volume"] in ("", "0"):
                    continue
                values.append((day, price))
    return values


def cash_events(doc):
    block = doc.get("stockDividends") or {}
    if not isinstance(block.get("cashEvents"), list):
        return None
    rows = {}
    for event in block["cashEvents"]:
        day = event["exDate"]
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("Non-canonical ex-date")
        key = (day, event.get("year", ""))
        amount = Decimal(str(event["perShare"]))
        if not amount.is_finite() or amount <= 0:
            raise ValueError("Invalid stored cash amount")
        if key in rows and rows[key] != amount:
            raise ValueError(f"Conflicting cash record at {day}")
        rows[key] = amount
    # FinMind records distinct fiscal distributions. Cash-only sum, one factor
    # per effective date; stock dividends / split events never become cash.
    totals = Counter()
    for (day, _), amount in rows.items():
        totals[day] += amount
    return {day: float(total) for day, total in totals.items()}


def scan(bars, cash, start, end, sessions=None):
    """EMA20 seeded with SMA20, like build_breakouts.strategy_signals.

    Each event only rescales accumulated history when its date is reached.
    This is an ex-date retrospective, not proof the announcement was already
    known. Three-session counts ignore missing/censored forward observations.
    """
    rows = []
    skipped = Counter()
    series = []
    seed = []
    adj_seed = []
    raw = adjusted = prev = None
    byday = {day: i for i, (day, _) in enumerate(bars)}
    for day in cash:
        if start <= day <= end and day not in byday:
            skipped["ex_date_without_trade"] += 1
    for i, (day, price) in enumerate(bars):
        if day > end:
            break
        prior = raw
        amount = cash.get(day)
        f = 1.0
        bad = None
        if amount is not None:
            if prev is None or not 0 < amount < prev:
                bad = "no_usable_preclose"
            elif sessions is not None and (
                day not in sessions or bars[i - 1][0] not in sessions
                or sessions[day] != sessions[bars[i - 1][0]] + 1
            ):
                bad = "nonadjacent_preclose"
            else:
                f = 1.0 - amount / prev
            if bad and start <= day:
                skipped[bad] += 1
        if adjusted is None:
            if f != 1:
                adj_seed = [v * f for v in adj_seed]
            adj_seed.append(price)
            seed.append(price)
            if len(seed) == WINDOW:
                raw, adjusted = sum(seed) / WINDOW, sum(adj_seed) / WINDOW
        else:
            adjusted *= f
            raw += (price - raw) * ALPHA
            adjusted += (price - adjusted) * ALPHA
        series.append((raw, adjusted))
        if start <= day <= end and amount is not None and not bad:
            if prior is None:
                skipped["insufficient_warmup"] += 1
            elif prev > prior:
                broken = price < raw * (1 - BAND)
                recovered = broken and price > adjusted
                rows.append({
                    "i": i, "day": day, "cash": amount, "preclose": prev,
                    "close": price, "rawEMA": raw, "cashEMA": adjusted,
                    "break": broken, "falseBreak": recovered,
                    "adjustedBelowBand": price < adjusted * (1 - BAND),
                    "rawBreakNoLongerBelowBand": broken and price >= adjusted * (1 - BAND),
                })
        prev = price
    for row in rows:
        i = row.pop("i")
        triple = list(range(i, min(i + 3, len(series))))
        observable = len(triple) == 3 and (
            sessions is None or all(bars[j][0] in sessions for j in triple)
            and sessions[bars[i + 2][0]] == sessions[bars[i][0]] + 2
        )
        row["followupKnown"] = observable
        # Publish both persistence definitions rather than adjusting a threshold
        # after looking at the target: raw below its line vs. divergence lasting.
        row["rawBelow3"] = observable and row["falseBreak"] and all(
            bars[j][1] < series[j][0] for j in triple)
        row["divergent3"] = observable and row["falseBreak"] and all(
            series[j][1] < bars[j][1] < series[j][0] for j in triple)
        row["belowBand3"] = observable and row["falseBreak"] and all(
            bars[j][1] < series[j][0] * (1 - BAND) for j in triple)
    return rows, skipped


def run(archive, financials, start, end, examples=10):
    # The TW market calendar only needs a daily close; don't filter index volume.
    sessions = set()
    for path in sorted((archive / "tw" / "^TWII").glob("*.csv")):
        with path.open(newline="", encoding="utf-8") as stream:
            sessions.update(row["Date"] for row in csv.DictReader(stream)
                            if row["Date"] <= end and date.fromisoformat(row["Date"]).weekday() < 5)
    if not sessions or min(sessions) >= start or max(sessions) < start:
        raise ValueError("No TW calendar covering this audit")
    position = {d: i for i, d in enumerate(sorted(sessions))}
    totals, omitted, samples = Counter(), Counter(), []
    for path in sorted(financials.glob("*.json")):
        if not SYMBOL.fullmatch(path.stem):
            continue
        totals["stockFiles"] += 1
        doc = json.loads(path.read_text(encoding="utf-8"))
        cash = cash_events(doc)
        if cash is None:
            omitted["stock_without_cash_coverage"] += 1
            continue
        candidates = sum(start <= day <= end for day in cash)
        totals["cashEventDays"] += candidates
        if not candidates:
            continue
        bars = closes(archive, path.stem, end)
        if not bars:
            omitted["events_without_archive"] += candidates
            continue
        # Share capital events are not cash. For ambiguous price/share basis,
        # report the original-input diagnostic separately, not a verified signal.
        actions = [e for name in ("twSplits", "capitalReductions", "stockDividends")
                   for e in (doc.get(name) or {}).get("events", [])]
        uncertain = [e.get("exDate") or e.get("date") for e in actions]
        rows, missed = scan(bars, cash, start, end, position)
        omitted.update(missed)
        for row in rows:
            totals["aboveBefore"] += 1
            for field in ("break", "falseBreak", "rawBelow3", "divergent3", "belowBand3",
                          "adjustedBelowBand", "rawBreakNoLongerBelowBand"):
                totals[field] += bool(row[field])
            if row["falseBreak"] and not row["followupKnown"]:
                totals["falseBreakCensored"] += 1
            if any(not d or d >= row["day"] for d in uncertain):
                totals["aboveBeforeWithUnverifiedShareBasis"] += 1
                if row["falseBreak"]:
                    totals["falseBreakWithUnverifiedShareBasis"] += 1
            elif row["falseBreak"] and len(samples) < examples:
                samples.append(dict(symbol=path.stem, **row))
    if not totals["stockFiles"] or not totals["cashEventDays"] or not totals["aboveBefore"]:
        raise ValueError("Required archive or financials are empty")
    return {"interval": [start, end], "mode": "retrospective-cash-events; not official PIT evidence",
            "counts": dict(sorted(totals.items())), "omissions": dict(sorted(omitted.items())), "examples": samples}


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--archive", type=Path, required=True)
    args.add_argument("--financials", type=Path, required=True)
    args.add_argument("--start", type=date.fromisoformat, required=True)
    args.add_argument("--end", type=date.fromisoformat, required=True)
    args.add_argument("--examples", type=int, default=10)
    opts = args.parse_args()
    if opts.start > opts.end or opts.examples < 0:
        args.error("Invalid interval or sample count")
    print(json.dumps(run(opts.archive, opts.financials, opts.start.isoformat(), opts.end.isoformat(), opts.examples),
                     ensure_ascii=False, sort_keys=True))
