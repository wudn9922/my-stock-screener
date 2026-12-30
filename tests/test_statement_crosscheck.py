"""Daily comparison of figures that must agree (scripts/statement_crosscheck.py). Offline; the companies' published figures."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import _test_paths  # noqa: F401
import check_data_freshness as health
import statement_crosscheck as cross

NOW = datetime(2026, 12, 22, 0, 35, tzinfo=timezone.utc)
QUARTERS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]


def document(market="US", income=4_000e6, parts=(1_000e6,) * 4, eps=4.0, shares=1_000e6, year="2025-12-31", **more):
    quarters = [year[:4] + end[4:] for end in QUARTERS]
    fiscal = int(year[:4])
    return {"version": 1, "market": market, "currency": "TWD" if market == "TW" else "USD",
            "annual": {"end": [year], "fy": [fiscal], "values": {"revenue": [10_000e6], "netIncome": [income], "epsDiluted": [eps]}},
            "quarterly": {"end": quarters, "fy": [fiscal] * 4, "fq": [1, 2, 3, 4], "values": {
                "revenue": [2_500e6] * 4, "netIncome": list(parts), "epsDiluted": [eps / 4] * 4, "dilutedShares": [shares] * 4}}, **more}


class CompareTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.report = Path(folder.name, "docs/report")
        self.stocks, self.valuation, self.official = {}, {"NONE": {}}, {"0000": {}}
        patched = mock.patch.object(cross.statements, "mops_rows", lambda _: self.official)
        patched.start()
        self.addCleanup(patched.stop)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def add(self, symbol, doc, cap=100_000e6, price=100.0, eps=None):
        self.stocks[symbol] = (doc, cap, price)
        if eps is not None:
            self.valuation[symbol] = {"epsAnnual": eps, "annualPeriodEnd": "2025-12-31"}

    def found(self):
        rows = {market: [[symbol, price, cap] for symbol, (doc, cap, price) in self.stocks.items() if doc["market"] == market]
                or [["NONE" + (".TW" if market == "TW" else ""), 1, 1]] for market in ("TW", "US")}
        self.write(self.report / "universe.json", {"fields": ["symbol", "close", "marketCap"], "markets": {
            market: {"scope": "full", "rows": part} for market, part in rows.items()}})
        for symbol, (doc, _, _) in self.stocks.items():
            self.write(self.report / "financials" / f"{symbol}.json", doc)
        self.write(self.report.parent / "atlas/valuation/us.json", {"items": self.valuation})
        self.write(self.report / "fundamentals/tw.json", {"source": {"official": True}})
        return cross.compare(self.report)

    def symbols(self, name):
        return [row[1] for row in sorted(self.found()[name][1])]

    def test_agreeing_figures_are_compared_and_not_listed(self):
        self.add("GOOD", document(), eps=4.0)
        self.add("2330.TW", document("TW"))
        self.official = {"2330": {"2025Q4": [10_000_000, 4.0, 4_000_000, 0]}}
        self.assertEqual({name: tuple(value) for name, value in self.found().items()}, {name: (1, []) for name in cross.CHECKS})

    def test_each_contradiction_is_found_by_its_own_check(self):
        self.add("ABNB", document(eps=4.03), eps=1.03)                                         # the other file's year
        self.add("TMC", document(income=-319.8e6, parts=(-79.95e6,) * 4, eps=0.83), eps=0.83)   # a loss shown as a profit
        self.add("FCX", document(income=4_152e6, parts=(793e6, 772e6, 1_247e6, 565e6)))
        self.add("SNDK", document(shares=154e6), cap=117_623_621_237, price=91.85)
        self.add("5439.TWO", document("TW", income=559.056e6, year="2024-12-31"))
        self.official = {"5439": {"2024Q4": [10_000_000, 3.51, 326_769, 0]}}
        found = self.found()
        self.assertEqual({name: [row[1] for row in rows] for name, (_, rows) in found.items()}, {
            "tw-official": ["5439.TWO"], "us-year": ["FCX"], "us-sign": ["TMC"], "us-annual-eps": ["ABNB"], "us-shares": ["SNDK"]})
        self.assertEqual(found["tw-official"][1][0][2], "2024 年淨利 5.59 億，官方 3.27 億")
        self.assertIn("8.32 倍", found["us-shares"][1][0][2])

    def test_what_cannot_be_compared_is_not_counted(self):
        self.add("TSM", document(foreignReporter=True), eps=0.1)
        self.add("CNY", {**document(), "currency": "CNY"}, eps=0.1)
        self.add("BLANK", {"version": 1, "market": "US", "currency": "USD"}, cap=None, price=None, eps=0.1)
        self.add("1101.TW", document("TW"))
        self.official = {"1101": {"2025Q4": [1, 1, 1, cross.tw.FLAG_OPENAPI]}}                   # preliminary figures
        self.assertEqual({name: tuple(value) for name, value in self.found().items()}, {name: (0, []) for name in cross.CHECKS})

    def test_an_ads_of_a_10k_filer_is_compared_per_ads(self):
        beone = document(income=286.933e6, parts=(71.73e6,) * 4, eps=0.19, shares=1_525e6)       # 1 ADS = 13 shares
        self.add("ONC", beone, cap=52_500e6, price=447.76, eps=2.47)
        self.add("OTHER", beone, cap=52_500e6, price=447.76, eps=2.47)
        found = self.found()
        self.assertEqual([[row[1] for row in found[name][1]] for name in ("us-annual-eps", "us-shares")], [["OTHER"], ["OTHER"]])

    def test_rounding_and_one_missing_quarter_are_no_difference(self):
        self.add("ROUND", document(income=4_001e6, eps=4.0), eps=4.04)
        gap = document(income=9_000e6)
        gap["quarterly"]["values"]["netIncome"][1] = None
        self.add("GAP", gap)
        found = self.found()
        self.assertEqual((found["us-year"][1], found["us-annual-eps"][1]), ([], []))

    def test_a_check_without_data_is_not_remembered_as_zero(self):
        self.add("ABNB", document(eps=4.03), eps=1.03)
        self.found()
        row = cross.check(self.report, NOW)["history"][-1]
        self.assertEqual((row.get("tw-official"), row["us-annual-eps"]), (None, 1))

    def test_a_damaged_input_is_reported_as_not_checked(self):
        with redirect_stdout(io.StringIO()) as log:
            result = cross.check(self.report, NOW, {"history": [{"date": "2026-12-21", "us-sign": 5}]})
        self.assertIsNone(result["checks"])
        self.assertEqual(result["history"], [{"date": "2026-12-21", "us-sign": 5}])
        self.assertIn("::warning::Statement cross-check failed", log.getvalue())

    def test_the_result_is_bounded_largest_first_with_one_row_a_day(self):
        for i in range(15):
            self.add(f"S{i}", document(eps=4.0), cap=100_000e6 + i, eps=1.0)
        self.found()
        result = None
        for hour in range(0, 24 * 40, 12):
            result = cross.check(self.report, NOW + timedelta(hours=hour), result)
        item = next(item for item in result["checks"] if item["id"] == "us-annual-eps")
        self.assertEqual((item["compared"], item["off"], [symbol for symbol, _ in item["largest"]]),
                         (15, 15, [f"S{i}" for i in range(14, 4, -1)]))
        days = [row["date"] for row in result["history"]]
        self.assertEqual((len(days), days), (cross.HISTORY_DAYS, sorted(set(days))))


class AlertTests(unittest.TestCase):
    def days(self, counts, previous=None):
        """The alert of each day, as the stored history carries it on."""
        rows, before, result = [], {}, []
        for i, count in enumerate(counts):
            today = (NOW + timedelta(days=i)).date()
            before = {"alert": cross.alert("us-sign", count, rows, before, today)}
            rows = [*rows, {"date": today.isoformat(), "us-sign": count}]
            result.append(before["alert"] and before["alert"]["since"][-2:])
        return result

    def test_a_level_or_a_slow_drift_is_no_alert(self):
        self.assertEqual(self.days([359, 359, 362, 350, 371, 355]), [None] * 6)
        self.assertEqual(self.days([4, 5, 6, 7, 8]), [None] * 5)

    def test_a_sudden_rise_is_shown_a_few_days_and_reported_as_one_event(self):
        self.assertEqual(self.days([20, 20, 40, 41, 40, 40, 40, 40]), [None, None, "24", "24", "24", None, None, None])

    def test_it_ends_when_the_count_falls_back_and_a_second_rise_is_new(self):
        self.assertEqual(self.days([20, 40, 21, 21, 40]), [None, "23", None, None, "26"])
        self.assertEqual(self.days([20, 40, 40, 40, 40, 80]), [None, "23", "23", "23", None, "27"])

    def test_the_watchdog_tells_about_a_rise_once_and_never_of_its_end(self):
        def status(alert):
            return {"statementCrossCheck": {"checks": [{"id": "us-sign", "label": "美股", "off": 40, "alert": alert}, {"id": "x", "alert": None}]}}
        rise = status({"since": "2026-12-24", "from": 20})
        issues = health.cross_check_issues(rise, None)
        self.assertEqual(list(issues), ["statement-check:us-sign:2026-12-24"])
        self.assertIn("從 20 檔變成 40 檔", issues["statement-check:us-sign:2026-12-24"])
        state, events = health.plan(None, issues, set(), NOW)
        self.assertEqual(len(events), 1)
        tomorrow = health.cross_check_issues(rise, state)
        self.assertEqual((tomorrow, health.plan(state, tomorrow, set(), NOW + timedelta(days=1))[1]), ({}, []))
        self.assertEqual(len(health.cross_check_issues(status({"since": "2026-12-30", "from": 40}), state)), 1)
        for broken in (None, {}, {"statementCrossCheck": {"checks": None}}, {"statementCrossCheck": 5}, status({"since": "soon"})):
            self.assertEqual(health.cross_check_issues(broken, deepcopy(state)), {})


if __name__ == "__main__":
    unittest.main()
