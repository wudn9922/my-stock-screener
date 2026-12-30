#!/usr/bin/env python3
"""Causal market risk warnings. Read-only prices/cache; only derived outputs are written."""
from __future__ import annotations

import argparse
import copy
import csv
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import sys
import time

import exchange_calendars as xcals
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_breakouts as bo
import build_full_market_breakouts as full
from build_breadth import write_json_atomic
from market_warnings_log import append_observations
from market_retention import InsufficientCoverage, retained
from swing_cohort import COUNTING_MODEL, included, swing_attempts
from market_sessions import UNKNOWN_VOLUME_DATES, market_prices, primary_reference
from breakout_outcomes import BARRIER_PCT, CLOSE_BUFFER_ATR, GATE_ATR_PERIOD, OBSERVATION_DAYS
from swing_breakouts import ATR_PERIOD, REVERSAL_ATR
from index_daily import read_index_daily, IndexDailyError, DEFAULT_ARCHIVE
from scripts import indicator_liquidity as liquidity

ROOT = Path(__file__).resolve().parents[1]
PARAMS = json.loads(Path(__file__).with_name("market_warnings_params.json").read_text())
PARAMS.update(closeBufferAtr=CLOSE_BUFFER_ATR, atrPeriod=GATE_ATR_PERIOD,
              observationDays=OBSERVATION_DAYS, barrier=BARRIER_PCT,
              swingAtrPeriod=ATR_PERIOD, swingReversalAtr=REVERSAL_ATR)
EVIDENCE = json.loads(Path(__file__).with_name("market_warnings_evidence.json").read_text())


@lru_cache(maxsize=8)
def exchange(market, year):
    return xcals.get_calendar("XTAI" if market == "tw" else "XNYS",
                              start=f"{year - 25}-01-01", end=f"{year + 1}-12-31")


def completed_calendar(market, now, start):
    cal = exchange(market, now.year)
    end = now.astimezone(cal.tz).date()
    # Cached rows older than the calendar's first session (e.g. 2000) are outside every
    # warning window; clamp instead of letting exchange_calendars reject the whole run.
    first = pd.Timestamp(cal.first_session).tz_localize(None) if pd.Timestamp(cal.first_session).tzinfo else pd.Timestamp(cal.first_session)
    days = cal.sessions_in_range(max(pd.Timestamp(start), first), pd.Timestamp(end))
    return pd.DatetimeIndex([day.tz_localize(None) for day in days
                             if cal.session_close(day).to_pydatetime() <= now])


def volume_series(bars, calendar, params=PARAMS):
    """Reindex BEFORE comparisons: missing/invalid sessions never get bridged."""
    bars = bars.reindex(calendar)
    prices = bars[list(bo.PRICE_COLUMNS)]
    valid = pd.Series(np.isfinite(prices).all(axis=1), index=calendar) & (prices > 0).all(axis=1)
    valid &= (bars.High >= prices.max(axis=1)) & (bars.Low <= prices.min(axis=1)) & (bars.Volume > 0)
    change = bars.Close.div(bars.Close.shift(1)).sub(1)
    valid &= change.isna() | (change.abs() <= params["maxReturn"] + 1e-12)
    adjacent = valid & valid.shift(1, fill_value=False)
    up, down = adjacent & (change > 0), adjacent & (change < 0)
    out = pd.DataFrame(index=calendar)
    for window in params["windows"]:
        for name, mask, direction in (("up_vol_up_ratio", up, bars.Volume > bars.Volume.shift(1)),
                                       ("down_vol_down_ratio", down, bars.Volume < bars.Volume.shift(1))):
            denominator = mask.astype(int).rolling(window, min_periods=window).sum()
            numerator = (mask & direction).astype(int).rolling(window, min_periods=window).sum()
            out[f"{name}_{window}"] = numerator / denominator.replace(0, np.nan)
    out["avg60"] = (out.up_vol_up_ratio_60 + out.down_vol_down_ratio_60) / 2
    out["median756"] = out.avg60.shift(1).rolling(params["medianWindow"], min_periods=params["medianMinValid"]).median()
    out["vol60_weak"] = (out.avg60 < out.median756 - params["volumeGap"]).where(out.median756.notna() & out.avg60.notna())
    return out


