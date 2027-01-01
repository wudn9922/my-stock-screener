"""Annual SEC period stays authoritative even when its EPS cannot be published."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
import build_valuation_us as build
from atlas.scripts.us_annual_pe import out_of_range


def financial(fy=2025, income=200, eps=None, shares=100, **extra):
    return {"market": "US", "currency": "USD", "annual": {"end": [f"{fy}-12-31"], "fy": [fy],
            "src": ["sec"], "values": {"epsDiluted": [eps], "netIncome": [income], "dilutedShares": [shares]}},
            "split": {"adjusted": False, "events": []}, **extra}


def apply(doc, eps=3, year=2024, price=5.25, shares=100, symbol="TEST"):
    items = {symbol: {"epsAnnual": eps, "fiscalYear": year, "annualPeriodEnd": f"{year}-12-31", "asOf": "2027-01-01"}}
    before = deepcopy(doc)
    with TemporaryDirectory() as d:
        path = Path(d, symbol + ".json")
        path.write_text(json.dumps(doc))
        def replay():
            return build.apply_newer_annuals(items, {symbol: {"price": price, "marketCap": price * shares}}, d)
        replay()
        first = deepcopy(items)
        replay()
        assert first == items and json.loads(path.read_text()) == before
    return items[symbol]


class AnnualPeTests(unittest.TestCase):
    def test_wnw_latest_filed_year_loss_without_inventing_eps(self):
        doc = financial(income=-18_590_749, shares=None, foreignReporter=True,
                        split={"adjusted": False, "events": [["2025-04-01", .05], ["2026-04-06", .01]]})
        r = apply(doc, eps=161.4484, symbol="WNW")
        self.assertEqual((r['fiscalYear'], r['annualPeriodEnd'], r['epsAnnual'], r['annualAssessment']['status']),
                         (2025, '2025-12-31', None, 'loss'))
        carried = build.build_record(1, None, r, '2027-01-02', False)
        self.assertEqual(carried['annualAssessment'], r['annualAssessment'])
        self.assertNotIn('annualAssessment', build.build_record(1, (1, '2026-12-31'), r, '2027-01-02', True))

    def test_estimate_only_same_period_sec_diluted_shares_not_basic_or_class_shares(self):
        r = apply(financial())
        self.assertEqual((r['epsAnnual'], r['annualAssessment']['status']), (2, 'estimated'))
        for doc in (financial(shares=None), financial(currency='CAD'), financial(foreignReporter=True)):
            with self.subTest(doc=doc):
                r = apply(doc)
                self.assertEqual((r['fiscalYear'], r['epsAnnual'], r['annualAssessment']['status']), (2025, None, 'missing'))
        doc = financial()
        doc['annual']['fieldSrc'] = [{'dilutedShares':'yahoo'}]
        self.assertEqual(apply(doc)['annualAssessment']['status'], 'missing')
        doc = financial()
        doc['annual']['secFilingBasis'] = [{'reportedFields':['netIncome'], 'retainedFields':['dilutedShares']}]
        self.assertEqual(apply(doc)['annualAssessment']['status'], 'missing')

    def test_multiclass_history_prevents_guess_even_if_current_row_has_no_class_marker(self):
        doc = financial()
        doc['quarterly'] = {'epsClass':[{'epsDiluted':{'member':'ClassOfStock=CommonClassA'}}]}
        self.assertEqual(apply(doc)['annualAssessment']['status'], 'missing')

    def test_filed_reverse_split_once_with_proven_share_count_or_withhold(self):
        doc = financial(income=20, shares=100, eps=.2, split={"adjusted": False, "events": [["2026-04-01", .1]]})
        r = apply(doc, eps=.2, year=2025, shares=10, price=20)
        self.assertEqual((r['epsAnnual'], r['annualAssessment']['reason']), (2, 'split-adjusted'))
        for old, shares in ((.2, 60), (1.33, 10)):
            r = apply(doc, eps=old, year=2025, shares=shares, price=20)
            self.assertEqual((r['epsAnnual'], r['annualAssessment']['status']), (None, 'review'))

    def test_proven_carried_reverse_split_is_not_applied_twice(self):
        doc = financial(eps=-236.4, income=-344507000, shares=1457390,
                        split={'adjusted': True, 'events': [['2026-12-10', .025]], 'carried': '2026-12-10'})
        r = apply(doc, eps=-5.91, year=2025, price=10, shares=1457390)
        self.assertEqual((r['epsAnnual'], r['annualAssessment']['reason']), (-236.4, 'split-adjusted'))
        r = apply(doc, eps=-5.91, year=2025, price=1.77, shares=1457390)
        self.assertEqual((r['epsAnnual'], r['annualAssessment']['reason']), (None, 'range'))

    def test_cross_check_requires_reproducible_split_basis_not_just_marker(self):
        from scripts.statement_crosscheck import american
        doc = financial(income=20, shares=100, eps=.2, split={'adjusted': False, 'events': [['2026-04-01', .1]]})
        r = apply(doc, eps=.2, year=2025, shares=10, price=20)
        self.assertEqual(american(doc,r,200,20)['us-annual-eps'], (True, None))
        self.assertTrue(american(doc,{**r,'epsAnnual':999},200,20)['us-annual-eps'][1])

    def test_transition_is_not_a_full_year_and_filed_loss_precedes_an_implausible_magnitude(self):
        doc = financial(income=200, eps=2)
        doc['annual']['epsFiling'] = [{'form': '10-KT', 'start': '2025-07-01', 'end': '2025-12-31'}]
        self.assertEqual(apply(doc)['fiscalYear'], 2024)
        doc['annual']['epsFiling'][0]['form'] = '10-K'
        self.assertEqual(apply(doc)['fiscalYear'], 2024)
        r = apply(financial(income=-200_000, eps=-2_000), price=1)
        self.assertEqual((r['fiscalYear'], r['epsAnnual'], r['annualAssessment']['status']), (2025, None, 'loss'))
        malformed = financial(eps=2, split={'adjusted': True, 'events': [None]})
        self.assertEqual(apply(malformed, eps=3, year=2025)['annualAssessment']['status'], 'review')

    def test_week_ending_alias_and_aapl_like_agreement_unchanged(self):
        doc = financial(2026, income=898, eps=8.98, shares=100)
        doc['annual']['end'] = ['2026-09-30']
        doc['annual']['secEnd'] = ['2026-09-26']
        r = {'epsAnnual':8.98,'annualPeriodEnd':'2026-09-30','fiscalYear':2026}
        self.assertIsNone(build.us_annual_pe.review(r, {'price':220}, doc))
        self.assertEqual(apply(financial(2025, income=100, eps=1), eps=1, year=2025)['epsAnnual'], 1)

    def test_thresholds_do_not_label_genuine_small_losses(self):
        for eps, price, expected in ((2,1,False),(2.001,1,True),(-100,1,False),(-100.01,1,True),(-1,10,False),(2,None,False)):
            self.assertEqual(out_of_range(eps,price),expected)
        r = apply({}, eps=-14899.95, year=2025)
        self.assertEqual(r['annualAssessment']['reason'], 'range')
