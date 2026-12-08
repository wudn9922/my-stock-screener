"""Offline cohort, raw-source, calendar and read-only workflow contracts."""
import hashlib
import json
import tempfile
from datetime import datetime
from pathlib import Path
from unittest import TestCase, mock

import yaml

from scripts import dry_run_us_source_revision as runner

ROOT = Path(__file__).resolve().parents[1]
DAYS = ["2026-12-03", "2026-12-04", "2026-12-07"]
OLD = [[DAYS[0], 10, 11, 9, 10, 5], [DAYS[1], 10, 11, 9, 10, 5]]


def payload(symbol="PEP"):
    stamps = [int(datetime.fromisoformat(day + "T09:30:00").replace(tzinfo=runner.NY).timestamp())
              for day in DAYS]
    return {"chart": {"error": None, "result": [{
        "meta": {"symbol": symbol, "exchangeTimezoneName": "America/New_York", "currency": "USD",
                 "dataGranularity": "1d", "instrumentType": "EQUITY"},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": [10, 10, 10], "high": [11.01, 11, 11], "low": [9, 9, 9],
                                  "close": [10, 10, 10], "volume": [4, 5, 6]}],
                       "adjclose": [{"adjclose": [8, 9, 10]}]}}]}}


class Clock:
    def __init__(self):
        self.now = 0

    def sleep(self, t):
        self.now += t


class RunnerTests(TestCase):
    def test_pinned_cohort_matches_original_warning_and_only_us_paths_selected(self):
        roster = runner.cohort()
        self.assertEqual(len(roster), 259)
        self.assertEqual([s for s in roster if not runner.US_SYMBOL.fullmatch(s)],
                         ["4304.TWO", "5276.TWO", "5345.TWO", "6198.TWO"])
        self.assertEqual(runner.ARCHIVE, "81180884253ba44a303345c92b1bfdddc59dd9fd")

    def test_calendar_replays_dec7_does_not_depend_on_current_time(self):
        days = runner.session_grid(2026)
        self.assertEqual(days[-1], "2026-12-07")
        self.assertIn("2026-11-27", days)  # early-close Friday
        self.assertNotIn("2026-11-26", days)
        self.assertNotIn("2026-12-08", days)

    def test_report_conserves_denominator_does_not_use_adjclose_or_write_archive(self):
        fetch = mock.Mock(side_effect=lambda symbol, first, end: payload(symbol))
        clock = Clock()
        report = runner.run(["PEP", "SPY", "4304.TWO"], None, fetch, clock=lambda: clock.now,
                            sleep=clock.sleep, read=lambda *args: OLD, grid=lambda y: DAYS)
        self.assertEqual(fetch.call_args_list, [mock.call("PEP", DAYS[0], DAYS[-1]),
                                               mock.call("SPY", DAYS[0], DAYS[-1])])
        self.assertEqual(clock.now, runner.SPACING)
        self.assertEqual(report["counts"], {"would-append": 2, "out-of-scope": 1})
        self.assertEqual(report["results"][0]["receipt"]["appendCount"], 1)
        self.assertEqual(report["distributions"]["maxDifference"]["high"]["max"], .01)
        self.assertEqual(report["distributions"]["changedDays"], {"n": 2, "min": 1, "p50": 1,
                                                                  "p90": 1, "p95": 1, "max": 1})

    def test_429_halts_all_source_requests_preserves_unmeasured_and_separate_taiwan(self):
        fetch = mock.Mock(side_effect=runner.Unavailable("yahoo-http-429", stop=True))
        result = runner.run(["PEP", "MSFT", "4304.TWO"], None, fetch, read=lambda *a: OLD,
                            grid=lambda y: DAYS)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result["counts"], {"unmeasured": 2, "out-of-scope": 1})
        self.assertEqual(result["results"][1]["reason"], "not-requested:yahoo-http-429")
        self.assertEqual(result["distributions"]["changedDays"], {"n": 0})

    def test_missing_session_invalid_split_and_nonmatching_meta_never_pass(self):
        wrong = payload()
        wrong["chart"]["result"][0]["events"] = {"splits": {"bad": {}}}
        for obj in [wrong, payload("SPY")]:
            with self.assertRaises(runner.Unavailable):
                runner.chart_evidence(obj, "PEP")
        with self.assertRaises(runner.Unavailable):
            runner.chart_evidence({"chart": {"error": None, "result": []}}, "PEP")
        bad = payload()
        for key in runner.PRICE_FIELDS:
            del bad["chart"]["result"][0]["indicators"]["quote"][0][key][1]
        del bad["chart"]["result"][0]["timestamp"][1]
        r = runner.run(["PEP"], None, lambda *args: bad, read=lambda *args: OLD, grid=lambda y: DAYS)
        self.assertEqual(r["counts"], {"hold": 1})

    def test_archive_index_must_prove_all_selected_files_not_just_one_year(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "us/PEP").mkdir(parents=True)
            (root / "index/us").mkdir(parents=True)
            csv = b"Date,Open,High,Low,Close,Volume\n2026-12-03,10,11,9,10,500\n"
            desc = {"rows": 1, "firstDate": DAYS[0], "lastDate": DAYS[0], "csvBytes": len(csv),
                    "sha256": hashlib.sha256(csv).hexdigest()}
            (root / "us/PEP/2026.csv").write_bytes(csv)
            (root / "index/us/PEP.json").write_text(json.dumps(
                {"symbol": "PEP", "market": "us", "version": 1, "years": {"2026": desc}}))
            self.assertEqual(runner.archived_rows(root, "PEP")[0][0], DAYS[0])
            (root / "us/PEP/2026.csv").write_bytes(csv.replace(b"500", b"499"))
            with self.assertRaisesRegex(runner.Unavailable, "archive-index-or-hash-invalid"):
                runner.archived_rows(root, "PEP")

    def test_workflow_pins_inputs_no_secrets_no_write_no_comparison_or_notification(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/kline-alpaca-us-compare.yml").read_text())
        inputs = flow[True]["workflow_dispatch"]["inputs"]
        self.assertIs(inputs["revision_dry_run"]["default"], False)
        job = flow["jobs"]["revision-dry-run"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertIn("refs/heads/dot/us-source-revision-dry-run", job["if"])
        self.assertNotIn("secrets.", str(job))
        self.assertNotIn("git push", str(job))
        checkouts = [s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
        self.assertEqual([s["with"]["ref"] for s in checkouts], ["${{ github.sha }}", runner.ARCHIVE])
        self.assertTrue(all(s["with"]["persist-credentials"] is False for s in checkouts))
        for name in ["compare", "notify-system-failure"]:
            self.assertIn("!inputs.revision_dry_run", flow["jobs"][name]["if"])