def leader_membership(close, volume, market, params=PARAMS):
    cfg = params["markets"][market]
    # Endpoint return over market sessions. Both endpoints must exist; neither a
    # forward fill nor today's return can enter today's selection.
    returns = close.div(close.shift(params["leaderReturnDays"])).sub(1).shift(1)
    discontinuity = close.pct_change(fill_method=None).abs() > params["stockJumpLimit"] + 1e-9
    returns = returns.where(discontinuity.rolling(params["leaderReturnDays"]).max().shift(1) == 0)
    amount = (close * volume).rolling(params["liquidityDays"], min_periods=params["liquidityDays"]).mean().shift(1)
    eligible = (amount >= cfg["minAmount"]) & (close.shift(1) >= cfg["minPrice"]) & returns.notna()
    ranks = returns.where(eligible).rank(axis=1, ascending=False, method="first")
    count = np.ceil(eligible.sum(axis=1) * cfg["leaderShare"])
    return ranks.le(count, axis=0) & eligible


def stock_matrices(frames, calendar):
    price_valid = pd.DataFrame({s: ((f[list(bo.PRICE_COLUMNS)] > 0).all(axis=1) &
                                    np.isfinite(f[list(bo.PRICE_COLUMNS)]).all(axis=1))
                                for s, f in frames.items()}).reindex(calendar).fillna(False).astype(bool)
    close = pd.DataFrame({s: f.Close for s, f in frames.items()}).reindex(calendar).where(price_valid)
    volumes = {}
    for symbol, bars in frames.items():
        unknown = pd.to_datetime(list(bars.attrs.get(UNKNOWN_VOLUME_DATES, ())))
        volumes[symbol] = bars.Volume.mask(bars.index.isin(unknown))
    volume = pd.DataFrame(volumes).reindex(calendar).where(price_valid)
    volume = volume.where(volume >= 0)
    # A known zero contributes zero to the 20-session liquidity mean. Unknown
    # volume remains NaN; neither is an active breakout/coverage observation.
    return close, volume, price_valid & (volume > 0)


def matured_rates(events, leaders, calendar, window, params=PARAMS):
    """At observation t use its t-1 leader list and events t-(W+4)..t-5."""
    positions = {day: i for i, day in enumerate(calendar)}
    columns = {symbol: i for i, symbol in enumerate(leaders.columns)}
    membership = leaders.to_numpy(dtype=bool)
    by_day = {}
    for symbol, attempt in events:
        if not included(attempt) or attempt["outcome"]["status"] != "complete":
            continue
        day = attempt["date"]
        win = int(attempt["outcome"]["wins"]["hold5"])
        by_day.setdefault(positions[day], []).append((columns[symbol], win))
    # A bounded per-stock rolling cohort avoids a sessions × stocks × windows
    # allocation. Membership is evaluated at the observation date, not event date.
    counts, wins = np.zeros(len(columns)), np.zeros(len(columns))
    totals = np.full((len(calendar), 4), np.nan)
    for t in range(len(calendar)):
        end = t - params["observationDays"]
        for column, win in by_day.get(end, ()):
            counts[column] += 1
            wins[column] += win
        for column, win in by_day.get(end - window, ()):
            counts[column] -= 1
            wins[column] -= win
        if end >= window - 1:
            mask = membership[t]
            totals[t] = counts.sum(), wins.sum(), counts[mask].sum(), wins[mask].sum()
    observed = pd.DataFrame(totals, index=calendar, columns=["n", "wins", "leader_n", "leader_wins"])
    out = pd.DataFrame(index=calendar)
    for name, prefix in (("market_success", ""), ("leader_success", "leader_")):
        n, wins = observed[f"{prefix}n"], observed[f"{prefix}wins"]
        raw = (wins / n).where(n >= params["minBreakouts"])
        out[name] = raw.rolling(params["smoothDays"], min_periods=params["smoothDays"]).mean()
        out[f"{name}_n"] = n
    return out


def breakout_counts(events, valid, listed, params=PARAMS):
    counts = pd.Series(0., index=valid.index)
    for _, attempt in events:
        if included(attempt):
            counts.loc[attempt["date"]] += 1
    denominator = valid.astype(int).rolling(params["countWindow"], min_periods=params["countWindow"]).max().sum(axis=1)
    sufficient = valid.sum(axis=1) / listed >= params["minCoverage"]
    return (counts.rolling(params["countWindow"], min_periods=params["countWindow"]).sum() / denominator * 1000).where(
        sufficient.astype(int).rolling(params["countWindow"], min_periods=params["countWindow"]).min() == 1)


def past_quantile(values, params=PARAMS):
    return values.shift(1).rolling(params["quantileWindow"], min_periods=params["quantileMinValid"]).quantile(params["countQuantile"])


def latest_quantile_sample_count(values, params=PARAMS):
    """Number of finite observations in the latest strictly prior P30 window."""
    return int(np.isfinite(values.iloc[-(params["quantileWindow"] + 1):-1]).sum())


