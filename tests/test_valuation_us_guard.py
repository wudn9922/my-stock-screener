"""US valuation must not silently shrink when the symbol directory or quote batches are partial."""
import json
import pathlib
import tempfile
import unittest
from datetime import date

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_valuation_us as valuation


class ShrinkGuardTests(unittest.TestCase):
    def test_losing_a_whole_exchange_keeps_the_previous_file(self):
        # 2026-11-02: otherlisted.txt was unavailable, 5,122 -> 3,059 records.
        previous = {f"S{i}": {} for i in range(5122)}
        with self.assertRaises(RuntimeError):
            valuation.check_shrink({f"S{i}": {} for i in range(3059)}, previous)

    def test_ordinary_churn_and_first_build_pass(self):
        previous = {f"S{i}": {} for i in range(5122)}
        valuation.check_shrink({f"S{i}": {} for i in range(5000)}, previous)
        valuation.check_shrink({f"S{i}": {} for i in range(3059)}, {})



def financials(ends, eps, currency="USD"):
    return {"currency": currency, "quarterly": {"end": ends, "values": {"epsDiluted": eps}}}


YEAR = ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


class UnsupportedTtmTests(unittest.TestCase):
    """Yahoo epsTrailingTwelveMonths of 2026-12-22 against the reported EPS."""

    def test_wrong_share_counts_are_not_supported(self):
        for symbol, eps, price, annual in (
                ("VWAV", 253005200.0, 1.22, -11.2), ("SMX", 6947172.0, 3.32, -15546000.0), ("CDT", 1816250.0, 1.35, -11778.9),
                ("DCX", 2025565.5, 0.56, -50.64), ("AEHL", 33711.36, 9.04, -62.78), ("BYND", 14.7, 7.52, -55.8001),
                ("CHSN", 29064.0, 2.85, 0.03), ("TSGB", 2610.28, 5.09, None), ("SPRC", 1241.2, 0.33, 98.07)):
            with self.subTest(symbol):
                self.assertFalse(valuation.ttm_supported(eps, price, annual, None))

    def test_low_pe_with_reported_earnings_stays(self):
        for symbol, eps, price, annual, quarters in (
                ("LE", 10.75, 7.21, 0.18, (10.7, True)), ("SCOR", 3.82, 2.85, 4.25, None), ("CTRM", 1.79, 1.28, 0.36, None),
                ("HUCK", 7.49, 3.02, -1.45, (7.95, False)), ("NAMM", 1.99, 0.56, 1.84, None),
                ("ordinary", 5.0, 100.0, -3.0, None), ("loss", -20.0, 3.0, 1.0, None), ("no price", 50.0, None, -1.0, None)):
            with self.subTest(symbol):
                self.assertTrue(valuation.ttm_supported(eps, price, annual, quarters))

    def test_four_reported_quarters_outrank_the_annual_figure(self):
        self.assertFalse(valuation.ttm_supported(10.0, 5.0, 8.0, (-4.0, True)))
        self.assertTrue(valuation.ttm_supported(10.0, 5.0, 8.0, (-4.0, False)))

    def test_trailing_quarters_read_one_year_in_usd(self):
        self.assertEqual(valuation.trailing_quarters(financials(["2025-09-30", *YEAR], [9.0, 1.0, 1.0, 1.0, 1.0])), (4.0, True))
        self.assertEqual(valuation.trailing_quarters(financials(YEAR, [1.0, None, 1.0, 1.0])), (3.0, False))
        for document in (None, financials([], []), financials(YEAR, [None] * 4), financials(YEAR, [1.0] * 4, "CNY")):
            self.assertIsNone(valuation.trailing_quarters(document))

    def test_records_stay_and_only_unsupported_figures_are_blank(self):
        items = {symbol: valuation.build_record(eps, (annual, "2025-12-31"), None, "2026-12-22", False)
                 for symbol, eps, annual in (("CDT", 1816250.0, -11778.9), ("SPRC", 1241.2, 98.07), ("LE", 10.75, 0.18))}
        quotes = {"CDT": {"price": 1.35}, "SPRC": {"price": 0.33}, "LE": {"price": 7.21}}
        with tempfile.TemporaryDirectory() as folder:
            (pathlib.Path(folder) / "LE.json").write_text(json.dumps(financials(YEAR, [0.1, 0.05, 10.56, 0.04])))
            self.assertEqual(valuation.drop_unsupported_ttm(items, quotes, folder), ["CDT", "SPRC"])
        self.assertEqual({s: (r["epsTtm"], r["epsAnnual"]) for s, r in items.items()},
                         {"CDT": (None, -11778.9), "SPRC": (None, None), "LE": (10.75, 0.18)})
        self.assertTrue(valuation.needs_annual({**items["SPRC"], "annualCheckedAt": "2026-12-15"}, date(2026, 12, 22)))


