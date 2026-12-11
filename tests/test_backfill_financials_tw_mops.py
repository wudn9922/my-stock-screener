"""Offline checks for the bounded MOPS income statement backfill."""

from copy import deepcopy
from datetime import date, datetime, timezone
import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_fundamentals_tw import FakeHttp, fixture, tw

import backfill_financials_tw_mops as backfill
import build_financials as fin
import build_financials_tw_finmind as fm

RUN_NOW = datetime(2026, 11, 30, 19, tzinfo=timezone.utc)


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

    def test_net_income_fallback_uses_the_issuer_cell_and_its_actual_heading(self):
        text = fixture("mops_net_income_rows.html")
        actual = tw.parse_mops(text)["entries"]
        backfilled = backfill.parse_income_page(text, 0)["entries"]
        parent, total = "淨利(淨損)歸屬於母公司業主", "本期淨利(淨損)"
        for code, amount, heading in (("8101", -120, total), ("8102", 95, parent),
                                      ("8103", None, None), ("8104", 0, parent)):
            with self.subTest(code=code):
                self.assertEqual(actual[code][2], amount)
                self.assertEqual(backfilled[code].get("netIncome"), [amount, heading] if heading else None)

        # Do not subtract a parent's Q1 YTD from a whole-company Q2 YTD (or vice versa).
        quarters = {("2016Q1", "sii"): {"8101": {"netIncome": [10, parent]}},
                    ("2016Q2", "sii"): backfilled}
        self.assertNotIn("netIncome", backfill.publishable_periods(quarters)["8101"]["quarterly"].get("2016-06-30", {}))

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
    def test_ifrs_request_start_differs_by_market(self):
        due = list(backfill.requests_due(date(2016, 11, 30)))
        for market in ("sii", "otc", "rotc"):
            first = next(key for key, typek in due if typek == market)
            self.assertEqual(first, "2015Q1" if market == "rotc" else "2013Q1")
        self.assertNotIn(("2016Q4", "sii"), due)

    def prepare(self, root, changes=()):
        fin.write_atomic(str(root / "fundamentals/tw.json"), tw.empty_store() | {
            "fetch": {"2026Q2": {"sii": {"final": True, "n": 20}}},
        })
        fin.write_atomic(str(root / backfill.CORRECTIONS_FILE), {"version": 1, "changes": list(changes)})
        statement = root / "financials/8101.TW.json"
        fin.write_atomic(str(statement), report())
        return statement

    def run_page(self, root, page, key, market, logs):
        http = FakeHttp({"*": (200, page, "text/html")})
        with patch.object(backfill, "requests_due", return_value=[(key, market)]):
            result = backfill.run(root, 20, date(2026, 11, 30), http, lambda _: None, logs.append, now=RUN_NOW)
        return result, len(http.calls)

    def test_each_validation_failure_blocks_the_entire_table(self):
        rows = "".join(f"<tr><td>{code}</td><td>{'--' if code >= 9020 else '100'}</td></tr>"
                       for code in range(9001, 9022))
        bad_format = ("<html><table><tr><th>公司代號</th><th>收益</th></tr>"
                      + rows + "</table></html>")
        otherwise_valid = fixture("mops_t163sb04_small.html")
        protected = {"symbol": "8101.TW", "period": "annual", "end": "2018-12-31", "field": "revenue",
                     "old": 1000000, "new": None}
        cases = (
            ("parse failures", "2018Q4", bad_format, ()),
            ("comparable FinMind", "2016Q4", otherwise_valid, ()),
            ("financial-sector correction", "2018Q4", otherwise_valid, (protected,)),
        )
        for message, key, page, corrections in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                statement = self.prepare(root, corrections)
                before, logs = statement.read_bytes(), []
                self.assertEqual(self.run_page(root, page, key, "sii", logs), (1, 1))
                self.assertEqual(statement.read_bytes(), before)
                self.assertTrue(any(line.startswith("::error::") and message in line for line in logs))
                state = json.loads((root / backfill.STATE_FILE).read_text())
                self.assertEqual(state["pages"], {})
                self.assertEqual(state["rejections"], {f"{key}:sii": 1})
                self.assertEqual(state["first_writes"], [])

    def test_normal_table_writes_once_and_has_a_first_market_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            statement = self.prepare(root)
            good, logs = fixture("mops_t163sb04_small.html"), []
            self.assertEqual(self.run_page(root, good, "2018Q4", "sii", logs), (0, 1))
            saved = statement.read_bytes()
            self.assertEqual(json.loads(saved)["annual"]["values"]["revenue"], [7, 1000000])
            line = next(line for line in logs if line.startswith("MOPS backfill first sii write: 2018Q4 sii "))
            stats = json.loads(line[line.index("{"):])
            self.assertEqual(stats["companies"], 13)
            self.assertEqual(stats["fill_count"], 2)
            self.assertEqual(self.run_page(root, good, "2018Q4", "sii", []), (0, 0))
            self.assertEqual(statement.read_bytes(), saved)
            state = json.loads((root / backfill.STATE_FILE).read_text())
            self.assertIn("2018Q4:sii", state["pages"])

    def test_three_rejected_runs_hold_only_that_table_for_manual_review(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            statement = self.prepare(root)
            before, page = statement.read_bytes(), fixture("mops_t163sb04_small.html")
            for count in range(1, 4):
                self.assertEqual(self.run_page(root, page, "2016Q4", "sii", []), (1, 1))
                state = json.loads((root / backfill.STATE_FILE).read_text())
                self.assertEqual(state["rejections"], {"2016Q4:sii": count})
                self.assertEqual(state["pages"], {})
            logs = []
            self.assertEqual(self.run_page(root, page, "2016Q4", "sii", logs), (0, 0))
            self.assertIn("held for manual review", logs[0])
            self.assertEqual(statement.read_bytes(), before)
            self.assertEqual(self.run_page(root, page, "2018Q4", "sii", []), (0, 1))

    def test_interrupted_installation_rolls_back_already_replaced_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = self.prepare(root)
            second = first.with_name("8102.TW.json")
            second.write_bytes(first.read_bytes())
            before = {path: path.read_bytes() for path in (first, second)}
            replace = os.replace

            def fail_second(src, dest):
                if dest == second and "after" in Path(src).parts:
                    raise OSError("simulated installation failure")
                return replace(src, dest)

            with patch.object(backfill.os, "replace", side_effect=fail_second):
                with self.assertRaisesRegex(OSError, "simulated installation failure"):
                    backfill.commit_table(root, {first: {}, second: {}}, {"version": 1})
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            self.assertFalse((root / backfill.STATE_FILE).exists())
            self.assertFalse((root / backfill.TRANSACTION_DIR).exists())

    def test_final_backfill_falls_back_with_the_remaining_time_and_still_checks_company_count(self):
        elapsed, calls = 0, []
        small = fixture("mops_t163sb04_small.html")

        def sleep(seconds):
            nonlocal elapsed
            elapsed += seconds

        class Http(FakeHttp):
            def post(self, url, data, headers, timeout):
                calls.append((url, timeout))
                if url == tw.MOPS_URLS[0]:
                    sleep(timeout)
                    raise TimeoutError("primary timed out")
                return 200, small, "text/html"

        with tempfile.TemporaryDirectory() as directory, patch.object(backfill.random, "random", return_value=0):
            root = Path(directory)
            self.prepare(root)
            fin.write_atomic(str(root / "fundamentals/tw.json"), tw.empty_store() | {
                "fetch": {"2026Q2": {"sii": {"final": True, "n": 40}}},
            })
            with patch.object(backfill, "requests_due", return_value=[("2018Q4", "sii")]), \
                 patch.object(tw, "DEFAULT_BUDGET_SECONDS", 200):
                logs = []
                backfill.run(root, 20, date(2026, 11, 30), Http(), sleep, logs.append, clock=lambda: elapsed, now=RUN_NOW)
            self.assertEqual(calls, list(zip(tw.MOPS_URLS, (180, 5), strict=False)))
            self.assertIn("13 companies, expected at least 20", logs[0])
            self.assertFalse((root / backfill.STATE_FILE).exists())

    def test_refusal_retries_once_and_second_refusal_resumes_next_run(self):
        requests = [("2018Q1", "rotc"), ("2018Q2", "rotc"), ("2018Q3", "rotc")]
        page = (200, fixture("mops_t163sb04_small.html"), "text/html")
        blocked = (200, fixture("mops_blocked.html"), "text/html")
        answers = iter([page, blocked, blocked, page, page])
        client, logs, sleeps = FakeHttp({"*": lambda: next(answers)}), [], []
        with tempfile.TemporaryDirectory() as directory, patch.object(backfill, "requests_due", return_value=requests):
            root = Path(directory)
            self.prepare(root)

            def run(limit):
                return backfill.run(root, limit, date(2026, 11, 30), client, sleeps.append, logs.append,
                                    now=RUN_NOW, clock=lambda: sum(sleeps))

            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 3)
            self.assertEqual(sleeps.count(tw.BLOCK_WAIT), 1)
            self.assertTrue(any("2018Q2 rotc" in line for line in logs))
            state = json.loads((root / backfill.STATE_FILE).read_text())
            self.assertEqual(set(state["pages"]), {"2018Q1:rotc"})
            self.assertEqual(state["rejections"], {})
            self.assertEqual(run(1), 0)
            self.assertEqual(len(client.calls), 4)
            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 5)
            self.assertEqual(run(20), 0)
            self.assertEqual(len(client.calls), 5)

    def test_retry_success_continues_and_cooldown_counts_toward_budget(self):
        due = [("2018Q1", "rotc"), ("2018Q2", "rotc")]
        page = (200, fixture("mops_t163sb04_small.html"), "text/html")
        blocked = (429, b"Too many requests", "text/html")
        for official, expected in ((0, [90, 17.5]), (2, [150, 90, 17.5])):
            with self.subTest(official=official), tempfile.TemporaryDirectory() as directory, \
                 patch.object(backfill, "requests_due", return_value=due), \
                 patch.object(backfill.random, "random", return_value=0.5):
                root = Path(directory)
                self.prepare(root)
                answers = iter([blocked, page, page])
                client, sleeps, logs = FakeHttp({"*": lambda answers=answers: next(answers)}), [], []
                self.assertEqual(backfill.run(root, 20, date(2026, 11, 30), client, sleeps.append, logs.append,
                                              now=RUN_NOW, official_mops_requests=official,
                                              clock=lambda sleeps=sleeps: sum(sleeps)), 0)
                self.assertEqual(sleeps, expected)
                self.assertEqual(len(client.calls), 3)
                self.assertEqual(client.calls[0], client.calls[1])
                state = json.loads((root / backfill.STATE_FILE).read_text())
                self.assertEqual(set(state["pages"]), {"2018Q1:rotc", "2018Q2:rotc"})
                self.assertEqual(state["rejections"], {})

    def test_window_boundaries_use_utc_and_skip_without_touching_files(self):
        cases = (
            ("2026-11-30T15:59:59+00:00", 0),
            ("2026-11-30T16:00:00+00:00", 28800),
            ("2026-11-30T23:59:59+00:00", 1),
            ("2026-12-01T00:00:00+00:00", 0),
            ("2026-12-01T00:00:00+08:00", 28800),
            ("2026-12-01T08:00:00+08:00", 0),
        )
        for stamp, seconds in cases:
            now = datetime.fromisoformat(stamp)
            self.assertEqual(backfill.window_remaining_seconds(now), seconds)
            if not seconds:
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    client, logs = FakeHttp(), []
                    self.assertEqual(backfill.run(root, 20, http=client, sleep=self.fail, log=logs.append, now=now), 0)
                    self.assertEqual(client.calls, [])
                    self.assertEqual(list(root.iterdir()), [])
                    self.assertIn("outside Taiwan 00:00", logs[0])

    def test_cooldown_cannot_overrun_budget_or_window(self):
        for now, budget in ((RUN_NOW, 120), (RUN_NOW.replace(hour=23, minute=58), 600)):
            with self.subTest(now=now, budget=budget), tempfile.TemporaryDirectory() as directory, \
                 patch.object(backfill, "requests_due", return_value=[("2018Q1", "rotc")]), \
                 patch.object(tw, "DEFAULT_BUDGET_SECONDS", budget), \
                 patch.object(backfill.random, "random", return_value=0):
                root = Path(directory)
                self.prepare(root)
                client, logs = FakeHttp(), []
                self.assertEqual(backfill.run(root, 20, http=client, sleep=self.fail, log=logs.append, now=now,
                                              official_mops_requests=2, clock=lambda: 0), 0)
                self.assertEqual(client.calls, [])
                self.assertFalse((root / backfill.STATE_FILE).exists())
                self.assertIn("insufficient budget for cooldown", logs[-1])

    def test_retry_cannot_exceed_request_limit_or_cutoff(self):
        blocked = (403, b"Access denied", "text/html")
        for limit, now in ((1, RUN_NOW), (20, RUN_NOW.replace(hour=23, minute=59))):
            with self.subTest(limit=limit, now=now), tempfile.TemporaryDirectory() as directory, \
                 patch.object(backfill, "requests_due", return_value=[("2018Q1", "rotc")]):
                root = Path(directory)
                self.prepare(root)
                client, logs = FakeHttp({"*": blocked}), []
                self.assertEqual(backfill.run(root, limit, http=client, sleep=self.fail, log=logs.append,
                                              now=now, clock=lambda: 0), 0)
                self.assertEqual(len(client.calls), 1)
                self.assertFalse((root / backfill.STATE_FILE).exists())

    def test_paced_posts_include_alternate_hosts_and_timeout_is_bounded(self):
        class Http:
            def __init__(self):
                self.timeouts = []

            def post(self, url, data, headers, timeout):
                self.timeouts.append(timeout)
                return 200, b"", "text/html"

        for jitter, delay in ((0, 15), (0.999, 19.995)):
            with self.subTest(jitter=jitter), patch.object(backfill.random, "random", return_value=jitter):
                http, sleeps = Http(), []
                paced = backfill.PacedRequests(http, 3, 25, sleeps.append, lambda sleeps=sleeps: sum(sleeps))
                paced.post("first", {}, {}, 180)
                paced.post("alternate", {}, {}, 180)
                self.assertAlmostEqual(sleeps[0], delay)
                self.assertAlmostEqual(http.timeouts[-1], 25 - delay)
                with self.assertRaises(tw.MopsBudgetExceeded):
                    paced.post("third", {}, {}, 180)
                self.assertEqual(paced.calls, 2)

    def test_one_unparsed_row_is_accepted_for_a_small_format(self):
        page = backfill.parse_income_page(fixture("mops_t163sb04_sii.html"), 0)
        summary = backfill.page_statistics(page, "2018Q4", "rotc", lambda _: None)
        backfill.check_formats(summary)
        self.assertEqual(summary["format_rows"]["一般業"]["failed"], 1)

    def test_gzip_verification_reports_fills_and_replays_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            symbols = ("2237", *sorted(backfill.FINANCIAL_SAMPLES))
            for code in symbols:
                fin.write_atomic(str(root / f"financials/{code}.TW.json"), report() | {"symbol": f"{code}.TW"})
            path = root / "report.html.gz"
            html = fixture("mops_t163sb04_small.html").replace("8101", "2237").replace("8102", "2801")
            path.write_bytes(gzip.compress(html.encode("utf-8")))
            logs = []
            with patch.object(tw, "Http", side_effect=AssertionError("unexpected HTTP")):
                self.assertEqual(backfill.verify(root, [("2017Q4", "rotc", path)], logs.append), 0)
            page, changes, repeat = map(json.loads, logs)
            self.assertEqual((page["companies"], page["parse_failure_pct"]), (13, 0))
            self.assertIn("2017-12-31", changes["sample_fills"]["2237.TW"]["annual"])
            finance = changes["financial_samples"]["2801.TW"]
            self.assertEqual(finance["existing_values_changed"], [])
            self.assertTrue(finance["source_corrections_preserved"])
            self.assertIn("2017-12-31", finance["null_to_value"]["annual"])
            self.assertEqual(repeat, {"second_pass_files_with_fills": 0})
            self.assertEqual(json.loads((root / "financials/2237.TW.json").read_text())["annual"], report()["annual"])
            self.assertFalse((root / backfill.STATE_FILE).exists())


if __name__ == "__main__":
    unittest.main()
