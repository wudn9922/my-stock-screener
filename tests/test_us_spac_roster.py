"""Same-run directory, SEC SIC receipts and classification fixtures; no SEC or Nasdaq request."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
import build_universe_full as bu
from scripts import universe_sources as src


def sec_issuer(cik, name, sic, tickers):
    return {"screening": "excluded_sic_6770" if sic == 6770 else "operating_candidate",
            "screeningEvidence": {"cik": cik, "entityName": name, "sic": sic, "submissionsTickers": tickers,
                                  "basis": "SEC submissions.sic == 6770"}}


SEC_SCREEN = {"issuers": {
    "0000000001": sec_issuer("0000000001", "Atlas Opportunity I", 6770, ["AESP", "AESP-WT"]),
    "0000000002": sec_issuer("0000000002", "Atlas Expanded Company /DE/", 6770, ["APAC"]),
    "0000000003": sec_issuer("0000000003", "Atlas Acquisition Corp", 6022, ["ARCL"]),
    "0000000004": sec_issuer("0000000004", "Old Holder", 6770, ["HVMC"]),
    "0000000005": sec_issuer("0000000005", "Test Holdings (Cayman Islands)", 6770, ["CCCT"]),
    "0000000006": sec_issuer("0000000006", "Merged Operating Inc.", 6770, ["MOPS"]),
    # Two SEC issuers claim the same ticker with different SIC: ambiguous, no receipt.
    "0000000007": sec_issuer("0000000007", "Twin Holdings", 6770, ["TWIN"]),
    "0000000008": sec_issuer("0000000008", "Twin Holdings", 2834, ["TWIN"]),
    # Mismatched CIK inside the receipt is not SEC evidence for this issuer.
    "0000000009": sec_issuer("0000000010", "Forged Holdings", 6770, ["FRGD"]),
}}

NASDAQ = (
    "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\n"
    "AESP|Atlas Opportunity I - Common Stock|Q|N|N|100|N|N\n"
    "APAC|Atlas Expanded Company - Common Stock|Q|N|N|100|N|N\n"
    "ARCL|Atlas Acquisition Corp - Common Stock|Q|N|N|100|N|N\n"
    "HVMC|New Clinical Company - Common Stock|Q|N|N|100|N|N\n"
    "MOPS|Merged Operating Inc. - Common Stock|Q|N|N|100|N|N\n"
    "TWIN|Twin Holdings - Common Stock|Q|N|N|100|N|N\n"
    "FRGD|Forged Holdings - Common Stock|Q|N|N|100|N|N\n"
    "NOSC|Nasdaq Label Only - Common Stock|Q|N|N|100|N|N\n"
    "File Creation Time: 1217202604:00|\n"
)
NYSE = (
    "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
    "CCCT|Test Holdings - Common Stock|N|CCCT|N|100|N|CCCT\n"
    "File Creation Time: 1217202604:00|\n"
)
BASE = {"sector": "Finance", "marketCap": 100, "lastSale": 1.0}
SCREENER = {
    "AESP": BASE | {"name": "Atlas Opportunity I Common Stock", "industry": "Blank Checks"},
    "APAC": BASE | {"name": "Atlas Expanded Company", "industry": ""},
    "ARCL": BASE | {"name": "Atlas Acquisition Corp", "industry": "Regional Banks"},
    "HVMC": BASE | {"name": "Old Holder", "industry": "Blank Checks"},
    "CCCT": BASE | {"name": "Test Holdings", "industry": "Special Purpose Acquisition Companies"},
    # SEC receipt predates a merger: this run's screener shows an operating industry.
    "MOPS": BASE | {"name": "Merged Operating Inc.", "industry": "Industrial Machinery/Components"},
    "TWIN": BASE | {"name": "Twin Holdings", "industry": "Blank Checks"},
    "FRGD": BASE | {"name": "Forged Holdings", "industry": "Blank Checks"},
    # A Nasdaq label without an SEC SIC receipt is not enough to add an exclusion.
    "NOSC": BASE | {"name": "Nasdaq Label Only", "industry": "Blank Checks"},
}


class SPACRosterTest(unittest.TestCase):
    def test_sec_sic_receipts_are_unambiguous_and_from_the_same_cik(self):
        receipts = src.sec_blank_check_issuers(SEC_SCREEN)
        self.assertEqual(receipts["APAC"], {"cik": "0000000002", "name": "Atlas Expanded Company"})
        self.assertEqual(receipts["CCCT"]["name"], "Test Holdings")
        self.assertNotIn("ARCL", receipts)
        self.assertNotIn("TWIN", receipts)
        self.assertNotIn("FRGD", receipts)
        self.assertNotIn("AESP-WT", receipts)  # warrant suffixes never become common-stock keys
        self.assertEqual(src.sec_blank_check_issuers({"issuers": []}), {})
        self.assertEqual(src.sec_blank_check_issuers(None), {})

    def test_sec_sic_6770_same_issuer_excludes_and_operating_company_stays(self):
        receipts = src.sec_blank_check_issuers(SEC_SCREEN)
        excluded = {}
        roster = src.parse_us_listed(NASDAQ, NYSE, excluded, current_screener=SCREENER, today="2026-12-17",
                                     sec_blank_checks=receipts)
        self.assertEqual(set(roster), {"ARCL", "HVMC", "MOPS", "TWIN", "FRGD", "NOSC"})
        self.assertEqual(excluded, {"spac-classification": 3})

    def test_without_sec_receipts_a_listing_label_adds_no_exclusion(self):
        roster = src.parse_us_listed(NASDAQ, NYSE, current_screener=SCREENER, today="2026-12-17")
        self.assertEqual(set(roster), {"AESP", "APAC", "ARCL", "HVMC", "MOPS", "TWIN", "FRGD", "NOSC", "CCCT"})

    def test_stale_directory_ignores_classification(self):
        receipts = src.sec_blank_check_issuers(SEC_SCREEN)
        stale = src.parse_us_listed(NASDAQ, NYSE, current_screener=SCREENER, today="2026-12-21",
                                    sec_blank_checks=receipts)
        # Name rules only: "Atlas Acquisition Corp" stays excluded as before.
        self.assertEqual(set(stale), {"AESP", "APAC", "HVMC", "MOPS", "TWIN", "FRGD", "NOSC", "CCCT"})

    def test_sec_receipt_loader_fails_open_to_no_new_exclusion(self):
        logs = []
        with TemporaryDirectory() as tmp:
            self.assertEqual(bu.load_sec_blank_checks(tmp, logs.append), {})
            target = Path(tmp) / bu.SEC_ISSUER_SCREEN
            target.parent.mkdir(parents=True)
            target.write_text("{broken", encoding="utf-8")
            self.assertEqual(bu.load_sec_blank_checks(tmp, logs.append), {})
            target.write_text(json.dumps(SEC_SCREEN), encoding="utf-8")
            self.assertIn("APAC", bu.load_sec_blank_checks(tmp, logs.append))
        self.assertEqual(bu.load_sec_blank_checks(None, logs.append), {})


if __name__ == "__main__":
    unittest.main()
