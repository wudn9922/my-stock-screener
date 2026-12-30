"""Read-only repair of the recent daily sessions of report indices and US theme ETFs."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from scripts.kline_instruments import INDEX_METADATA, bucket, url_path
from scripts.market_sessions import verified_closures

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ["Open", "High", "Low", "Close", "Volume"]
CALENDARS = {
    "^TWII": "XTAI", "^TWOII": "XTAI",
    **dict.fromkeys(("^GSPC", "^DJI", "^IXIC", "^RUT", "^SOX"), "XNYS"),
    "^FCHI": "XPAR", "^FTSE": "XLON", "^GDAXI": "XETR", "^STOXX50E": "STOXX-Europe",
    "^N225": "XTKS", "^KS11": "XKRX", "^HSI": "XHKG", "000001.SS": "XSHG",
    "^AXJO": "XASX", "^GSPTSE": "XTSE", "^BSESN": "XBOM", "^BVSP": "BVMF",
}
WINDOW = 7
TOLERANCE = .001  # Same split basis/anchor tolerance as index_daily's archive-tail guard.
BAR = pd.Timedelta(minutes=5)
BAR_SHARE = .95         # of a full session's 5-minute bars, the first and the last one included
LAST_BAR = .005         # the last trade next to the official close: at most .12% apart over 20 sessions of 8 symbols


@lru_cache(maxsize=96)
def close_schedule(exchange, day):
    end = pd.Timestamp(day)
    start = end - pd.Timedelta(days=60)
    if exchange == "STOXX-Europe":
        # https://www.stoxx.com/res-dissemination ; SX5E calculation ends at 18:00 CET/CEST.
        # Neither Xetra nor Paris has exactly the index-provider calendar (e.g. May 1).
        from dateutil.easter import easter
        holidays = set()
        for year in range(start.year, end.year + 1):
            sunday = pd.Timestamp(easter(year))
            holidays.update([pd.Timestamp(year, 1, 1), sunday - pd.Timedelta(days=2),
                             sunday + pd.Timedelta(days=1), pd.Timestamp(year, 12, 25), pd.Timestamp(year, 12, 26)])
        days = pd.bdate_range(start, end).difference(holidays)
        return pd.Series((days + pd.Timedelta(hours=18)).tz_localize("Europe/Berlin").tz_convert("UTC"), index=days)
    return xcals.get_calendar(exchange, start=start, end=end).schedule["close"]


@lru_cache(maxsize=2)
def closures(exchange):
    return verified_closures("tw" if exchange == "XTAI" else "us") if exchange in ("XTAI", "XNYS") else {}


def completed_sessions(exchange, now, *, settle_minutes=0):
    ready = pd.Timestamp(now)
    if ready.tzinfo is None:
        raise ValueError("A timezone-aware report clock is required")
    ready = ready.tz_convert("UTC") - pd.Timedelta(minutes=settle_minutes)
    # UTC+14 allows tomorrow's Asian session label without admitting it before its close.
    times = close_schedule(exchange, (ready + pd.Timedelta(hours=14)).date())
    closed = times.loc[times <= ready].index
    return closed[~closed.strftime("%Y-%m-%d").isin(closures(exchange))][-WINDOW:]


def foreign_index_exchange(symbol):
    return (CALENDARS.get(symbol) if INDEX_METADATA.get(symbol, {}).get("bucket") == "global"
            and symbol not in ("000001.SS", "^AXJO") else None)  # Shanghai/Sydney have stricter native gates.


def completed_recent_frame(frame, sessions):
    return frame.loc[(frame.index < sessions[0]) | frame.index.isin(sessions)]


def prior_session(symbol, day):
    """Never substitute the preceding observation for the preceding exchange session."""
    exchange = CALENDARS.get(symbol)
    if not exchange:
        return None
    try:
        days = close_schedule(exchange, day).index
    except (ValueError, OverflowError):  # No exchange schedule: an unknown return, not a guessed weekday.
        return None
    prior = days[days < pd.Timestamp(day)]
    prior = prior[~prior.strftime("%Y-%m-%d").isin(closures(exchange))]
    return prior[-1].strftime("%Y-%m-%d") if len(prior) and pd.Timestamp(day) in days and day not in closures(exchange) else None


def bars(frame, symbol):
    """Keep original local daily labels and reject ambiguous or invalid observations."""
    import kline_integrity
    if not isinstance(frame, pd.DataFrame) or not set(FIELDS).issubset(frame):
        return pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([]))
    out = frame[FIELDS].copy()
    out.index = pd.DatetimeIndex(pd.to_datetime(out.index)).tz_localize(None).normalize()
    out = out.loc[~out.index.duplicated(keep=False)].sort_index().apply(pd.to_numeric, errors="coerce")
    return kline_integrity.usable_frame(out, symbol)


def alternate(symbol, sessions):
    import yfinance as yf
    return yf.Ticker(symbol).history(start=sessions[0].date().isoformat(),
                                     end=(sessions[-1] + pd.Timedelta(days=1)).date().isoformat(),
                                     interval="1d", auto_adjust=False, actions=False, timeout=15)


def intraday(symbol, missing, exchange, history=None):
    """Sessions Yahoo's daily chart leaves empty (2026-12-22, every US symbol), from its own 5-minute bars.

    Open, high and low are those of the bars; the close is the official one the chart states: its latest regular price
    when that is the session's, else the previous close of the next session's chart. The volume of the bars leaves out
    the auctions, so it stays unknown. A row before the first session has the chart's previous close, as the shared
    close repair() compares. New York only, where this was measured. For calculations, never for the archive.
    """
    if exchange != "XNYS":
        return pd.DataFrame(columns=FIELDS)
    if history is None:
        def history(day):
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            frame = ticker.history(start=day.date().isoformat(), end=(day + pd.Timedelta(days=1)).date().isoformat(),
                                   interval="5m", auto_adjust=False, actions=False, prepost=False, timeout=15)
            return frame, ticker.history_metadata or {}
    schedule = xcals.get_calendar(exchange, start=missing[0] - pd.Timedelta(days=15),
                                  end=missing[-1] + pd.Timedelta(days=15)).schedule
    rows = {}
    for day in missing:
        opened, closed = schedule.loc[day, "open"], schedule.loc[day, "close"]
        frame, meta = history(day)
        if frame.empty:
            continue
        at = pd.DatetimeIndex(frame.index).tz_convert("UTC")
        frame = frame.loc[(at >= opened) & (at < closed)].dropna(subset=FIELDS[:4])
        at = pd.DatetimeIndex(frame.index).tz_convert("UTC")
        if (len(frame) < BAR_SHARE * ((closed - opened) / BAR) or at[0] >= opened + BAR or at[-1] < closed - BAR):
            continue
        before = schedule.index[schedule.index < day][-1]
        if meta.get("chartPreviousClose"):
            rows.setdefault(before, [meta["chartPreviousClose"]] * 4 + [np.nan])
        stated = meta.get("regularMarketTime") or 0         # epoch seconds, or a Timestamp once yfinance has read it
        stated = stated if isinstance(stated, pd.Timestamp) else pd.Timestamp(stated, unit="s", tz="UTC")
        if closed <= stated < closed + pd.Timedelta(hours=4):
            close = meta.get("regularMarketPrice")
        else:
            following = schedule.index[schedule.index > day][0]
            close = history(following)[1].get("chartPreviousClose") if stated >= schedule.loc[following, "open"] else None
        if not close or abs(close / frame.Close.iloc[-1] - 1) > LAST_BAR:
            continue
        rows[day] = [frame.Open.iloc[0], max(frame.High.max(), close), min(frame.Low.min(), close), close, np.nan]
    return pd.DataFrame.from_dict(rows, orient="index", columns=FIELDS)


def local_sources(symbol, now, archive, data):
    from scripts.index_daily import read_verified_archive
    # A real index/ETF is required; never repair SPY with a constituent or ^GSPC proxy.
    for name, load in (
        ("kline-archive", lambda: read_verified_archive(archive, symbol, "1y", now)),
        ("daily-CSV", lambda: pd.read_csv(Path(data) / f"{symbol}.csv", index_col="Date")),
    ):
        try:
            yield name, load()
        except (KeyError, ValueError, OSError, IndexError, TypeError) as exc:
            print(f"{symbol} {name} unavailable: {type(exc).__name__}")


def repair(symbol, primary, now, *, exchange, fetch=None, local=None, minutes=None,
           archive=ROOT / ".cache/kline-archive", data=ROOT / "data", settle_minutes=0):
    """One alternate request with explicit inclusive/exclusive endpoints; local sources never written.

    Only fill missing sessions. Any disagreement on a recent shared close rejects that source,
    including split/dividend-basis or scale revisions. Require overlap for stitching; a bounded
    stand-alone alternate window cannot stand in for missing long primary history.
    """
    fetch = alternate if fetch is None else fetch
    local = local_sources if local is None else local
    minutes = intraday if minutes is None else minutes
    sessions = completed_sessions(exchange, now, settle_minutes=settle_minutes)
    out = bars(primary, symbol)
    out = completed_recent_frame(out, sessions)
    missing = sessions.difference(out.index)
    sources = []
    if not len(missing):
        return out, sources
    def candidates():
        try:
            yield "Yahoo history", fetch(symbol, sessions)
        except Exception as exc:  # Yahoo uses vendor-specific exception classes.
            print(f"{symbol} alternate history unavailable: {type(exc).__name__}")
        yield from local(symbol, now, archive, data)
        try:
            yield "Yahoo 5-minute bars", minutes(symbol, missing, exchange)
        except Exception as exc:
            print(f"{symbol} 5-minute bars unavailable: {type(exc).__name__}")
    print(f"{symbol} missing completed session(s): {', '.join(missing.strftime('%Y-%m-%d'))}")
    for name, raw in candidates():
        try:
            candidate = bars(raw, symbol)
        except (ValueError, TypeError, OverflowError) as exc:
            print(f"{symbol} rejecting invalid {name}: {type(exc).__name__}")
            continue
        # Do not splice when there is no common evidence. A digest-checked, standalone
        # archive can however replace an entirely absent history without mixing bases.
        if out.empty and name == "kline-archive" and len(candidate) >= 126:
            out = completed_recent_frame(candidate, sessions)
            if not out.empty:
                sources.append(name)
                break
        shared = sessions.intersection(out.index).intersection(candidate.index)
        fill = missing.intersection(candidate.index)
        if not len(fill) or not len(shared):
            continue
        ratios = candidate.loc[shared, "Close"] / out.loc[shared, "Close"]
        if not np.all(np.isfinite(ratios) & (abs(ratios - 1) <= TOLERANCE)):
            print(f"{symbol} rejecting {name}: overlapping closes disagree")
            continue
        out = pd.concat([out, candidate.loc[fill]]).sort_index()
        sources.append(name)
        print(f"{symbol} {name} supplied {', '.join(fill.strftime('%Y-%m-%d'))}")
        missing = sessions.difference(out.index)
        if not len(missing):
            break
    return out, sources


def sparse_patterns(now):
    """Exact read-only paths for the scheduled report, never clone all stock histories."""
    from scripts.themes_us import BENCHMARK, THEMES
    symbols = set(INDEX_METADATA) | {BENCHMARK} | {t["etf"] for t in THEMES if t.get("etf")}
    for symbol in sorted(symbols):
        yield f"/index/{url_path(symbol)}.json"
        for year in (now.year - 1, now.year):
            yield f"/{bucket(symbol)}/{symbol}/{year}.csv"


if __name__ == "__main__":
    print("\n".join(sparse_patterns(datetime.now(timezone.utc))))