def correction_segments(close, threshold=PARAMS["correctionDrop"]):
    """Retrospective percentage zigzag, NEVER used by warning calculation."""
    close = close.dropna()
    if close.empty:
        return []
    peak = trough = close.index[0]
    falling = False
    segments = []
    for day, value in close.items():
        if not falling:
            if value >= close.loc[peak]:
                peak = day
            elif value <= close.loc[peak] * (1 - threshold):
                falling, trough = True, day
        else:
            if value <= close.loc[trough]:
                trough = day
            elif value >= close.loc[trough] * (1 + threshold):
                segments.append({"start": str(peak.date()), "end": str(trough.date()),
                                 "drawdown": float(close.loc[trough] / close.loc[peak] - 1), "confirmed": True})
                falling, peak = False, day
    if falling:
        segments.append({"start": str(peak.date()), "end": str(trough.date()),
                         "drawdown": float(close.loc[trough] / close.loc[peak] - 1), "confirmed": False})
    return segments


def scalar(value):
    if pd.isna(value):
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return round(float(value), 7)


def records(frame, start):
    return [{"date": str(day.date()), **{name: scalar(v) for name, v in row.items()}}
            for day, row in frame.loc[start:].iterrows()]


def warning_flags(row, market):
    keys = ("vol60_weak", "leader_lag", "breadth_divergence") if market == "tw" else ("leader_lag", "breadth_divergence")
    # Unknown is not a green signal. A partial count is accompanied by completeness.
    return {"warning_level": sum(row.get(key) is True for key in keys),
            "warning_complete": all(row.get(key) is not None for key in keys)}


# A count reconstruction that found nothing is retried no more often than this.
RECONSTRUCTION_RETRY_DAYS = 30
# Sessions of bars needed before a day's count stops depending on where the bars
# start: a breakout first needs an earlier confirmed swing high. Truncating the
# archive at 16 TW and 11 US dates (2021-2026), the 21-session count was short by a
# median 64%/82% at session 60 and 9%/15% at 100; from 150 on it stayed within 3.0%/2.4%.
# Not in PARAMS: a changed params block would discard the whole saved history.
COUNT_WARMUP = 150
# Archive and cache must agree on sessions where both are warm. Published cache counts
# and archive counts differed by 0.4% (TW) and 0.3% (US) on average over the 21 sessions
# after the warm-up, and by at most 0.4%/5.9% over any later 21. A source joined 80
# sessions or less after its own start is off by 11% or more, at 60 by at least 41%.
SPLICE_TOLERANCE = 0.10
SPLICE_FLOOR = 1.0  # per 1000 stocks, so one stray event in a quiet market is not a mismatch
SUCCESS_COLUMNS = ["leader_success", "market_success", "leader_success_n", "market_success_n"]


def warm_position(valid):
    """First session with COUNT_WARMUP earlier sessions since this source's bars begin.

    Bars begin when half of the best-covered session's stocks are present: a few
    halted names reach further back, and later listings have no older history.
    """
    present = valid.sum(axis=1).to_numpy()
    return int(np.argmax(present >= present.max() / 2)) + COUNT_WARMUP


def carried_history(previous, calendar, lag):
    """Saved dated values. Snapshots from before COUNT_WARMUP lose their cold cache start."""
    old = pd.DataFrame(previous.get("series", []), columns=["date", "breakout_count_per_1000", *SUCCESS_COLUMNS])
    old = old.set_index(pd.to_datetime(old.pop("date"))).astype(float).reindex(calendar)
    if "countWarmupSessions" not in previous:
        # The cache's first count follows its archive prefix, `lag` sessions after its first bar.
        through = (previous.get("countReconstruction") or {}).get("through")
        first = old.loc[calendar > pd.Timestamp(through or 0), "breakout_count_per_1000"].first_valid_index()
        if first is not None:
            first = calendar.get_loc(first)
            warm = max(first, first - lag + COUNT_WARMUP)
            old.iloc[first:warm, 0] = np.nan
            old.iloc[:warm, 1:] = np.nan
    return old


def splice_problem(earlier, cached, params):
    """Why the archive may not be joined to the cache, from sessions both measured warm."""
    both = pd.concat([earlier, cached], axis=1, join="inner").dropna()
    if len(both) <= params["countWindow"] // 2:
        return f"可比對的重疊日只有 {len(both)} 個"
    gap, level = both.iloc[:, 0].sub(both.iloc[:, 1]).abs().mean(), both.iloc[:, 1].mean()
    detail = f"{both.index[0].date()} 至 {both.index[-1].date()} 重疊 {len(both)} 日，快取平均 {level:.1f}、平均相差 {gap:.2f}"
    if gap > max(SPLICE_TOLERANCE * level, SPLICE_FLOOR):
        return detail
    print(f"Market warnings archive splice accepted: {detail}", flush=True)
    return None


