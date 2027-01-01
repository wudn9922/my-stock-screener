"""Read one anonymous, market-wide official cash-evidence file; never send monitored symbols.

A known positive with missing/mismatching cash or reference is different from
an unrelated issuer absent in a partial file. The latter retains the legacy
calculation without any claim of comprehensive dividend coverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from http.client import HTTPException
import json
import re
import threading
import time
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from breakout_alert.cash_dividend_basis import Basis, CashAction, ONE
from breakout_alert import us_cash

RECENT = "https://raw.githubusercontent.com/wudn9922/my-stock-screener/generated/docs/report/cash-decision/tw-recent.json"
LIMIT = 8 * 1024 * 1024
STOCK = re.compile(r"[0-9]{4,6}[A-Z]?\.(TW|TWO)")
ORIGIN = {"TWSE":"data.gov.tw:89748+11873", "TPEX":"data.gov.tw:11634+11633"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_bundle(*, us=False):
    # No ticker, account, private data, auth or arbitrary URL. Do not probe
    # alternate hosts on refusal and keep this reader independent from the Yahoo feed.
    with build_opener(NoRedirect()).open(Request(RECENT.replace("tw-recent.json", "us.json") if us else RECENT), timeout=2) as r:
        b = r.read(LIMIT + 1)
        if not b or len(b) > LIMIT:
            raise ValueError("unexpected cash evidence size")
        return json.loads(b)


@lru_cache(maxsize=2000)
def tw_previous(day):
    from breakout_alert.market_clock import get_exchange_calendar
    try:
        return get_exchange_calendar("XTAI").previous_session(day.isoformat()).date()
    except (KeyError, ValueError):
        return None


@dataclass(frozen=True)
class SymbolEvidence:
    basis: Basis
    today_cash: Decimal | None
    coverage: str

    @property
    def today_pending(self):
        return self.basis.as_of in self.basis.pending

    def on(self, start):
        events = [(d, f) for d, f in self.basis.events if start < d]
        missing = [d.isoformat() for d in self.basis.pending if start < d]
        # Use actual effective dates/factors, not a fetch timestamp, as basis identity.
        # A new receipt with the same contents must not reset the stored direction.
        return {"tag": "|".join(f"{d}:{f}" for d, f in events), "pending": missing,
                "todayPending": self.today_pending, "coverage": self.coverage}


def parse_action(item):
    def dec(k):
        s = item.get(k)
        return None if s is None else Decimal(s)

    prev = item.get("before_session")
    return CashAction(item["symbol"], dec("amount"), dec("before"), dec("reference"),
                      date.fromisoformat(prev) if prev else None, item["source"], item["currency"],
                      kind=item["kind"], free_shares=dec("free_shares"), rights_shares=dec("rights_shares"),
                      subscription=dec("subscription"), reference_kind=item.get("reference_kind","ex_reference"),
                      tick=dec("tick"), opening=dec("opening"), total_value=dec("total_value"))


def evidence(doc, ticker, now, first, previous):
    venue = "TPEX" if ticker.endswith(".TWO") else "TWSE"
    session = now.astimezone(ZoneInfo("Asia/Taipei")).date()
    origin = ORIGIN[venue]
    if (not isinstance(doc, dict) or doc.get("version") != 1 or doc.get("scope") != "positive-evidence-only"
            or not isinstance(doc.get("sessions"), dict)):
        raise ValueError("cash evidence unavailable")
    factors, pending, today = [], [], None
    latest = doc.get("through")
    hinted = set()
    for k, rows in doc["sessions"].items():
        if k > session.isoformat():
            continue
        for row in rows:
            if row["venue"] != venue or row["source"] != origin:
                continue
            known = datetime.fromisoformat(row["knownAt"])
            if known.utcoffset() is None:
                raise ValueError("undated public observation")
            if known <= now:
                hinted.update(date.fromisoformat(v) for v, sym in row.get("announced", ())
                              if sym == ticker and first.isoformat() <= v <= session.isoformat())
    today_observed = False
    for k, rows in sorted(doc["sessions"].items()):
        d = date.fromisoformat(k)
        if not first <= d <= session:
            continue  # never apply a future action even if already announced
        matches, last_time, ambiguous = None, None, False
        cleared_at = None
        for row in rows:
            if row["venue"] != venue:
                continue
            known = datetime.fromisoformat(row["knownAt"])
            if known.utcoffset() is None or row["session"] != k or row["source"] != origin:
                raise ValueError("invalid official receipt")
            if known > now:
                continue
            if ticker in row.get("cleared", ()):
                cleared_at = known if cleared_at is None else max(cleared_at, known)
            if d == session and not row["unavailable"]:
                today_observed = True
            events = [e for e in row["events"] if e["symbol"] == ticker]
            if not events:
                # Missing from a partial response is not a withdrawal.
                continue
            if last_time is not None and last_time == known and matches != events:
                ambiguous = True
            elif last_time is None or last_time < known:
                last_time, matches, ambiguous = known, events, False
        if cleared_at is not None and (last_time is None or cleared_at > last_time):
            hinted.discard(d)
            continue
        if matches is None:
            continue
        hinted.discard(d)
        if len(matches) != 1 or ambiguous:
            pending.append(d)
            continue
        try:
            act = parse_action(matches[0])
            if act.source != origin:
                raise ValueError("unmatched source")
            prev = previous(d)
            f = act.verified_factor(venue, prev) if prev is not None else None
        except (ArithmeticError, KeyError, TypeError, ValueError):
            f = None
        if f is None:
            pending.append(d)
        elif f != 1:
            factors.append((d, f))
            if d == session:
                today = act.amount
    pending = sorted(set(pending) | hinted)
    return SymbolEvidence(Basis(session, first, tuple(factors), tuple(pending)), today,
                          "positive-evidence-only" if latest == session.isoformat() and today_observed
                          else "source-unconfirmed")


def validate_candidate(doc, prior=None):
    """Validate once per refresh; a malformed/retrograde publication cannot erase cached positives."""
    if (not isinstance(doc, dict) or doc.get("version") != 1
            or doc.get("scope") != "positive-evidence-only" or not isinstance(doc.get("sessions"), dict)):
        raise ValueError("invalid public cash evidence")
    through = date.fromisoformat(doc["through"])
    if through.isoformat() != doc["through"] or prior is not None and doc["through"] < prior["through"]:
        raise ValueError("invalid or retrograde coverage date")
    for key, rows in doc["sessions"].items():
        if date.fromisoformat(key).isoformat() != key or key > doc["through"] or not isinstance(rows, list):
            raise ValueError("invalid cash session")
        for r in rows:
            venue = r["venue"]
            if (venue not in ORIGIN or r.get("source") != ORIGIN[venue] or r.get("session") != key
                    or datetime.fromisoformat(r["knownAt"]).utcoffset() is None
                    or not isinstance(r.get("unavailable"), list) or not isinstance(r.get("events"), list)):
                raise ValueError("invalid cash session receipt")
            suffix = ".TW" if venue == "TWSE" else ".TWO"
            tickers = [e["symbol"] for e in r["events"]]
            tickers.extend(r.get("cleared", ()))
            for effective, sym in r.get("announced", ()):
                if date.fromisoformat(effective).isoformat() != effective or effective <= key:
                    raise ValueError("invalid cash announcement date")
                tickers.append(sym)
            if any(not isinstance(s, str) or not STOCK.fullmatch(s) or not s.endswith(suffix) for s in tickers):
                raise ValueError("invalid cash issuer")
        if prior is not None and key in prior["sessions"]:
            old = prior["sessions"][key]
            if rows[:len(old)] != old:
                raise ValueError("prior cash evidence was removed or rewritten")
    if prior is not None:
        for d in prior["sessions"]:
            if (through - date.fromisoformat(d)).days <= 800 and d not in doc["sessions"]:
                raise ValueError("active cash evidence day disappeared")
    return doc


def _issuer_row(relevant, base, symbol):
    if symbol not in relevant:
        relevant[symbol] = {**base,"events":[],"announced":[],"cleared":[]}
    return relevant[symbol]


class IssuerIndex:
    """Index the market tape once, not once per holding per minute.

    Only a ticker's positive receipts and that day's venue availability are
    needed. The decision code still evaluates original timestamps including
    historical revisions; no later observation replaces a prior one.
    """
    def __init__(self, doc):
        self.header = {k:doc[k] for k in ("version","scope","through")}
        self.issuers, self.venues = {}, {}
        for day, rows in doc["sessions"].items():
            for row in rows:
                base = {k:row[k] for k in ("venue","source","session","knownAt","unavailable")}
                self.venues.setdefault((day, row["venue"]), []).append({**base, "events":[]})
                relevant = {}
                for event in row["events"]:
                    _issuer_row(relevant, base, event["symbol"])["events"].append(event)
                for ex, symbol in row.get("announced", ()):
                    _issuer_row(relevant, base, symbol)["announced"].append((ex, symbol))
                for symbol in row.get("cleared", ()):
                    _issuer_row(relevant, base, symbol)["cleared"].append(symbol)
                for symbol, only in relevant.items():
                    self.issuers.setdefault(symbol, {}).setdefault(day, []).append(only)

    def view(self, ticker, session):
        k = session.isoformat()
        venue = "TPEX" if ticker.endswith(".TWO") else "TWSE"
        rows = self.issuers.get(ticker, {}).copy()
        health = self.venues.get((k, venue))
        if health:
            rows[k] = [*rows.get(k, ()), *health]
        return {**self.header,"sessions":rows}


class PublicCashReader:
    """One cached public market read per process, independent of number of stocks/rules."""
    def __init__(self, *, fetch=read_bundle, clock=time.monotonic, previous=tw_previous, fetch_us=None):
        self.fetch, self.clock, self.previous = fetch, clock, previous
        self.doc, self.index, self.after = None, None, 0.0
        self.lock = threading.Lock()
        self.fetch_us = fetch_us or (lambda: read_bundle(us=True))
        self.us_doc, self.us_index, self.us_after = None, {}, 0.0

    def read_us(self, ticker, now, first, *, frame=None):
        """SEC cross-check only. No per-symbol requests or evidence of zero from silence."""
        if not us_cash.US_SYMBOL.fullmatch(ticker):
            return None
        session = now.astimezone(us_cash.NY).date()
        with self.lock:
            t = self.clock()
            if t >= self.us_after:
                self.us_after = t + 300
                try:
                    doc = self.fetch_us()
                    if self.us_doc:
                        old = self.us_doc["receipts"]
                        if doc["receipts"][:len(old)] != old:
                            raise ValueError("SEC receipt history changed")
                    list(us_cash.timeline(doc))
                    index = {}
                    for row in doc["receipts"]:
                        index.setdefault(row["symbol"], []).append(row)
                    self.us_doc, self.us_index = doc, index
                except (ArithmeticError, OSError, HTTPException, ValueError, TypeError, AttributeError, KeyError):
                    pass
            rows = self.us_index.get(ticker, ())
        if not rows:
            return None
        evidence_doc = dict(version=1, source=us_cash.SOURCE, receipts=rows)
        timeline = us_cash.timeline(evidence_doc, symbol_only=ticker, frame=frame, through=session)
        latest = {ex: (f, amount) for _, ex, at, f, amount, _ in timeline if at <= now and first < ex <= session}
        if not latest:
            return None
        events = tuple(sorted((ex, f) for ex, (f, _) in latest.items() if f and f != ONE))
        pending = tuple(sorted(ex for ex, (f, _) in latest.items() if f is None))
        today = latest.get(session)
        return SymbolEvidence(Basis(session, first, events, pending),
                              today[1] if today and today[0] else None, "positive-evidence-only")

    def read(self, ticker, now, first=None):
        if not STOCK.fullmatch(ticker):
            return None  # US, indexes and unsupported instruments: untouched
        session = now.astimezone(ZoneInfo("Asia/Taipei")).date()
        first = first or session
        with self.lock:
            t = self.clock()
            if (self.doc is None and self.after == 0) or t >= self.after:
                self.after = t + 300
                try:
                    candidate = self.fetch()
                    # Do not replace previously good data with an error page or an older publication.
                    validate_candidate(candidate, self.doc)
                    index = IssuerIndex(candidate)
                    self.doc, self.index = candidate, index
                except (OSError, HTTPException, ValueError, TypeError, AttributeError, KeyError):
                    # Last good from earlier days remains useful, but never certifies
                    # that today's calendar is available.
                    pass
            index = self.index
        if index is not None:
            try:
                return evidence(index.view(ticker, session), ticker, now, first, self.previous)
            except (ValueError, KeyError, TypeError, InvalidOperation):
                pass
        return SymbolEvidence(Basis(session, first, (), ()), None, "source-unconfirmed")


PUBLIC_CASH = PublicCashReader()
