#!/usr/bin/env python3
"""美股熱門 20 檔 (docs/report/us-hot.json) from published files and cached daily bars; offline.

Deterministic: the output depends only on the inputs (universe, themes, trending, bars cache,
config/us-hot.json); --now only decides whether the universe is too old to use. Bad or stale
input leaves the previous file untouched and exits 1.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from scripts.jsonio import read_json, write_json_atomic
from scripts.output_guard import OutputRejected, require, unique_keys
from universe_cache import bars_path, read_bars

CONFIG = json.loads((ROOT / "config/us-hot.json").read_text(encoding="utf-8"))
LABEL = "us-hot.json"
OUTPUT = "docs/report/us-hot.json"
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.^=-]{0,31}")
STATES = ("剛突破", "已漲太多", "趨勢中")
REQUIRED = ("symbol", "name", "close", "changePct", "volume", "turnover20", "r5", "r21", "rs21",
            "ma20", "atrPct", "fromHi52", "asOf", "industry")


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def day(value, what):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), LABEL, f"invalid {what}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise OutputRejected(f"{LABEL}: invalid {what}") from None


def percentiles(values):
    """{key: value} -> {key: mid-rank percentile in [0, 1]}; equal values share a percentile."""
    ordered = sorted(values.values())
    total = len(ordered)
    return {key: (bisect_left(ordered, value) + bisect_right(ordered, value)) / (2 * total)
            for key, value in values.items()}


def universe_rows(universe, now, config):
    limits = config["input"]
    source = (universe.get("markets") or {}).get("US") if isinstance(universe, dict) else None
    require(isinstance(source, dict), LABEL, "universe has no US market")
    require(source.get("scope") == "full", LABEL, "US universe is not the full market")
    as_of = source.get("asOf")
    age = (now.date() - day(as_of, "universe asOf")).days
    require(0 <= age <= limits["maxAgeDays"], LABEL, f"universe date {as_of} is {age} days old")
    fields = universe.get("fields")
    require(isinstance(fields, list) and set(REQUIRED) <= set(fields), LABEL, "universe is missing columns")
    rows = [dict(zip(fields, row, strict=False)) for row in source.get("rows") or []]
    require(len(rows) >= limits["minRows"], LABEL, f"only {len(rows)} universe rows")
    unique_keys((row.get("symbol") for row in rows), LABEL)
    current = [row for row in rows if row.get("asOf") == as_of
               and isinstance(row.get("symbol"), str) and SYMBOL.fullmatch(row["symbol"])]
    require(len(current) >= limits["minCurrentShare"] * len(rows), LABEL, "too few rows carry the market date")
    return as_of, current


def liquid(row, config):
    limits = config["eligibility"]
    return (not row.get("dataAnomaly") and row.get("industry") not in limits["excludeIndustries"]
            and finite(row.get("close")) and row["close"] >= limits["minPrice"]
            and finite(row.get("turnover20")) and row["turnover20"] >= limits["minTurnover20Usd"]
            and row["turnover20"] > 0)


def eligible(row, config):
    return (liquid(row, config) and finite(row.get("volume")) and row["volume"] > 0
            and finite(row.get("rs21")) and row["rs21"] > 0
            and any(finite(row.get(key)) and row[key] > 0 for key in ("changePct", "r5")))


def theme_strength(themes, as_of, config):
    """{symbol: (percentile, theme key, theme name, rank)} for each symbol's strongest theme."""
    try:
        lag = (date.fromisoformat(as_of) - date.fromisoformat(themes["asOf"])).days
        ranked = {theme["key"]: theme for theme in themes["themes"] if finite(theme.get("momentum"))}
    except (KeyError, TypeError, ValueError):
        return None, {}
    # A later theme file would use information unknown on the list date.
    if not ranked or not 0 <= lag <= config["input"]["themesMaxLagDays"]:
        return None, {}
    strength = percentiles({key: theme["momentum"] for key, theme in ranked.items()})
    result = {}
    for key, theme in sorted(ranked.items(), key=lambda item: (-item[1]["momentum"], item[0])):
        for member in theme.get("constituents") or []:
            result.setdefault(member.get("symbol"), (strength[key], key, theme["name"], theme.get("rank")))
    return themes["asOf"], result


