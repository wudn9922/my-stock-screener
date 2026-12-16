"""Saturday US-only daily refresh, with all data suppliers replaced offline."""
from contextlib import chdir
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import yaml

import _test_paths  # noqa: F401
import main as daily
import report_json
from sector_weekly import SECTOR_CONFIGS
from scripts import saturday_report as saturday
from scripts.output_guard import OutputRejected


def previous():
    tw = {"market": "tw", "symbol": "^TWII", "close": 22100, "asOf": "2026-12-11"}
    us = {"market": "us", "symbol": "^GSPC", "close": 7046.57, "asOf": "2026-12-10"}
    return {
        "version": 1, "reportDate": "2026-12-11", "generatedAt": "2026-12-11T08:47:00Z",
        "markets": [{"key": "tw", "indices": [tw]}, {"key": "us", "indices": [us]}],
        "worldIndices": [tw, us, {"market": "jp", "symbol": "^N225", "close": 38000}],
        "scanCoverage": {"TW": {"requested": 1987, "evaluable": 1952, "asOf": tw["asOf"]},
                         "US": {"requested": 503, "evaluable": 503, "asOf": us["asOf"]}},
        "groups": [{"key": "tw_all", "market": "TW", "items": [{"symbol": "2330.TW", "close": 1880}]},
                   {"key": "us_all", "market": "US", "items": [{"symbol": "AAPL", "close": 340}]}],
        "lineMessages": {"stocks": "previous actual notification"}, "sectors": [],
    }


