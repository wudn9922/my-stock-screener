"""Read-only daily Taiwan archive health; no quote or GitHub requests."""
from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import importlib
import json
import math
from pathlib import Path
import re

if __package__:
    from . import market_sessions as sessions
    from .scan_market_closures import completed_days
else:
    import market_sessions as sessions
    from scan_market_closures import completed_days

WINDOW_SESSIONS = 20
CONTEXT_SESSIONS = 10  # confirmation/return need neighbors beyond the monitoring slice
MAX_ROSTER = 10_000
SYMBOL = re.compile(r"[0-9A-Z]{1,10}\.TW(?:O)?")
HEADERS = ["Date", "Open", "High", "Low", "Close", "Volume"]
# >3 scale steps in a trading month or >20 symbols with gaps (~1% of TW)
# deserve review; any transient >=3x reversal can distort a signal. Flat
# zero-volume on >1% of known-volume bars merits review, not auto-deletion.
THRESHOLDS = {"splitCandidates": 3, "badSegments": 0, "missingSymbols": 20, "noTradeFlatFraction": .01}


def count(value):
    return type(value) is int and value >= 0


def valid_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def result_for(value, threshold, reason=None):
    return {"value": value, "threshold": threshold, "state": (
        "unavailable" if value is None else "warning" if value > threshold else "ok"
    ), "reason": reason}


def unknown(report, reason):
    for name, threshold in THRESHOLDS.items():
        report["metrics"][name] = result_for(None, threshold, reason)
    return report


def hooks():
    """Do not require any of the three independently merged repair producers."""
    prefix = f"{__package__}." if __package__ else ""
    def module(name):
        try:
            return importlib.import_module(name)
        except ImportError:
            return None
    split = module(prefix + "tw_archive_split_basis")
    segments = module("kline_integrity")
    gaps = module(prefix + "tw_archive_gap_recovery")
    return (getattr(split, "scan", None), getattr(segments, "transient_scale_bounds", None),
            getattr(gaps, "coverage", None), getattr(gaps, "no_trade", None))


def safe_read(path):
    if path.is_symlink():
        raise ValueError("unsafe archive file")
    return json.loads(path.read_text(encoding="utf-8"))


def snapshot(root, symbol, days):
    """Scan at most two relevant annual files for this index-verified symbol."""
    directory = root / "tw" / symbol
    if directory.is_symlink():
        raise ValueError("unsafe archive symbol directory")
    index = root / "index/tw" / (symbol + ".json")
    if not index.exists():
        return [], False
    meta = safe_read(index)
    if (not isinstance(meta, dict) or meta.get("version") != 1 or meta.get("symbol") != symbol
            or meta.get("market") != "tw" or not isinstance(meta.get("years"), dict)):
        raise ValueError("invalid archive symbol index")
    years = {day[:4] for day in days}
    out = []
    complete = True
    for year in sorted(years & meta["years"].keys()):
        source = directory / f"{year}.csv"
        if source.is_symlink():
            raise ValueError("unsafe archive year path")
        if not source.is_file():
            complete = False
            continue
        with source.open(newline="") as handle:
            reader = csv.reader(handle)
            if next(reader, None) != HEADERS:
                raise ValueError("invalid archive CSV header")
            first = previous = ""
            observed = 0
            for row in reader:
                if not row or len(row) != 6 or row[0] <= previous or row[0][:4] != year:
                    raise ValueError("invalid archive CSV order")
                first = first or row[0]
                previous = row[0]
                observed += 1
                if row[0] not in days:
                    continue
                prices = [float(p) for p in row[1:5]]
                volume = float(row[5]) if row[5] else None
                if (not all(math.isfinite(p) and p > 0 for p in prices)
                        or prices[2] > min(prices[0], prices[3]) or prices[1] < max(prices[0], prices[3])
                        or (volume is not None and (volume < 0 or not math.isfinite(volume)))):
                    raise ValueError("invalid archive OHLCV")
                out.append(row)
        manifest = meta["years"][year]
        if (not isinstance(manifest, dict) or not first or observed != manifest.get("rows")
                or first != manifest.get("firstDate") or previous != manifest.get("lastDate")):
            raise ValueError("archive index and sampled file differ")
    return out, complete


@lru_cache(maxsize=16)
def _verified_tw():
    return frozenset(sessions.verified_closures("tw"))