def industry_strength(rows, config):
    """Percentile of each industry's median 21-day relative strength over its liquid members."""
    members = defaultdict(list)
    for row in rows:
        if liquid(row, config) and row.get("industry") and finite(row.get("rs21")):
            members[row["industry"]].append(row["rs21"])
    medians = {name: statistics.median(values) for name, values in members.items()
               if len(values) >= config["selection"]["minIndustryMembers"]}
    return percentiles(medians) if medians else {}


def near_recent_high(bars, row, as_of, config):
    """True/False from cached bars ending on as_of; None when they cannot answer."""
    state = config["state"]
    if bars is None or len(bars) < state["highBars"]:
        return None
    last = bars.index[-1].strftime("%Y-%m-%d")
    # A split adjustment or a later rebuild makes the cache inconsistent with this universe.
    if last != as_of or abs(float(bars["Close"].iloc[-1]) / row["close"] - 1) > 0.01:
        return None
    high = float(bars["High"].tail(state["highBars"]).max())
    return row["close"] >= high * (1 - state["nearHighPct"] / 100)


def extension_atr(row):
    """(close − SMA20) ÷ ATR14; ma20 is the % distance of close from SMA20 and atrPct is ATR ÷ close."""
    if not (finite(row.get("ma20")) and finite(row.get("atrPct")) and row["atrPct"] > 0 and row["ma20"] > -100):
        return None
    return row["ma20"] / (1 + row["ma20"] / 100) / row["atrPct"]


def classify(row, recent_high, config):
    state = config["state"]
    extension = extension_atr(row)
    if ((extension is not None and extension >= state["overextendedAtr"])
            or (finite(row.get("r21")) and row["r21"] >= state["overextendedR21"])):
        return "已漲太多"
    year_high = finite(row.get("fromHi52")) and row["fromHi52"] >= -state["nearHighPct"]
    return "剛突破" if recent_high or year_high else "趨勢中"


def trending_symbols(trending, as_of, config):
    try:
        fetched = datetime.fromisoformat(trending["fetchedAt"].replace("Z", "+00:00")).date()
        lag = (fetched - date.fromisoformat(as_of)).days
        if not -1 <= lag <= config["input"]["trendingMaxLagDays"]:
            return None, set()
        return trending["fetchedAt"], {s for s in trending["symbols"] if isinstance(s, str)}
    except (AttributeError, KeyError, TypeError, ValueError):
        return None, set()


def reasons(row, ratio, group, ranks):
    """Factual lines, the strongest score component first."""
    lines = {
        "volumeRatio": f"成交金額是 20 日均的 {ratio:.1f} 倍",
        "relativeStrength21": f"21 日贏大盤 {row['rs21']:.1f}%",
        "groupStrength": (f"{group['theme']}題材排名第 {group['rank']}" if group["theme"] and group["rank"]
                          else f"產業強度贏過 {int(group['percentile'] * 100)}% 產業" if group["percentile"] is not None
                          else None),
    }
    return [lines[key] for key in sorted(ranks, key=lambda key: -ranks[key]) if lines[key]]


