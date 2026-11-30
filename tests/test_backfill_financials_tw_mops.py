"""Offline checks for the bounded MOPS income statement backfill."""

from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_fundamentals_tw import FakeHttp, fixture, tw

import backfill_financials_tw_mops as backfill
import build_financials as fin
import build_financials_tw_finmind as fm


def report():
    return {
        "version": 1, "symbol": "8101.TW", "market": "TW", "currency": "TWD",
        "annual": {"end": ["2016-12-31", "2018-12-31"], "fy": [2016, 2018],
                   "src": ["finmind", "finmind"], "values": {"totalAssets": [900, 950], "revenue": [7, None]}},
        "quarterly": {"end": [], "fy": [], "fq": [], "values": {}},
        "quality": {"issues": ["financial-sector-format"]},
        "sourceCorrections": [{"period": "annual", "end": "2016-12-31", "field": "revenue", "new": 7}],
    }


class ParseTest(unittest.TestCase):
    def test_all_formats_and_failed_company_count(self):
        page = backfill.parse_income_page(fixture("mops_t163sb04_sii.html"), 0)
        self.assertEqual(page["companies"], 9)
        self.assertEqual(page["unparsed"], 1)
        self.assertEqual(page["formats"], {"一般業": 3, "銀行業": 1, "金控業": 1, "證券業": 1, "保險業": 1, "異業": 1})
        self.assertEqual(page["entries"]["2330"]["costOfRevenue"][0], 500000000)
        self.assertEqual(page["entries"]["2801"]["revenue"][0], 10000000)
        self.assertEqual(page["entries"]["2801"]["taxProvision"][0], 700000)

    def test_rejected_and_truncated_pages_are_transport_failures(self):
        for name in ("mops_blocked.html", "mops_t163sb04_truncated.html"):
            with self.assertRaises(tw.MopsTransportError):
                backfill.parse_income_page(fixture(name), 0)


class MergeTest(unittest.TestCase):
    def test_half_year_missing_whole_year_and_original_corrections(self):
        pages = {
            ("2016Q2", "sii"): {"8101": {"revenue": [100, "營業收入"]}},
            ("2016Q4", "sii"): {"8101": {"revenue": [300, "營業收入"], "netIncome": [9, "母公司"]}},
            ("2017Q4", "rotc"): {"8101": {"revenue": [400, "營業收入"], "netIncome": [11, "母公司"]}},
            ("2018Q1", "sii"): {"8101": {"revenue": [100, "營業收入"], "netIncome": [7, "母公司"]}},
            ("2018Q2", "sii"): {"8101": {"revenue": [300, "淨收益"], "netIncome": [11, "母公司"]}},
        }
        proposed = backfill.publishable_periods(pages)["8101"]
        current = report()
        original = deepcopy(current)
        updated, edits, _ = backfill.apply_periods(current, proposed)
        self.assertEqual(current, original)
        self.assertEqual(updated["quality"], original["quality"])
        self.assertEqual(updated["sourceCorrections"], original["sourceCorrections"])
        self.assertEqual(updated["annual"]["src"], ["finmind", "mops", "finmind"])
        self.assertEqual(updated["annual"]["values"]["revenue"], [7, 400000, None])
        self.assertEqual(updated["annual"]["fieldSrc"], [{"netIncome": "mops"}, None, None])
        self.assertEqual(edits["quarterly"]["2018-06-30"], {"netIncome": 4000})
        self.assertNotIn("2016-06-30", edits["quarterly"])
        self.assertNotIn("2016-12-31", edits["quarterly"])
        self.assertNotIn("2017-12-31", edits["quarterly"])
        again, edits, _ = backfill.apply_periods(updated, proposed)
        self.assertEqual(edits, {})
        self.assertEqual(again, updated)

    def test_yahoo_and_finmind_keep_stored_mops_fields(self):
        current, _, _ = backfill.apply_periods(report(), {
            "annual": {"2016-12-31": {"netIncome": 100}, "2017-12-31": {"netIncome": 200}},
        })
        old, _ = fin.read_section(current["annual"])
        new = [fin.period("2016-12-31", {"netIncome": 900}), fin.period("2017-12-31", {"netIncome": 900})]
        merged, _ = fin.merge_section(old, new, "annual", "2026-11-30")
        self.assertEqual([row["values"].get("netIncome") for row in merged], [100, 200, None])
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "8101.TW.json"
            fin.write_atomic(str(path), current)
            annual = [fin.period(row["end"], {"netIncome": None, "totalAssets": 99}, "finmind") for row in new]
            self.assertEqual(fm.write_stock(directory, "8101.TW", annual, [], (), now, now.date()), "written")
            saved = json.loads(path.read_text())
        self.assertEqual(saved["annual"]["values"]["netIncome"], [100, 200, None])
        self.assertEqual(saved["annual"]["fieldSrc"][:2], [{"netIncome": "mops"}] * 2)


class BatchTest(unittest.TestCase):
    def test_first_refusal_stops_and_the_next_run_resumes_within_request_limit(self):
        requests = [("2018Q1", "rotc"), ("2018Q2", "rotc"), ("2018Q3", "rotc")]
        page = (200, fixture("mops_t163sb04_small.html"), "text/html")
        blocked = (200, fixture("mops_blocked.html"), "text/html")
        answers = iter([page, blocked, page, page])
        client, logs = FakeHttp({"*": lambda: next(answers)}), []
        with tempfile.TemporaryDirectory() as directory, patch.object(backfill, "requests_due", return_value=requests):
            root = Path(directory)
            fin.write_atomic(str(root / "fundamentals/tw.json"), tw.empty_store())
            fin.write_atomic(str(root / "financials/8101.TW.json"), report())

            def run(limit):
                return backfill.run(root, limit, date(2026, 11, 30), client, lambda _: None, logs.append)

            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 2)
            self.assertIn("2018Q2 rotc", logs[1])
            self.assertEqual(run(1), 0)
            self.assertEqual(len(client.calls), 3)
            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 4)
            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 4)

    def test_parse_threshold_checks_complete_responses_before_writing(self):
        page = (200, fixture("mops_t163sb04_sii.html"), "text/html")
        with self.assertRaisesRegex(backfill.ValidationError, "more than 5% parse failures"):
            backfill.fetch_page(FakeHttp({"*": page}), None, "2018Q4", "rotc", lambda _: None)


if __name__ == "__main__":
    unittest.main()
