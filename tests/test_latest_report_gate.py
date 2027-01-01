"""Offline coverage gate and daily LINE / publication failure propagation."""
from copy import deepcopy
from datetime import datetime

import pandas as pd
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import main
import report_json
from scripts.output_guard import OutputRejected
from scripts import report_run_status

ROOT = Path(__file__).resolve().parents[1]


def fixture(day="2026-11-27", n=20):
    return {
        "reportDate": day, "generatedAt": "fixture",
        "markets": [{"key": market, "indices": [{"symbol": symbol, "close": 100}]}
                    for market, symbol in [("tw", "^TWII"), ("jp", "^N225"), ("kr", "^KS11"), ("eu", "^FCHI"), ("us", "^GSPC")]],
        "groups": [{"key": market.lower() + "_all", "market": market, "items": [
            {"symbol": f"{market}{i}", "close": i + 1} for i in range(n)]} for market in ("TW", "US")],
        "worldIndices": [{"symbol": f"INDEX{i}", "close": 100} for i in range(20)],
        "sectors": [],
    }


class LatestReportGateTest(unittest.TestCase):
    def test_rejects_before_atomic_write(self):
        prior = fixture()
        mutations = [
            lambda p: p.clear(),
            lambda p: p.update(reportDate="2026-02-30"),
            lambda p: p.update(reportDate="2026-11-26"),
            lambda p: p["markets"].pop(1),
            lambda p: p["markets"][1]["indices"].clear(),
            lambda p: p["markets"][0]["indices"][0].update(close=0),
            lambda p: p["markets"][-1]["indices"][0].update(close=float("inf")),
            lambda p: p["groups"].append(deepcopy(p["groups"][0])),
            lambda p: p["groups"][0].update(items=p["groups"][0]["items"][:16]),
            lambda p: p["groups"][1].update(items=[]),
            lambda p: p.update(worldIndices=p["worldIndices"][:16]),
            lambda p: p.update(worldIndices=[]),
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(report_json, "is_public_report_owner", return_value=True):
            path = Path(directory) / "latest.json"
            raw = json.dumps(prior, indent=2).encode()
            for mutate in mutations:
                with self.subTest(mutate=mutate):
                    path.write_bytes(raw)
                    candidate = fixture("2026-11-28")
                    mutate(candidate)
                    with self.assertRaises(OutputRejected):
                        report_json.write_report_json(candidate, directory, source_user_id="owner")
                    self.assertEqual(path.read_bytes(), raw)

    def candidate_report(self, n, *, requested=500, usable=500, session="2026-11-27"):
        report = fixture(n=n)
        for market in report["markets"]:
            market["indices"][0]["asOf"] = session
        grouped = {market: (requested, {session: usable}) for market in ("TW", "US")}
        with patch.object(report_json, "build_report_indices",
                          return_value=(report["markets"], report["worldIndices"])):
            built = report_json.build_report_payload(report["reportDate"], {}, {}, [], {}, {}, {}, {}, {},
                                                     scan_candidates=grouped)
        report["scanCoverage"] = built["scanCoverage"]
        return report

    def test_same_session_keeps_first_lists_and_new_us_session_can_advance_on_sunday(self):
        friday = self.candidate_report(21)
        friday["scanCoverage"]["US"]["asOf"] = friday["markets"][-1]["indices"][0]["asOf"] = "2026-11-26"
        sunday = self.candidate_report(20)
        sunday.update(reportDate="2026-11-29", generatedAt="2026-11-29T09:30:00Z")
        with tempfile.TemporaryDirectory() as directory, patch.object(report_json, "is_public_report_owner", return_value=True):
            path = Path(directory) / "latest.json"
            for payload in [friday, friday, sunday, sunday]:
                report_json.write_report_json(payload, directory, source_user_id="owner")
                saved = json.loads(path.read_text())
                self.assertEqual(saved["groups"][0], friday["groups"][0])
                self.assertEqual(saved["groups"][1], payload["groups"][1])
                self.assertEqual(saved["reportDate"], "2026-11-27")
                self.assertEqual(saved["generatedAt"], payload["generatedAt"])
            self.assertEqual(sunday["reportDate"], "2026-11-29")  # raw run was not mutated
            bad = deepcopy(sunday)
            bad["scanCoverage"]["TW"]["evaluable"] = 1
            with self.assertRaises(OutputRejected):
                report_json.write_report_json(bad, directory, source_user_id="owner")
            self.assertEqual(json.loads(path.read_text()), saved)
            monday = self.candidate_report(22, session="2026-11-30")
            monday["reportDate"] = "2026-11-30"
            report_json.write_report_json(monday, directory, source_user_id="owner")
            self.assertEqual(json.loads(path.read_text())["groups"], monday["groups"])

    def test_170_to_100_matches_publish_with_complete_candidates_even_on_upgrade(self):
        candidate = self.candidate_report(100)
        for prior in (fixture(n=170), self.candidate_report(170)):
            with self.subTest(legacy="scanCoverage" not in prior):
                report_json.validate_report(candidate, prior)

    def test_current_and_prior_candidate_coverage_are_independent_guards(self):
        prior = self.candidate_report(170)
        for candidate in (self.candidate_report(170, usable=400),  # healthy match count, missing bars
                          self.candidate_report(100, requested=100, usable=100),  # truncated directory
                          self.candidate_report(170, usable=0)):  # every cached bar stale
            with self.assertRaisesRegex(OutputRejected, "scan coverage"):
                report_json.validate_report(candidate, prior)
        # First rollout also rejects a directory fallback without a stored coverage count.
        with self.assertRaisesRegex(OutputRejected, "scan coverage"):
            report_json.validate_report(self.candidate_report(2, requested=3, usable=3), fixture(n=170))
        for previous in (None, fixture(n=0)):
            for requested in (0, 3, 5):
                with self.subTest(requested=requested), self.assertRaisesRegex(OutputRejected, "requested candidates"):
                    report_json.validate_report(self.candidate_report(0, requested=requested, usable=requested), previous)
        # Exactly 85% is sufficient; genuine zero output is still protected.
        report_json.validate_report(self.candidate_report(100, usable=425), prior)
        with self.assertRaisesRegex(OutputRejected, "groups"):
            report_json.validate_report(self.candidate_report(0), prior)

    def test_incident_replay_completed_us_session_and_no_mixed_index(self):
        completed = main.latest_completed_us_session(datetime.fromisoformat("2026-12-16T09:31:58+00:00"))
        self.assertEqual(completed, "2026-12-15")
        raw = pd.DataFrame({"Close": [100., 104., 11.]}, index=pd.to_datetime(
            ["2026-12-14", "2026-12-15", "2026-12-16"]))
        with patch.dict(report_json.INDEX_HISTORY_CACHE, {"^GSPC": {"df": raw, "source": "Yahoo"}}):
            status = report_json.build_index_status("^GSPC", "S&P", "us", [2],
                                                   "partial", through=completed)
            self.assertEqual((status["asOf"], status["close"], status["changePct"]),
                             ("2026-12-15", 104., 4.))
            self.assertEqual(status["maValues"], {"2": 102.})
            self.assertEqual(status["lineText"], "")
            self.assertEqual(len(raw), 3)
        candidate = fixture("2026-12-16")
        candidate["markets"][0]["indices"][0]["asOf"] = "2026-12-16"
        for anchor_day, expected in [("2026-12-14", 0), ("2026-12-15", 503), ("2026-12-16", 0)]:
            candidate["markets"][-1]["indices"][0]["asOf"] = anchor_day
            with patch.object(report_json, "build_report_indices", return_value=(candidate["markets"], [])):
                report = report_json.build_report_payload(
                    "2026-12-16", {}, {}, [], {}, {}, {}, {}, {},
                    scan_candidates={"TW": (1988, {"2026-12-16": 1933}), "US": (503, {"2026-12-15": 503})},
                    completed_us_session=completed)
            self.assertEqual(report["scanCoverage"]["US"]["evaluable"], expected)

    def test_partial_daily_publication_retains_consistent_market_and_signals_failure(self):
        prior = self.candidate_report(22, session="2026-12-15")
        prior["reportDate"] = "2026-12-15"
        for bad_market in ("TW", "US"):
            with self.subTest(bad_market=bad_market), tempfile.TemporaryDirectory() as directory, \
                    patch.dict(os.environ, {"RUNNER_TEMP": directory}), \
                    patch.object(report_json, "is_public_report_owner", return_value=True):
                report_run_status.reset_status()
                path = Path(directory) / "latest.json"
                path.write_text(json.dumps(prior))
                candidate = self.candidate_report(21, session="2026-12-16")
                candidate["reportDate"] = "2026-12-16"
                candidate["scanCoverage"][bad_market]["evaluable"] = 0
                report_json.write_report_json(candidate, directory, allow_partial=True)
                saved = json.loads(path.read_text())
                index = 0 if bad_market == "TW" else 1
                good_market = "US" if index == 0 else "TW"
                self.assertEqual(saved["groups"][index], prior["groups"][index])
                self.assertEqual(saved["groups"][1-index], candidate["groups"][1-index])
                self.assertEqual(saved["scanCoverage"][bad_market]["asOf"], "2026-12-15")
                self.assertEqual(saved["scanCoverage"][good_market]["asOf"], "2026-12-16")
                self.assertEqual(saved["marketUpdates"][bad_market]["status"], "retained")
                self.assertEqual(report_run_status.main(), 1)
                previous_bytes = path.read_bytes()
                candidate["scanCoverage"][good_market]["evaluable"] = 0
                with self.assertRaises(OutputRejected):
                    report_json.write_report_json(candidate, directory, allow_partial=True)
                self.assertEqual(path.read_bytes(), previous_bytes)

    def test_positive_but_regressed_us_index_does_not_block_new_taiwan(self):
        previous = self.candidate_report(22, session="2026-12-15")
        previous["reportDate"] = "2026-12-15"
        incoming = self.candidate_report(29, session="2026-12-16")
        incoming["reportDate"] = "2026-12-16"
        incoming["markets"][-1]["indices"][0]["asOf"] = "2026-12-14"
        incoming["scanCoverage"]["US"].update(asOf="2026-12-14", evaluable=0)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"RUNNER_TEMP": directory}), \
                patch.object(report_json, "is_public_report_owner", return_value=True):
            path = Path(directory) / "latest.json"
            path.write_text(json.dumps(previous))
            report_json.write_report_json(incoming, directory, allow_partial=True)
            public = json.loads(path.read_text())
            self.assertEqual(public["scanCoverage"]["US"], previous["scanCoverage"]["US"])
            self.assertEqual(public["markets"][-1], previous["markets"][-1])
            self.assertEqual(public["scanCoverage"]["TW"], incoming["scanCoverage"]["TW"])
            self.assertEqual(report_run_status.main(), 1)
            # Malformed evidence is still fatal, unlike a valid stale date.
            before = path.read_bytes()
            incoming["scanCoverage"]["US"]["asOf"] = "not a date"
            with self.assertRaisesRegex(OutputRejected, "invalid candidate session"):
                report_json.write_report_json(incoming, directory, allow_partial=True)
            self.assertEqual(path.read_bytes(), before)

    def test_missing_or_stale_evidence_cannot_downgrade_the_gate(self):
        prior = self.candidate_report(170)
        for mutate in (lambda p: p.pop("scanCoverage"),
                       lambda p: p["scanCoverage"].pop("US"),
                       lambda p: p["scanCoverage"]["US"].update(evaluable=True),
                       lambda p: p["scanCoverage"]["US"].update(evaluable=600),
                       lambda p: p["scanCoverage"]["US"].update(asOf="2026-11-26"),
                       lambda p: p["markets"][-1]["indices"][0].update(asOf=None)):
            candidate = self.candidate_report(170)
            mutate(candidate)
            with self.assertRaisesRegex(OutputRejected, "scan coverage"):
                report_json.validate_report(candidate, prior)
        with self.assertRaisesRegex(OutputRejected, "session regressed"):
            report_json.validate_report(self.candidate_report(170, session="2026-11-26"), prior)

    def test_boundary_group_changes_and_cold_start(self):
        prior = fixture()
        candidate = fixture("2026-11-28", 17)
        candidate["groups"][0]["key"] = "custom_new"
        candidate["groups"].append({"key": "empty", "market": "US", "items": []})
        candidate["worldIndices"] = candidate["worldIndices"][:17]
        candidate["sectors"] = []
        report_json.validate_report(candidate, prior)
        with tempfile.TemporaryDirectory() as directory, patch.object(report_json, "is_public_report_owner", return_value=True):
            path = Path(directory) / "latest.json"
            path.write_text(json.dumps(prior))
            report_json.write_report_json(candidate, directory, source_user_id="owner")
            self.assertEqual(json.loads(path.read_text()), candidate)
        small = fixture(n=19)
        small["worldIndices"] = small["worldIndices"][:4]
        empty = fixture(n=0)
        empty["worldIndices"] = []
        report_json.validate_report(empty, small)
        report_json.validate_report(empty, None)
        empty["markets"][0]["indices"] = []
        with self.assertRaises(OutputRejected):
            report_json.validate_report(empty, None)

    def test_duplicate_group_members_cannot_hide_drop(self):
        prior = fixture()
        candidate = fixture(n=16)
        candidate["groups"].append({**deepcopy(candidate["groups"][0]), "key": "copy"})
        with self.assertRaisesRegex(OutputRejected, "TW groups"):
            report_json.validate_report(candidate, prior)


