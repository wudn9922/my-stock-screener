from dataclasses import replace
from unittest import TestCase

from scripts.us_dividend_archive import CashEvent, normalized_witness, verified_append


class DividendProof(TestCase):
    def setUp(self):
        self.a, self.b, self.c = '2026-12-02', '2026-12-03', '2026-12-04'
        self.old = [(day, 100, 110, 90, 100, 500) for day in (self.a, self.b)]
        self.new = [(day, 99, 108.9, 89.1, 99, 500) for day in (self.a, self.b)]
        self.new.append((self.c, 99, 105, 95, 103, 555))
        self.proof = {self.b: self.old[-1], self.c: self.new[-1]}
        self.event = CashEvent('ABC', 'USD', self.c, '1.00')

    def run_proof(self, **opts):
        args = dict(symbol='ABC', retained=self.old, source=self.new, event=self.event,
                    independent=self.proof, sessions=[self.c])
        return verified_append(**(args | opts))

    def test_append_only_no_archive_price_rewrite(self):
        copy = list(self.old)
        self.assertEqual(self.run_proof(), (self.new[-1],))
        self.assertEqual(self.old, copy)

    def test_missing_wrong_date_symbol_currency_amount_rejected(self):
        for change in ({'currency': 'CAD'}, {'symbol': 'DEF'}, {'ex_date': self.b},
                       {'amount': '1.01'}, {'amount': '-1'}, {'amount': 'NaN'}):
            with self.subTest(change=change):
                self.assertIsNone(self.run_proof(event=replace(self.event, **change)))
        self.assertIsNone(self.run_proof(event=None))

    def test_bad_overlapping_ohlcv_or_independent_tail_rejected(self):
        for i in range(1, 6):
            first = list(self.new[0])
            first[i] += 1
            with self.subTest(column=i):
                self.assertIsNone(self.run_proof(source=[tuple(first), *self.new[1:]]))
        self.assertIsNone(self.run_proof(independent={}))
        self.assertIsNone(self.run_proof(independent={**self.proof, self.c: self.old[-1]}))
        self.assertIsNone(self.run_proof(source=self.new[1:]))
        self.assertIsNone(self.run_proof(sessions=[self.c, '2026-12-07']))


    def test_malformed_independent_feed_is_not_rounded_or_a_job_error(self):
        raw = dict(Open=10, High=11, Low=9, Close=10, Volume=500)
        self.assertIsNotNone(normalized_witness(self.c, raw, tuple))
        for bad in [dict(Volume="500.1"), dict(High=None), dict(Open="NaN"), dict(Volume=None)]:
            with self.subTest(bad=bad):
                self.assertIsNone(normalized_witness(self.c, raw | bad, tuple))

    def test_tolerance_is_bounded_on_price_volume_and_date(self):
        for bad in [(self.c, 99, 105, 95, 104, 555), (self.c, 99, 105, 95, 103, 400),
                    (self.c, 99, 105, 95, 103, 0)]:
            with self.subTest(bad=bad):
                self.assertIsNone(self.run_proof(independent={**self.proof, self.c: bad}))

    def test_half_day_settlement_cutoff_shared_by_expected_and_accepted_bars(self):
        from datetime import date, datetime
        import kline_integrity
        from scripts import universe_cache
        from scripts.us_dividend_archive import completed_sessions
        for minute, expected in [(29, False), (30, True)]:
            now = datetime.fromisoformat(f"2026-11-27T18:{minute}:00+00:00")
            self.assertEqual(kline_integrity.session_complete("2026-11-27", "KMB", now), expected)
            self.assertEqual(universe_cache.session_done("2026-11-27", "US", now), expected)
            self.assertEqual(completed_sessions(date(2026, 11, 25), now), ["2026-11-27"] if expected else [])