def build(universe, themes, trending, load_bars, now, config=CONFIG):
    as_of, rows = universe_rows(universe, now, config)
    themes_as_of, by_theme = theme_strength(themes or {}, as_of, config)
    industries = industry_strength(rows, config)
    candidates = {row["symbol"]: row for row in rows if eligible(row, config)}
    require(bool(candidates), LABEL, "no eligible stocks")
    ratios = {s: row["close"] * row["volume"] / row["turnover20"] for s, row in candidates.items()}
    groups = {}
    for symbol, row in candidates.items():
        industry = row.get("industry") or None
        if symbol in by_theme:
            percentile, key, name, rank = by_theme[symbol]
            groups[symbol] = {"key": "theme:" + key, "percentile": percentile, "theme": name, "rank": rank}
        else:
            groups[symbol] = {"key": "industry:" + industry if industry else "symbol:" + symbol,
                              "percentile": industries.get(industry), "theme": None, "rank": None}
    volume_rank = percentiles(ratios)
    strength_rank = percentiles({s: row["rs21"] for s, row in candidates.items()})
    weights = config["score"]
    scored = {}
    for symbol in candidates:
        percentile = groups[symbol]["percentile"]
        ranks = {"volumeRatio": volume_rank[symbol], "relativeStrength21": strength_rank[symbol],
                 # A stock without a theme or a measurable industry is neither helped nor hurt.
                 "groupStrength": 0.5 if percentile is None else percentile}
        scored[symbol] = (sum(weights[key] * value for key, value in ranks.items()) / sum(weights.values()), ranks)

    selection = config["selection"]
    used, companies, picked, states, recent_highs = Counter(), set(), [], {}, {}
    for symbol in sorted(candidates, key=lambda s: (-scored[s][0], -ratios[s], s)):
        # Two share classes of one company take one place.
        company = re.split(r"\s+(?:Class|Common|Ordinary|American)\b", str(candidates[symbol].get("name") or symbol))[0]
        if used[groups[symbol]["key"]] >= selection["maxPerGroup"] or company in companies:
            continue
        recent_highs[symbol] = near_recent_high(load_bars(symbol), candidates[symbol], as_of, config)
        state = classify(candidates[symbol], recent_highs[symbol], config)
        # Strength ranking favours names that already ran; keep room for ones that have not.
        if state == "已漲太多" and list(states.values()).count(state) >= selection["maxOverextended"]:
            continue
        states[symbol] = state
        used[groups[symbol]["key"]] += 1
        companies.add(company)
        picked.append(symbol)
        if len(picked) == selection["count"]:
            break

    trending_at, hot = trending_symbols(trending or {}, as_of, config)
    output, without_bars = [], 0
    for rank, symbol in enumerate(picked, 1):
        row, group = candidates[symbol], groups[symbol]
        without_bars += recent_highs[symbol] is None
        output.append({
            "rank": rank, "symbol": symbol, "name": row.get("name") or symbol, "close": row["close"],
            "changePct": row.get("changePct"), "volumeRatio": round(ratios[symbol], 2),
            "r5": row.get("r5"), "r21": row.get("r21"), "rs21": row["rs21"],
            "theme": group["theme"], "industry": row.get("industry") or None,
            "score": round(scored[symbol][0], 4),
            "reasons": reasons(row, ratios[symbol], group, scored[symbol][1]),
            "trending": symbol in hot, "state": states[symbol],
        })
    return {"version": 1, "rules": config["rules"], "market": "US", "asOf": as_of,
            "generatedAt": universe.get("generatedAt"), "themesAsOf": themes_as_of,
            "trendingFetchedAt": trending_at, "eligibleCount": len(candidates),
            # Rows whose 20-day high could not be checked; their tag used the 52-week high only.
            "recentHighUnknown": without_bars, "rows": output}


def run(root=ROOT, cache=None, now=None):
    root = Path(root)
    cache = cache or root / ".cache/universe-full"
    report = root / "docs/report"
    now = now or datetime.now(timezone.utc)
    universe = read_json(report / "universe.json", None)
    require(universe is not None, LABEL, "universe.json is missing or unreadable")
    result = build(universe, read_json(report / "themes.json", None), read_json(report / "trending-stocks.json", None),
                   lambda symbol: read_bars(bars_path(cache, symbol)), now)
    previous = read_json(root / OUTPUT, None)
    if isinstance(previous, dict) and isinstance(previous.get("asOf"), str):
        require(result["asOf"] >= previous["asOf"], LABEL, "market date regressed")
    write_json_atomic(root / OUTPUT, result, compact=True, mode=0o644)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--now", type=datetime.fromisoformat, help="ISO time used for the staleness check")
    args = parser.parse_args(argv)
    try:
        result = run(args.root, args.cache_dir, args.now)
    except OutputRejected as error:
        print(f"::error::{error}")
        return 1
    print(f"US hot list {result['asOf']}: {len(result['rows'])} of {result['eligibleCount']} eligible; "
          f"20-day high unknown for {result['recentHighUnknown']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
