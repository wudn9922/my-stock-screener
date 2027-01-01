"""Local-only, issuer-indexed cash receipts for daily decision prices.

No fetching or archive writes. TW uses its official receipts. US prices use
private Yahoo factors only, with SEC retained for comparison.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from breakout_alert.cash_evidence_reader import ORIGIN, STOCK, parse_action
from breakout_alert.cash_dividend_basis import ONE, ZONE
from breakout_alert import us_cash, yahoo_cash
from scripts import us_decision_cache

DIR = Path(__file__).resolve().parents[1] / "docs/report/cash-decision"
TZ = ZoneInfo(ZONE["TWSE"])
PRICES = ("Open", "High", "Low", "Close")


def close_time(day):
    return datetime.combine(day, time(13, 30), TZ)


def _read(path, limit=16 * 1024 * 1024):
    if path.stat().st_size > limit:
        raise ValueError("oversized cash-evidence file")
    return json.loads(path.read_bytes())


class Ledger:
    def __init__(self):
        self.rows = defaultdict(lambda: defaultdict(list))
        self.history = defaultdict(dict)
        self.us = defaultdict(list)

    def observations(self, symbol, frame):
        rows = dict(self.rows.get(symbol, {}))
        if symbol in self.us:
            doc = dict(version=1, source=us_cash.SOURCE, receipts=self.us[symbol])
            for _, ex, at, factor, _, _ in us_cash.timeline(doc, symbol_only=symbol, frame=frame):
                rows.setdefault(ex, []).append((at, factor))
        return rows

    def decision_factors(self, symbol, frame):
        first, last = span(frame)
        if "Dividends" in frame:
            record = yahoo_cash.from_frame(frame)
        elif yahoo_cash.ATTR in frame.attrs:
            record = frame.attrs[yahoo_cash.ATTR]
        else:
            record = us_decision_cache.lookup(symbol)
        factors, pending = yahoo_cash.select(record, first, last)
        if symbol in self.us or symbol in self.rows:
            try:
                verified, _ = self.for_close(symbol, first, last, frame=frame)
                yahoo_cash.compare(symbol, factors, verified.items())
            except (ArithmeticError, AttributeError, KeyError, ValueError, TypeError, OSError, ImportError):
                print(f"US cash comparison unavailable: {symbol}")
        return factors, pending

    def historical(self, key, row):
        """11633 imports never impersonate the live two-source collection."""
        from scripts.tw_cash_decision import session_date, tpex_row

        session = date.fromisoformat(key)
        received = datetime.fromisoformat(row["knownAt"])
        if (row.get("version") != 1 or row["session"] != key or row["venue"] != "TPEX"
                or row["source"] != "data.gov.tw:11633" or received.utcoffset() is None
                or received < close_time(session)):
            raise ValueError("invalid 11633 history")
        for e in row["events"]:
            symbol, raw = e["symbol"], e["result"]
            published = datetime.fromisoformat(e["publishedAt"]) if e.get("publishedAt") else None
            if (not STOCK.fullmatch(symbol) or symbol != raw["代號"] + ".TWO"
                    or session_date(raw["除權息日期"]) != session or e["source"] != row["source"]
                    or session in self.history[symbol]
                    or published and (published.utcoffset() is None or published > received)):
                raise ValueError("invalid 11633 issuer, date or source")
            act = parse_action(e)
            factor = act.verified_factor("TPEX", act.before_session)
            if factor not in (None, ONE):
                if (not act.before_session or act.before_session >= session
                        or published and published < close_time(act.before_session)
                        or tpex_row(raw, act.before_session, origin=row["source"]) != act
                        or str(factor) != e.get("decisionFactor")):
                    factor = None
            if factor != ONE:
                self.history[symbol][session] = (received, published, factor)

    def add(self, symbol, day, at, factor):
        if not (STOCK.fullmatch(symbol) or us_cash.US_SYMBOL.fullmatch(symbol)) or at.utcoffset() is None:
            raise ValueError("invalid cash issuer or timestamp")
        if factor is not None and (not isinstance(factor, Decimal) or not factor.is_finite() or not 0 < factor <= 1):
            raise ValueError("invalid cash evidence factor")
        self.rows[symbol][day].append((at, factor))

    def receipt(self, key, row):
        session = date.fromisoformat(key)
        venue = row["venue"]
        if venue not in ORIGIN or row["session"] != key or row["source"] != ORIGIN[venue]:
            raise ValueError("invalid source/venue/session certificate")
        at = datetime.fromisoformat(row["knownAt"])
        if at.utcoffset() is None:
            raise ValueError("receipt requires a timezone")
        suffix = ".TW" if venue == "TWSE" else ".TWO"

        def issuer(symbol):
            if not STOCK.fullmatch(symbol) or not symbol.endswith(suffix):
                raise ValueError("cash evidence issuer/venue mismatch")
            return symbol

        for ex, symbol in row.get("announced", ()):
            effective = date.fromisoformat(ex)
            if effective <= session:
                raise ValueError("announcement is not an upcoming event")
            self.add(issuer(symbol), effective, at, None)
        grouped = defaultdict(list)
        for e in row["events"]:
            grouped[issuer(e["symbol"])].append(e)
        for symbol, matches in grouped.items():
            f = None
            if len(matches) == 1:
                try:
                    a = parse_action(matches[0])
                    f = a.verified_factor(venue, a.before_session) if a.source == ORIGIN[venue] and a.currency == "TWD" else None
                    # A dated pre-close and matching separately verified certificate
                    # are required. Rights-only entries are explicitly proved zero.
                    encoded = matches[0].get("decisionFactor")
                    if (f is None or encoded is None or Decimal(encoded) != f or
                            f != ONE and (not a.before_session or a.before_session >= session)):
                        f = None
                except (ArithmeticError, ValueError, TypeError, KeyError):
                    f = None
            self.add(symbol, session, at, f)
        for symbol in row.get("cleared", row.get("unchanged", ())):
            # A no-action record is relevant only to announced issuers. Do not
            # index every unchanged price or infer completeness from absence.
            issuer(symbol)
            if symbol not in grouped and session in self.rows.get(symbol, {}):
                self.add(symbol, session, at, ONE)

    @staticmethod
    def latest(rows, cutoff):
        known = [(t, f) for t, f in rows if t <= cutoff]
        if not known:
            return False, None
        stamp = max(t for t, _ in known)
        values = {f for t, f in known if t == stamp}
        return True, values.pop() if len(values) == 1 else None

    def for_close(self, symbol, first, last, frame=None):
        cutoff = close_time if STOCK.fullmatch(symbol) else us_cash.close
        confirmed, pending = {}, []
        for ex, rows in self.observations(symbol, frame).items():
            if first < ex <= last:
                known, factor = self.latest(rows, cutoff(last))
                if known and factor is None:
                    pending.append(ex)
                elif known and factor != ONE:
                    confirmed[ex] = factor
        # Only a subsequently observed close may use an imported result.
        # A live observation for that issuer/day always has priority.
        for ex, (received, _, factor) in self.history.get(symbol, {}).items():
            live = self.rows.get(symbol, {}).get(ex, ())
            if first < ex <= last and received <= close_time(last) and not self.latest(live, close_time(last))[0]:
                if factor is None:
                    pending.append(ex)
                else:
                    confirmed[ex] = factor
        return confirmed, sorted(pending)

    def as_traded(self, symbol, first, last, frame=None, pending=None):
        """Evidence available at EACH close, not the end of the backtest.

        A material correction *after* the ex session is a new information
        boundary. Don't recalculate already emitted signals or interpolate wins
        across it. Re-warm on the corrected scale for subsequent signals.
        """
        domestic = bool(STOCK.fullmatch(symbol))
        cutoff = close_time if domestic else us_cash.close
        confirmed, boundaries = {}, set()
        observations = self.observations(symbol, frame)
        # Historical signals can use demonstrably public results, never a
        # guessed timestamp. Later live revisions remain separate boundaries.
        for ex, (_, published, factor) in self.history.get(symbol, {}).items():
            live = observations.get(ex, ())
            if published and published <= close_time(ex) and not self.latest(live, close_time(ex))[0]:
                observations[ex] = [(published, factor), *live]
        for ex, rows in observations.items():
            # Every supplied bar is already post-event when ex <= first. A
            # late correction to that earlier event cannot invalidate or
            # rescale this price window.
            if not first < ex <= last:
                continue
            known, f = self.latest(rows, cutoff(ex))
            if first < ex:
                if known and f is None:
                    if domestic:
                        boundaries.add(ex)
                    elif pending is not None:
                        pending.add(ex)
                elif known and f != ONE:
                    confirmed[ex] = f
            for stamp in sorted({t for t, _ in rows if cutoff(ex) < t <= cutoff(last)}):
                # A late evening publication first affects the *next* day's
                # decision. Frame slicing resolves holidays and absent bars.
                local = stamp.astimezone(TZ if domestic else us_cash.NY)
                observed = local.date()
                if not domestic:
                    observed = us_cash.calendar().date_to_session(observed.isoformat(), direction="next").date()
                if stamp > cutoff(observed):
                    observed += timedelta(days=1)
                state, new = self.latest(rows, stamp)
                if (state, new) != (known, f) and first < observed <= last:
                    if domestic or (new is not None and f is not None and new != f):
                        boundaries.add(observed)
                    elif pending is not None and new is None:
                        pending.add(ex)
                known, f = state, new
        return confirmed, sorted(boundaries)


@lru_cache(maxsize=2)
def local_ledger(directory=DIR):
    """Immutable session history outlives the 800-day compact alert horizon."""
    directory = Path(directory)
    out = Ledger()
    seen = set()
    for path in sorted((directory / "tw").glob("????-??-??.json")):
        data = _read(path)
        if data.get("version") != 1 or data["session"] != path.stem:
            raise ValueError("cash history date mismatch")
        for row in data["observations"]:
            out.receipt(path.stem, row)
        seen.add(path.stem)
    recent = directory / "tw-recent.json"
    if recent.is_file():
        doc = _read(recent)
        if doc.get("version") != 1 or doc.get("scope") != "positive-evidence-only":
            raise ValueError("unknown cash evidence")
        for day, rows in sorted(doc["sessions"].items()):
            if day not in seen:
                for row in rows:
                    out.receipt(day, row)
    us = directory / "us.json"
    if us.is_file():
        try:
            doc = _read(us)
            list(us_cash.timeline(doc))
            for row in doc["receipts"]:
                out.us[row["symbol"]].append(row)
        except (ArithmeticError, AttributeError, ImportError, KeyError, OSError, TypeError, ValueError) as exc:
            print(f"::warning::US cash evidence unavailable ({type(exc).__name__})")
    for path in sorted((directory / "tw").glob("tpex-????-??-??.json")):
        out.historical(path.stem[5:], _read(path))
    return out


@lru_cache(maxsize=1)
def published_ledger():
    """An unreadable evidence file must not stop a whole market's report: fall back to price-only, loudly."""
    try:
        return local_ledger()
    except (ArithmeticError, AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        print(f"::warning::Cash-dividend evidence unreadable ({type(error).__name__}: {error}); using unadjusted prices")
        return Ledger()


def subject(symbol, market):
    pattern = {"TW": STOCK, "US": us_cash.US_SYMBOL}.get(str(market).upper())
    return isinstance(symbol, str) and pattern is not None and bool(pattern.fullmatch(symbol))


def scaled(frame, factors, *, forward):
    """Forward units: raw(t) / cumulative factor through t. No future event
    can change an earlier value. End-date units: ordinary backward analytical
    OHLC, expressed in the last actual session's currency. Never scale volume.
    """
    if not factors or frame.empty:
        return frame
    out = frame.copy()
    days = frame.index.values
    deltas = np.ones(len(days))
    for ex, f in sorted(factors.items()):
        i = int(np.searchsorted(days, np.datetime64(ex)))
        if 0 < i < len(days):
            deltas[i] *= float(f)
    curve = np.cumprod(deltas)
    mult = (1. / curve) if forward else (curve[-1] / curve)
    for k in PRICES:
        if k in out:
            out[k] = frame[k].to_numpy(dtype=float) * mult
    return out


def span(frame):
    return frame.index[0].date(), frame.index[-1].date()


def signal_frame(frame, symbol, market, ledger=None, *, pending=None):
    if not subject(symbol, market) or frame.empty:
        return frame, ()
    ledger = published_ledger() if ledger is None else ledger
    if not STOCK.fullmatch(symbol):
        fs, missing = ledger.decision_factors(symbol, frame)
        if pending is not None:
            pending.update(missing)
        # Causal forward units keep every historical prefix unchanged. Ratios
        # within each decision window are identical to backward-adjusted OHLC.
        return scaled(frame, fs, forward=True), ()
    fs, cuts = ledger.as_traded(symbol, *span(frame), frame=frame, pending=pending)
    return scaled(frame, fs, forward=True), tuple(pd.Timestamp(d) for d in cuts)


def metric_frame(frame, symbol, market, ledger=None):
    if not subject(symbol, market) or frame.empty:
        return frame, None
    ledger = published_ledger() if ledger is None else ledger
    if not STOCK.fullmatch(symbol):
        fs, missing = ledger.decision_factors(symbol, frame)
        # No action dates, amounts or factors in published report metadata.
        return scaled(frame, fs, forward=False), {
            "status": "除息未確認" if missing else "已核實現金除息",
            "relativeStrength": "price-vs-price",
        }
    fs, pending = ledger.for_close(symbol, *span(frame))
    info = None if not (fs or pending) else {
        "method": "verified-cash-only", "scope": "positive-evidence-only",
        "status": "除息未確認" if pending else "已核實現金除息",
        "effectiveSessions": sorted(d.isoformat() for d in fs),
        "unconfirmed": [d.isoformat() for d in pending],
        # ^TWII is a price index. Do not mix an adjusted numerator with a
        # price-only denominator, invent index dividends or adjust the index.
        "relativeStrength": "price-vs-price",
    }
    return scaled(frame, fs, forward=False), info
