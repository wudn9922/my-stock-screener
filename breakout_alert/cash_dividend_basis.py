"""Point-in-time, cash-only analytical basis. No fetching, archive writes or signals.

Input schedules are immutable complete observations, not inferred from a price
drop. Snapshots and revisions are selected as they were known to the decision.
A missing source day is not a declaration that nobody went ex-dividend.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from math import prod
from zoneinfo import ZoneInfo

ONE = Decimal(1)
ZERO = Decimal(0)
ZONE = {"TWSE": "Asia/Taipei", "TPEX": "Asia/Taipei", "US": "America/New_York"}


def _number(v):
    return isinstance(v, Decimal) and v.is_finite()


def cash_factor(previous, amount):
    """Both values must be in the ex announcement's original share units."""
    if not (_number(previous) and _number(amount) and ZERO < amount < previous):
        return None
    return (previous - amount) / previous


def tw_tick(price, *, etf):
    if etf:
        return Decimal(".01" if price < 50 else ".05")
    for ceiling, tick in ((10, ".01"), (50, ".05"), (100, ".1"), (500, ".5"), (1000, "1")):
        if price < ceiling:
            return Decimal(tick)
    return Decimal(5)


@dataclass(frozen=True)
class CashAction:
    symbol: str
    # cash is the total *cash* per original share, not stock rights or consideration.
    amount: Decimal | None
    before: Decimal | None
    reference: Decimal | None
    before_session: date | None
    source: str
    # Identity and currency are proved by the caller before normalization.
    currency: str
    kind: str = "cash"  # cash, mixed, rights_only, pending
    free_shares: Decimal | None = None  # shares per pre-ex share
    rights_shares: Decimal | None = None
    subscription: Decimal | None = None
    # Only the actual reference-price field or the auction benchmark.
    # Unlike the full reference, the TW auction ignores cash subscription rights.
    reference_kind: str = "ex_reference"
    # Optional named, verified trading tick for the auction reference, never an
    # arbitrary epsilon. Non-TW-ordinary instruments need their own rule.
    tick: Decimal | None = None
    opening: Decimal | None = None
    total_value: Decimal | None = None

    def verified_factor(self, venue, previous_session):
        if self.kind == "rights_only":
            # Positive proof that no cash leg exists, not an empty vendor field.
            return ONE if self.amount == ZERO and self.source else None
        if self.kind not in ("cash", "mixed") or not self.source:
            return None
        if self.currency != ("USD" if venue == "US" else "TWD"):
            return None
        if previous_session is None or self.before_session != previous_session:
            # A substitute auction base after a suspension isn't a traded preclose.
            return None
        f = cash_factor(self.before, self.amount)
        if f is None or not _number(self.reference) or self.reference <= 0:
            return None
        cash_price = self.before - self.amount
        if self.kind == "mixed":
            if not all(_number(v) and v >= 0 for v in (self.free_shares, self.rights_shares, self.subscription)):
                return None
            if self.free_shares + self.rights_shares <= 0 or self.rights_shares and self.subscription <= 0:
                return None
            if self.reference_kind == "auction":
                reference = cash_price / (1 + self.free_shares)
            else:
                reference = (cash_price + self.rights_shares * self.subscription) / (
                    1 + self.free_shares + self.rights_shares)
        else:
            if any(v not in (None, ZERO) for v in (self.free_shares, self.rights_shares, self.subscription)):
                return None
            reference = cash_price
        if self.reference_kind == "auction":
            # The official opening benchmark is rounded. Exact ties require an
            # independently known rounding convention, otherwise fail closed.
            if not _number(self.tick) or self.tick <= 0 or self.reference % self.tick:
                return None
            agrees = abs(reference - self.reference) < self.tick / 2
        elif self.reference_kind == "tpex_result":
            if venue != "TPEX" or not self.symbol.endswith(".TWO"):
                return None
            etf = self.symbol.startswith("00")
            if self.before % tw_tick(self.before, etf=etf):
                return None
            # The calculated reference is NOT a quote on the trading grid.
            # A cent-rounded result needs separate six-decimal corroboration.
            agrees = self.reference == reference
            if self.total_value is not None:
                if not _number(self.total_value) or abs(self.before - reference - self.total_value) >= Decimal(".0000005"):
                    return None
                agrees |= self.reference % Decimal(".01") == 0 and abs(reference - self.reference) < Decimal(".005")
            if self.opening is not None:
                if not _number(self.opening) or self.opening <= 0:
                    return None
                auction = cash_price / (1 + (self.free_shares or ZERO))
                tick = tw_tick(auction, etf=etf)
                if self.opening % tick or abs(auction - self.opening) >= tick / 2:
                    return None
        elif self.reference_kind == "ex_reference":
            agrees = reference == self.reference
        else:
            agrees = False
        # Factor NEVER includes the share-capital treatment already in OHLC.
        return f if agrees else None