class DailyOutputStatusTest(unittest.TestCase):
    def test_actual_main_never_stages_line_after_gate_rejection(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "RUNNER_TEMP": directory, "LINE_USER_ID": "owner", "SUPABASE_USER_ID": "owner"
        }):
            path = Path(directory) / "latest.json"
            old = fixture()
            raw = json.dumps(old, indent=2).encode()
            path.write_bytes(raw)
            candidate = fixture("2026-11-28")
            candidate["markets"][0]["indices"] = []
            line, universe, tpex, push = Mock(), Mock(), Mock(), Mock()
            def write(payload, **kwargs):
                line.assert_not_called()
                return report_json.write_report_json(payload, directory, **kwargs)
            mocks = dict(
                is_public_report_owner=Mock(return_value=True), load_configs_from_supabase=Mock(return_value=({}, {}, {})),
                get_tw_tickers=Mock(return_value=[]), get_us_tickers=Mock(return_value=[]),
                collect_market_frames=Mock(return_value={}),
                BACKFILL_ENABLED=False, update_tpex_otc_index_history=Mock(),
                process_index_charts=Mock(return_value=[]), process_sector_weekly_charts=Mock(return_value=([], {})),
                build_report_universe=Mock(return_value=({}, {})), _market_scan_report=Mock(return_value=[]),
                process_group_for_data_dict=Mock(), get_sorted_custom_group_keys=Mock(return_value=[]),
                build_index_map=Mock(return_value={}), append_index_market_report=Mock(return_value=[]),
                build_sector_monday_message=Mock(return_value="sectors"), build_sector_line_message=Mock(return_value="sectors"),
                stage_daily=line, build_report_payload=Mock(return_value=candidate),
                write_report_json=Mock(side_effect=write), write_report_universe=universe, write_tpex_otc_series=tpex,
                prune_stale_csv=Mock(), push_report_to_github=push,
            )
            def check_status():
                return subprocess.run([sys.executable, str(ROOT / "scripts/report_run_status.py")],
                                      capture_output=True, text=True, timeout=10).returncode
            with patch.multiple(main, **mocks), patch.object(main.kline, "flush_journal"), patch.object(report_json, "is_public_report_owner", return_value=True):
                self.assertIsNone(main.main())
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(report_run_status._read(), ["latest.json: OutputRejected"])
                self.assertEqual(check_status(), 1)
                line.assert_not_called()
                universe.assert_called_once()
                tpex.assert_called_once()
                push.assert_called_once()
                line.reset_mock()
                candidate["markets"][0]["indices"] = [{"symbol": "^TWII", "close": 100}]
                self.assertIsNone(main.main())
                self.assertEqual(json.loads(path.read_text()), candidate)
                self.assertEqual(report_run_status._read(), [])
                self.assertEqual(check_status(), 0)
                line.assert_called_once()
                line.reset_mock()
                universe.side_effect = OSError("universe error")
                tpex.side_effect = ValueError("series error")
                self.assertIsNone(main.main())
                self.assertEqual(report_run_status._read(), ["universe.json write: OSError", "TPEx series: ValueError"])
                self.assertEqual(check_status(), 1)
                self.assertEqual(push.call_count, 3)

    def test_status_check_missing_file_is_failure(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"RUNNER_TEMP": directory}):
            self.assertEqual(report_run_status.main(), 1)
            report_run_status.reset_status()
            self.assertEqual(report_run_status.main(), 0)


