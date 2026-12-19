#!/usr/bin/env python3
"""全市場寬度：唯讀完整市場名單與日 K 快取，不退回 S&P 500 或 data/ 部分名單。"""

import argparse
import json
import os
import sys

import pandas as pd
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from market_retention import resolve_coverage  # noqa: E402
import build_breadth as breadth  # noqa: E402
import build_full_market_breakouts as full  # noqa: E402
from scripts import indicator_liquidity as liquidity  # noqa: E402
from scripts.indicator_liquidity import coverage_universe  # noqa: E402


def build_payload(inputs, generated_at):
    # Use exactly the entry-success universe, including small caps and TPEx.
    specs = {
        key: {**spec, "liquidity_market": key, "segment_of": {
            symbol: "tpex" if symbol.endswith(".TWO") else "twse"
            for symbol in spec["frames"]
        } if key == "tw" else None}
        for key, spec in inputs.items()
    }
    payload = breadth.build_breadth_payload(specs, generated_at)
    for key, market in payload["markets"].items():
        spec = inputs[key]
        loaded = len(spec["frames"])
        market.update(
            scope="full", universeCount=spec["listed"],
            coverage={"loaded": loaded, "missing": spec["listed"] - loaded,
                      "notTraded": loaded - market["rawPresent"]},
            listingAsOf=spec["listingAsOf"], listingSource=spec["listingSource"],
        )
    return payload


def coverage_problems(payload):
    problems = {}
    for key in ("tw", "us"):
        market = payload["markets"].get(key)
        if not market:
            problems[key] = f"{key.upper()} 全市場沒有可評估日線"
            continue
        count = market["segments"]["all"]["count"]
        try:
            listed = coverage_universe(market, market["universeCount"], key, evaluated=count)
        except (TypeError, ValueError):
            problems[key] = f"{key.upper()} 全市場流動性統計不一致"
            continue
        if not 0 < count <= listed or count / listed < full.MIN_COVERAGE:
            problems[key] = f"{key.upper()} 全市場有效日線 {count}/{listed}，未達 {full.MIN_COVERAGE:.0%}"
    return problems


def insufficient_markets(payload):
    return list(coverage_problems(payload).values())


def verified_prior(key, market):
    history = market["history"]
    segment = market["segments"]["all"]
    coverage = market["coverage"]
    return (market["universe"] == full.LABELS[key]
            and not coverage_problems({"markets": {key: market}}).get(key)
            and history["dates"][-1] == market["asOf"]
            and segment["count"] <= market.get("rawPresent", segment["count"])
            and market.get("rawPresent", segment["count"]) + coverage["notTraded"] == coverage["loaded"]
            and coverage["loaded"] + coverage["missing"] == market["universeCount"]
            and min(coverage["missing"], coverage["notTraded"]) >= 0
            and all(len(history[ma + "Pct"]) == len(history["dates"])
                    and history[ma + "Pct"][-1] == segment[ma]["pct"]
                    and 0 <= segment[ma]["above"] <= segment[ma]["total"] <= segment["count"]
                    for ma in ("ma20", "ma60")))


def audit_inputs(inputs):
    """Compare modest thresholds on exactly the same read-only cache and date."""
    output = {}
    for market, spec in inputs.items():
        frames = spec["frames"]
        if not frames:
            continue
        latest = breadth.as_of_date(frames)
        first = latest - pd.Timedelta(days=45)
        clipped = {s: bars.loc[first:latest] for s, bars in frames.items()}
        present = breadth.present_matrix(clipped)
        trading = breadth.trading_days(present, latest)
        if trading.empty:
            continue
        day = trading[-1]
        sessions = liquidity.sessions_for(market, first, day, spec.get("closedSessions", ()))
        if day not in sessions:
            raise ValueError(f"Market {market}: latest measured day {day.date()} not in exchange calendar")
        volume = pd.DataFrame({s: liquidity.raw_volume(bars) for s, bars in clipped.items()}).reindex(sessions)
        avg = liquidity.prior_average(volume).loc[day]
        raw = present.loc[day]
        candidates = ((3_000, 5_000, 10_000) if market == "tw" else (5_000, 10_000, 20_000))
        output[market] = {"dataDay": str(day.date()), "listingAsOf": spec["listingAsOf"],
                          "listed": spec["listed"], "rawCurrent": int(raw.sum()),
                          "unknown": int(spec["listed"] - avg.notna().sum()), "thresholds": {}}
        for cap in candidates:
            low = int(avg.lt(cap).sum())
            denominator = spec["listed"] - low
            qualified = int(avg.ge(cap).sum())
            observed = int((raw & avg.ge(cap)).sum())
            output[market]["thresholds"][cap] = {
                "excludedLow": low, "qualified": qualified, "observed": observed,
                "coverageUniverse": denominator, "coverage": round(observed / denominator, 6) if denominator else None,
            }
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", default=os.environ.get("UNIVERSE_CACHE_DIR") or full.DEFAULT_CACHE)
    parser.add_argument("--out", default=breadth.DEFAULT_OUT)
    parser.add_argument("--audit-liquidity", action="store_true", help="Print sample/coverage comparisons only; do not write")
    parser.add_argument("--previous", help="Read-only published baseline for offline replay")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        inputs = full.load_inputs(args.cache_dir, now.date().isoformat())
        if args.audit_liquidity:
            print(json.dumps(audit_inputs(inputs), indent=2))
            return 0
        payload = build_payload(inputs, now.isoformat())
        resolve_coverage(payload, args.previous or args.out, coverage_problems(payload), verified_prior)
        breadth.write_json_atomic(args.out, payload)
    except (OSError, ValueError, TypeError) as exc:
        print(f"❌ 全市場寬度未更新，保留原檔：{exc}", flush=True)
        return 1
    for key, market in payload["markets"].items():
        if market.get("update", {}).get("status") == "retained":
            continue
        print(f"✅ {key.upper()} 全市場寬度：{market['asOf']}，"
              f"有效 {market['segments']['all']['count']}/{coverage_universe(market, market['universeCount'], key)} 檔，"
              f"快取缺漏 {market['coverage']['missing']} 檔", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
