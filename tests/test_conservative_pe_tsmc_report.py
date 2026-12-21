"""No network: a made-up results page and report text in the shape of TSMC's, not its real documents."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_tsmc_report as tsmc

H1, H2 = "a" * 40, "b" * 40
PAGE = f"""<a href="/english/encrypt/files/encrypt_file/reports/2026-07/{H1}/2Q26%20ManagementReport.pdf">2Q26</a>
<a href="/english/encrypt/files/encrypt_file/reports/2026-10/{H2}/3Q26%20Presentation.pdf">slides</a>
<a href="/english/encrypt/files/encrypt_file/reports/2026-10/{H2}/3Q26%20ManagementReport.pdf">report</a>"""
URL = f"https://investor.tsmc.com/english/encrypt/files/encrypt_file/reports/2026-10/{H2}/3Q26%20ManagementReport.pdf"
TEXT = """Quarterly Management Report
October 15, 2026
Net Revenue by Platform 3Q26 2Q26 3Q25
HPC 60% 58% 57%
Net Revenue by Geography 3Q26 2Q26 3Q25
North America 79% 78% 76%
Asia Pacific 10% 8% 9%
China 5% 6% 8%
Japan 3% 4% 4%
"""
TODAY = dt.date(2026, 12, 21)


class TsmcReport(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tsmc.json"

    def http(self, text=TEXT):
        pages = {tsmc.LIST_URL: PAGE.encode(), URL: b"%PDF-1.7 made up"}
        self.enterContext(patch.object(tsmc, "pdf_text", return_value=text))
        self.enterContext(patch.object(tsmc, "layout_text", return_value=""))
        return Mock(side_effect=lambda url: pages[url])

    def test_newest_report_and_china_row(self):
        self.assertEqual(tsmc.newest_report(PAGE), dict(quarter="2026Q3", url=URL))
        self.assertEqual(tsmc.parse(TEXT, "2026Q3"),
                         dict(date="2026-10-15", labels=["3Q26", "2Q26", "3Q25"], china=["5%", "6%", "8%"]))
        self.assertIsNone(tsmc.parse(TEXT, "2026Q2"))  # the PDF is not the listed quarter
        self.assertIsNone(tsmc.parse(TEXT.replace("China", "Greater region"), "2026Q3"))

    def test_fetch_reads_a_new_quarter_once_and_gives_one_geography_row(self):
        http = self.http()
        self.assertEqual(tsmc.fetch(self.path, http=http), "kept")
        self.assertEqual(tsmc.fetch(self.path, http=http), "current")
        self.assertEqual(http.call_count, 3)  # page, PDF, page
        [row] = tsmc.receipts({"symbol": "2330.TW"}, TODAY, path=self.path)
        self.assertEqual((row["kind"], row["source"], row["url"], row["date"], row["number"], row["cap"], row["period"]),
                         ("geography", "official-issuer-release", URL, "2026-10-15", "5%", .05, "2026Q3"))
        self.assertIn("China 5% of net revenue (2Q26 6%, 3Q25 8%)", row["excerpt"])
        self.assertEqual(tsmc.receipts({"symbol": "2308.TW"}, TODAY, path=self.path), [])
        self.assertEqual(tsmc.receipts({"symbol": "2330.TW"}, TODAY + dt.timedelta(days=60), path=self.path), [])

    def test_a_changed_report_or_an_outage_keeps_the_last_one(self):
        self.assertEqual(tsmc.fetch(self.path, http=self.http("no table here")), "unchanged")
        self.assertFalse(self.path.exists())
        self.assertEqual(tsmc.fetch(self.path, http=Mock(side_effect=OSError())), "unchanged")
        self.path.write_text(json.dumps({"version": 1, "quarter": "2026Q3", "url": "https://example.com/x.pdf",
                                         "date": "2026-10-15", "labels": ["a", "b", "c"], "china": ["5%"] * 3}))
        self.assertEqual(tsmc.receipts({"symbol": "2330.TW"}, TODAY, path=self.path), [])


if __name__ == "__main__":
    unittest.main()
