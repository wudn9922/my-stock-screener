"""Offline, synthetic full-market input for the Atlas pull-request check only."""

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import build_full_market_breadth as breadth
import build_full_market_breakouts as breakout
import universe_cache as cacheio
from market_sessions import exchange_sessions

# Keep the roster, exchange sessions, OHLCV and report clock independent of
# the production cache, generated branch and CI run date.
NOW = datetime(2026, 9, 30, 22, tzinfo=UTC)
FIRST_DAY = "2025-11-03"
LAST_DAY = "2026-09-30"
COHORTS = 24
LIST_SIZES = {"TWSE": 820, "TPEx": 520, "US": 3080}
MISSING_EVERY = 50


class FixtureClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


def symbol_for(exchange, i):
    # Letters keep fixtures out of real stock calendars and correction records.
    return f"CI{i:04d}" + {"TWSE": ".TW", "TPEx": ".TWO", "US": ""}[exchange]


def write_cohort(path, days, cohort):
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("Date", "Open", "High", "Low", "Close", "Volume"))
        # A pair of confirmed ascending pivots, followed by a first qualified
        # close above the second pivot and at least five more observed sessions.
        wave = [102, 104, 106, 108, 110, 109, 107, 107, 108, 112, 114, 116,
                118, 117, 114, 113, 115, 117, 120, 121, 122, 123, 122, 122, 121]
        wave_start = len(days) - len(wave) - cohort % 4
        for i, day in enumerate(days):
            # Controlled trends, contraction and price/volume expansion provide
            # real breakout scenarios rather than every series being constant.
            base = 60 + cohort * 4 + i // 12
            phase = (i + cohort * 7) % 37
            if cohort % 4 == 0:
                cursor = i - wave_start
                close = (100 if cursor < 0 else wave[min(cursor, len(wave) - 1)]) + cohort * 4
                spread = .25
                open_ = close
            else:
                close = base + phase // 4 + (8 if phase >= 30 else 0)
                spread = 1
                open_ = close + (-spread if phase % 3 else spread)
            writer.writerow((day, open_, max(close, open_) + spread, min(close, open_) - spread, close,
                             300_000 * (2 if phase in (18, 30) else 1) + 400 * phase))


def create_cache(cache, sizes=None):
    sizes = LIST_SIZES if sizes is None else sizes
    bars = cache / "bars"
    bars.mkdir(parents=True)
    templates = cache / "cohorts"
    templates.mkdir()
    days = {
        market: sorted(d for d in exchange_sessions(market, FIRST_DAY, LAST_DAY)
                       if FIRST_DAY <= d <= LAST_DAY)
        for market in ("tw", "us")
    }
    for market, sessions in days.items():
        assert sessions[-1] == LAST_DAY
        for cohort in range(COHORTS):
            write_cohort(templates / f"{market}-{cohort}.csv", sessions, cohort)

    listings, state = {}, {}
    for exchange, count in sizes.items():
        market = "us" if exchange == "US" else "tw"
        items = {}
        for i in range(count):
            symbol = symbol_for(exchange, i)
            items[symbol] = f"Synthetic CI stock {symbol}"
            if i % MISSING_EVERY == MISSING_EVERY - 1:
                continue  # Known gaps are part of the denominator.
            (bars / (symbol + ".csv")).hardlink_to(templates / f"{market}-{i % COHORTS}.csv")
            state[symbol] = {"full": LAST_DAY, "last": LAST_DAY}
        listings[exchange] = {"items": items, "fetchedAt": NOW.isoformat(), "source": "synthetic-pr-fixture"}
    cacheio.write_json(cache / "lists.json", listings)
    cacheio.save_state(cache, {"version": cacheio.STATE_VERSION, "symbols": state})


def verify_report(path, kind, sizes=None):
    sizes = LIST_SIZES if sizes is None else sizes
    expected = {"tw": [sizes["TWSE"], sizes["TPEx"]], "us": [sizes["US"]]}
    report = json.loads(path.read_bytes())
    if set(report["markets"]) != set(expected) or report["generatedAt"] != NOW.isoformat():
        raise ValueError(f"Unexpected {kind} market scope or fixture clock")
    for key, counts in expected.items():
        market = report["markets"][key]
        observed = market["evaluated"] if kind == "breakouts" else market["segments"]["all"]["count"]
        if (
            market["asOf"] != LAST_DAY
            or market["universeCount"] != sum(counts)
            or observed != sum(n - n // MISSING_EVERY for n in counts)
            or market.get("scope") != "full"
            or market.get("update", {}).get("status") == "retained"
            or "synthetic-pr-fixture" not in market["listingSource"]
        ):
            raise ValueError(f"Unexpected {kind} solver coverage for {key}: {observed}/{sum(counts)}")
    if kind == "breakouts":
        for market in report["markets"].values():
            cohort = market["windows"]["1m"]["strategies"]
            if not all(cohort[name]["comparison"]["n"] > 0 for name in breakout.ACTIVE_STRATEGIES):
                raise ValueError("Synthetic breakout inputs did not exercise all strategies")
    else:
        for market in report["markets"].values():
            if not market["segments"]["all"]["ma60"]["total"]:
                raise ValueError("Synthetic historical breadth did not evaluate MA60")


def run(output):
    # This directory must be isolated, so neither report can load a previous
    # production or synthetic report if the unchanged production gate fails.
    output.mkdir(parents=True)
    cache = output / "fixture-cache"
    create_cache(cache)
    report_dir = output / "reports"
    for kind, builder in (("breadth", breadth), ("breakouts", breakout)):
        path = report_dir / (kind + ".json")
        cmd = ["--cache-dir", str(cache), "--out", str(path)]
        if kind == "breakouts":
            cmd += ["--breadth-dir", str(report_dir)]
        with patch.object(builder, "datetime", FixtureClock):
            if builder.main(cmd) != 0:
                raise ValueError(f"{kind} rejected the pinned synthetic fixture")
        verify_report(path, kind)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path, help="new scratch directory (not the repo)")
    run(p.parse_args().output.resolve())
