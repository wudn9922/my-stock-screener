"""Fiscal basis guards use owned reports and receipt-backed SEC dates, not Yahoo labels alone."""
from copy import deepcopy
import unittest

import _test_paths  # noqa: F401
from build_financials import assign_fiscal_labels
from us_fiscal_basis import authoritative_fy_end_month, select_statement_periods
from refresh_sec_eps_gaps import FIELDS, receipt_annual_end
from test_refresh_sec_eps_gaps import CIK, NOW
from unittest.mock import patch


def series(ends, years, quarters, src, eps, income, revenue):
    data = {"end": ends, "fy": years, "src": src,
            "values": {"epsDiluted": eps, "netIncome": income, "revenue": revenue}}
    if quarters:
        data["fq"] = quarters
    return data


class FiscalBasisTests(unittest.TestCase):
    def test_fiscal_id_selects_sec_dpz_and_pepsico_not_duplicate_or_ytd(self):
        for official, eps, incorrect in (("2026-09-06", 4.60, 12.80), ("2026-09-05", 2.23, 2.23)):
            with self.subTest(official=official):
                q = series([official, "2026-09-30"], [2026, 2026], [3, 3], ["sec", "yahoo"],
                           [eps, incorrect], [10, 10], [100, 100])
                doc = {"market": "US", "quarterly": q}
                before = deepcopy(doc)
                selected, rejected = select_statement_periods(doc, "quarterly")
                self.assertEqual(rejected, {"2026-09-30"})
                self.assertEqual(selected["end"], [official])
                self.assertEqual(selected["values"]["epsDiluted"], [eps])
                self.assertEqual(doc, before)

    def test_fedex_duplicate_off_calendar_with_fiscal_may_anchor_fails_closed(self):
        annual = series(["2025-05-31", "2026-05-31"], [2025, 2026], None, ["sec", "sec"],
                        [16.81, 18.55], [4, 4], [90, 94])
        q = series(["2026-05-31", "2026-06-30", "2026-09-30"], [2026, 2027, 2027], [4, 1, 1],
                   ["sec", "yahoo", "yahoo"], [6.64, 25.28, 1.21], [10, None, 4], [90, None, 33])
        selected, rejected = select_statement_periods({"market": "US", "annual": annual, "quarterly": q}, "quarterly")
        self.assertEqual(selected["end"], ["2026-05-31"])
        self.assertEqual(rejected, {"2026-06-30", "2026-09-30"})
        q["end"][-1] = "2026-08-31"
        selected, _ = select_statement_periods({"market": "US", "annual": annual, "quarterly": q}, "quarterly")
        self.assertEqual(selected["end"], ["2026-05-31", "2026-08-31"])

    def test_foreign_annual_eps_only_labels_need_documented_annual_month(self):
        annual = series(["2024-03-31", "2025-03-31", "2025-06-30", "2025-09-30", "2026-03-31"],
                        [2024, 2025, 2025, 2025, 2026], None, ["sec", "sec", "yahoo", "yahoo", "yahoo"],
                        [1, 2, 3, 4, 5], [10, 11, None, None, 14], [20, 21, None, None, 24])
        selected, rejected = select_statement_periods({"market": "US", "annual": annual}, "annual")
        self.assertEqual(selected["values"]["epsDiluted"], [1, 2, 5])
        self.assertEqual(rejected, {"2025-06-30", "2025-09-30"})

    def test_aapl_annual_end_is_only_attached_when_entire_displayed_basis_agrees(self):
        ends = ["2025-09-27", "2026-09-30"]
        doc = {"market": "US", "annual": {"end": ends, "fy": [2025, 2026], "src": ["sec", "yahoo"],
                                           "values": {k: [2, i + 2] for i, k in enumerate(FIELDS)}}}
        before = deepcopy(doc)
        sec = {"2026-09-26": {"end": "2026-09-26", "values": {k: i + 2 for i, k in enumerate(FIELDS)}}}
        receipt = {"cik": CIK, "form": "10-K", "accession": "0000320193-26-000026",
                   "start": "2025-09-28", "end": "2026-09-26", "filed": "2026-11-04"}
        with patch("refresh_sec_eps_gaps.evidence", return_value=receipt) as proof:
            self.assertTrue(receipt_annual_end(doc, sec, object(), {}, NOW))
        self.assertEqual(doc["annual"]["end"], ends)
        selected, _ = select_statement_periods(doc, "annual")
        self.assertEqual(selected["end"], [ends[0], "2026-09-26"])
        self.assertEqual(selected["values"], before["annual"]["values"])
        proof.assert_called_once()
        kept = {**before, "annual": {**deepcopy(before["annual"]), "epsFiling": [None, {"accession": "gap fill"}]}}      # TEL
        with patch("refresh_sec_eps_gaps.evidence", return_value=receipt):
            self.assertTrue(receipt_annual_end(kept, sec, object(), {}, NOW))
        self.assertEqual((kept["annual"]["secEnd"][-1], kept["annual"]["epsFiling"][-1]), ("2026-09-26", {"accession": "gap fill"}))
        before["annual"]["values"]["revenue"][-1] = 100
        with patch("refresh_sec_eps_gaps.evidence", side_effect=AssertionError("basis disagrees")):
            self.assertFalse(receipt_annual_end(before, sec, object(), {}, NOW))

    def test_annual_anchor_uses_verified_latest_regime_and_calendar_fy(self):
        annual = [{"end": "2022-12-31", "src": "sec"}, {"end": "2023-12-31", "src": "sec"},
                  {"end": "2024-12-31", "src": "sec"},
                  {"end": "2026-05-31", "src": "sec"}, {"end": "2026-09-30", "src": "yahoo"}]
        quarterly = [{"end": "2026-08-31", "src": "yahoo"}]
        self.assertEqual(authoritative_fy_end_month(annual), 5)
        assign_fiscal_labels(annual, quarterly, prefer_sec=True)
        self.assertEqual((quarterly[0]["fy"], quarterly[0]["fq"]), (2027, 1))

    def test_receipted_quarter_rejects_ytd_duration_even_without_duplicate(self):
        q = series(["2026-09-06"], [2026], [3], ["sec"], [12.8], [4], [10])
        q["epsFiling"] = [{"start": "2025-12-28"}]
        selected, rejected = select_statement_periods({"market": "US", "quarterly": q}, "quarterly")
        self.assertEqual(selected["end"], [])
        self.assertEqual(rejected, {"2026-09-06"})
