"""Production-shaped, offline 12/31 partial publication → same-slot repair → single LINE intent."""
import base64
from contextlib import chdir
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import pandas as pd

import report_json
import ticker_lists
from scripts import daily_market_recovery as repair, scheduled_workflow_guard as guard
from scripts.output_guard import OutputRejected
from tests.test_latest_report_gate import fixture


SLOT = "2026-12-31T08:47:00+00:00"
DAY = "2026-12-31"
OLD = "2026-12-30"


def report(tw, us):
    value = fixture(DAY)
    for entry in value["markets"]:
        for row in entry["indices"]:
            row["asOf"] = tw if entry["key"] == "tw" else us
            row["market"] = entry["key"]
            row["lineText"] = "🔺 測試指數"
    value["worldIndices"] = [entry["indices"][0] for entry in value["markets"]]
    value["scanCoverage"] = {"TW": {"asOf": tw, "requested": 1999, "evaluable": 1940},
                             "US": {"asOf": us, "requested": 503, "evaluable": 503}}
    value["generatedAt"] = "2026-12-31T09:25:25+00:00"
    return value


def partial(market="TW"):
    d = report(OLD, OLD if market == "TW" else "2026-12-29")
    day = d["scanCoverage"][market]["asOf"]
    d["marketUpdates"] = {market: {"status": "retained", "asOf": day, "reason": "本次沿用"}}
    d["warnings"] = ["已記錄的其他提醒", "本次沿用"]
    d["reportDate"] = OLD
    return d


