"""As-of liquidity for full-market indicators, not the capture or listing roster."""
import numpy as np
import pandas as pd

from scripts.market_sessions import UNKNOWN_VOLUME_DATES, exchange_sessions, verified_closures

WINDOW = 20
MIN_OBSERVATIONS = 16
# 12/15 real cache: these floors exclude 30/1,988 TW and 78/5,311 US.
MIN_AVERAGE_SHARES = {"tw": 5_000, "us": 5_000}
RULE = "prior-completed-sessions-v1"
LOW, UNKNOWN, QUALIFIED = -1, 0, 1
RAW_VOLUME = "atlas_indicator_raw_share_volume"


def sessions_for(market, start, end, closed=()):
    start, end = pd.Timestamp(start).date().isoformat(), pd.Timestamp(end).date().isoformat()
    closed = {pd.Timestamp(day).date().isoformat() for day in closed} | set(verified_closures(market))
    dates = exchange_sessions(market, start, end)
    return pd.DatetimeIndex(sorted(d for d in dates - closed if start <= d <= end))


def preserve_raw_volume(raw, adjusted):
    """A later witnessed Taiwan split must not move an older day across the floor."""
    if raw is not adjusted:
        entries = raw["Volume"][raw["Volume"].ne(adjusted["Volume"])]
        adjusted.attrs[RAW_VOLUME] = tuple((day.isoformat(), float(value)) for day, value in entries.items())
    return adjusted


def raw_volume(frame):
    volume = pd.to_numeric(frame["Volume"], errors="coerce")
    if frame.attrs.get(RAW_VOLUME):
        before = pd.Series(dict(frame.attrs[RAW_VOLUME]), dtype=float)
        before.index = pd.DatetimeIndex(before.index)
        dates = volume.index.intersection(before.index)
        volume = volume.copy()
        volume.loc[dates] = before.loc[dates]
    unknown = pd.to_datetime(list(frame.attrs.get(UNKNOWN_VOLUME_DATES, ())))
    return volume.where(np.isfinite(volume) & (volume >= 0) & ~volume.index.isin(unknown))


def prior_average(volume):
    volume = volume.where(np.isfinite(volume) & (volume >= 0))
    return volume.rolling(WINDOW, min_periods=MIN_OBSERVATIONS).mean().shift(1)


def classify_volume(volume, market):
    """Explicit zero counts; missing doesn't. Evaluate strictly before this date."""
    average = prior_average(volume)
    floor = MIN_AVERAGE_SHARES[market]
    return average.ge(floor).astype("int8") - average.lt(floor).astype("int8")


def membership(frames, market, dates, closed=()):
    """Use the exchange's sessions, not the bars that happened to arrive."""
    wanted = pd.DatetimeIndex(dates)
    if wanted.empty:
        return pd.DataFrame(index=wanted, columns=list(frames), dtype="int8")
    first = wanted.min() - pd.Timedelta(days=45)
    sessions = sessions_for(market, first, wanted.max(), closed)
    volume = pd.DataFrame({symbol: raw_volume(frame).loc[first:wanted.max()]
                           for symbol, frame in frames.items()}).reindex(sessions)
    return classify_volume(volume, market).reindex(wanted, fill_value=UNKNOWN)


def coverage(states, listed, market):
    low = int((states == LOW).sum())
    qualified = int((states == QUALIFIED).sum())
    return {"rule": RULE, "windowSessions": WINDOW, "minObservations": MIN_OBSERVATIONS,
            "minAverageShares": MIN_AVERAGE_SHARES[market], "excludedLow": low,
            "unknown": listed - low - qualified, "qualified": qualified,
            "coverageUniverse": listed - low}


def coverage_universe(snapshot, original):
    return snapshot.get("liquidity", {}).get("coverageUniverse", original)


def description(meta):
    return (f"按各資料日前 {meta['windowSessions']} 個交易日、至少 {meta['minObservations']} 筆有效量計算；"
            f"日均量門檻 {meta['minAverageShares']:,} 股。"
            f"已排除低量 {meta['excludedLow']:,} 檔；量不足以判定 {meta['unknown']:,} 檔不計入指標、但仍計為覆蓋缺口。")
