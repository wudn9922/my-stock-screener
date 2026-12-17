"""Same-run directory and classification fixtures; no SEC or Nasdaq request."""
import unittest

from scripts import universe_sources as src


class SPACRosterTest(unittest.TestCase):
    def test_match_current_symbol_and_issuer_and_keep_operating_company(self):
        nasdaq = (
            "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\n"
            "AESP|Atlas Opportunity I - Common Stock|Q|N|N|100|N|N\n"
            "APAC|Atlas Expanded Company - Common Stock|Q|N|N|100|N|N\n"
            "ARCL|Atlas Acquisition Corp - Common Stock|Q|N|N|100|N|N\n"
            "HVMC|New Clinical Company - Common Stock|Q|N|N|100|N|N\n"
            "File Creation Time: 1217202604:00|\n"
        )
        nyse = (
            "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
            "CCCT|Test Holdings - Common Stock|N|CCCT|N|100|N|CCCT\n"
            "File Creation Time: 1217202604:00|\n"
        )
        base = {"sector": "Finance", "marketCap": 100, "lastSale": 1.0}
        screener = {
            "AESP": base | {"name": "Atlas Opportunity I Common Stock", "industry": "Blank Checks"},
            "APAC": base | {"name": "Atlas Expanded Company", "sic": "6770"},
            "ARCL": base | {"name": "Atlas Acquisition Corp", "industry": "Regional Banks"},
            "HVMC": base | {"name": "Old Holder", "industry": "Blank Checks"},
            "CCCT": base | {"name": "Test Holdings", "industry": "Special Purpose Acquisition Companies"},
        }
        excluded = {}
        roster = src.parse_us_listed(nasdaq, nyse, excluded, current_screener=screener, today="2026-12-17")
        self.assertEqual(set(roster), {"ARCL", "HVMC"})
        self.assertEqual(excluded, {"spac-classification": 3})
        stale = src.parse_us_listed(nasdaq, nyse, current_screener=screener, today="2026-12-21")
        self.assertEqual(set(stale), {"AESP", "APAC", "HVMC", "CCCT"})

    def test_sic_must_be_explicit_not_guessed(self):
        data = src.parse_nasdaq_screener({"data": {"rows": [
            {"symbol": "ZZ", "name": "Test", "sicCode": 6770},
            {"symbol": "XY", "name": "Other", "sicCode": "possibly 6770"},
        ]}})
        self.assertEqual(data["ZZ"]["sic"], "6770")
        self.assertNotIn("sic", data["XY"])


if __name__ == "__main__":
    unittest.main()
