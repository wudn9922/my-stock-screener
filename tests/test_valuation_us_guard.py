"""US valuation must not silently shrink when the symbol directory or quote batches are partial."""
import json
import pathlib
import tempfile
import unittest
from datetime import date

ROOT = pathlib.Path(__file__).resolve().parents[1]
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


if __name__ == "__main__":
    unittest.main()
