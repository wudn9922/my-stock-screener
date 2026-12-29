"""Offline before/after decision audit; no source fetch, production state or notification.

This named diagnostic scenario uses only the supplied retrospective cashEvents;
it NEVER creates official receipts or claims these amounts were known before
the opening. Exclude questionable pre-close/share-unit histories from BOTH
arms. Compare the identical set of issuers, sessions and raw liquidity.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import report_metrics as rm  # noqa: E402
from scripts import analytical_cash_series as cs, build_breakouts as bo, indicator_liquidity as liq  # noqa: E402
from scripts.audit_cash_dividend_signals import SYMBOL, cash_events  # noqa: E402
from breakout_alert.cash_dividend_basis import cash_factor  # noqa: E402
from breakout_outcomes import BARRIER_PCT, CLOSE_BUFFER_ATR, GATE_ATR_PERIOD, OBSERVATION_DAYS  # noqa: E402
from swing_breakouts import swing_high_trace, wilder_atr  # noqa: E402
from swing_cohort import included, swing_attempts  # noqa: E402

SPEC = [s for s in bo.STRATEGIES if s["key"] in ("box20","ema20")]


class Retrospective:
    """No invented knownAt; these are experimental factors, not a signal source."""
    def __init__(self, values):
        self.values = values

    def for_close(self, symbol, first, last):
        return {d: f for d,f in self.values.items() if first < d <= last}, []


def load(archive, symbol, first, end):
    parts = []
    for path in sorted((archive / "tw" / symbol).glob("????.csv")):
        if first[:4] <= path.stem <= end[:4]:
            parts.append(pd.read_csv(path,index_col="Date",parse_dates=True))
    if not parts:
        return None
    data = pd.concat(parts)
    if data.index.duplicated().any() or not data.index.is_monotonic_increasing:
        raise ValueError(f"noncanonical archive: {symbol}")
    return data.loc[first:end, ["Open","High","Low","Close","Volume"]].astype(float)


def scenario(doc, frame, position, first, end):
    events = cash_events(doc)
    if events is None:
        return None, "cash_history_unavailable"
    capital = [e.get("exDate") or e.get("date") for key in ("twSplits","capitalReductions","stockDividends")
               for e in (doc.get(key) or {}).get("events", [])]
    result = {}
    for s, cash in events.items():
        if not first <= s <= end:
            continue
        if any(not day or s <= day <= end for day in capital):
            return None, "historical_share_units_unverified"
        ex = pd.Timestamp(s)
        i = position.get(ex)
        idx = frame.index.get_indexer([ex])[0]
        if i is None or i < 1 or idx < 1 or position.get(frame.index[idx-1]) != i-1:
            return None, "missing_adjacent_traded_preclose"
        if not (frame.Volume.iloc[idx-1] > 0 and frame.Volume.iloc[idx] > 0):
            return None, "untraded_ex_or_previous_session"
        factor = cash_factor(Decimal(str(frame.Close.iloc[idx-1])), Decimal(str(cash)))
        if factor is None:
            return None, "invalid_cash_or_preclose"
        result[ex.date()] = factor
    return result,None


def classify(metric, day_volume, tw_volume):
    m = metric["ma"]
    def within(v, low, high):
        return v is not None and low <= v <= high
    a,b,c = (m[str(n)] for n in (20,50,200))
    near, rising = within(a,-2,1), (metric["ma20Slope5"] or 0)>0
    avg = metric["volumeAvg20"]
    out = {"a20":(a or 0)>0,"a50":(b or 0)>0,"a200":(c or 0)>0,"near20[-2,1]":near,
           "ma20Slope5>0":rising, "stack":None not in (a,b,c) and 0<a<b<c,
           "nobear":metric["trend"]!="down", "ema20>0":(metric["ema20"] or 0)>0,
           "r21>0":(metric["r21"] or 0)>0,"rs21>0":(metric["rs21"] or 0)>0,
           "averageVolume>=1M":avg is not None and avg>=tw_volume,
           "ambush":near and rising and avg is not None and avg >= tw_volume,
           "dailyLatent":near and rising and day_volume >= 1_000_000}
    for p in (5,10,20):
        out[f"within52wHigh{p}pct"]=within(metric["fromHi52"],-p,0)
    return Counter({key:int(v) for key,v in out.items()})


def count_hold(bars, calendar_positions, eligible, hits, levels, atr, start):
    """Exact hold5 subset of evaluate_attempt (regression-tested against it).
    Every distinct eligible attempt counted once; never duplicate rolling windows.
    """
    totals = Counter()
    close = bars.Close.to_numpy()
    lo = bars.Low.to_numpy()
    ohlc = bars[list(cs.PRICES)].to_numpy()
    for i in hits:
        if bars.index[i] < start or not eligible[i]:
            continue
        totals["signals"] += 1
        j = i + OBSERVATION_DAYS
        level, vol = levels[i], atr[i]
        if (j >= len(lo) or calendar_positions[i] < 0
                or np.any(calendar_positions[i:j+1] != calendar_positions[i] + np.arange(OBSERVATION_DAYS+1))
                or not np.isfinite(ohlc[i+1:j+1]).all() or not (ohlc[i+1:j+1] > 0).all()
                or not (np.isfinite(level) and level > 0 and np.isfinite(vol) and vol > 0)):
            continue
        totals["complete"] += 1
        totals["held"] += int(close[i] >= level + CLOSE_BUFFER_ATR * vol
                              and np.all(lo[i+1:j+1] > level * (1-BARRIER_PCT)))
    return totals


def signal_stats(frame, calendar, states, start):
    usable = frame.loc[(frame.Volume>0)&(frame.Close>0)&(frame.Low>0)&(frame.High>0)].copy()
    usable["High"] = np.maximum(usable.High, usable.Close)
    usable["Low"] = np.minimum(usable.Low, usable.Close)
    masks = usable.Close.pct_change().abs().gt(bo.JUMP_LIMIT+1e-9).cumsum()
    totals = {k:Counter() for k in ("swingHigh","box20","ema20")}
    for _, seg in usable.groupby(masks):
        if len(seg) <= 40:
            continue
        atr = wilder_atr(seg,GATE_ATR_PERIOD).to_numpy()
        positions = calendar.get_indexer(seg.index)
        eligible = states.reindex(seg.index).eq(liq.QUALIFIED).to_numpy()
        for k,(yes,lev,known) in bo.strategy_signals(seg,bo.BOX_MAX_WIDTH["tw"],SPEC).items():
            hits = np.flatnonzero((yes & known).to_numpy())
            totals[k].update(count_hold(seg,positions,eligible,hits,lev.to_numpy(),atr,start))
        trace = swing_high_trace(seg)
        attempts = swing_attempts(seg,calendar,trace=trace,with_outcomes=False)
        hits = [a["index"] for a in attempts if included(a)]
        totals["swingHigh"].update(count_hold(seg,positions,eligible,hits,trace.levels.to_numpy(),atr,start))
    return totals


def run(archive, financials, start, end):
    first = f"{int(start[:4])-1}-01-01" # identical full prior calendar year to warm up both arms
    benchmark = load(archive,"^TWII",first,end)
    if benchmark is None or benchmark.empty or benchmark.index[-1] != pd.Timestamp(end):
        raise ValueError("expected frozen TW market end date unavailable")
    cal = benchmark.index[benchmark.index.day_of_week < 5]
    position = {d:i for i,d in enumerate(cal)}
    begin = pd.Timestamp(start)
    tw_volume = json.loads((ROOT/"config/ambush-v2.json").read_text())["twMinAverageShares"]
    results = {a:{"filters":Counter(), "methods":{k:Counter() for k in ("swingHigh","box20","ema20")}} for a in ("raw","cash")}
    excluded, counts = Counter(),Counter()
    no_action_differences = 0
    for p in sorted(financials.glob("*.json")):
        symbol = p.stem
        if not SYMBOL.fullmatch(symbol):
            continue
        counts["inputIssuers"]+=1
        raw = load(archive,symbol,first,end)
        if raw is None or raw.empty:
            excluded["no_archive"]+=1
            continue
        raw = raw.loc[raw.index.isin(cal)]
        if raw.empty:
            excluded["no_regular_bars"]+=1
            continue
        factors, reason = scenario(json.loads(p.read_bytes()),raw,position,first,end)
        if reason:
            excluded[reason]+=1
            continue
        counts["pairedIssuers"]+=1
        counts["eligibleCashEvents"]+=len(factors)
        if not factors:
            counts["noActionIssuers"]+=1
        states = liq.classify_volume(liq.raw_volume(raw).reindex(cal),"tw")
        adjusted = cs.scaled(raw,factors,forward=True)
        result_raw = signal_stats(raw,cal,states,begin)
        result_cash = signal_stats(adjusted,cal,states,begin) if factors else result_raw
        for a,s in (("raw",result_raw),("cash",result_cash)):
            for k, v in s.items():
                results[a]["methods"][k].update(v)
        if raw.index[-1] != cal[-1]:
            counts["notCurrentForScreen"]+=1
            continue
        counts["pairedCurrentScreen"]+=1
        kwargs = dict(bench_close=benchmark.Close,bench_symbol="^TWII",market="TW",symbol=symbol)
        left = rm.compute_stock_metrics(raw,cash_ledger=Retrospective({}),**kwargs)
        right = rm.compute_stock_metrics(raw,cash_ledger=Retrospective(factors),**kwargs)
        if not factors and left != right:
            no_action_differences += 1
        if any(left[k]!=right[k] for k in ("rs21","rs63","rsScore","turnover20","volumeAvg20","volVsPrev","atrPct","range20")):
            raise ValueError(f"benchmark/raw field altered: {symbol}")
        for a,m in (("raw",left),("cash",right)):
            results[a]["filters"].update(classify(m,raw.Volume.iloc[-1],tw_volume))
    if not counts["pairedIssuers"] or not counts["eligibleCashEvents"] or no_action_differences:
        raise ValueError("empty or inconsistent paired replay")
    for r in results.values():
        for v in r["methods"].values():
            v["hold5Pct"] = round(100*v["held"]/v["complete"],3) if v["complete"] else None
    return {"mode":"retrospective FinMind; NOT production PIT coverage","start":start,"end":end,"warmupFrom":first,
            "cohort":counts,"excludedFromBothArms":excluded,"noActionMetricDifferences":no_action_differences,
            "results":results}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive",type=Path,required=True)
    p.add_argument("--financials",type=Path,required=True)
    p.add_argument("--start",type=date.fromisoformat,required=True)
    p.add_argument("--end",type=date.fromisoformat,required=True)
    args=p.parse_args()
    if args.start > args.end:
        p.error("reversed interval")
    print(json.dumps(run(args.archive,args.financials,args.start.isoformat(),args.end.isoformat()),
                     ensure_ascii=False,sort_keys=True))
