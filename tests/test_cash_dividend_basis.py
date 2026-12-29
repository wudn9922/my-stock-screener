"""Verified prices, public filings and the market calendar are fixtures, never live HTTP."""
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D
import unittest

from breakout_alert.cash_dividend_basis import CashAction, SessionBook, basis_for, cash_factor


def day(d):
    return date.fromisoformat(d)


def known(t):
    return datetime.fromisoformat(t)


class CashDecisionBasisTests(unittest.TestCase):
    sessions = tuple(map(day, ("2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30")))
    before, first, between, last = sessions
    now = known("2026-12-30T08:37:00+08:00")
    symbol = "1707.TW"

    def event(self, **kwargs):
        # 1707, 12/30: independent TWSE OGD forecast and opening-benchmark
        # sheets say TWD 1.90, traded preclose 78.70, official benchmark 76.80.
        x = CashAction(self.symbol, D("1.9"), D("78.70"), D("76.80"), self.between,
                       "TWSE-89748+11873", "TWD", reference_kind="auction", tick=D(".1"))
        return replace(x, **kwargs)

    def book(self, session, *events, at=None, complete=True, venue="TWSE"):
        return SessionBook(venue, session, self.now if at is None else at, complete, events)

    def basis(self, *events, now=None, index=False):
        return basis_for(self.symbol, "TWSE", now or self.now, self.sessions, events, index=index)

    def test_no_event_and_indices_are_exactly_unchanged(self):
        books = [self.book(d) for d in self.sessions[1:]]
        base = self.basis(*books)
        self.assertTrue(base.downside_allowed)
        row = {"Open": 100, "High": 102, "Low": 99, "Close": 101, "Volume": 14000, "Adj Close": 9}
        self.assertEqual(row, base.bar(self.before, row))
        self.assertIsInstance(base.bar(self.before, row)["Open"], int)
        self.assertEqual(self.basis(index=True).bar(self.before, row), row)
        self.assertTrue(self.basis(index=True).downside_allowed)

    def test_preopen_intraday_and_multiple_dividends(self):
        old = self.book(self.first, self.event(before_session=self.before, amount=D(2),
                        before=D(100), reference=D(98)), at=known("2026-12-28T08:50:00+08:00"))
        middle = self.book(self.between, at=known("2026-12-29T08:45:00+08:00"))
        today = self.book(self.last, self.event())
        base = self.basis(old, middle, today)
        first_f, last_f = D(".98"), D("76.8") / D("78.7")
        self.assertEqual(base.factor(self.before), first_f * last_f)
        self.assertEqual(base.factor(self.first), last_f)
        self.assertEqual(base.factor(self.last), 1)
        self.assertEqual(base, self.basis(old, middle, today, now=known("2026-12-30T10:00:00+08:00")))
        untouched = {"Open": D(100), "Close": D(88), "Volume": 992, "amount": 34}
        scaled = base.bar(self.before, untouched)
        self.assertEqual(scaled["Open"], 100 * first_f * last_f)
        self.assertEqual(scaled["Volume"], 992)
        self.assertEqual(scaled["amount"], 34)
        self.assertEqual(untouched["Open"], 100)
        # A real fall below the rebased line is not masked by the cash factor.
        self.assertTrue(base.downside_allowed)
        self.assertLess(70, base.price(self.between, 79))

    def test_effective_date_and_actual_receipt_are_independent_gates(self):
        early = self.book(self.last, self.event(), at=known("2026-12-29T16:02:00+08:00"))
        midday = known("2026-12-29T16:30:00+08:00")
        self.assertEqual(self.basis(early, now=midday).events, ())
        prior = [self.book(d) for d in self.sessions[1:-1]]
        late = self.book(self.last, self.event(), at=known("2026-12-30T10:20:00+08:00"))
        self.assertFalse(self.basis(*prior, late).downside_allowed)
        self.assertTrue(self.basis(*prior, late, now=known("2026-12-30T10:21:00+08:00")).downside_allowed)
        unknown = self.book(self.last, complete=False)
        self.assertIn(self.last, self.basis(*prior, unknown).pending)
        self.assertIn(self.last, self.basis(*prior, self.book(self.last,
                      at=known("2026-12-28T10:00:00+08:00"))).pending)

    def test_mixed_rights_cash_only_splits_already_in_archive(self):
        # 100 - 8 cash, 15% stock dividend and 5% rights subscribed at 86:
        # the FULL ex-reference is 80.25; the cash-only factor is .92, not .80.
        act = self.event(before=D(100), amount=D(8), kind="mixed", free_shares=D(".15"),
                         rights_shares=D(".05"), subscription=D(86), reference=D("80.25"),
                         reference_kind="ex_reference", tick=None)
        self.assertEqual(act.verified_factor("TWSE", self.between), D(".92"))
        auction = replace(act, reference=D(80), reference_kind="auction", tick=D(".1"))
        self.assertEqual(auction.verified_factor("TWSE", self.between), D(".92"))
        self.assertIsNone(replace(act, reference=D("80.10")).verified_factor("TWSE", self.between))
        self.assertEqual(replace(act, kind="rights_only", amount=D(0)).verified_factor("TWSE", self.between), 1)

    def test_suspension_invalid_special_cash_and_conflicts_fail_closed(self):
        valid = self.event()
        for item in (replace(valid, before_session=self.before), replace(valid, reference=D(76)),
                     replace(valid, amount=None), replace(valid, amount=D(100)),
                     replace(valid, currency="USD"), replace(valid, before=D("NaN")),
                     replace(valid, kind="capital_reduction")):
            self.assertIsNone(item.verified_factor("TWSE", self.between))
        self.assertIsNone(cash_factor(D(100), D("Infinity")))
        special = replace(valid, currency="USD", source="SEC-explicit-cash-and-ex-date", amount=D(30),
                          before=D(100), reference=D(70), reference_kind="ex_reference", tick=None)
        self.assertEqual(special.verified_factor("US", self.between), D(".7"))
        unexpected = self.book(self.last, valid, replace(valid, amount=D("1.91")))
        self.assertIn(self.last, self.basis(unexpected).pending)
        self.assertIn(self.last, self.basis(self.book(self.last, valid), self.book(self.last)).pending)

    def test_only_actual_knowledge_time_selects_revision_no_retroactive_rewrite(self):
        books = [self.book(d, at=known(str(d) + "T08:36:00+08:00")) for d in self.sessions[1:-1]]
        v1 = self.book(self.last, self.event())
        v2 = self.book(self.last, self.event(amount=D("2.0"), reference=D("76.70")),
                       at=known("2026-12-30T10:04:00+08:00"))
        self.assertEqual(self.basis(*books, v1, v2), self.basis(*books, v1))
        self.assertEqual(self.basis(*books, v1, v2, now=known("2026-12-30T10:04:01+08:00")).factor(self.between),
                         D("76.7") / D("78.7"))
        prior = self.basis(*books, v1, v2, now=known("2026-12-29T23:45:00+08:00"))
        self.assertEqual(prior.events, ())
        with self.assertRaises(ValueError):
            prior.factor(self.last)
