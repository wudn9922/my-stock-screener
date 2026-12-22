"""TSMC's China revenue share read from the inline XBRL of its 20-F. No network."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import conservative_pe_tsmc_annual as m


def context(cid, start, end, member=None, dimension="ifrs-full:GeographicalAreasAxis"):
    segment = (f"<xbrli:segment><xbrldi:explicitMember dimension=\"{dimension}\">{member}</xbrldi:explicitMember>"
               "</xbrli:segment>") if member else ""
    return (f"<xbrli:context id=\"{cid}\"><xbrli:entity><xbrli:identifier scheme=\"http://www.sec.gov/CIK\">"
            f"0001046179</xbrli:identifier>{segment}</xbrli:entity><xbrli:period><xbrli:startDate>{start}"
            f"</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period></xbrli:context>")


def fact(cid, value, name="ifrs-full:Revenue", scale=6):
    return (f"<ix:nonFraction unitRef=\"twd\" contextRef=\"{cid}\" decimals=\"-5\" name=\"{name}\" "
            f"format=\"ixt:num-dot-decimal\" scale=\"{scale}\">{value}</ix:nonFraction>")


FILING = "<html><body><ix:header><ix:resources>" + "".join((
    context("t25", "2025-01-01", "2025-12-31"), context("c25", "2025-01-01", "2025-12-31", "country:CN"),
    context("tw25", "2025-01-01", "2025-12-31", "country:TW"), context("t24", "2024-01-01", "2024-12-31"),
    context("c24", "2024-01-01", "2024-12-31", "country:CN"), context("q4", "2025-10-01", "2025-12-31"),
)) + "</ix:resources></ix:header><table>" + "".join((
    fact("t25", "3,826,000.0"), fact("c25", "344,340.0"), fact("tw25", "300,000.0"),
    fact("t24", "2,894,307.7"), fact("c24", "318,373.8"), fact("q4", "1,046,000.0"),
)) + "</table></body></html>"

SUBMISSIONS = {"filings": {"recent": {
    "form": ["6-K", "20-F", "20-F"], "accessionNumber": ["0001046179-26-000726", "0001628280-26-025362",
                                                       "0001628280-25-011111"],
    "filingDate": ["2026-10-15", "2026-04-16", "2025-04-17"],
    "primaryDocument": ["a3q26e.htm", "tsm-20251231.htm", "tsm-20241231.htm"]}}}


class Http:
    def __init__(self, filing=FILING):
        self.urls, self.filing = [], filing

    def get(self, url):
        self.urls.append(url)
        return json.dumps(SUBMISSIONS).encode() if "submissions" in url else self.filing.encode()


class AnnualGeographyTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tsmc.json"

    def test_newest_year_china_share_is_kept_and_becomes_one_geography_row(self):
        http = Http()
        self.assertEqual(m.fetch(self.path, http=http), "kept")
        self.assertTrue(http.urls[1].endswith("/1046179/000162828026025362/tsm-20251231.htm"))
        self.assertEqual(m.fetch(self.path, http=http), "current")
        self.assertEqual(len(http.urls), 3)  # the filing is read once
        [row] = m.receipts({"symbol": "2330.TW"}, dt.date(2026, 12, 22), path=self.path)
        self.assertEqual((row["kind"], row["source"], row["number"], row["period"]),
                         ("geography", "official-filing", "9%", "2025-12-31"))
        self.assertAlmostEqual(row["cap"], 0.09)
        self.assertIn("China 9% of net revenue (NT$344,340.0 million of NT$3,826,000.0 million)", row["excerpt"])
        self.assertEqual(m.receipts({"symbol": "2308.TW"}, dt.date(2026, 12, 22), path=self.path), [])
        self.assertEqual(m.receipts({"symbol": "2330.TW"}, dt.date(2027, 7, 1), path=self.path), [])

    def test_china_member_names(self):
        for name in ("country:CN", "srt:ChinaMember", "tsm:MainlandChinaMember", "tsm:China"):
            self.assertTrue(m.china_member(name), name)
        for name in ("country:TW", "tsm:ChinaAndHongKongMember", "country:HK", "tsm:OtherAsiaMember"):
            self.assertFalse(m.china_member(name), name)

    def test_a_filing_without_the_table_keeps_nothing(self):
        self.assertEqual(m.fetch(self.path, http=Http("<html>no facts</html>")), "unchanged")
        self.assertFalse(self.path.exists())
        self.assertEqual(m.receipts({"symbol": "2330.TW"}, dt.date(2026, 12, 22), path=self.path), [])

    def test_an_outage_keeps_nothing(self):
        class Down:
            def get(self, url):
                raise OSError("down")
        self.assertEqual(m.fetch(self.path, http=Down()), "unchanged")


if __name__ == "__main__":
    unittest.main()