def measure(root, now, policy=None, *, producers=None):
    report = {"version": 1, "market": "TW", "observedAt": now.isoformat(), "window": None, "metrics": {},
              "missingIndexedFiles": None, "knownVolumeRows": None, "flatZeroRows": None}
    if root is None or not Path(root).is_dir():
        return unknown(report, "archive-unavailable")
    root = Path(root)
    try:
        if root.is_symlink() or any((root / name).is_symlink() for name in ("tw", "index", "index/tw")):
            raise ValueError("unsafe archive root")
        manifest = safe_read(root / "manifest.json")
        market = manifest["markets"]["tw"]
        last = market["lastDate"]
        symbols = market["symbols"]
        if (not valid_day(last) or not isinstance(symbols, list) or not symbols or len(symbols) > MAX_ROSTER
                or not all(isinstance(symbol, str) for symbol in symbols)
                or len(set(symbols)) != len(symbols) or market.get("symbolCount") != len(symbols)):
            raise ValueError("invalid archive market scope")
        watch = sorted(s for s in symbols if SYMBOL.fullmatch(s))
        if not watch:
            return unknown(report, "archive-unavailable")
        # Bound the search and monitor completed sessions only; use archive's
        # as-of to avoid treating the uncollected latest session as a gap.
        before = (date.fromisoformat(last) - timedelta(days=80)).isoformat()
        blocked = _verified_tw() | frozenset(sessions.read_policy(policy).get("tw", {})) if policy else _verified_tw()
        as_of_end = min(now, datetime.combine(date.fromisoformat(last) + timedelta(days=1), time.min, timezone.utc))
        sampled = [day for day in completed_days("tw", before, as_of_end) if day <= last and day not in blocked]
        if len(sampled) < WINDOW_SESSIONS + 1:
            return unknown(report, "scope-insufficient")
        period = sampled[-WINDOW_SESSIONS:]
        context = sampled[-(WINDOW_SESSIONS + CONTEXT_SESSIONS):]
        report["window"] = {"start": period[0], "through": period[-1], "sessions": len(period)}
    except (OSError, ValueError, TypeError, KeyError, ImportError, RuntimeError):
        return unknown(report, "archive-unavailable")

    split, segments, gaps, no_trade = producers if producers is not None else hooks()
    if gaps is None:
        report["metrics"]["missingSymbols"] = result_for(None, THRESHOLDS["missingSymbols"], "producer-unavailable")
    else:
        try:
            coverage, _ = gaps(root, period, period[0], period[-1])
            names = ("symbolsWithGaps", "symbolsMissingAllIndexedFilesInWindow", "indexesMissingFromManifestRoster",
                     "missingIndexedFiles")
            if coverage.get("status") not in ("ok", "partial") or not all(count(coverage.get(name)) for name in names):
                raise ValueError("unknown gap coverage")
            missing = sum(coverage[name] for name in names[:3])  # the three cohorts are disjoint
            report["missingIndexedFiles"] = coverage["missingIndexedFiles"]
            reason = "coverage-partial" if coverage["status"] == "partial" else None
            report["metrics"]["missingSymbols"] = result_for(missing, THRESHOLDS["missingSymbols"], reason)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            report["metrics"]["missingSymbols"] = result_for(None, THRESHOLDS["missingSymbols"], "coverage-unavailable")
    if not any((split, segments, no_trade)):
        for key in ("splitCandidates", "badSegments", "noTradeFlatFraction"):
            report["metrics"][key] = result_for(None, THRESHOLDS[key], "producer-unavailable")
        return report

    active = set(period)
    window_days = set(context)
    exchange_pos = {day: i for i, day in enumerate(context)}
    total = flat = candidate_count = bad_count = 0
    complete = True
    try:
        for symbol in watch:
            rows, file_complete = snapshot(root, symbol, window_days)
            complete &= file_complete
            if split is not None:
                candidate_count += sum(rows[i][0] in active for i, _ in split(rows))
            if segments is not None:
                bad_count += sum(
                    rows[first][0] in active and exchange_pos[rows[last+1][0]] - exchange_pos[rows[first][0]] <= 10
                    and any(row[5] and float(row[5]) > 0 for row in rows[first:last+1])
                    for first, last in segments([row[4] for row in rows])
                )
            for bar in rows:
                if bar[0] not in active or bar[5] == "":
                    continue
                total += 1
                if no_trade is not None and no_trade(bar):
                    flat += 1
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        for key in ("splitCandidates", "badSegments", "noTradeFlatFraction"):
            report["metrics"][key] = result_for(None, THRESHOLDS[key], "coverage-unavailable")
        return report

    for key, available, value in (("splitCandidates", split, candidate_count), ("badSegments", segments, bad_count),
                                  ("noTradeFlatFraction", no_trade, flat / total if total else None)):
        reason = "producer-unavailable" if available is None else "scope-insufficient" if not total else None
        if reason is None and not complete:
            reason = "coverage-partial"
        report["metrics"][key] = result_for(value if reason in (None, "coverage-partial") else None, THRESHOLDS[key], reason)
    if no_trade is not None and total:
        report["knownVolumeRows"], report["flatZeroRows"] = total, flat
    return report


def warn(report, log=print):
    for name, metric in report["metrics"].items():
        if metric["state"] == "warning":
            log(f"::warning::TW archive health: {name} {metric['value']:.5g} exceeds {metric['threshold']:.5g}")
