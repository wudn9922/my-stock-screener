"""No network: made-up monthly revenues, not an issuer's real numbers."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import build_conservative_pe as pe

BASELINE = dict(eps=8, basis="ttm", end="2026-09-30", annualEnd="2025-12-31", currency="TWD",
                shareBasis="tw-restated", adrRatio=None)


def month(name, revenue, prior=100, reported=True):
    return dict(month=name, reported=reported, revenue=revenue, priorYearRevenue=prior)


class MonthlyRevenue(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "monthly.json"

    def write(self, rows, unit="TWD"):
        self.path.write_text(json.dumps(dict(unit=unit, items={"1234.TW": {"rows": rows}})))

    def read(self, today=dt.date(2026, 3, 15)):
        return pe.monthly_revenue("1234.TW", today, self.path)

    def test_last_six_months_cross_the_year_and_add_up_this_year(self):
        self.write([month("2025-08", 500)] + [month(f"2025-{n}", 100 + int(n)) for n in ("09", "10", "11", "12")]
                   + [month("2026-01", 80), month("2026-02", 150), month("2026-03", None, reported=False)])
        self.assertEqual(self.read(), {
            "yoy": {"2026-02": "+50.0%", "2026-01": "-20.0%", "2025-12": "+12.0%", "2025-11": "+11.0%",
                    "2025-10": "+10.0%", "2025-09": "+9.0%"}, "threeMonthYoY": "+14.0%", "yearToDateYoY": "+15.0%"})

    def test_three_month_total_weights_actual_revenue_and_never_fills_a_gap(self):
        # 3-month sum = 390/300 - 1 = 30%; mean of monthly YoYs (100%, -10%, 120%) is not that figure.
        self.write([month("2025-12", 100, prior=50), month("2026-01", 180, prior=200),
                    month("2026-02", 110, prior=50)])
        self.assertEqual(self.read()["threeMonthYoY"], "+30.0%")
        self.write([month("2025-11", 100), month("2026-01", 180), month("2026-02", 110)])
        self.assertNotIn("threeMonthYoY", self.read())

    def test_gap_is_not_filled_and_leaves_out_the_total(self):
        self.write([month("2026-02", 150)])
        self.assertEqual(self.read(), {"yoy": {"2026-02": "+50.0%"}})

    def test_old_unusable_or_missing_data_is_left_out(self):
        self.assertIsNone(self.read())
        self.write([month("2025-12", 150)])
        self.assertIsNone(self.read())
        self.write([month("2026-01", 150), month("2026-02", 150, prior=0)])
        self.assertIsNone(self.read())
        self.write([month("2026-02", 150)], unit="USD")
        self.assertIsNone(self.read())

    def test_goes_to_the_prompt_as_context(self):
        self.write([month("2026-01", 80), month("2026-02", 150)])
        public = dict(symbol="1234.TW", market="TW", companyName="Example", baseline=BASELINE)
        news = [{"url": "https://news.google.com/rss/articles/x", "date": "2026-03-10", "title": "Example headline"}]
        now = dt.datetime(2026, 3, 15, tzinfo=dt.timezone.utc)
        with patch.object(pe, "MONTHLY_REVENUE", self.path), patch.object(pe, "now", return_value=now):
            prompt, _, _ = pe.build_prompt(public, news, None)
            us, _, _ = pe.build_prompt(public | dict(market="US"), news, None)
        self.assertIn("company.monthlyRevenue is the official monthly revenue", prompt)
        self.assertEqual(json.loads(prompt.split(" Input:\n")[1])["company"]["monthlyRevenue"]["yoy"]["2026-02"], "+50.0%")
        self.assertNotIn("monthlyRevenue", us)


if __name__ == "__main__":
    unittest.main()
