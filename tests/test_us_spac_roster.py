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

    def test_trust_price_and_sec_sic_separate_shells_from_merged_companies(self):
        """Published names, labels and closes of 2026-12-21, except PRE's price; SEC names are abbreviated as SEC does."""
        rows = [  # symbol, directory name, industry, last sale
            ("APXT", "Apex Treasury Corporation", "Blank Checks", 10.25),
            ("TWLV", "Twelve Seas Investment Company III", "Blank Checks", 10.16),
            ("LEGO", "Legato Merger Corp. IV", "Military/Government/Technical", 10.09),
            ("XTER", "Xterax Corporation II", "Blank Checks", 9.86),
            ("NTAQ", "KRAKacquisition Corp", "Blank Checks", 10.09),
            ("IRHO", "Iron Horse Acquisitions II Corp.", "Blank Checks", 10.16),
            ("HCMA", "HCM III Acquisition Corp.", "Hotels/Resorts", 10.42),
            ("BGR", "BlackRock Energy and Resources Trust", "Trusts Except Educational Religious and Charitable", 16.06),
            ("PRE", "Prenetics Global Limited", "Blank Checks", 9.9),  # merged; closed at 8.70, moved into the trust price band here
            ("RACC", "Research Alliance Corporation III", "Blank Checks", 8.93),
            ("TMS", "Teamshares Inc.", "Blank Checks", 2.99),
            ("XRPN", "Evernorth Holdings Inc.", "Investment Bankers/Brokers/Service", 7.22),
            ("NTRS", "Northern Trust Corporation", "Major Banks", 153.96),
        ]
        progress = {"issuers": {cik: sec_issuer(cik, name, sic, [symbol]) for cik, symbol, name, sic in (
            ("01", "APXT", "Apex Treasury Corp", 6770), ("02", "TWLV", "Twelve Seas Investment Co III/Cayman", 6770),
            ("03", "LEGO", "Legato Merger Corp. IV", 6770), ("04", "IRHO", "Iron Horse Acquisition II Corp.", 7389),
            ("05", "PRE", "Prenetics Global Ltd", 2834), ("06", "RACC", "Research Alliance Corp III", 2834),
            ("07", "TMS", "Teamshares Inc", 5900), ("08", "XRPN", "Armada Acquisition Corp. II", 6770),
            ("09", "BANK", "Teamshares Inc", 0))}}
        directory = (NASDAQ.splitlines()[0] + "\n"
                     + "".join(f"{symbol}|{name} - Common Stock|Q|N|N|100|N|N\n" for symbol, name, *_ in rows)
                     + "File Creation Time: 1217202604:00|\n")
        screener = {symbol: {"name": name, "industry": industry, "lastSale": price, "sector": "Finance", "marketCap": 100}
                    for symbol, name, industry, price in rows}
        operating = src.sec_operating_symbols(progress)
        self.assertEqual(operating, {"IRHO", "PRE", "RACC", "TMS"})

        def roster(**kwargs):
            return set(src.parse_us_listed(directory, "", today="2026-12-17", **kwargs))

        kept = {"PRE", "RACC", "TMS", "XRPN", "NTRS"}
        receipts = src.sec_blank_check_issuers(progress)
        self.assertEqual(roster(current_screener=screener, sec_blank_checks=receipts, sec_operating=operating), kept)
        # Without the SEC screen the "Blank Checks" label alone still adds no exclusion.
        self.assertEqual(roster(current_screener=screener), kept | {"APXT", "TWLV", "LEGO", "XTER"})

    def test_debt_trust_certificates_and_closed_end_funds_are_named_precisely(self):
        excluded = {
            "Comcast Holdings ZONES": "debt", "PPlus Tr GSC-2 Tr Ctf Fltg Rate": "debt",
            "Tennessee Valley Authority Common Stock": "debt",
            "Goldman Sachs Group Securities STRATS Trust for Goldman Sachs Group Securities, Series 2006-2": "debt",
            "MicroSectors FANG  Index 2X Leveraged ETNs due January 8, 2038": "etf",
            "BNY Mellon Strategic Municipals, Inc. Common Stock": "fund",
            "Gabelli Utility Trust (The) Common Stock": "fund", "Royce Global Trust, Inc. Common Stock": "fund",
            "Source Capital, Inc. Cmn Shs of BI": "fund", "ASA  Gold and Precious Metals Limited": "fund",
        }
        for name, reason in excluded.items():
            self.assertEqual(src.us_exclusion_reason(name), reason, name)
        for name in ("Northern Trust Corporation - Common Stock", "Washington Trust Bancorp, Inc. - Common Stock",
                     "Comcast Corporation - Class A Common Stock", "Strategy Inc - Class A Common Stock",
                     "Eaton Corporation, PLC Ordinary Shares", "Digital Realty Trust, Inc. Common Stock",
                     "Mesabi Trust Common Stock", "Sabine Royalty Trust Common Stock", "BlackRock, Inc. Common Stock",
                     "Barings BDC, Inc. Common Stock", "Main Street Capital Corporation Common Stock",
                     "Blue Owl Capital Corporation Common Stock", "GAMCO Investors, Inc. Common Stock",
                     "Capital Southwest Corporation - Common Stock", "Credit Acceptance Corporation - Common Stock"):
            self.assertIsNone(src.us_exclusion_reason(name), name)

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
