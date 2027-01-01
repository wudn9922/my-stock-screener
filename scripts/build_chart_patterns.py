#!/usr/bin/env python3
"""每日收盤後的 K 線型態清單（docs/report/chart-patterns.json），只讀日 K 快取與長期封存，不連網。

每檔回放最近幾個交易日，所以不需要保存前一天的狀態：
- forming：型態成立、收盤還沒突破。near = 距突破價 NEAR_ATR 個 ATR 以內（快突破）。
- broken：收盤突破後第 days 天（突破當天 = 1）；滿 KEEP_DAYS 天，或收盤跌進型態下半部就移除。
- V轉整理的小箱還沒成形、準一字型沒有箱子，都沒有突破價，只列 forming。
- 一字型、準一字型常整天沒成交：QUIET_DAYS 天內有成交就留在清單，並註明最近成交日。
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
import json
from functools import partial
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from scripts import chart_patterns as cp
from scripts.jsonio import read_json, write_json_atomic
from scripts.output_guard import OutputRejected, require

LABEL = "chart-patterns.json"
OUTPUT = "docs/report/chart-patterns.json"
KEEP_DAYS = 10
NEAR_ATR = 0.5
TOUCH_DAYS = 3        # 盤中碰過突破價、收盤沒站上：型態多留幾天等它收上去
EDGE_ATR = {"box": 0.1, "vbox": 0.1, "flat": 0.1}  # 水平線容差：收盤要超過這麼多才算突破
QUIET_DAYS = 7
QUIET_PATTERNS = {"flat", "preflat"}
MIN_TURNOVER = {"TW": 20e6, "US": 5e6}  # 20 日成交金額中位數；一字型本來就沒量，不套用
MIN_CURRENT = {"TW": 1200, "US": 2500}
MIN_CURRENT_SHARE = 0.8


PRICE_TICKS = json.loads((ROOT / "config/breakout-price-ticks.json").read_text())


def quoted_hit(hit, market):
    """Turn a geometric resistance level into the first tradable price on or above it."""
    if hit.level is None:
        return hit
    price = Decimal(str(hit.level))
    step = next(Decimal(str(step)) for upper, step in PRICE_TICKS[market] if upper is None or price < upper)
    level = (price / step).to_integral_value(rounding=ROUND_CEILING) * step
    return replace(hit, level=float(level))


def market_of(symbol):
    return "TW" if symbol.endswith((".TW", ".TWO")) else "US"


def read_bars(path):
    frame = pd.read_csv(path).dropna(subset=["Open", "High", "Low", "Close"]).reset_index(drop=True)
    frame["Volume"] = frame.Volume.fillna(0)
    return frame


def row_of(pattern, hit, status, close, atr, **extra):
    row = {"pattern": pattern, "status": status, "note": hit.note, "low": round(float(hit.low), 4)}
    if hit.level is not None:
        level = float(hit.level)
        row.update(level=level, close=float(close), distPct=round((level / close - 1) * 100, 2))
        if status == "forming":
            row["near"] = bool(close >= level - NEAR_ATR * atr)
    return {**row, **extra}


def track(pattern, hits, close, high, atr, wait=TOUCH_DAYS):
    """hits: {當天索引: 尚未突破的 Hit}。wait：成立後幾天內突破才算。回傳今天要列出的一列，或 None。"""
    T = len(close) - 1
    u = max(hits)
    hit = hits[u]
    if hit.level is None:
        return row_of(pattern, hit, "forming", close[T], atr[T]) if u == T else None
    middle = (hit.level + hit.low) / 2
    over = np.flatnonzero(close[u + 1:] > hit.level + EDGE_ATR.get(pattern, 0) * atr[u])
    if len(over) and over[0] < wait:
        start = u + 1 + int(over[0])
        if (close[start:] < middle).any():
            return None
        days = T - start + 1
        return row_of(pattern, hit, "broken", close[T], atr[T], days=days)
    touched = u < T <= u + TOUCH_DAYS and high[u + 1:].max() >= hit.level and close[u + 1:].min() >= middle
    return row_of(pattern, hit, "forming", close[T], atr[T]) if u == T or touched else None


def daily_rows(frame, market):
    close, high = frame.Close.values, frame.High.values
    N = len(frame)
    if N < 100:
        return []
    turnover = (frame.Close * frame.Volume).tail(20)
    if turnover.median() < MIN_TURNOVER[market] or (frame.Volume.tail(20) == 0).sum() > 2:
        return []
    atr = cp.atr(frame, cp.PARAMS["atr_len"])
    found = {}
    for t in range(N - KEEP_DAYS - TOUCH_DAYS, N):
        for pattern, hit in cp.scan_frame(frame, t, atr).items():
            hit = quoted_hit(hit, market)
            unbroken = t - hit.broke
            if hit.level is None or close[unbroken] <= hit.level + EDGE_ATR.get(pattern, 0) * atr[unbroken]:
                found.setdefault(pattern, {}).setdefault(unbroken, hit)
    rows = (track(pattern, hits, close, high, atr) for pattern, hits in found.items())
    return [row for row in rows if row and row.get("days", 0) <= KEEP_DAYS]


def flat_rows(frame):
    """用每週收完的週線認一字型，再看之後的日收盤有沒有突破。"""
    frame = cp.undo_tw_jumps(frame)
    if len(frame) < 500:
        return []
    weeks = cp.weekly(frame)
    ends = np.searchsorted(frame.Date.values, weeks.Date.values)
    if not pd.Timestamp(frame.Date.iloc[-1]).dayofweek >= 4:
        weeks, ends = weeks.iloc[:-1], ends[:-1]  # 這週還沒收完
    close, high = frame.Close.values, frame.High.values
    atr = cp.atr(frame, cp.PARAMS["atr_len"])
    latest = None
    for back in (3, 2, 1, 0):  # 突破那週也可能仍在 20% 內，所以由舊到新，先認最早的突破
        end = len(weeks) - 1 - back
        hit = cp.detect_flat(weeks, end)
        if hit is None:
            continue
        hit = quoted_hit(hit, "TW")
        u = int(ends[end])
        while close[u] > hit.level + EDGE_ATR["flat"] * atr[u]:
            u -= 1  # 這週就已經收在上緣之外（算在允許超出的一兩週裡）
        row = track("flat", {u: hit}, close, high, atr, wait=len(close))
        if row and row["status"] == "broken":
            return [row] if row["days"] <= KEEP_DAYS else []
        if back == 0 and hit.low <= close[-1]:
            latest = row_of("flat", hit, "forming", close[-1], atr[-1])
    return [latest] if latest else []


def pre_flat_rows(frame):
    """準一字型用到今天為止的週線，不等這週收完。"""
    frame = cp.undo_tw_jumps(frame)
    weeks = cp.weekly(frame)
    hit = cp.detect_pre_flat(weeks, len(weeks) - 1)
    return [row_of("preflat", hit, "forming", frame.Close.iloc[-1], None)] if hit else []


def with_archive(frame, archive, symbol):
    """封存的長歷史接上快取的最新幾根。"""
    files = sorted((Path(archive) / "tw" / symbol).glob("*.csv")) if archive else []
    if not files:
        return frame
    old = pd.concat([pd.read_csv(path) for path in files]).drop_duplicates("Date").sort_values("Date")
    return pd.concat([old, frame[frame.Date > old.Date.iloc[-1]]], ignore_index=True)


def scan_symbol(path, archive=None):
    symbol = path.stem
    market = market_of(symbol)
    try:
        frame = read_bars(path)
        if frame.empty:
            return symbol, None, []
        rows = daily_rows(frame, market)
        code = symbol.split(".")[0]
        if market == "TW" and len(code) == 4 and code.isdigit() and not code.startswith("00"):
            history = with_archive(frame, archive, symbol)
            rows += flat_rows(history) or pre_flat_rows(history)
        return symbol, frame.Date.iloc[-1], [{"symbol": symbol, **row} for row in rows]
    except (ValueError, IndexError, KeyError, TypeError) as error:
        print(f"⚠️ {symbol} 型態略過：{type(error).__name__}")
        return symbol, None, []


def market_block(market, results):
    dates = {symbol: day for symbol, day, _ in results if day and market_of(symbol) == market}
    require(dates, LABEL, f"no {market} bars")
    as_of, current = Counter(dates.values()).most_common(1)[0]
    require(current >= MIN_CURRENT[market] and current >= MIN_CURRENT_SHARE * len(dates), LABEL,
            f"only {current}/{len(dates)} {market} stocks end on {as_of}")
    rows = []
    for symbol, day, found in results:
        if dates.get(symbol) == as_of:
            rows += found
        elif symbol in dates and 0 < (pd.Timestamp(as_of) - pd.Timestamp(day)).days <= QUIET_DAYS:
            rows += [{**row, "note": f"{row['note']}，最近成交 {day}"} for row in found if row["pattern"] in QUIET_PATTERNS]
    return {"asOf": as_of, "scanned": current, "rows": sorted(rows, key=lambda row: (row["symbol"], row["pattern"]))}


def build(cache_dir, archive, previous, workers=None):
    paths = [path for path in sorted((Path(cache_dir) / "bars").glob("*.csv")) if not path.name.startswith("^")]
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(partial(scan_symbol, archive=archive), paths, chunksize=32))
    markets, problems = {}, []
    for market in ("TW", "US"):
        old = ((previous or {}).get("markets") or {}).get(market)
        try:
            block = market_block(market, results)
            require(not old or old["asOf"] <= block["asOf"], LABEL, f"{market} bars are older than the published list")
            markets[market] = block
        except OutputRejected as error:
            problems.append(str(error))
            if old:
                markets[market] = old
    return markets, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", default=".cache/universe-full")
    parser.add_argument("--archive-dir")
    parser.add_argument("--out", default=OUTPUT)
    args = parser.parse_args(argv)
    markets, problems = build(args.cache_dir, args.archive_dir, read_json(args.out, None))
    if len(problems) < 2:
        write_json_atomic(args.out, {
            "version": 1, "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rules": {"daily": cp.PARAMS["version"], "weekly": cp.FLAT["version"], "preflat": cp.PRE_FLAT["version"], "keepDays": KEEP_DAYS, "nearAtr": NEAR_ATR},
            "markets": markets}, compact=True)
        for market, block in markets.items():
            print(market, block["asOf"], dict(Counter((row["pattern"], row["status"]) for row in block["rows"])))
    for problem in problems:
        print(f"❌ {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