class RunDiagnosticsTests(unittest.TestCase):
    def test_report_day_and_monday_flag_use_taipei_even_before_utc_midnight(self):
        from datetime import datetime
        for instant, expected, weekday in [
            ("2026-12-13T15:59:59+00:00", "2026-12-13", 6),
            ("2026-12-13T16:00:00+00:00", "2026-12-14", 0),
            ("2026-12-14T00:00:01+00:00", "2026-12-14", 0),
        ]:
            with self.subTest(instant=instant), patch.object(main, "datetime") as clock:
                clock.now.side_effect = datetime.fromisoformat(instant).astimezone
                day = main.report_day()
                self.assertEqual((day.isoformat(), day.weekday()), (expected, weekday))

    def test_skipped_inputs_log_symbol_and_exception_and_report_counts_only(self):
        import index_history
        import market_scan
        from scripts.saturday_report import merge_us
        import ticker_lists

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"RUNNER_TEMP": tmp}):
            report_run_status.reset_status()
            error = ValueError("not-for-publication")
            with self.assertLogs(level="WARNING") as logs:
                with patch.object(index_history.yf, "download", return_value="raw"), patch.object(
                    index_history, "extract_yfinance_data", side_effect=error
                ):
                    self.assertEqual(index_history.download_index_history("^AXJO"), "raw")
                with patch.object(ticker_lists.requests, "get", side_effect=[
                    Mock(status_code=200, text="證券代號,證券名稱\n2330,台積電\n2454,聯發科"),
                    Mock(status_code=200, **{"json.return_value": []}),
                ]), patch.object(ticker_lists, "register_tw_stock_name", side_effect=error):
                    # The published backup roster is an input, not part of this
                    # two-listed-symbol diagnostic fixture. Never read a live snapshot.
                    ticker_lists.get_tw_tickers(report_dir=tmp, day="2026-12-14")
                Path(tmp, "INTZ.csv").write_text("broken")
                with patch.object(market_scan.kline, "read_csv", side_effect=error):
                    self.assertEqual(market_scan.backfill_short_csvs(["INTZ"], data_dir=tmp), [])
            output = " ".join(logs.output)
            for symbol in ("^AXJO", "2330.TW", "2454.TW", "INTZ"):
                self.assertIn(f"symbol={symbol} error=ValueError", output)
            self.assertNotIn(str(error), output)
            with patch.object(report_json, "build_report_indices", return_value=([], [])), patch.object(
                report_json, "build_report_groups", return_value=[]
            ):
                report = report_json.build_report_payload("2026-12-14", {}, {}, [], {}, {}, [], {}, {})
            self.assertEqual(report["warnings"], [
                "csv-backfill: skipped 1", "index-history-cache: skipped 1", "twse-list: skipped 2"
            ])
            report["scanCoverage"] = {"TW": {}, "US": {}}
            clean = {**report, "warnings": []}
            self.assertEqual(merge_us(clean, report)["warnings"], report["warnings"])
            self.assertNotIn("warnings", merge_us(report, clean))
            report_run_status.reset_status()
            self.assertEqual(report_run_status.skip_warnings(), [])


if __name__ == "__main__":
    unittest.main()