def annual_file(end, eps, income, previous="2025-10-31", **changes):
    return {"currency": "USD", "foreignReporter": False, "split": {"adjusted": False, "events": []}, "quality": {"issues": []},
            "annual": {"end": [previous, end], "fy": [int(previous[:4]), int(end[:4])], "src": ["sec", "sec"],
                       "values": {"epsDiluted": [1.0, eps], "netIncome": [1e6, income]}}, **changes}


class NewerAnnualTests(unittest.TestCase):
    """Yahoo's annual EPS of 2026-12-22 against the 10-K figures already in docs/report/financials."""

    AVGO = {"epsTtm": 9.31, "epsAnnual": 4.77, "fiscalYear": 2025, "annualPeriodEnd": "2025-10-31"}
    QUOTE = {"price": 399.79, "marketCap": 1912585000000.0}

    def avgo(self, **changes):
        return annual_file("2026-11-01", 9.31, 45466000000, **changes)

    def test_a_newer_complete_year_replaces_the_old_one(self):
        for symbol, old, known, price, shares, end, eps, income in (
                ("AVGO", 4.77, "2025-10-31", 399.79, 4784.0e6, "2026-11-01", 9.31, 45466e6),
                ("COST", 18.21, "2025-08-31", 1030.56, 443.8e6, "2026-08-30", 20.76, 9226e6),
                ("PEGA", 0.37, "2023-12-31", 27.24, 163.7e6, "2025-12-31", 2.13, 393.4e6),
                ("HPE", -0.04, "2025-10-31", 48.46, 1313.6e6, "2026-10-31", 3.07, 4433e6),
                ("ARWR", -0.01, "2025-09-30", 45.03, 141.4e6, "2026-09-30", -5.11, -724e6)):
            with self.subTest(symbol):
                record = {"epsAnnual": old, "annualPeriodEnd": known, "fiscalYear": int(known[:4])}
                self.assertEqual(valuation.newer_annual(record, {"price": price, "marketCap": shares * price},
                                                        annual_file(end, eps, income, known)), (eps, end, int(end[:4])))

    def test_an_unsure_figure_leaves_the_stored_one(self):
        newer = valuation.newer_annual
        self.assertIsNotNone(newer(self.AVGO, self.QUOTE, self.avgo()))
        yahoo, graded, blank = self.avgo(), self.avgo(), self.avgo()
        yahoo["annual"]["src"][-1] = "yahoo"
        graded["annual"]["epsQuality"] = [None, {"epsDiluted": "C"}]
        blank["annual"]["values"]["epsDiluted"][-1] = None
        for reason, document in (
                ("no file", None), ("currency", self.avgo(currency="TWD")), ("foreign issuer", self.avgo(foreignReporter=True)),
                ("foreign issue", self.avgo(quality={"issues": ["foreign-filer"]})), ("summed", self.avgo(quality={"issues": ["eps-annual-summed"]})),
                ("not SEC", yahoo), ("grade", graded),
                ("no EPS", blank), ("split since", self.avgo(split={"adjusted": False, "events": [["2026-12-01", 2]]}))):
            with self.subTest(reason):
                self.assertIsNone(newer(self.AVGO, self.QUOTE, document))
        for reason, record, quote in (
                ("ADR record", {**self.AVGO, "method": "net income / ADR count"}, self.QUOTE),
                ("same year", {**self.AVGO, "annualPeriodEnd": "2026-10-31"}, self.QUOTE),
                ("no older year (preferred shares: MNSBP)", {"epsAnnual": None}, self.QUOTE), ("no quote", self.AVGO, {})):
            with self.subTest(reason):
                self.assertIsNone(newer(record, quote, self.avgo()))

    def same_year(self, stated, eps, income, shares, quarters, now=None):
        document = annual_file("2025-12-31", eps, income, "2024-12-31")
        document["annual"]["values"]["dilutedShares"] = [shares, shares]
        document["quarterly"] = {"end": ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"], "values": {"epsDiluted": quarters}}
        return valuation.newer_annual({"epsAnnual": stated, "annualPeriodEnd": "2025-12-31", "fiscalYear": 2025},
                                      {"price": 100.0, "marketCap": 100.0 * (now or shares)}, document)

    def test_a_proven_figure_replaces_a_contradicting_one_of_the_same_year(self):
        for symbol, stated, eps, income, shares, quarters in (
                ("ABNB: one quarter as the year", 1.03, 4.03, 2511e6, 623e6, [0.24, 1.03, 2.21, 0.55]),
                ("DLR: a fourth, preferred dividends off", 0.895, 3.58, 1308.589e6, 347.81e6, [0.27, 2.94, 0.15, 0.22]),
                ("CARG", 3.51, 1.55, 155.903e6, 100.41e6, [0.37, 0.22, 0.45, 0.51])):
            with self.subTest(symbol):
                self.assertEqual(self.same_year(stated, eps, income, shares, quarters), (eps, "2025-12-31", 2025))

    def test_the_same_year_stays_without_proof(self):
        year = (4.03, 2511e6, 623e6, [0.24, 1.03, 2.21, 0.55])
        for reason, arguments, now in (
                ("agrees", (4.0, *year), None), ("a missing quarter", (1.03, *year[:3], [0.24, None, 2.21, 0.55]), None),
                ("quarters disagree", (1.03, *year[:3], [0.24, 1.03, 2.21, 1.55]), None),
                ("between the two (WSO)", (11.44, 12.25, 496.8e6, 37.9e6, [1.93, 4.52, 3.98, 1.82]), None),
                ("2-for-1 split since (SFBS)", (2.53, 5.06, 276.8e6, 54.7e6, [1.16, 1.12, 1.2, 1.58]), 109.3e6)):
            with self.subTest(reason):
                self.assertIsNone(self.same_year(*arguments, now=now))

    def test_eps_of_another_share_count_is_not_used(self):
        for symbol, price, shares, eps, income in (
                ("ITP after a reverse split", 2.41, 0.5e6, -1.68, -24.36e6), ("ZSQR", 2.79, 53.2e6, -2.81, -11.9e6),
                ("RUSHA before its 3-for-2 split", 66.0, 116.0e6, 3.27, 263.7e6)):
            with self.subTest(symbol):
                self.assertIsNone(valuation.newer_annual(
                    {"annualPeriodEnd": "2024-12-31"}, {"price": price, "marketCap": price * shares},
                    annual_file("2025-12-31", eps, income, "2024-12-31")))

    def test_grades_follow_the_growth_build(self):
        from build_growth import eps_usable
        for grade in (None, "A", "B", "C", "D", "Y"):
            document = self.avgo()
            document["annual"]["epsQuality"] = [None, {"epsDiluted": grade}]
            self.assertEqual(valuation.newer_annual(self.AVGO, self.QUOTE, document) is not None, eps_usable(grade, True, False))

    def test_the_value_keeps_its_source_and_follows_later_corrections(self):
        items, quotes = {"AVGO": dict(self.AVGO)}, {"AVGO": self.QUOTE}
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "AVGO.json"
            path.write_text(json.dumps(self.avgo()))
            self.assertEqual(valuation.apply_newer_annuals(items, quotes, folder), ["AVGO"])
            self.assertEqual(items["AVGO"], {"epsTtm": 9.31, "epsAnnual": 9.31, "fiscalYear": 2026,
                                             "annualPeriodEnd": "2026-11-01", "annualSource": "SEC（財報）"})
            again = valuation.build_record(9.31, None, items["AVGO"], "2026-12-23", False)
            self.assertEqual((again["epsAnnual"], again["annualSource"]), (9.31, "SEC（財報）"))
            document = self.avgo()
            document["annual"]["values"]["epsDiluted"][-1] = 9.3
            path.write_text(json.dumps(document))
            self.assertEqual(valuation.apply_newer_annuals({"AVGO": again}, quotes, folder), [])
            self.assertEqual(again["epsAnnual"], 9.3)
        self.assertNotIn("annualSource", valuation.build_record(9.31, (9.31, "2026-10-31"), again, "2026-12-24", True))


class SameYearFilingTests(unittest.TestCase):
    END = "2025-12-31"

    def filing(self, stated, filed, income, shares, recent, current, quarters=()):
        record = {"epsAnnual": stated, "annualPeriodEnd": self.END}
        quote = {"marketCap": current * 10, "price": 10, "currency": "USD"}
        document = annual_file(self.END, filed, income, "2024-12-31")
        document["annual"]["values"]["dilutedShares"] = [None, shares]
        document["quarterly"] = {
            "end": ["2025-03-31", "2025-06-30", "2025-09-30", self.END, "2026-09-30"],
            "values": {"epsDiluted": [*(quarters or [None] * 4), None], "dilutedShares": [None] * 4 + [recent]},
        }
        return record, quote, document

    def test_reported_diluted_eps_despite_different_income_or_quarter_sum(self):
        for symbol, stated, filed, income, shares, recent, current, quarters in (
                ("RPRX", 1.367, 1.78, 770947000, 564455000, 557001000, 574989695, [.55, .07, .67, .49]),
                ("BG", 4.219, 4.91, 816000000, 166466940, 194000000, 192142329, [1.48, 2.61, .84, .49]),
                ("WSO", 11.44, 12.25, 496994000, 37899859, 38558158, 41350091, [1.93, 4.52, 3.98, 1.82]),
                ("WSO-B", 11.44, 12.25, 496994000, 37899859, 38558158, 41350089, [1.93, 4.52, 3.98, 1.82]),
                ("VMRK", 2.6495, 2.94, 1120089000, 390411000, 773779120, 774798514, [.67, .5, .76, 1.01]),
                ("ATRO", .675, .81, 29359000, 36464000, 48531000, 43126707, [.26, .03, -.31, .78])):
            with self.subTest(symbol):
                args = self.filing(stated, filed, income, shares, recent, current, quarters)
                self.assertEqual(valuation.newer_annual(*args), (filed, self.END, 2025))

    def test_wrong_sign_even_if_shares_match(self):
        for symbol, filed, income, shares in (("DMRA", 3.98, -209839000, 1363005),
                                               ("DRIO", 10.12, -41714000, 3982956),
                                               ("PRPL", 12., -51414000, 4329800)):
            with self.subTest(symbol):
                args = self.filing(-filed, filed, income, shares, shares, shares)
                self.assertIsNone(valuation.newer_annual(*args))

    def test_same_year_guards(self):
        for field, value in (("epsClass", {"epsDiluted": {"proof": "cover"}}),  # PAGP
                             ("epsClass", {"epsDiluted": {"proof": "other-class"}}),  # METCB
                             ("shareBasisUnproven", 1), ("epsQuality", {"epsDiluted": "B"}),
                             ("fieldSrc", {"epsDiluted": "yahoo"}), ("fieldSrc", {"dilutedShares": "yahoo"})):
            with self.subTest(field=field, value=value):
                record, quote, doc = self.filing(1.1, 1, 100, 100, 100, 100)
                doc["annual"][field] = [None, value]
                doc["annual"]["values"]["epsBasic"] = [None, 1.2]
                self.assertIsNone(valuation.newer_annual(record, quote, doc))
        record, quote, doc = self.filing(1.1, 1, 100, 100, 100, 100)
        self.assertIsNotNone(valuation.newer_annual(record, quote, doc))
        self.assertIsNone(valuation.newer_annual(dict(record, method="net income / ADR count"), quote, doc))
        self.assertIsNone(valuation.newer_annual(record, dict(quote, currency="EUR"), doc))
        self.assertIsNone(valuation.newer_annual(record, quote, dict(doc, foreignReporter=True)))
        self.assertIsNone(valuation.newer_annual(dict(record, epsAnnual=1.05), quote, doc))
        self.assertIsNone(valuation.newer_annual(record, quote, dict(doc, currency="CAD")))

    def test_reverse_split_requires_direction_coverage_and_current_count(self):
        # CALC: 1-for-5 followed by issuance. SKIN: 1-for-20. Both are losses.
        for symbol, stated, filed, income, shares, recent, current, ratio in (
                ("CALC", -1.97, -9.85, -29562000, 3002264, 6909889, 6895148, .2),
                ("SKIN", -.16, -3.2, -9519000, 6789910, 6510178, 6542468, .05)):
            with self.subTest(symbol):
                record, quote, doc = self.filing(stated, filed, income, shares, recent, current)
                split = {"events": [["2026-08-31", ratio]], "adjusted": True, "carried": "2026-11-10"}
                self.assertIsNone(valuation.newer_annual(record, quote, doc))
                doc["split"] = split
                self.assertEqual(valuation.newer_annual(record, quote, doc), (filed, self.END, 2025))
                for change in ({"adjusted": False}, {"carried": "2026-08-30"}, {"events": [["2026-08-31", 1 / ratio]]},
                               {"events": [*split["events"], ["2026-12-01", .1]]}):
                    self.assertIsNone(valuation.newer_annual(record, quote, dict(doc, split=split | change)))
                self.assertIsNone(valuation.newer_annual(record, dict(quote, marketCap=10 * shares / ratio), doc))
                doc["quarterly"]["values"]["dilutedShares"][-1] = None
                self.assertIsNone(valuation.newer_annual(record, quote, doc))


if __name__ == "__main__":
    unittest.main()