def market_attempts(clipped, valid, calendar, market, params, *, with_outcomes=True):
    events = []
    started = time.monotonic()
    for i, (symbol, bars) in enumerate(clipped.items(), 1):
        good = bars.loc[valid[symbol].reindex(bars.index, fill_value=False)]
        # Reset causally at each discontinuity; a FUTURE split cannot erase past events.
        jumps = good.Close.pct_change().abs() > params["stockJumpLimit"] + 1e-9
        for _, segment in good.groupby(jumps.cumsum()):
            if len(segment) > params["swingAtrPeriod"]:
                attempts = (swing_attempts(segment, calendar) if with_outcomes else
                            swing_attempts(segment, calendar, with_outcomes=False))
                events.extend((symbol, a) for a in attempts)
        if i % 250 == 0 or i == len(clipped):
            print(f"Market warnings {market}: {i}/{len(clipped)} symbols, {len(events)} attempts, {time.monotonic()-started:.1f}s", flush=True)
    return events


def archived_stock(root, symbol, market, years):
    """Stream only verified annual CSVs. Avoid a second decimal serialization of millions of rows."""
    from kline_archive import FIELDS, digest, instrument_url_path, market_of

    if market_of(symbol) != market:
        return
    path = instrument_url_path(symbol)
    meta = json.loads((root / "index" / f"{path}.json").read_bytes())
    if (meta["version"] != 1 or meta["symbol"] != symbol or meta["path"] != path
            or meta["market"] != market or meta["kind"] != "stock"):
        return
    for year in sorted(years):
        if year not in meta["years"]:
            continue
        detail = meta["years"][year]
        body = (root / market / symbol / f"{year}.csv").read_bytes()
        if len(body) != detail["csvBytes"] or digest(body) != detail["sha256"]:
            raise ValueError("Archive checksum mismatch")
        reader = csv.reader(body.decode("utf-8").splitlines())
        if next(reader, None) != FIELDS:
            raise ValueError("Unexpected archive columns")
        last, n = "", 0
        for n, (day, op, high, low, close, volume) in enumerate(reader, 1):
            if day <= last or day[:4] != year or (n == 1 and day != detail["firstDate"]):
                raise ValueError("Invalid archive chronology")
            last = day
            yield day, op, high, low, close, volume
        if not last or last != detail["lastDate"] or n != detail["rows"]:
            raise ValueError("Invalid archive date/count")