class SaturdayReportTests(unittest.TestCase):
    def test_us_scan_keeps_tw_markets_groups_and_notifications(self):
        owner = "U" + "a" * 32
        symbols = [f"US{i}" for i in range(503)]
        frame = pd.DataFrame({"Close": range(1, 51), "Volume": 600_000}, index=pd.bdate_range(end="2026-12-11", periods=50))
        indices = [{"ticker": ticker, "name": ticker, "enabled": True} for ticker in saturday.US_INDICES]
        metadata = {f"custom_{market}": {"market": market, "is_custom": True} for market in ("us", "tw")}
        matched = [{"ticker": symbols[0], "chart_data": {"candles": [{"time": "2026-12-11", "close": 50}]}}]
        sectors = [{**sector, "chart_data": matched[0]["chart_data"]} for sector in SECTOR_CONFIGS]
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), (
            patch.dict(os.environ, {"US_SATURDAY_ONLY": "1", "LINE_USER_ID": owner, "SUPABASE_USER_ID": owner,
                                    "ADMIN_LINE_USER_ID": owner, "RUNNER_TEMP": tmp})
        ), patch.object(daily, "datetime") as clock, patch.object(
            daily, "load_configs_from_supabase", return_value=({}, indices, metadata)
        ), patch.object(daily, "get_tw_tickers", side_effect=AssertionError), patch.object(
            daily, "send_line_messages_combined", side_effect=AssertionError
        ), patch("ticker_lists.get_us_tickers", return_value=symbols), patch(
            "market_scan.collect_market_frames", return_value=dict.fromkeys(symbols, frame)
        ) as collect, patch("market_scan._market_scan_report", return_value=matched), patch(
            "sector_weekly.process_sector_weekly_charts", return_value=(sectors, [])
        ), patch(
            "index_charts.process_index_charts"
        ) as charts, patch("index_charts.analyze_index_trend", return_value=""), patch.dict(
            report_json.INDEX_HISTORY_CACHE, {s: {"df": frame} for s in saturday.US_INDICES}
        ), patch("report_metrics.load_benchmark", return_value=frame.Close), patch(
            "report_metrics.build_universe", return_value={"records": []}
        ), patch("report_metrics.make_lookup", return_value=lambda symbol: {}), patch(
            "custom_groups.process_group_for_data_dict"
        ) as group:
            clock.now.return_value = datetime(2026, 12, 12, 8, 47, tzinfo=timezone.utc)
            directory = Path("docs/report")
            directory.mkdir(parents=True)
            path = directory / "latest.json"
            prior = previous()
            path.write_text(json.dumps(prior))
            daily.main()
            collect.assert_called_once_with(symbols)
            charts.assert_called_once_with(indices)
            self.assertEqual([call.args[3] for call in group.call_args_list],
                             ["us_g1", "us_g2", "us_g3", "us_g4", "custom_us"])
            result = json.loads(path.read_text())
            self.assertEqual(len(result["sectors"]), 11)
            self.assertEqual({row["asOf"] for row in result["sectors"]}, {"2026-12-11"})
            self.assertEqual(result["groups"][0], prior["groups"][0])
            self.assertEqual(result["markets"][0], prior["markets"][0])
            self.assertIn(prior["worldIndices"][-1], result["worldIndices"])
            self.assertEqual(result["scanCoverage"]["TW"], prior["scanCoverage"]["TW"])
            self.assertEqual(result["lineMessages"], prior["lineMessages"])
            self.assertEqual(result["groups"][1]["items"][0]["asOf"], "2026-12-11")
            self.assertEqual(result["groups"][1]["scanRule"], "daily-scan-v2")
            self.assertEqual(result["groups"][1]["scanRuleAsOf"], "2026-12-11")
            themes = directory / "themes.json"
            themes.write_text('{"asOf":"2026-12-10"}')
            with self.assertRaisesRegex(ValueError, "US report or themes"):
                saturday.verify_dates(directory, clock.now())
            themes.write_text('{"asOf":"2026-12-11"}')
            saturday.verify_dates(directory, clock.now())
            result["scanCoverage"]["US"]["evaluable"] = 20
            with self.assertRaises(OutputRejected):
                report_json.validate_report(result, prior)

    def test_incomplete_or_mixed_sector_rankings_preserve_previous_week(self):
        prior = previous()
        prior["sectors"] = [{"symbol": c["ticker"], "asOf": "2026-12-04"} for c in SECTOR_CONFIGS]
        current = previous()
        current["scanCoverage"]["US"]["asOf"] = "2026-12-11"
        sectors = [{**row, "asOf": "2026-12-11"} for row in prior["sectors"]]
        for invalid in (sectors[1:], [prior["sectors"][0], *sectors[1:]], [sectors[1], *sectors[1:]]):
            result = saturday.merge_us(prior, {**current, "sectors": invalid})
            self.assertEqual(result["sectors"], prior["sectors"])
            self.assertEqual(result["scanCoverage"]["US"]["asOf"], "2026-12-11")

    def test_holiday_friday_does_not_require_a_nonexistent_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "latest.json").write_text('{"scanCoverage":{"US":{"asOf":"2026-12-24"}}}')
            (directory / "themes.json").write_text('{"asOf":"2026-12-24"}')
            saturday.verify_dates(directory, datetime(2026, 12, 26, 8, 47, tzinfo=timezone.utc))

    def test_separate_saturday_trigger_and_preview_without_delivery(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        self.assertIn("47 8 * * 0-5", (workflows / "schedule.yml").read_text())
        job = (workflows / "schedule-us-saturday.yml").read_text()
        workflow = yaml.safe_load(job)
        self.assertEqual(workflow[True]["schedule"], [{"cron": "47 8 * * 6"}])
        self.assertFalse(workflow[True]["workflow_dispatch"]["inputs"]["delivery"]["default"])
        self.assertIn("github.ref == 'refs/heads/main'", workflow["jobs"]["build"]["if"])
        self.assertIn("github.event.workflow_run.display_title == 'Saturday US publication'",
                      (workflows / "generated-pages.yml").read_text())
        self.assertIn("US_SATURDAY_ONLY: '1'", job)
        self.assertIn("python scripts/build_themes.py --market us", job)
        self.assertIn("default: false", job)
        self.assertIn("if: needs.delivery-slot.outputs.slot != ''\n        run: python scripts/generated_branch.py publish daily", job)
        for name in ("themes-tw.yml", "universe-full.yml", "financials.yml"):
            self.assertNotIn("Saturday US Screener", (workflows / name).read_text())