@dataclass(frozen=True)
class SessionBook:
    venue: str
    effective: date
    known_at: datetime
    # The source enumerated all actions for this venue AND session, after the
    # prior close. Historical snapshots or an empty/error response aren't proof.
    complete: bool
    events: tuple[CashAction, ...]
    unchanged: frozenset[str] = frozenset()
    # Earlier official notices may identify an upcoming date, never its settled basis.
    announced: tuple[tuple[date, str], ...] = ()


@dataclass(frozen=True)
class Basis:
    as_of: date
    start: date
    events: tuple[tuple[date, Decimal], ...]
    pending: tuple[date, ...]

    @property
    def downside_allowed(self):
        return not self.pending

    def factor(self, bar_session):
        if not self.start <= bar_session <= self.as_of:
            raise ValueError("bar outside the point-in-time decision interval")
        return prod((f for day, f in self.events if bar_session < day), start=ONE)

    def price(self, day, price):
        # Preserve the original numeric value and type on the identity path.
        f = self.factor(day)
        if price is None or f == ONE:
            return price
        return price * (f if isinstance(price, Decimal) else float(f))

    def bar(self, day, row):
        """New analytical OHLC; volume, corporate actions and other fields aren't scaled."""
        copy = row.copy()
        for key in ("Open", "High", "Low", "Close", "open", "high", "low", "close"):
            if key in row:
                copy[key] = self.price(day, row[key])
        return copy


def basis_for(symbol, venue, as_of, sessions, books, *, decision_session=None, index=False):
    """sessions comes from the exchange calendar, including a pre-lookback predecessor.

    Timestamp and exchange-local date are independent: an announcement of a
    future dividend doesn't alter today's prices. A later correction can alter
    a later decision but cannot rewrite what the earlier decision knew.
    """
    if as_of.utcoffset() is None:
        raise ValueError("as_of requires a timezone")
    zone = ZoneInfo(ZONE[venue])
    local_day = as_of.astimezone(zone).date()
    day = decision_session or local_day
    if day > local_day:
        raise ValueError("future decision session")
    days = tuple(d for d in sessions if d <= day)
    if not days or days[-1] != day or days != tuple(sorted(set(days))):
        raise ValueError("need ordered, unique trading sessions through this decision")
    if index or symbol.startswith("^"):
        return Basis(day, days[0], (), ())
    active = {}
    for book in books:
        if book.venue != venue or book.effective > day:
            continue
        if book.known_at.utcoffset() is None:
            raise ValueError("receipt requires a timezone")
        if book.known_at > as_of:
            continue
        latest = active.get(book.effective)
        if latest is None or book.known_at > latest[0]:
            active[book.effective] = (book.known_at, book)
        elif book.known_at == latest[0] and latest[1] != book:
            active[book.effective] = (book.known_at, None)
    verified, pending = [], []
    # The first session is the first input bar. A cash event on or before
    # that bar cannot change any price in this lookback.
    for previous, session in zip(days[:-1], days[1:], strict=True):
        lookup = active.get(session)
        book = lookup and lookup[1]
        # A preannouncement before the preceding regular close cannot prove a
        # final opening reference or say that the eventual roster was complete.
        # Conservative on US half-days: a later cutoff only withholds evidence.
        prior_end = datetime.combine(previous, time(16) if venue == "US" else time(13, 30), zone)
        if book is None or book.known_at < prior_end:
            pending.append(session)
            continue
        matches = [v for v in book.events if v.symbol == symbol]
        if not matches and (book.complete or symbol in book.unchanged):
            continue
        # A partial roster may certify a single issuer's explicit event, never
        # a non-event. Reject multiple same-day rows: they may be corrections
        # rather than additive distributions.
        if len(matches) != 1:
            pending.append(session)
            continue
        f = matches[0].verified_factor(venue, previous)
        if f is None:
            pending.append(session)
        elif f != ONE:
            verified.append((session, f))
    return Basis(day, days[0], tuple(verified), tuple(pending))