def archive_counts(root, symbols, listed, market, calendar, params, *, use_liquidity=False):
    """Reconstruct warm counts on the existing completed-session calendar."""
    from kline_archive import LOG
    import kline_integrity as ki
    from tw_archive_split_basis import apply_rows, number

    root = Path(root)
    journal = root / LOG
    if not journal.is_file():
        return pd.Series(dtype=float)
    try:
        log = ki.read_log(journal)
        blocked = {(r["symbol"], r["date"]) for r in log["quarantined"]}
        factors = ki.tw_price_factors(journal) if market == "tw" else {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return pd.Series(dtype=float)

    # Use precisely the cache's roster and listing denominator. A missing year,
    # corrupt CSV or quarantined session must not reduce the coverage requirement.
    dates = dict(zip(calendar.strftime("%Y-%m-%d"), calendar, strict=True))
    years = {str(y) for y in calendar.year.unique()}
    frames = {}
    for symbol in symbols:
        try:
            rows = [r for r in archived_stock(root, symbol, market, years)
                    if r[0] in dates and (symbol, r[0]) not in blocked]
            volume_rows = rows
            rows = apply_rows(rows, factors.get(symbol))
            if rows:
                bars = pd.DataFrame(
                    [[*r[1:5], number(r[5])] for r in rows], index=[dates[r[0]] for r in rows],
                    columns=["Open", "High", "Low", "Close", "Volume"], dtype=float)
                op, high, low, close, volume = bars.to_numpy().T
                ok = (low <= np.minimum(op, close)) & (high >= np.maximum(op, close)) & np.isfinite(volume)
                frames[symbol] = bars.loc[ok]
                if use_liquidity and volume_rows is not rows:
                    raw_bars = bars.assign(Volume=pd.to_numeric([r[5] for r in volume_rows], errors='coerce')).loc[ok]
                    liquidity.preserve_raw_volume(raw_bars, frames[symbol])
        except (OSError, ValueError, TypeError, KeyError, csv.Error):
            continue
    if len(frames) / listed < params["minCoverage"]:
        return pd.Series(dtype=float)
    close, _, valid = stock_matrices(frames, calendar)
    warm = warm_position(valid)
    events = market_attempts(frames, valid, calendar, f"{market} archive", params, with_outcomes=False)
    if use_liquidity:
        volume = pd.DataFrame({s: liquidity.raw_volume(bars) for s, bars in frames.items()}).reindex(calendar).where(close.notna())
        states = liquidity.classify_volume(volume, market)
        events = [(s, a) for s, a in events if states.at[a["date"], s] == liquidity.QUALIFIED]
        valid &= states.eq(liquidity.QUALIFIED)
        listed = listed - states.eq(liquidity.LOW).sum(axis=1)
    counts = breakout_counts(events, valid, listed, params).round(7)
    counts.iloc[:warm] = np.nan
    return counts


def build_market(spec, indices, market, now, params=PARAMS, previous=None, archive_dir=None):
    cfg = params["markets"][market]
    frames = spec["frames"]
    if not frames:
        raise InsufficientCoverage(f"{market} 沒有完整名單日線")
    start = min(min(frame.index) for frame in frames.values())
    start = min(start, *(min(indices[symbol].index) for symbol in cfg["indices"]))
    calendar = completed_calendar(market, now, start)
    # Anchor to the cache's common completed data date, not the execution date.
    clipped = {s: f.loc[f.index.isin(calendar)] for s, f in frames.items()}
    clipped = {s: f for s, f in clipped.items() if not f.empty}
    reference = primary_reference(indices[cfg['indices'][0]],cfg['indices'][0],'warning-index-daily',now)
    clipped, closed = market_prices(clipped,reference,spec.get('closedSessions',()),market=market,official=spec.get('officialSessions'))
    calendar = calendar[~calendar.strftime("%Y-%m-%d").isin(closed)]
    if not clipped:
        raise InsufficientCoverage(f"{market} 沒有已收盤有效日線")
    as_of = bo.as_of_date(clipped)
    calendar = calendar[calendar <= as_of]
    close, volume, valid = stock_matrices(clipped, calendar)
    raw = None
    if spec.get("liquidity_market"):
        raw = pd.DataFrame({s: liquidity.raw_volume(bars) for s, bars in clipped.items()}).reindex(calendar).where(close.notna())
    states = liquidity.classify_volume(raw, market) if raw is not None else None
    listed = spec["listed"]
    measured = valid if states is None else valid & states.eq(liquidity.QUALIFIED)
    meta = None if states is None else liquidity.coverage(states.iloc[-1], listed, market, as_of)
    denominator = listed if meta is None else meta["coverageUniverse"]
    evaluated = int(measured.iloc[-1].sum())
    if not denominator or evaluated / denominator < params["minCoverage"] or evaluated < params["minEvaluated"]:
        raise InsufficientCoverage(f"{market.upper()} 全市場有效日線 {evaluated}/{denominator}，覆蓋不足，保留舊檔")
    leaders = leader_membership(close, volume, market, params)
    events = market_attempts(clipped, valid, calendar, market, params)
    if states is not None:
        if previous:
            try:
                if "liquidity" not in previous:
                    previous = None
                else:
                    liquidity.coverage_universe(previous, previous["universeCount"], market,
                                                evaluated=previous["evaluated"])
            except (KeyError, TypeError, ValueError):
                previous = None
        # Never splice old/unverified observations into the new percentile history.
        events = [(s, a) for s, a in events if states.at[a["date"], s] == liquidity.QUALIFIED]
        leaders &= states.eq(liquidity.QUALIFIED)
    coverage_series = listed if states is None else listed - states.eq(liquidity.LOW).sum(axis=1)
    successes = matured_rates(events, leaders, calendar, cfg["successWindow"], params)
    # Match the persisted series precision so equal past/current counts do not
    # change sides of a strict quantile comparison after a JSON round trip.
    count = breakout_counts(events, measured, coverage_series, params).round(7)
    # The cache's own first counts see almost no confirmed swing highs yet: they are
    # not low readings but unmeasured days, to be taken from the archive or left null.
    start_pos = np.flatnonzero(measured.sum(axis=1) / coverage_series >= params["minCoverage"])[0]
    failed = count.isna() & (np.arange(len(calendar)) >= start_pos + params["countWindow"] - 1)
    cold = np.arange(len(calendar)) < warm_position(valid)
    count[cold] = np.nan
    successes.loc[cold, SUCCESS_COLUMNS] = np.nan
    # Retain already-calculated dated observations after the rolling price cache
    # drops their input. This lets 400/756-session thresholds mature prospectively.
    previous = previous or {}
    lag = params["countWindow"] - 1 + (0 if states is None else liquidity.MIN_OBSERVATIONS)
    old = carried_history(previous, calendar, lag)
    observed_days = valid.index[valid.any(axis=1)]
    # Once old prices roll out, keep the previously observed left edge rather
    # than recomputing it with an incomplete wave/return warmup.
    warmup = params["leaderReturnDays"] + cfg["successWindow"] + params["observationDays"] + params["smoothDays"]
    keep = (calendar < observed_days[min(warmup, len(observed_days) - 1)]) | cold
    count = old["breakout_count_per_1000"].combine_first(count).where(keep, count)
    # Beyond warmup the current inputs are authoritative: a failed coverage
    # window must stay unknown, even when a previous snapshot had a count.
    history_start = as_of - pd.DateOffset(years=params["historyYears"])
    # Rebuild the days the cache could not measure once, never the interior of a failed
    # coverage window. The saved cohort can be shorter than 400 if older coverage is thin.
    rebuilt = previous.get("countReconstruction")
    # An attempt that found nothing is remembered too, so a thin archive is not
    # re-read on every scheduled run; it is retried after RECONSTRUCTION_RETRY_DAYS.
    due = (not rebuilt or "countWarmupSessions" not in previous
           or "checkedAsOf" in rebuilt and as_of - pd.Timestamp(rebuilt["checkedAsOf"])
           >= pd.Timedelta(days=RECONSTRUCTION_RETRY_DAYS))
    prior = rebuilt if rebuilt and rebuilt.get("samples") else None
    # An earlier reconstruction already found nothing usable before its first day.
    target = max(history_start, calendar[-min(len(calendar), params["quantileWindow"] + 1)],
                 pd.Timestamp(prior["from"] if prior else 0))
    missing = calendar[cold & count.isna() & ~failed & (calendar >= target)]
    overlap = count[~cold].dropna().iloc[:params["countWindow"]]
    if archive_dir and due and len(missing) and len(overlap):
        begin = max(0, calendar.get_loc(missing[0]) - max(warmup, COUNT_WARMUP))
        kwargs = {"use_liquidity": True} if states is not None else {}
        earlier = archive_counts(archive_dir, clipped, spec["listed"], market,
                                 calendar[begin:calendar.get_loc(overlap.index[-1]) + 1], params, **kwargs)
        observed = earlier.reindex(missing).dropna()
        problem = None if observed.empty else splice_problem(earlier, overlap, params)
        if problem:
            print(f"⚠️ {market.upper()} 突破家數封存與快取不一致，不接合並留空：{problem}", flush=True)
            if prior:  # the same archive supplied this prefix; do not rank against it either
                count.loc[prior["from"]:prior["through"]] = np.nan
                prior = None
        if problem or observed.empty:
            rebuilt = {**(prior or {"samples": 0, "listingAsOf": spec["listingAsOf"]}), "checkedAsOf": str(as_of.date())}
        else:
            count.loc[observed.index] = observed
            rebuilt = {"from": str(observed.index[0].date()), "through": str(observed.index[-1].date()),
                       "samples": len(observed), "listingAsOf": spec["listingAsOf"]}
            if prior:
                rebuilt.update({"from": min(prior["from"], rebuilt["from"]), "through": max(prior["through"], rebuilt["through"]),
                                "samples": prior["samples"] + len(observed), "priorListingAsOf": prior["listingAsOf"]})
    p30 = past_quantile(count, params)
    primary = indices[cfg["indices"][0]].reindex(calendar).Close
    if pd.isna(primary.iloc[-1]) or primary.iloc[-1] <= 0:
        raise IndexDailyError(f"{market} 指數缺少 {as_of.date()} 完成日線")
    # As with the existing chart SMA, use actual completed index closes; don't
    # fabricate a close for an omitted source date (e.g. an emergency closure).
    observed_close = primary.dropna()
    observed_ma = observed_close.rolling(params["trendDays"]).mean()
    ma, prior_ma = observed_ma.reindex(calendar), observed_ma.shift(params["trendSlopeDays"]).reindex(calendar)
    uptrend = (primary > ma) & (ma > prior_ma)
    out = successes.copy()
    out["breakout_count_per_1000"], out["count_p30"] = count, p30
    out["uptrend"] = uptrend.where(prior_ma.notna() & primary.notna())
    high = observed_close.rolling(params["highWindow"]).max().reindex(calendar)
    out["breadth_divergence"] = ((primary >= high * params["nearHigh"]) & (count < p30)).where(high.notna() & p30.notna() & count.notna())
    for column in SUCCESS_COLUMNS:
        out[column] = old[column].combine_first(out[column]).where(keep, out[column])
    out["leader_lag"] = (uptrend & (out.leader_success < out.market_success - params["leaderGap"])).where(out.leader_success.notna() & out.market_success.notna() & out.uptrend.notna())
    index_out = {}
    for symbol in cfg["indices"]:
        bars = indices[symbol].reindex(calendar).copy()
        proxy = params["indexVolumeProxies"].get(symbol)
        if proxy:
            bars["Volume"] = indices[proxy].reindex(calendar).Volume
        values = volume_series(bars, calendar, params)
        # Keep actual index closes on completed sessions only, independently of
        # volume validity (including when a separate ETF is the volume proxy).
        values["close"] = bars.Close.where(np.isfinite(bars.Close) & (bars.Close > 0))
        index_out[symbol] = {"proxy": proxy, "validated": market == "tw" and symbol == "^TWII",
                             "series": records(values, history_start),
                             "latest": records(values.tail(1), history_start)[-1],
                             "corrections": correction_segments(bars.Close, params["correctionDrop"])}
        sources = getattr(indices, "sources", {})
        if symbol in sources:
            index_out[symbol]["meta"] = {"price": sources[symbol], "volume": sources.get(proxy or symbol)}
    primary_latest = index_out[cfg["indices"][0]]["series"]
    primary_by_day = {r["date"]: r for r in primary_latest}
    series = records(out, history_start)
    for row in series:
        v = primary_by_day[row["date"]]
        row.update(avg60=v["avg60"], median756=v["median756"], vol60_weak=v["vol60_weak"] if market == "tw" else None)
        row.update(warning_flags(row, market))
    result = {"asOf": str(as_of.date()), "universeCount": spec["listed"], "evaluated": evaluated,
            "countP30PriorSamples": latest_quantile_sample_count(count, params),
            # Also tells the next run that this snapshot's early cache days were already checked.
            "countWarmupSessions": COUNT_WARMUP,
            "listingAsOf": spec["listingAsOf"], "series": series, "latest": series[-1], "indices": index_out,
            "limitations": ["名單是目前上市股票，含存活者偏差；歷史也使用這份現有名單，並非當時上市成分。",
                             "個股歷史依快取與已驗證封存實際覆蓋；已產生的突破家數沿用日期累積，三年分位數至少400個值，歷史不足保留缺值，不推定正常。",
                             f"日線起點後前 {COUNT_WARMUP} 個交易日，波段高點還不夠：突破家數改用封存回算，封存沒有就留空；成功率留空。",
                             "缺乏上一個已確認高點的第一次高點不納入；日線無法推斷成交先後與可執行價格。"]}
    if meta is not None:
        result["liquidity"] = meta
        result["limitations"].append(liquidity.description(meta))
        result["limitations"].append("既有歷史研究證據為舊樣本口徑，不與新流動性樣本直接比較。")
    if rebuilt and not rebuilt.get("samples"):
        result["countReconstruction"] = rebuilt
    elif rebuilt and rebuilt["through"] >= str(history_start.date()):
        result["countReconstruction"] = rebuilt
        listings = "、".join(dict.fromkeys(filter(None, (rebuilt.get("priorListingAsOf"), rebuilt["listingAsOf"]))))
        result["limitations"].append(
            f"突破家數 {rebuilt['from']} 至 {rebuilt['through']} 依 {listings} 名單與永久封存事後回算，"
            "並非當時觀測；前瞻紀錄未回填。")
    return result


def build_payload(inputs, indices, now, previous=None, archive_dir=None):
    previous = previous or {}
    if previous.get("params") != {**PARAMS, "swingCountingModel": COUNTING_MODEL}:
        previous = {}
    markets, updated = {}, 0
    for key, cfg in PARAMS["markets"].items():
        prior = previous.get("markets", {}).get(key)
        try:
            needed = cfg["indices"] + [PARAMS["indexVolumeProxies"][s] for s in cfg["indices"] if s in PARAMS["indexVolumeProxies"]]
            missing = [getattr(indices, "errors", {}).get(s, f"{s} 指數日線未取得") for s in needed if s not in indices]
            if missing:
                raise IndexDailyError("；".join(missing))
            old_market = prior if prior and "asOf" in prior else None
            markets[key] = build_market({**inputs[key], "liquidity_market": key}, indices, key, now,
                                        previous=old_market, archive_dir=archive_dir)
            markets[key]["update"] = {"status": "updated", "checkedAt": now.isoformat(),
                                       "generatedAt": now.isoformat(), "reason": None}
            updated += 1
        except InsufficientCoverage as exc:
            # An unusable or mismatched prior must not turn a failed calculation
            # into a successful update. The immutable log ignores retained rows.
            prior_denominator = (liquidity.coverage_universe(prior, prior["universeCount"], key,
                                                              evaluated=prior["evaluated"])
                                 if prior else 0)
            if (not prior or previous.get("version") != 1
                    or not PARAMS["minEvaluated"] <= prior["evaluated"] <= prior_denominator
                    or prior["evaluated"] < PARAMS["minCoverage"] * prior_denominator
                    or prior["latest"] != prior["series"][-1] or prior["latest"]["date"] != prior["asOf"]
                    or any(prior["indices"][symbol]["latest"]["date"] != prior["asOf"]
                           for symbol in cfg["indices"])):
                raise
            markets[key] = retained(key, prior, previous["generatedAt"], now.isoformat(), str(exc))
        except IndexDailyError as exc:
            reason = str(exc)
            if prior and "asOf" in prior:
                markets[key] = copy.deepcopy(prior)
                generated = (prior.get("update") or {}).get("generatedAt") or previous["generatedAt"]
                markets[key]["update"] = {"status": "retained", "checkedAt": now.isoformat(),
                                           "generatedAt": generated, "reason": reason}
            else:
                markets[key] = {"update": {"status": "unavailable", "checkedAt": now.isoformat(),
                                            "generatedAt": None, "reason": reason}}
            print(f"Market warnings {key.upper()} 未更新：{reason}；" +
                  (f"保留 {prior['asOf']} 已發布資料" if prior and "asOf" in prior else "尚無可保留的已發布資料"), flush=True)
    if not updated:
        raise IndexDailyError("兩個市場都無法更新，保留整份舊檔")
    return {"version": 1, "generatedAt": now.isoformat(),
            "params": {**PARAMS, "swingCountingModel": COUNTING_MODEL}, "evidence": EVIDENCE, "markets": markets}


def fetch_indices(*, now=None, archive_dir=DEFAULT_ARCHIVE):
    # Same Yahoo daily OHLC source as main.download_index_history / IndexStatus;
    # never import main's account/report side effects or adjust by dividends.
    symbols = [s for cfg in PARAMS["markets"].values() for s in cfg["indices"]] + list(PARAMS["indexVolumeProxies"].values())
    return read_index_daily(symbols, period="7y", min_bars=60, now=now, archive_dir=archive_dir,
                            archive_tail=True)


def main(argv=None, inputs_loader=full.load_inputs, indices_loader=fetch_indices, now=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", default=full.DEFAULT_CACHE)
    parser.add_argument("--archive-dir", default=str(DEFAULT_ARCHIVE))
    parser.add_argument("--staged-payload", help="Same-run archive payload; supplies index sessions Yahoo returns empty")
    parser.add_argument("--out", default=str(ROOT / "docs/report/market-warnings.json"))
    parser.add_argument("--log", default=str(ROOT / "docs/report/market-warnings-log.csv"))
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    started = time.monotonic()
    try:
        print("Market warnings: reading complete universe cache", flush=True)
        inputs = inputs_loader(args.cache_dir, now.date().isoformat())
        print(f"Market warnings: inputs loaded in {time.monotonic()-started:.1f}s; reading index daily bars", flush=True)
        try:
            previous = json.loads(Path(args.out).read_text())
        except (OSError, ValueError):
            previous = {}
        if indices_loader is fetch_indices:
            from build_breakout_warning import warning_input
            try:
                with warning_input(args.archive_dir, args.staged_payload) as archive_root:
                    indices = fetch_indices(now=now, archive_dir=archive_root)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                print(f"Market warnings: 本次封存檔無法使用（{exc}），改用已發布封存", flush=True)
                indices = fetch_indices(now=now, archive_dir=args.archive_dir)
        else:
            indices = indices_loader()
        payload = build_payload(inputs, indices, now, previous, archive_dir=args.archive_dir)
        # Validate the entire payload before appending any forward observations.
        json.dumps(payload, allow_nan=False)
        append_observations(args.log, payload)
        write_json_atomic(args.out, payload)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(f"❌ 多頭末期警示未更新，保留原檔：{exc}", flush=True)
        return 1
    print(f"Market warnings completed in {time.monotonic()-started:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
