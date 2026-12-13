import json
from pathlib import Path
import tempfile
import unittest

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from build_screener_history import KEEP_DATES, capture


class ScreenerHistoryTests(unittest.TestCase):
    def test_date_options_reflect_actual_scan_dates_including_empty_completed_scans(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "docs/report"
            report.mkdir(parents=True)
            source = {"fields": ["symbol"], "markets": {"US": {"asOf": "2026-12-11", "rows": [["T"]]},
                                                        "TW": {"asOf": "2026-12-11", "rows": [["2330.TW"]]}}}
            (report / "universe.json").write_text(json.dumps(source))
            groups = [{"key": "us_all", "market": "US", "kind": "scan", "items": [{"asOf": "2026-12-10"}]},
                      {"key": "tw_all", "market": "TW", "kind": "scan", "items": []}]
            coverage = {"TW": {"asOf": "2026-12-11", "evaluable": 1500}}
            (report / "latest.json").write_text(json.dumps({"groups": groups, "scanCoverage": coverage}))
            self.assertEqual(capture(folder), 2)
            index = json.loads((report / "screener-history/index.json").read_text())
            self.assertEqual(index["groupDates"]["US"]["2026-12-11"]["us_all"], "2026-12-10")
            self.assertEqual(index["groupDates"]["TW"]["2026-12-11"]["tw_all"], "2026-12-11")

    def test_late_report_fills_only_its_session_then_freezes_even_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "docs/report"
            report.mkdir(parents=True)
            history = report / "screener-history"
            first, second = "2026-12-10", "2026-12-11"

            def run(universe_day, scan_day, symbol):
                source = {"fields": ["symbol"], "markets": {"US": {"asOf": universe_day, "rows": [["A"]]}}}
                (report / "universe.json").write_text(json.dumps(source))
                group = {"key": "us_all", "market": "US", "kind": "scan",
                         "items": [{"asOf": scan_day, "symbol": symbol}]}
                (report / "latest.json").write_text(json.dumps({"groups": [group]}))
                return capture(folder)

            self.assertEqual(run(first, "2026-12-09", "STALE"), 1)
            path = history / f"US-{first}.json"
            before = json.loads(path.read_text())
            self.assertEqual(before["report"]["groups"], [])
            # A newer report with only a halted stock from the prior day
            # does not prove that prior day's complete membership.
            stale = {"key": "us_all", "market": "US", "kind": "scan",
                     "items": [{"asOf": first, "symbol": "HALTED"}]}
            (report / "latest.json").write_text(json.dumps({
                "groups": [stale], "scanCoverage": {"US": {"asOf": second, "evaluable": 500}}}))
            self.assertEqual(capture(folder), 0)
            self.assertEqual(json.loads(path.read_text()), before)
            self.assertEqual(run(second, first, "A"), 1)
            aligned = json.loads(path.read_text())
            self.assertEqual(aligned["universe"], before["universe"])
            self.assertEqual(aligned["universeCapturedAt"], before["capturedAt"])
            self.assertEqual(aligned["report"]["groups"][0]["items"][0]["symbol"], "A")
            saved = path.read_bytes()
            self.assertEqual(run(second, first, "CHANGED"), 0)
            self.assertEqual(path.read_bytes(), saved)
            self.assertEqual(run(second, second, "B"), 0)
            index = json.loads((history / "index.json").read_text())
            self.assertEqual(index["groupDates"]["US"], {day: {"us_all": day} for day in (first, second)})

    def test_legacy_chain_repaired_once_without_moving_universe_or_losing_old_reports(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "docs/report"
            history = report / "screener-history"
            history.mkdir(parents=True)
            days = [f"2026-12-{day:02d}" for day in (3, 4, 7, 8, 9, 10, 11)]

            def scan(day):
                return {"version": 1, "groups": [{"key": "us_all", "market": "US", "kind": "scan",
                                                "count": 1, "items": [{"asOf": day, "symbol": "T"}]},
                                               {"key": "us_g1", "market": "US", "kind": "fixed",
                                                "count": 0, "unmatchedCount": 1,
                                                "items": [{"asOf": day, "symbol": "U"}]}]}

            for prior, day in zip(days[:-1], days[1:], strict=True):
                universe = {"markets": {"US": {"asOf": day, "rows": [["T"]]}}, "fields": ["symbol"]}
                snap = {"version": 1, "market": "US", "dataDate": day, "capturedAt": day + "T17:00:00Z",
                        "universe": universe, "report": scan(prior)}
                (history / f"US-{day}.json").write_text(json.dumps(snap))
            (report / "universe.json").write_text(json.dumps(universe))
            (report / "latest.json").write_text(json.dumps(scan(days[-1])))
            self.assertEqual(capture(folder), 0)
            files = {p: p.read_bytes() for p in history.glob("US-*.json")}
            self.assertEqual(len(files), len(days) - 1)
            for prior, day in zip(days[:-1], days[1:], strict=True):
                snap = json.loads(files[history / f"US-{day}.json"])
                self.assertEqual(snap["universe"]["markets"]["US"]["asOf"], day)
                self.assertEqual(snap["report"], scan(day))
                self.assertEqual(snap["unalignedReport"], scan(prior))
                self.assertEqual(snap["universeCapturedAt"], day + "T17:00:00Z")
            self.assertEqual(capture(folder), 0)
            self.assertEqual({p: p.read_bytes() for p in history.glob("US-*.json")}, files)

    def test_first_snapshot_wins_market_dates_growth_and_source_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            report.mkdir(parents=True)
            source = {"version": 1, "fields": ["symbol"], "markets": {"TW": {"asOf": "2026-10-27", "rows": [["2330.TW"]]}, "US": {"asOf": "2026-10-26", "rows": [["AAPL"]]}}}
            (report / "universe.json").write_text(json.dumps(source))
            (report / "growth.json").write_text(json.dumps({"version": 1, "fields": ["symbol"], "rows": [["2330-TW"], ["AAPL"]]}))
            original = (report / "universe.json").read_bytes()
            self.assertEqual(capture(root, "2026-10-28T01:00:00Z"), 2)
            path = report / "screener-history/TW-2026-10-27.json"
            first = path.read_bytes()
            self.assertEqual(json.loads(first)["growth"]["rows"], [["2330-TW"]])
            self.assertEqual(capture(root, "2026-10-28T02:00:00Z"), 0)
            self.assertEqual(path.read_bytes(), first)
            self.assertEqual((report / "universe.json").read_bytes(), original)
            source["markets"]["TW"]["asOf"] = "2026-10-28"
            (report / "universe.json").write_text(json.dumps(source))
            self.assertEqual(capture(root, "2026-10-28T12:00:00Z"), 1)
            self.assertEqual(path.read_bytes(), first)
            index = json.loads((report / "screener-history/index.json").read_text())
            self.assertEqual(index["markets"]["TW"], ["2026-10-27", "2026-10-28"])

    def test_keeps_only_the_latest_market_days(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            history = report / "screener-history"
            history.mkdir(parents=True)
            days = [f"2026-10-{d:02d}" for d in range(1, KEEP_DATES + 3)]
            for day in days[:-1]:
                (history / f"TW-{day}.json").write_text(json.dumps({
                    "market": "TW", "dataDate": day, "universe": {
                        "fields": ["symbol"], "markets": {"TW": {"asOf": day, "rows": [["2330.TW"]]}}
                    }
                }))
            (history / "US-2026-09-30.json").write_text("{}")
            source = {"version": 1, "fields": ["symbol"], "markets": {"TW": {"asOf": days[-1], "rows": [["2330.TW"]]}}}
            (report / "universe.json").write_text(json.dumps(source))
            self.assertEqual(capture(root, "2026-10-28T01:00:00Z"), 1)
            kept = sorted(p.stem for p in history.glob("TW-*.json"))
            self.assertEqual(kept, [f"TW-{day}" for day in days[-KEEP_DATES:]])
            index = json.loads((history / "index.json").read_text())
            self.assertEqual(index["markets"]["TW"], days[-KEEP_DATES:])
            self.assertEqual(index["markets"]["US"], ["2026-09-30"])

    def test_missing_or_malformed_input_does_not_create_fabricated_history(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(capture(folder), 0)
            self.assertFalse((Path(folder) / "docs/report/screener-history/index.json").exists())


if __name__ == "__main__":
    unittest.main()