class DailyRecoveryTest(unittest.TestCase):
    def test_three_slow_timeouts_recover_a_roster_not_old_prices(self):
        # Daily scanned 1095/1999 names before the fix. All observations in the
        # saved universe are a day old; their prices never enter scanCoverage.
        listed = range(1100, 2195)
        twse = Mock(status_code=200, text="證券代號,證券名稱\n" + "\n".join(f"{n},上市" for n in listed))
        rows = [[f"{n}.TWO", "上櫃", OLD] for n in range(6000, 6904)]
        rows.extend([["7777.TWO", "已停更", "2026-11-20"], ["99999.TWO", "錯誤代號", OLD]])
        universe = {"fields": ["symbol", "name", "asOf"], "markets": {
            "TW": {"scope": "full", "asOf": OLD, "rows": rows}}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"universe.json"
            path.write_text(json.dumps(universe))
            updates = {}
            with patch.object(ticker_lists.requests, "get",
                              side_effect=[twse, *[ticker_lists.requests.Timeout() for _ in range(3)]]) as http, \
                    patch.object(ticker_lists.time, "sleep") as wait:
                names = ticker_lists.get_tw_tickers(day=DAY, report_dir=folder, market_updates=updates)
            self.assertEqual(len(names), 1999)
            self.assertNotIn("7777.TWO", names)
            self.assertEqual([c.kwargs["timeout"] for c in http.call_args_list[1:]], [(10, 45)] * 3)
            self.assertEqual([c.args[0] for c in wait.call_args_list], [3, 8])
            self.assertIn("上櫃名單沿用 2026/12/30", updates["TW"]["rosterNote"])
            self.assertEqual(updates["TW"]["rosterCount"], 904)
            current = report(DAY, OLD)
            current["marketUpdates"] = updates
            previous = report(OLD, "2026-12-29")
            previous["reportDate"] = OLD
            latest = Path(folder)/"latest.json"
            latest.write_text(json.dumps(previous))
            current["scanCoverage"]["TW"]["requested"] = len(names)
            with patch.object(report_json, "is_public_report_owner", return_value=True):
                report_json.write_report_json(current, folder, source_user_id="owner", allow_partial=True)
            result = json.loads(latest.read_text())
            self.assertEqual(result["scanCoverage"]["TW"]["asOf"], DAY)
            self.assertNotEqual(result["marketUpdates"]["TW"]["status"], "retained")
            current["scanCoverage"]["TW"]["evaluable"] = 1077  # candidate names do not count as valid quotes
            with self.assertRaises(OutputRejected):
                report_json.validate_report(current, previous)
            for t, scope in (("2026-11-20", "full"), ("2027-01-04", "full"), (DAY, "liquid")):
                universe["markets"]["TW"].update(asOf=t, scope=scope)
                path.write_text(json.dumps(universe))
                self.assertEqual(ticker_lists.saved_tpex_roster(folder, DAY), ({}, None))

    def test_daily_entry_runs_only_the_held_tw_scan_at_the_original_session(self):
        import main as daily
        owner = "U" + "a" * 32
        tickers = [f"{i}.TWO" for i in range(4000, 5940)]
        frame = pd.DataFrame({"Close": range(1, 51), "Volume": 600000}, index=pd.bdate_range(end=DAY, periods=50))
        indices = [{"ticker": s, "name": s, "enabled": True} for s in ("^TWII", "^TWOII")]
        matched = [{"ticker": tickers[0], "chart_data": {"candles": [{"time": DAY, "close": 50}]}}]
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), (
            patch.dict(os.environ, {"LINE_USER_ID": owner, "SUPABASE_USER_ID": owner, "ADMIN_LINE_USER_ID": owner,
                                    "ATLAS_LINE_SLOT": SLOT, "ATLAS_DAILY_RETRY_MARKET": "TW", "RUNNER_TEMP": tmp})
        ), patch.object(daily, "load_configs_from_supabase", return_value=({}, indices, {})), (
            patch("ticker_lists.get_tw_tickers", return_value=tickers)
        ), patch("ticker_lists.get_us_tickers", side_effect=AssertionError), (
            patch("market_scan.collect_market_frames", return_value=dict.fromkeys(tickers, frame))
        ) as collect, patch("market_scan._market_scan_report", return_value=matched), (
            patch("tpex_otc.update_tpex_otc_index_history")
        ), patch("index_charts.process_index_charts"), patch("index_charts.analyze_index_trend", return_value=""), (
            patch.dict(report_json.INDEX_HISTORY_CACHE, {r["ticker"]: {"df": frame} for r in indices})
        ), patch("report_metrics.load_benchmark", return_value=frame.Close), (
            patch("report_metrics.build_universe", return_value={"records": []})
        ), patch("report_metrics.make_lookup", return_value=lambda symbol: {}), (
            patch("custom_groups.process_group_for_data_dict")
        ), patch.object(repair, "stage_daily") as stage:
            path = Path("docs/report/latest.json")
            path.parent.mkdir(parents=True)
            before = partial()
            path.write_text(json.dumps(before))
            daily.main()
            collect.assert_called_once_with(tickers)
            final = json.loads(path.read_text())
            self.assertEqual(final["scanCoverage"]["TW"], {"asOf": DAY, "requested": len(tickers), "evaluable": len(tickers)})
            self.assertEqual(final["scanCoverage"]["US"], before["scanCoverage"]["US"])
            self.assertNotIn("marketUpdates", final)
            self.assertEqual(stage.call_args.args[0], DAY)

    def test_official_or_saved_symbols_survive_an_unusable_display_name(self):
        twse = Mock(status_code=200, text="證券代號,證券名稱\n2330,台積電")
        entries = {"6104.TWO": "甲", "6488.TWO": "乙"}
        for origin in ("live", "saved"):
            doc = [{"SecuritiesCompanyCode": s[:4], "CompanyName": n} for s, n in entries.items()]
            tpex = Mock(status_code=200, **{"json.return_value": doc if origin == "live" else []})
            def register(sym, name):
                if name == "乙":
                    raise ValueError("unusable display name")
            with self.subTest(origin=origin), patch.object(ticker_lists.requests, "get", side_effect=[twse, tpex]), (
                patch.object(ticker_lists, "saved_tpex_roster", return_value=(entries, OLD))
            ) as fallback, patch.object(ticker_lists, "register_tw_stock_name", register), (
                patch.object(ticker_lists, "record_skip")
            ) as note:
                self.assertEqual(ticker_lists.get_tw_tickers(day=DAY), ["2330.TW", *entries])
                self.assertEqual(fallback.call_count, int(origin == "saved"))
                self.assertEqual(note.call_args.args[:2], ("tpex-list-name", "6488.TWO"))

    def guard_cli(self, state, *, attempted=False):
        def fetch(path):
            path = urlsplit(path)
            if path.path == "actions/runs/10":
                return {"created_at": "2026-12-31T16:45:00+00:00"}
            if path.path.startswith("actions/workflows"):
                return {"workflow_runs": [{"id": 9, "created_at": "2026-12-31T09:15:00+00:00",
                         "head_branch": "main", "event": "workflow_dispatch", "status": "completed"}]}
            if path.path == "contents/docs/report/latest.json":
                self.assertEqual(path.query, "ref=generated")
                return {"size": 10000, "type": "file", "encoding": "base64",
                        "content": base64.b64encode(json.dumps(state).encode()).decode()}
            self.assertEqual(path.path, "actions/runs/9/attempts/1/jobs")
            names = [guard.EXTERNAL_OPT_IN, f"{guard.RECEIPT} {SLOT}"]
            if attempted:
                names.append(f"{guard.DAILY_RECOVERY} {SLOT}")
            return {"jobs": [{"name": "build", "status": "completed", "steps": [
                {"name": n, "completed_at":"2026-12-31T09:30:00Z","status":"completed","conclusion":"success"} for n in names]}]}

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)/"result"
            env = {"GITHUB_REPOSITORY":"test/repo", "GITHUB_REF":"refs/heads/main", "GITHUB_EVENT_NAME":"schedule",
                   "GITHUB_RUN_ID":"10", "GITHUB_RUN_ATTEMPT":"1", "GENERATED_BRANCH_MODE":"1", "GITHUB_OUTPUT":str(out)}
            with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["guard","schedule.yml"]), \
                    patch.object(guard, "github_request", return_value=fetch):
                guard.main()
            return dict(line.split("=", 1) for line in out.read_text().splitlines())

    def test_rate_limit_and_non_retryable_bad_payload_do_not_hammer_tpex(self):
        twse = Mock(status_code=200, text="證券代號,證券名稱\n2330,台積電")
        for otc in (Mock(status_code=429), Mock(status_code=403), Mock(status_code=200, **{"json.return_value": {}})):
            with tempfile.TemporaryDirectory() as folder, patch.object(ticker_lists.requests, "get",
                    side_effect=[twse, otc]) as http, patch.object(ticker_lists.time, "sleep") as wait:
                self.assertEqual(ticker_lists.get_tw_tickers(report_dir=folder, day=DAY), ["2330.TW"])
                self.assertEqual(http.call_count, 2)
                wait.assert_not_called()

    def test_published_receipt_is_not_proof_that_both_markets_updated(self):
        for market in ("TW", "US"):
            out = self.guard_cli(partial(market))
            self.assertEqual((out["skip"], out["retry_market"], out["slot"]), ("false", market, SLOT))
        for state in (report(DAY, OLD), {**partial(), "generatedAt": "2026-12-30T09:25:00Z"}):
            out = self.guard_cli(state)
            self.assertEqual(out["skip"], "true")
            self.assertNotIn("retry_market", out)
        self.assertEqual(self.guard_cli(partial(), attempted=True)["skip"], "true")

    def test_only_rejected_market_rebuilt_and_unproven_or_wrong_session_never_staged(self):
        for market in ("TW", "US"):
            for mode in ("success", "stale", "low-coverage"):
                with self.subTest(market=market, mode=mode), tempfile.TemporaryDirectory() as folder:
                    latest = Path(folder)/"latest.json"
                    prior = partial(market)
                    latest.write_text(json.dumps(prior))
                    old_bytes = latest.read_bytes()
                    wanted = DAY if market == "TW" else OLD
                    fixed = report(DAY, OLD)
                    other = "US" if market == "TW" else "TW"
                    next(g for g in fixed["groups"] if g["market"] == other)["items"][0]["symbol"] = "UNAPPROVED"
                    if mode == "stale":
                        fixed["scanCoverage"][market]["asOf"] = prior["scanCoverage"][market]["asOf"]
                    if mode == "low-coverage":
                        fixed["scanCoverage"][market]["evaluable"] = 15
                    with patch.object(repair, "build_tw", return_value=fixed) as tw, \
                            patch("scripts.saturday_report.build_us", return_value=fixed) as us, \
                            patch.object(report_json, "is_public_report_owner", return_value=True), \
                            patch.object(repair, "stage_daily") as stage:
                        if mode == "success":
                            repair.recover(market, SLOT, "owner", {}, {}, {}, report_dir=folder)
                            final = json.loads(latest.read_text())
                            self.assertEqual(final["scanCoverage"][market]["asOf"], wanted)
                            self.assertEqual(final["scanCoverage"][other], prior["scanCoverage"][other])
                            self.assertNotIn("UNAPPROVED", str(final))
                            self.assertNotIn("marketUpdates", final)
                            self.assertEqual(final["warnings"], ["已記錄的其他提醒"])
                            self.assertEqual(stage.call_args.args[0], DAY)
                        else:
                            with self.assertRaises(OutputRejected):
                                repair.recover(market, SLOT, "owner", {}, {}, {}, report_dir=folder)
                            self.assertEqual(latest.read_bytes(), old_bytes)
                            stage.assert_not_called()
                        self.assertEqual((tw.call_count, us.call_count), (1, 0) if market == "TW" else (0, 1))
