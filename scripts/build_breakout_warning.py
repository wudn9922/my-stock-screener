#!/usr/bin/env python3
"""突破達成率偏低提醒 → docs/report/breakout-warning.json（不修改永久 K 線封存）。

每天重算「全市場突破條件達成率」（與市場頁卡片同口徑：參考日前 21 個交易日的訊號中，
已有完整 5 日結果者的「五日守住」成功率，至少 15 筆），再看它在自己近兩年（504 個交易日、
至少 252 個有效值）中的百分位；低於第 10 百分位＝偏低提醒。

只發布回測有警示意味的組合（2021–2026 封存資料、以獨立事件和隨機日比較）：
  美股：突破波段前高、突破 20EMA；台股：突破 20EMA（台股波段前高與箱型歷史上沒有警示效果）。
歷史統計同樣只用當時可得資料：每段提醒（相隔不到 20 個交易日的視為同一段）的第一天，
之後 40 個交易日內最低價是否較當日收盤跌 7% 以上，並與任一天的同一比例對照。
提醒代表「風險升高、下跌可能較深」，不是買賣訊號；提醒後平均報酬並未較差。

歷史突破取自封存內全部普通股，包含後來下市的；覆蓋率以現行上市名單為分母（與市場寬度、
每週達成率相同），下市股票不算缺漏。台美股納入本輪待歸檔的已收盤日 K。
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.parse import unquote

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_breakouts as bo
from breakout_outcomes import GATE_ATR_PERIOD, OBSERVATION_DAYS, evaluate_attempt
from swing_breakouts import wilder_atr
from swing_cohort import included, swing_attempts
from build_breadth import write_json_atomic
from stock_screener.market.dow_states import DOW_SWING_PIVOT_BARS, DOW_TREND_PIVOT_BARS, DOW_TREND_NEW_HIGH_BARS, compute_dow_states
import margin_temperature
from output_guard import OutputRejected, require, retain_count, unique_keys
from market_retention import InsufficientCoverage, retained
from scripts import indicator_liquidity as liquidity
from scripts.analytical_cash_series import signal_frame
from scripts import us_decision_cache

ROOT = Path(__file__).resolve().parents[1]
VERSION = 1
PARAMS = {
    "windowDays": 21, "observationDays": OBSERVATION_DAYS, "minSignals": 15, "rule": "hold5",
    "percentileWindow": 504, "percentileMinValid": 252, "lowPercentile": 10,
    "activeDays": {"tw": 20, "us": 40},
    "horizonDays": 40, "drawdown": 0.07, "episodeGapDays": 20, "jumpLimit": bo.JUMP_LIMIT,
}
METHODS = {"swing": "突破波段前高", "ema20": "突破20EMA"}
MARKETS = {
    "tw": {"index": "^TWII", "indexName": "加權指數", "methods": ["ema20"],
           "note": "台股只採用突破20EMA：2021–2026 回測中，波段前高與箱型的偏低提醒和隨機日沒有差別。"},
    "us": {"index": "^GSPC", "indexName": "S&P 500", "methods": ["swing", "ema20"], "note": None},
}
EMA_SPEC = [s for s in bo.STRATEGIES if s["key"] == "ema20"]
MIN_STOCKS = 200
OUTCOMES = ("hit7", "retest", "bearSwingAny", "bearSwingDay40", "bearTrend")
GROUP_OUTCOMES = ("hit7", "retest", "bearSwingDay40")
BY_DAY = {"tw": (1, 6, 11, 21, 31), "us": (1, 6, 11, 21, 31, 41)}


def archive_symbols(root, market, kind):
    out = []
    for path in sorted((Path(root) / "index" / market).glob("*.json")):
        try:
            meta = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if meta.get("kind") == kind:
            out.append(unquote(path.stem))
    return out


def load_bars(root, market, symbol):
    """封存的年度 CSV → OHLCV DataFrame（不補值；週末列丟掉）。"""
    frames = []
    for path in sorted((Path(root) / market / symbol).glob("*.csv")):
        frames.append(pd.read_csv(path, index_col=0, parse_dates=True))
    if not frames:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df[df.index.day_of_week < 5].astype(float)


def stock_events(bars, calendar, market, methods, *, cash_boundaries=()):
    """一檔股票的已完成突破 → [(訊號日, 方法, 五日守住是否成功)]。異常跳價處重新起算，不用未來資料。"""
    bars = bars[(bars.Volume > 0) & (bars.Close > 0) & (bars.High > 0) & (bars.Low > 0)].copy()
    if len(bars) < 60:
        return []
    bars["High"] = np.maximum(bars.High, bars.Close)
    bars["Low"] = np.minimum(bars.Low, bars.Close)
    days = [d for d in calendar if bars.index[0] <= d <= bars.index[-1]]
    positions = {d: i for i, d in enumerate(days)}
    out = []
    jumps = bars.Close.pct_change().abs() > PARAMS["jumpLimit"] + 1e-9
    # Keep past signals, but never bridge a missing/corrected dividend
    # basis. A five-day horizon crossing that boundary is missing, not a loss.
    for boundary in cash_boundaries:
        i = int(bars.index.searchsorted(boundary))
        if i < len(bars):
            jumps.iloc[i] = True
    for _, seg in bars.groupby(jumps.cumsum()):
        if len(seg) <= 40:
            continue
        if "swing" in methods:
            for a in swing_attempts(seg, days):
                if included(a) and a["outcome"]["status"] == "complete":
                    out.append((a["date"], "swing", bool(a["outcome"]["wins"]["hold5"])))
        if "ema20" in methods:
            fresh, level, known = bo.strategy_signals(seg, bo.BOX_MAX_WIDTH[market], EMA_SPEC)["ema20"]
            atr = wilder_atr(seg, GATE_ATR_PERIOD)
            for i in np.flatnonzero((fresh & known).to_numpy()):
                o = evaluate_attempt(seg, int(i), float(level.iloc[i]), atr, days, positions)
                if o["status"] == "complete":
                    out.append((seg.index[i], "ema20", bool(o["wins"]["hold5"]) and not o.get("commonFailure")))
    return out


def rate_series(events, calendar, method):
    """卡片口徑：參考日 t 的訊號日落在 [t-20, t-5]（已滿 5 日）→ (成功率, 筆數)。"""
    index = pd.DatetimeIndex(calendar)
    pos = {d: i for i, d in enumerate(index)}
    n, w = np.zeros(len(index)), np.zeros(len(index))
    for day, m, win in events:
        i = pos.get(pd.Timestamp(day))
        if m == method and i is not None:
            n[i] += 1
            w[i] += win
    span = PARAMS["windowDays"] - PARAMS["observationDays"]
    nn = pd.Series(n, index=index).rolling(span).sum().shift(PARAMS["observationDays"])
    ww = pd.Series(w, index=index).rolling(span).sum().shift(PARAMS["observationDays"])
    return (ww / nn).where(nn >= PARAMS["minSignals"]), nn


def trailing_percentile(values):
    """與自己過去 504 個交易日比，嚴格低於今天的比例（%），有效值不足 252 → NaN。"""
    out = np.full(len(values), np.nan)
    v = values.to_numpy(float)
    win, need = PARAMS["percentileWindow"], PARAMS["percentileMinValid"]
    for i in range(len(v)):
        if not np.isfinite(v[i]):
            continue
        past = v[max(0, i - win + 1):i]
        past = past[np.isfinite(past)]
        if len(past) + 1 >= need:
            out[i] = float((past < v[i]).mean() * 100) if len(past) else np.nan
    return pd.Series(out, index=values.index)


def forward_drawdown(close, low):
    """t 日收盤之後 40 個交易日內的最低價跌幅；視窗未滿 → NaN。"""
    h = PARAMS["horizonDays"]
    c, lo = close.to_numpy(float), low.to_numpy(float)
    out = np.full(len(c), np.nan)
    for i in range(len(c) - h):
        window = lo[i + 1:i + h + 1]
        if np.isfinite(c[i]) and c[i] > 0 and np.isfinite(window).all():
            out[i] = float(window.min() / c[i] - 1)
    return pd.Series(out, index=close.index)


def episode_starts(flags):
    """偏低提醒每段的第一天；距上一段開始不到 20 個交易日的併入同一段。"""
    starts, last = [], None
    values = flags.to_numpy(bool)
    for i, on in enumerate(values):
        if on and (i == 0 or not values[i - 1]):
            if last is None or i - last >= PARAMS["episodeGapDays"]:
                starts.append(i)
            last = i
    return starts


def forward_outcomes(index):
    """All outcomes use the same fully observed forward window and reference close."""
    h = PARAMS["horizonDays"]
    high, low, close = (index[key].tolist() for key in ("High", "Low", "Close"))
    swing = pd.Series(compute_dow_states(high, low, close, DOW_SWING_PIVOT_BARS), index=index.index)
    trend = pd.Series(compute_dow_states(high, low, close, DOW_TREND_PIVOT_BARS, DOW_TREND_NEW_HIGH_BARS),
                      index=index.index)
    dd = forward_drawdown(index.Close, index.Low)
    future_low = index.Low.rolling(h).min().shift(-h)
    prior_low = index.Low.rolling(20).min()
    # Subtract in decimal so the multiplier is exactly the float 0.93.
    hit_factor = float(1 - Decimal(str(PARAMS["drawdown"])))
    flags = pd.DataFrame({
        "hit7": future_low <= index.Close * hit_factor,
        "retest": future_low < prior_low,
        "bearSwingAny": swing.rolling(h).min().shift(-h) == -1,
        "bearSwingDay40": swing.shift(-h) == -1,
        "bearTrend": (trend == 1) & (trend.rolling(h).min().shift(-h) == -1),
    })
    flags = flags.astype("boolean")
    flags.loc[dd.isna() | prior_low.isna()] = pd.NA
    return flags.assign(drawdown=dd)


def weekly_margins(index_rows, margin_rows):
    # build_rows interpolates entirely missing weeks using a later balance. Exclude
    # those weeks before computing ranks, then carry observed weekly rows as-of.
    observed = {row["date"] for row in margin_rows if row.get("mrg_amt")}

    def week(row):
        return date.fromisoformat(row["date"]).isocalendar()[:2]

    weeks = {week(row) for row in index_rows if row["date"] in observed}
    rows = margin_temperature.build_rows([row for row in index_rows if week(row) in weeks], margin_rows)
    values = []
    for row in rows:
        heat, mdd = row["pct"], row["mdd"]
        values.append(None if heat is None and mdd is None else {
            "heatPct": heat, "coldMdd": None if mdd is None else mdd / 100,
            "state": "hot" if row["hot"] else "cold" if row["cold"] else "neutral",
        })
    return pd.Series(values, index=pd.to_datetime([row["date"] for row in rows]), dtype=object)


def market_context(close, weekly):
    peak = close.rolling(60).max()
    from_high = (close - peak) / peak
    margins = weekly.reindex(close.index, method="ffill") if weekly is not None else [None] * len(close)
    return [{"fromHigh60": None if pd.isna(v) else float(v), "margin": m if isinstance(m, dict) else None}
            for v, m in zip(from_high, margins, strict=False)]


def counts(frame, keys=OUTCOMES):
    valid = frame.loc[:, list(keys)].dropna()
    return {"n": len(valid), **{key: int(valid[key].sum()) for key in keys}}


def long_history(index_rows, weekly, as_of):
    if weekly.empty:
        return None
    frame = pd.DataFrame(index_rows).set_index("date").sort_index().loc["2007-01-01":as_of]
    if frame.empty:
        return None
    frame.index = pd.to_datetime(frame.index)
    frame = frame[["high", "low", "close"]].astype(float).rename(columns=str.title)
    outcomes = forward_outcomes(frame)
    context = market_context(frame.Close, weekly)
    depth = pd.Series([c["fromHigh60"] for c in context], dtype=float)
    mdd = pd.Series([c["margin"]["coldMdd"] if c["margin"] else None for c in context], dtype="Float64")
    cold = mdd <= -.30
    groups = []
    for label, band in (("between-15-and-10", (depth > -.15) & (depth <= -.10)),
                        ("at-or-below-15", depth <= -.15)):
        for margin_cold in (True, False):
            starts = episode_starts((band & (cold == margin_cold)).fillna(False))
            groups.append({"fromHigh": label, "marginCold": margin_cold,
                           **counts(outcomes.iloc[starts], GROUP_OUTCOMES)})
    return groups


def load_tw_history(as_of):
    try:
        index_rows = margin_temperature.csv_rows(margin_temperature.DATA / "taiex.csv")
        margins = margin_temperature.csv_rows(margin_temperature.DATA / "margin_daily.csv")
        weekly = weekly_margins(index_rows, margins)
    except (OSError, csv.Error, KeyError, ValueError, TypeError, ArithmeticError) as exc:
        print(f"⚠️ 融資資料無法讀取：{exc}")
        return None, None
    try:
        return weekly, long_history(index_rows, weekly, as_of)
    except (KeyError, ValueError, TypeError) as exc:
        print(f"⚠️ 台股長期指數資料無法讀取：{exc}")
        return weekly, None


def by_start(outcomes, starts, context):
    groups = {name: [] for name in ("hot", "neutral", "cold", "above-10", "at-or-below-10")}
    for i in starts:
        high, margin = context[i]["fromHigh60"], context[i]["margin"]
        if margin is not None:
            groups[margin["state"]].append(i)
        if high is not None:
            groups["above-10" if high > -.10 else "at-or-below-10"].append(i)
    return [{"group": name, **counts(outcomes.iloc[idx], GROUP_OUTCOMES)} for name, idx in groups.items()]


def method_payload(rate, n, pct, outcomes, label, market, context):
    low = pct <= PARAMS["lowPercentile"]
    starts = episode_starts(low.fillna(False))
    episodes = []
    for i in starts:
        outcome = outcomes.iloc[i]
        flags = {key: None if pd.isna(outcome[key]) else bool(outcome[key]) for key in OUTCOMES}
        episodes.append({"date": rate.index[i].strftime("%Y-%m-%d"), "rate": round(float(rate.iloc[i]), 4),
                         "pct": round(float(pct.iloc[i]), 1),
                         "drawdown": None if pd.isna(outcome.drawdown) else round(float(outcome.drawdown), 4),
                         "hit": flags.pop("hit7"), **flags, **context[i]})
    done = [e for e in episodes if e["hit"] is not None]
    baseline = outcomes.loc[pct.notna() & outcomes.hit7.notna()]
    base_counts = counts(baseline)
    base_n = base_counts["n"]
    base = {"n": base_n, **{k + "Rate": round(base_counts[k] / base_n, 4) if base_n else None for k in OUTCOMES}}
    by_day = []
    for day in BY_DAY[market]:
        refs = [i + day - 1 for i in starts if i + day <= len(outcomes)]
        by_day.append({"day": day, **counts(outcomes.iloc[refs])})
    first = rate.first_valid_index()
    rows = []
    for day in rate.index[rate.index >= first] if first is not None else []:
        r, p = rate.loc[day], pct.loc[day]
        rows.append({"date": day.strftime("%Y-%m-%d"), "rate": None if np.isnan(r) else round(float(r), 4),
                     "n": int(n.loc[day]) if np.isfinite(n.loc[day]) else 0,
                     "pct": None if np.isnan(p) else round(float(p), 1), "low": bool(p <= PARAMS["lowPercentile"])})
    streak = 0
    for row in reversed(rows):
        if not row["low"]:
            break
        streak += 1
    latest = None
    if rows:
        age = len(rate) - starts[-1] if starts else None
        latest = dict(rows[-1], lowDays=streak, episodeStart=episodes[-1]["date"] if starts else None,
                      episodeDay=age, active=age is not None and age <= PARAMS["activeDays"][market])
    stats = {"episodes": len(done), "hits": sum(e["hit"] for e in done),
             "avgDrawdown": round(float(np.mean([e["drawdown"] for e in done])), 4) if done else None,
             "baseHitRate": base["hit7Rate"],
             "baseAvgDrawdown": round(float(baseline.drawdown.mean()), 4) if base_n else None,
             "pending": len(episodes) - len(done), "list": episodes, "base": base, "byDay": by_day}
    if market == "tw":
        stats["byStart"] = by_start(outcomes, starts, context)
    return {"label": label, "rows": rows, "latest": latest, "stats": stats}


@contextmanager
def warning_input(root, staged):
    """The real archive publisher runs later. Replay its exact accepted TW/US
    stocks + index batch in a private copy, including holds and adjustments.
    Never merge unchecked cache rows or update the checkout used by other jobs.
    """
    if not staged:
        yield root
        return
    import kline_archive
    with tempfile.TemporaryDirectory(prefix="warning-preview-") as tmp:
        preview = Path(tmp) / "preview"
        shutil.copytree(root, preview, ignore=shutil.ignore_patterns(".git"))
        kline_archive.apply_operations(preview, staged, rebuild_manifest=False)
        yield preview


def _work(args):
    root, market, symbol, calendar, methods, volume_calendar, cache_dir = args
    try:
        bars = load_bars(root, market, symbol)
        if bars.empty:
            raise ValueError('empty archived bars')
        # A backfill can reach years before the index: those bars have no session to be placed on.
        bars = bars.loc[calendar[0]:calendar[-1]]
        if bars.empty:
            raise ValueError('no archived bars within the index history')
        volumes = liquidity.raw_volume(bars).reindex(volume_calendar)
        states = liquidity.classify_volume(volumes, market)
        if market == "us":
            us_decision_cache.attach(bars, symbol, cache_dir)
        pending = set()
        decisions, boundaries = signal_frame(bars, symbol, market, pending=pending)
        events = [event for event in stock_events(decisions, calendar, market, methods, cash_boundaries=boundaries)
                  if states.get(event[0]) == liquidity.QUALIFIED]
        return bars.index[-1], events, int(states.get(calendar[-1], liquidity.UNKNOWN)), bool(volumes.get(calendar[-1], np.nan) > 0), bool(pending)
    except Exception as exc:  # noqa: BLE001 - one broken file must not stop the market
        print(f"⚠️ {symbol}: {type(exc).__name__}: {exc}")
        return None


def build_market(root, market, workers=None, listing=None, cache_dir=None):
    cfg = MARKETS[market]
    index = load_bars(root, market, cfg["index"])
    if index.empty:
        raise ValueError(f"{market} 封存沒有 {cfg['index']}")
    calendar = list(index.index)
    symbols = archive_symbols(root, market, "stock")
    if len(symbols) < MIN_STOCKS:
        raise ValueError(f"{market} 封存只有 {len(symbols)} 檔股票")
    unique_keys(symbols, f'{market} archive stocks')
    volume_calendar = liquidity.sessions_for(market, calendar[0], calendar[-1])
    jobs = [(root, market, s, calendar, cfg["methods"], volume_calendar, cache_dir) for s in symbols]
    if workers == 1:
        results = list(map(_work, jobs))
    else:
        from multiprocessing import Pool
        with Pool(workers or os.cpu_count() or 1) as pool:
            results = pool.map(_work, jobs, chunksize=8)
    # The archive never drops a delisted stock. Its past breakouts stay in the
    # rate history, but it cannot trade today, so it is not a coverage gap.
    # A listed stock without archived bars is one: it stays in the denominator.
    by_symbol = dict(zip(symbols, results, strict=True))
    roster = symbols if listing is None else sorted(listing)
    cohort = [by_symbol.get(symbol) for symbol in roster]
    failed = sum(r is None for r in cohort)
    as_of = calendar[-1].strftime("%Y-%m-%d")
    liquidity_meta = liquidity.coverage(pd.Series([r[2] for r in cohort if r], dtype="int8"),
                                        len(roster), market, as_of)
    current = sum(r[2] == liquidity.QUALIFIED and r[3] for r in cohort if r)
    liquidity.validate_coverage(liquidity_meta, len(roster), market, as_of, current)
    if market == "us":
        # Match breadth's modal last stock session. A fresh index alone cannot
        # turn an old equity cohort into a new achievement-rate observation.
        dates = Counter(r[0] for r in cohort if r)
        if not dates or max(dates, key=lambda d: (dates[d], d)) < calendar[-1]:
            raise ValueError("US stock input behind index close; keep prior warning")
    events = [e for r in results if r for e in r[1]]
    liquidity_meta["evaluated"] = current
    weekly, history = load_tw_history(as_of) if market == "tw" else (None, None)
    context = market_context(index.Close, weekly)
    outcomes = forward_outcomes(index)
    by_method = {}
    methods = {}
    for method in cfg["methods"]:
        rate, n = rate_series(events, calendar, method)
        methods[method] = method_payload(rate, n, trailing_percentile(rate), outcomes, METHODS[method], market, context)
        episodes = methods[method]["stats"]["list"]
        by_method[method] = {k: episodes[-1][k] for k in ("fromHigh60", "margin")} if episodes else None
    first = min((m["rows"][0]["date"] for m in methods.values() if m["rows"]), default=None)
    closes = [{"date": d.strftime("%Y-%m-%d"), "close": round(float(c), 2)}
              for d, c in index.Close.items() if first and d.strftime("%Y-%m-%d") >= first]
    result = {"asOf": as_of, "index": {"symbol": cfg["index"], "name": cfg["indexName"]},
              "context": {**context[-1], "byMethod": by_method}, "stocks": len(roster),
              "evaluated": len(roster) - failed, "failedStocks": failed, "note": cfg["note"],
              "methods": methods, "closes": closes, "liquidity": liquidity_meta}
    if market == "tw":
        result["longHistory"] = history
    elif any(r and r[4] for r in cohort):
        result["cashDecision"] = {"status": "除息未確認", "stocks": sum(1 for r in cohort if r and r[4])}
    return result


def validate_market(market, current, previous):
    label = f"{market} breakout-warning {current['asOf']}"
    evaluated, failed = current["evaluated"], current["failedStocks"]
    total = current["stocks"]
    require(evaluated + failed == total and evaluated >= 0 and failed >= 0 and total > 0,
            label, f"invalid evaluated/failed counts {evaluated}/{failed}/{total}")
    require(failed * 10 <= total, label, f"failedStocks {failed}/{total} exceeds 10%")
    # Legacy snapshots already record stocks and failedStocks, so they supply a baseline.
    prior = previous.get("evaluated", previous.get("stocks", 0) - previous.get("failedStocks", 0))
    retain_count(evaluated, prior, label, min_share=.85)
    # Reading stocks successfully does not guarantee a usable rate history:
    # Atlas rejects the whole snapshot if even one method has no rows/latest.
    for key in MARKETS[market]["methods"]:
        method = current["methods"].get(key) or {}
        require(method.get("rows") and method.get("latest"), label, f"{key}: no usable rate history")
    require(current["closes"], label, "missing index close history")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", default=str(ROOT / ".cache/kline-archive"))
    parser.add_argument("--out", default=str(ROOT / "docs/report/breakout-warning.json"))
    parser.add_argument("--staged-payload", help="Same-run combined stock/index archive payload")
    parser.add_argument("--cache-dir", help="Universe cache that holds the current exchange listing")
    parser.add_argument("--markets", default="tw,us")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)
    previous = {}
    if os.path.exists(args.out):
        try:
            previous = json.loads(Path(args.out).read_text())
        except (OSError, ValueError):
            previous = {}
    # One isolated preview for both exchanges. A bad transport is fatal:
    # do not fall back to stale archive bars while claiming today's run.
    with warning_input(args.archive_dir, args.staged_payload) as root:
        return publish_markets(root, args, previous)


def retained_us(prior, now, detail):
    previous = prior["markets"]["us"]
    if prior["version"] != VERSION or prior["params"] != PARAMS:
        raise ValueError("Prior US breakout warning has different parameters")
    validate_market("us", previous, {})
    through = previous["asOf"]
    if previous["closes"][-1]["date"] != through or any(
            item["latest"]["date"] != item["rows"][-1]["date"] or item["latest"]["date"] > through
            for item in previous["methods"].values()):
        raise ValueError("Prior US breakout warning has inconsistent session dates")
    if "liquidity" in previous:
        denominator = liquidity.coverage_universe(previous, previous["stocks"], "us")
        if not denominator or previous["liquidity"]["evaluated"] * 10 < denominator * 9:
            raise ValueError("Prior US breakout warning does not meet coverage")
    # Copy its dated receipt (if present); never attach the failed day's denominator.
    return retained("us", previous, prior["generatedAt"], now, detail)


def current_symbols(cache_dir, market):
    """Without a usable listing keep the wider archive roster, which is stricter."""
    if not cache_dir:
        return None
    from build_full_market_breakouts import current_listing
    try:
        return current_listing(cache_dir, market, datetime.now(timezone.utc).date().isoformat())[0]
    except ValueError as exc:
        print(f"⚠️ {market}: {exc}；覆蓋率改以封存全部股票為分母")
        return None


def publish_markets(root, args, prior):
    previous = prior.get("markets", {})
    markets, errors, rejected = dict(previous), [], []
    requested = [m.strip() for m in args.markets.split(",") if m.strip()]
    updated = set()
    held_us = False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for market in requested:
        try:
            listing = current_symbols(args.cache_dir, market)
            cache = {"cache_dir": args.cache_dir} if market == "us" and args.cache_dir else {}
            candidate = build_market(root, market, args.workers, listing, **cache)
            if "liquidity" in candidate:
                denominator = liquidity.coverage_universe(candidate, candidate["stocks"], market)
                evaluated = candidate["liquidity"]["evaluated"]
                if not denominator or evaluated * 10 < denominator * 9:
                    raise InsufficientCoverage(f"{market.upper()} current stocks {evaluated}/{denominator} below 90%")
            validate_market(market, candidate, previous.get(market, {}))
            markets[market] = candidate
            updated.add(market)
            print(f"{market}: asOf {candidate['asOf']}, {candidate['evaluated']} evaluated, {candidate['failedStocks']} failed")
        except InsufficientCoverage as exc:
            errors.append(f"{market}: {exc}")
            if market == "us":
                try:
                    markets["us"] = retained_us(prior, now, str(exc))
                    held_us = True
                except (KeyError, TypeError, ValueError, OutputRejected) as invalid:
                    print(f"⚠️ 美股突破達成率無法核實上次完整資料：{invalid}")
        except OutputRejected as exc:
            rejected.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - keep the other market and the previous file
            errors.append(f"{market}: {type(exc).__name__}: {exc}")
    if rejected:
        print('⚠️ ' + '; '.join(rejected + errors))
        return 1
    if not any(m in markets for m in MARKETS) or len(errors) == len(requested):
        print("⚠️ 兩個市場都失敗，保留舊檔：" + "; ".join(errors))
        return 1
    write_json_atomic(args.out, {"version": VERSION, "generatedAt": now, "params": PARAMS, "markets": markets})
    for err in errors:
        print("⚠️ " + err)
    # The workflow's exact-attempt stage still verifies that TW is current,
    # updated and meets 90%. A verified US-only hold must not skip that stage.
    safe_tw_partial = updated == {"tw"} and held_us and len(errors) == 1
    return int(bool(errors) and not safe_tw_partial)


if __name__ == "__main__":
    raise SystemExit(main())
