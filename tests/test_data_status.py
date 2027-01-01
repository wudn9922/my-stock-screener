import sys
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import io

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from build_data_status import SOURCES, Source, build, evaluate, expected_date, workflow_status, github_json, WORKFLOWS
from market_holds import archive_blocks
from data_status_history import FILENAME, update as update_history


def now(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class DataStatusTests(unittest.TestCase):
    def test_us_sec_rotation_held_count_is_not_an_outage_or_proof_of_a_run(self):
        at = now("2026-12-16T20:00:00Z")
        valid = {"checkedOn": "2026-12-16", "listed": 4_900, "held": 3_001,
                 "status": "checked", "requested": 32, "updated": 2}
        cases = (
            ("checked", {}, "ok", "3,001 檔過期或未取得"),
            ("no-request", {"status": "no-request", "requested": 0, "updated": 0}, "ok", "3,001 檔"),
            ("source-hold", {"status": "source-hold", "held": 0}, "late", "SEC 來源中斷"),
            ("no-contact", {"status": "no-contact", "requested": 0, "updated": 0}, "late", "未能連線 SEC"),
            ("unverified", {"status": "unchecked"}, "missing", "缺少可驗證"),
            ("malformed", {"held": "3001"}, "missing", "缺少可驗證"),
            ("false contact", {"status": "no-contact"}, "missing", "缺少可驗證"),
            ("future", {"checkedOn": "2026-12-17"}, "missing", "日期在未來"),
            ("old", {"checkedOn": "2026-12-01"}, "stale", "3,001 檔"),
        )
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "docs/report/financials/index.json"
            index.parent.mkdir(parents=True)
            for name, patch_values, expected, detail in cases:
                with self.subTest(name=name):
                    index.write_text(json.dumps({"version": 1, "usSecMarketRotation": valid | patch_values}))
                    history = []
                    result = build(directory, at, history=history)
                    row = next(row for row in result["sources"] if row["id"] == "us-sec-market-rotation")
                    self.assertEqual(row["status"], expected, row["reason"])
                    self.assertIn(detail, row["reason"])
                    if expected != "ok":
                        self.assertNotIn("已達正常更新範圍", row["reason"])
                    journal = next(row for row in history if row["id"] == "us-sec-market-rotation")
                    self.assertEqual(journal["status"], expected)
                    if expected in ("late", "missing"):
                        self.assertIsNone(journal["lastSuccessAt"])

            # A UTC check after midnight is not a record from the future
            # just because the NYSE calendar is still on the previous date.
            after_utc_midnight = now("2026-12-17T00:20:00Z")
            index.write_text(json.dumps({"version": 1, "usSecMarketRotation": valid | {
                "checkedOn": "2026-12-17",
            }}))
            result = build(directory, after_utc_midnight)
            row = next(row for row in result["sources"] if row["id"] == "us-sec-market-rotation")
            self.assertEqual(row["status"], "ok", row["reason"])
            self.assertEqual(row["dataDate"], "2026-12-17")

            index.write_text(json.dumps({"version": 1, "generatedAt": at.isoformat()}))
            result = build(directory, at)
            row = next(row for row in result["sources"] if row["id"] == "us-sec-market-rotation")
            self.assertEqual(row["status"], "missing")
            self.assertIn("尚無可驗證", row["reason"])

    def test_history_retains_thirty_taipei_calendar_days_across_midnight(self):
        source = {"kind": "source", "id": "rates", "status": "ok",
                  "reasonCode": "within-window", "lastSuccessAt": "2026-10-31"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / FILENAME
            older = now("2026-10-31T15:59:59Z")  # Oct 31, Taipei.
            boundary = older + timedelta(seconds=1)  # Nov 1, Taipei.
            update_history(path, older, [source])
            update_history(path, boundary, [source])
            update_history(path, now("2026-11-30T15:59:59Z"), [source])
            rows = list(map(json.loads, path.read_text().splitlines()))
            self.assertEqual([r["observedAt"] for r in rows], [
                "2026-10-31T16:00:00+00:00", "2026-11-30T15:59:59+00:00"])
            new_day = now("2026-11-30T16:00:00Z")  # Dec 1, Taipei.
            update_history(path, new_day, [])
            self.assertEqual(len(path.read_text().splitlines()), 1)

    def test_history_same_day_dedupes_time_only_changes_and_keeps_recovery(self):
        start = now("2026-12-04T05:00:00Z")
        success = {"kind": "workflow", "id": "schedule.yml", "status": "success",
                   "reasonCode": "schedule-ok", "lastSuccessAt": "2026-12-04T04:20:00Z"}
        failed = {**success, "status": "failure", "lastSuccessAt": "2026-12-03T04:20:00Z"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / FILENAME
            update_history(path, start, [success])
            first = path.read_bytes()
            update_history(path, start + timedelta(minutes=1), [{**success, "lastSuccessAt": start.isoformat()}])
            self.assertEqual(path.read_bytes(), first)
            update_history(path, start + timedelta(minutes=2), [failed])
            update_history(path, start + timedelta(minutes=3), [success])
            rows = list(map(json.loads, path.read_text().splitlines()))
            self.assertEqual([r["status"] for r in rows], ["success", "failure", "success"])
            self.assertEqual(rows[1]["lastSuccessAt"], success["lastSuccessAt"])
            latest = path.read_bytes()
            update_history(path, start, [failed])
            self.assertEqual(path.read_bytes(), latest)  # No truncation on a replay.

    def test_history_only_projects_stable_source_and_workflow_fields(self):
        as_of = now("2026-12-04T10:00:00Z")
        history = []
        def request(path, repository, token):
            return {"workflow_runs": [{
                "status": "completed", "conclusion": "success", "updated_at": "2026-12-04T09:15:00Z",
                "actor": {"login": "secret-test-actor"}, "run_started_at": "2026-12-04T09:00:00Z",
            }]}
        runs = workflow_status("a/b", "secret-test-token", request, as_of, history)
        with tempfile.TemporaryDirectory() as directory:
            output = build(directory, as_of, workflows=runs, history=history)
            self.assertEqual(output, build(directory, as_of, workflows=runs))
        self.assertEqual(len(history), len(WORKFLOWS) + len(SOURCES))
        index = {(row["kind"], row["id"]): row for row in history}
        self.assertEqual(index[("workflow", "schedule.yml")], {
            "kind": "workflow", "id": "schedule.yml", "status": "success",
            "lastSuccessAt": "2026-12-04T09:15:00+00:00", "reasonCode": "schedule-ok"})
        self.assertEqual(index[("workflow", "financials.yml")]["lastSuccessAt"], "2026-12-04T09:15:00+00:00")
        self.assertEqual(index[("source", "rates")]["reasonCode"], "input-unavailable")
        self.assertNotIn("secret-test", json.dumps(history))

    def test_source_history_never_attributes_wrapper_refresh_to_one_source(self):
        tpex_source = next(s for s in SOURCES if s.id == "chips-tpex")
        # Even a bundle exposing its own generatedAt cannot prove a per-source refresh.
        source = replace(tpex_source, generated_field="generatedAt")
        history = []
        for at, status, day in (
                ("2026-10-27T14:00:00Z", "ok", "2026-10-27"),
                ("2026-10-28T14:00:00Z", "stale", "2026-10-27"),
                ("2026-10-29T14:00:00Z", "ok", "2026-10-29")):
            payload = {"generatedAt": at, "sources": {
                "tpex": {"asOf": day, "status": status},
                "twse": {"asOf": at[:10], "status": "ok"},
            }}
            row = evaluate(source, payload, now(at), history=history)
            self.assertEqual(row, evaluate(source, payload, now(at)))
            self.assertEqual(row["generatedAt"], now(at).isoformat())
        self.assertEqual([row["lastSuccessAt"] for row in history],
                         ["2026-10-27", "2026-10-27", "2026-10-29"])
        self.assertEqual([row["reasonCode"] for row in history],
                         ["within-window", "upstream-retained", "within-window"])

    def test_corrupt_history_does_not_change_cli_snapshot_or_repeat_corrupt_payload(self):
        from build_data_status import main
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "data-status.json"
            history = report.with_name(FILENAME)
            args = ["build_data_status.py", "--root", directory, "--output", str(report),
                    "--now", "2026-12-04T10:00:00Z", "--offline"]
            with patch.object(sys, "argv", args):
                main()
                expected = report.read_bytes()
                before = history.read_bytes()
                history.write_bytes(before + b"incomplete-private-detail-\xff")
                main()
                self.assertEqual(report.read_bytes(), expected)
                self.assertEqual(history.read_bytes(), before)
                with patch("build_data_status.data_status_history.update", side_effect=OSError("secret")):
                    main()
                self.assertEqual(report.read_bytes(), expected)

    def test_unrepresentable_cron_only_marks_affected_schedule_unknown(self):
        timestamp = "2026-12-04T09:35:00Z"
        def request(path, repository, token):
            return {"workflow_runs": [{"status": "completed", "conclusion": "success", "updated_at": timestamp}]}

        for cron in ("0 8 * * MON", "0 8 29 2 *"):
            with self.subTest(cron=cron), patch.dict("build_data_status.workflow_cadence.SCHEDULES",
                                                     {"schedule.yml": ("每日報告", (cron,))}):
                rows = workflow_status("a/b", "", request, now("2026-12-04T10:00:00Z"))
                by_file = {r["file"]: r for r in rows}
                self.assertEqual(set(by_file), set(WORKFLOWS))
                self.assertEqual(by_file["schedule.yml"]["conclusion"], "success")
                self.assertEqual(by_file["schedule.yml"]["cadence"], {
                    "cron": [cron], "expectedIntervalMinutes": None, "status": "unknown",
                    "lastSuccessAt": "2026-12-04T09:35:00+00:00"})
                self.assertEqual(by_file["daily-watchdog.yml"]["cadence"]["status"], "ok")

    def test_incomplete_actions_responses_are_local_to_one_workflow(self):
        from http.client import IncompleteRead
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                def request(path, repository, token, *, fallback=fallback):
                    if "schedule.yml" not in path:
                        return {"workflow_runs": []}
                    if fallback and "status=success" not in path:
                        return {"workflow_runs": [{"status": "completed", "conclusion": "failure"}]}
                    raise IncompleteRead(b"private response")

                rows = workflow_status("a/b", "", request, now("2026-12-04T10:00:00Z"))
                by_file = {r["file"]: r for r in rows}
                self.assertEqual(set(by_file), set(WORKFLOWS))
                row = by_file["schedule.yml"]
                self.assertEqual(row["cadence"]["status"], "unknown")
                self.assertEqual(row["conclusion"], "failure" if fallback else None)
                self.assertIn("IncompleteRead", row["reason"])
                self.assertNotIn("private", json.dumps(rows))
                self.assertEqual(by_file["daily-watchdog.yml"]["cadence"]["status"], "missing")

    def test_success_after_as_of_does_not_hide_prior_success(self):
        def completed(when):
            return {"status": "completed", "conclusion": "success", "updated_at": when}
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                def request(path, repository, token, *, fallback=fallback):
                    if fallback and "status=success" not in path:
                        return {"workflow_runs": [{"status": "in_progress"}]}
                    return {"workflow_runs": [completed("2026-12-04T10:00:01Z"),
                                              completed("2026-12-04T10:00:00Z")]}

                row = workflow_status("a/b", "", request, now("2026-12-04T10:00:00Z"))[0]
                self.assertEqual(row["cadence"]["lastSuccessAt"], "2026-12-04T10:00:00+00:00")
                self.assertEqual(row["cadence"]["status"], "ok")

    def test_universe_counts_describe_exclusions_not_lagging_published_rows(self):
        at = now("2026-12-04T18:00:00Z")
        for market in ("TW", "US"):
            with self.subTest(market=market):
                source = next(s for s in SOURCES if s.id == f"universe-{market.lower()}")
                counts = {"stale": 2, "missing": 1}
                # Older dates on included stocks are not part of either exclusion count.
                doc = {"generatedAt": at.isoformat(), "markets": {market: {
                    "asOf": "2026-12-04", "counts": counts, "rows": [{"date": "2026-12-03"}]}}}
                row = evaluate(source, doc, at)
                self.assertEqual(row["counts"], counts)
                self.assertIn("未列入選股名單：近 5 個交易日無日 K 2 檔、歷史日 K 不完整 1 檔", row["reason"])
                self.assertIn("不含已列入、但資料日較早", row["reason"])

    def test_extended_quotes_reports_coverage_not_trade_time(self):
        source = next(s for s in SOURCES if s.id == "extended-quotes")
        now = datetime(2026, 12, 4, 15, tzinfo=UTC)
        doc = {"version": 1, "generatedAt": now.isoformat(), "counts": {"stale": 268, "missing": 2},
               "rosterValidated": True}
        status = evaluate(source, doc, now)
        self.assertEqual(status["counts"], {"stale": 268, "missing": 2})
        self.assertIn("48 小時", status["reason"])
        self.assertIn("24 小時", evaluate(source, {**doc, "maxUnattemptedHours": 24.0}, now)["reason"])
        self.assertEqual(evaluate(source, {**doc, "maxUnattemptedHours": "48"}, now)["status"], "missing")
        self.assertEqual(evaluate(source, {**doc, "counts": {"stale": -1}}, now)["status"], "missing")

    def test_former_quote_coverage_is_separate_and_can_only_downgrade(self):
        source = next(s for s in SOURCES if s.id == "extended-quotes")
        observed = now("2026-12-14T04:55:00Z")
        doc = {"version": 1, "generatedAt": "2026-12-12T01:49:44.499296+00:00",
               "counts": {"stale": 0, "missing": 0}, "activeSymbols": 190, "formerSymbols": 373,
               "formerStale": 243, "maxUnattemptedHours": 48.0, "rosterValidated": True, "expiredRemoved": 0}
        history = []
        row = evaluate(source, doc, observed, history=history)
        self.assertEqual((row["status"], row["lagTradingDays"], row["counts"]), ("late", 0, doc["counts"]))
        self.assertEqual(history[0]["reasonCode"], "late-source")
        self.assertIn("243/373 檔（65.1%）", row["reason"])
        for state, explanation in (("retained", "沿用前版"), ("missing", "暫無可驗證的前版")):
            with self.subTest(ipo=state):
                summary = evaluate(source, {**doc, "ipo": {"state": state}}, observed)
                self.assertIn("243/373", summary["reason"])
                self.assertIn(explanation, summary["reason"])
        self.assertNotIn("已達正常更新範圍", row["reason"])
        for total, expired, expected in [(0, 0, "ok"), (5, 1, "ok"), (4, 1, "late"), (1, 2, "missing")]:
            sample = {**doc, "formerSymbols": total, "formerStale": expired}
            self.assertEqual(evaluate(source, sample, observed)["status"], expected)
        self.assertEqual(evaluate(source, doc, observed + timedelta(days=6))["status"], "stale")

    def test_world_pending_close_matches_publish_grace_and_cannot_hide_lag(self):
        for key in ("usdjpy", "gold"):
            source = next(s for s in SOURCES if s.id == f"world-{key}")
            asset = {"asOf": "2026-12-24", "status": "ok", "pendingClose": {
                "date": "2026-12-25", "dueAt": "2026-12-26T08:00:00+00:00",
            }}
            document = {"series": {key: asset}}
            with self.subTest(key=key):
                early = evaluate(source, document, now("2026-12-26T05:32:33Z"))
                self.assertEqual((early["status"], early["lagTradingDays"], early["expectedDate"]),
                                 ("ok", 0, "2026-12-24"))
                self.assertIn("來源尚未提供 2026-12-25 收盤價", early["reason"])
                self.assertNotIn("來源本次更新失敗", early["reason"])
                for cutoff, status, lag, expected, code in (
                    ("2026-12-26T08:00:00Z", "ok", 1, "2026-12-25", "within-window"),
                    ("2026-12-28T07:59:59Z", "ok", 1, "2026-12-25", "within-window"),
                    ("2026-12-29T08:00:00Z", "late", 2, "2026-12-28", "late-source"),
                    ("2026-12-30T08:00:00Z", "stale", 3, "2026-12-29", "stale-source"),
                ):
                    # A cached pending row, with no new producer run, ages exactly like an ordinary close.
                    history = []
                    result = evaluate(source, document, now(cutoff), history=history)
                    self.assertEqual((result["status"], result["lagTradingDays"], result["expectedDate"]), (status, lag, expected))
                    self.assertEqual(history[0]["reasonCode"], code)
                    self.assertIn("來源尚未提供 2026-12-25 收盤價", result["reason"])
                    self.assertNotIn("失敗", result["reason"])
                    if status != "ok":
                        self.assertIn(f"最後有效資料日 2026-12-24，落後 {lag} 個交易日", result["reason"])
                        self.assertNotIn("已達正常更新範圍", result["reason"])

    def test_fx_retention_and_calendar_lag_do_not_issue_contradictory_messages(self):
        source = next(s for s in SOURCES if s.id == "world-usdjpy")
        observed = now("2026-12-14T04:55:00Z")
        for day, state, expected, lag in [("11", "ok", "ok", 0), ("11", "stale", "stale", 0),
                                          ("09", "ok", "late", 2), ("08", "ok", "stale", 3)]:
            doc = {"series": {"usdjpy": {"asOf": "2026-12-" + day, "status": state,
                   "fetchedAt": "2026-12-13T13:40:48+00:00", "checkedAt": "2026-12-13T17:20:34+00:00"}}}
            row = evaluate(source, doc, observed)
            self.assertEqual((row["status"], row["lagTradingDays"]), (expected, lag))
            self.assertEqual("已達正常更新範圍" in row["reason"], expected == "ok")
            if expected != "ok":
                self.assertIn("最後有效資料日 2026-12-" + day, row["reason"])
                self.assertIn(f"落後 {lag} 個交易日", row["reason"])
            if state == "stale":
                self.assertIn("最後成功擷取日 2026-12-13（台北）", row["reason"])

    def test_large_archive_manifest_uses_authenticated_raw_media_without_a_base64_envelope(self):
        manifest = {'version': 2, 'markets': {'tw': {'lastDate': '2026-11-04'}}, 'bySymbol': {'synthetic': 'x' * 1_100_000}}
        with patch('build_data_status.urlopen', return_value=io.BytesIO(json.dumps(manifest).encode())) as request:
            result = github_json('contents/manifest.json?ref=kline-archive', 'example/repo', 'synthetic-token', accept='application/vnd.github.raw+json')
        self.assertEqual(result['markets']['tw']['lastDate'], '2026-11-04')
        sent = request.call_args.args[0]
        self.assertEqual(sent.get_header('Accept'), 'application/vnd.github.raw+json')
        self.assertEqual(sent.get_header('Authorization'), 'Bearer synthetic-token')
        self.assertNotIn('synthetic-token', sent.full_url)
    tw = Source("test", "測試", "TW", "x.json", "asOf")
    us = Source("test", "測試", "US", "x.json", "asOf", calendar="XNYS", publish_minutes=360)

    def test_weekend_is_not_late(self):
        row = evaluate(self.tw, {"asOf": "2026-10-23", "generatedAt": "2026-10-23T10:00:00Z"}, now("2026-10-25T12:00:00Z"))
        self.assertEqual((row["status"], row["lagTradingDays"], row["expectedDate"]), ("ok", 0, "2026-10-23"))

    def test_taiwan_national_holiday(self):
        self.assertEqual(expected_date(self.tw, now("2026-10-09T15:00:00Z")), "2026-10-08")

    def test_us_independence_holiday(self):
        self.assertEqual(expected_date(self.us, now("2026-07-04T14:00:00Z")), "2026-07-02")

    def test_lag_one_and_three_sessions(self):
        for day, status, lag in [("2026-10-27", "late", 1), ("2026-10-22", "stale", 3)]:
            row = evaluate(self.tw, {"asOf": day, "generatedAt": "2026-10-28T09:00:00Z"}, now("2026-10-28T10:00:00Z"))
            self.assertEqual((row["status"], row["lagTradingDays"]), (status, lag))

    def test_breakouts_are_weekly_without_diluting_daily_sources(self):
        sources = {source.id: source for source in SOURCES}
        tw = sources['breakouts-tw']
        us = sources['breakouts-us']
        self.assertEqual((tw.kind, tw.normal_delay, tw.stale_after), ('weekly', 6, 7))
        self.assertEqual((us.kind, us.normal_delay, us.stale_after), ('weekly', 6, 7))
        at = now('2026-11-21T20:00:00Z')
        def report(day):
            return {'markets': {'tw': {'asOf': day}, 'us': {'asOf': day}}, 'generatedAt': at.isoformat()}
        self.assertEqual(evaluate(tw, report('2026-11-13'), at)['status'], 'ok')
        self.assertEqual(evaluate(us, report('2026-11-13'), at)['status'], 'ok')
        self.assertEqual(evaluate(tw, report('2026-11-11'), at)['status'], 'stale')
        self.assertIn('每週更新一次（週六）', evaluate(tw, report('2026-11-13'), at)['reason'])
        daily = sources['universe-tw']
        self.assertEqual(evaluate(daily, {'markets': {'TW': {'asOf': '2026-11-13', 'counts': {'stale': 0, 'missing': 0}}},
                                          'generatedAt': at.isoformat()}, at)['status'], 'stale')

    def test_daily_pipeline_timing_is_not_late(self):
        sources = {source.id: source for source in SOURCES}
        tw, us = sources["universe-tw"], sources["universe-us"]
        # Taipei 18:35 on Oct 27: today's TW report has not run yet (it lands ~23:30).
        self.assertEqual(evaluate(tw, {"markets": {"TW": {"asOf": "2026-10-26", "counts": {"stale": 0, "missing": 0}}}, "generatedAt": "2026-10-26T15:30:00Z"}, now("2026-10-27T10:35:00Z"))["status"], "ok")
        # After that night's run window, a missing Oct 27 TW update is late.
        self.assertEqual(evaluate(tw, {"markets": {"TW": {"asOf": "2026-10-26", "counts": {"stale": 0, "missing": 0}}}, "generatedAt": "2026-10-26T15:30:00Z"}, now("2026-10-27T18:00:00Z"))["status"], "late")
        # Taipei morning/afternoon of Oct 28: the US Oct 27 session arrives with that night's run.
        self.assertEqual(evaluate(us, {"markets": {"US": {"asOf": "2026-10-26", "counts": {"stale": 0, "missing": 0}}}, "generatedAt": "2026-10-27T15:30:00Z"}, now("2026-10-28T10:35:00Z"))["status"], "ok")
        self.assertEqual(evaluate(us, {"markets": {"US": {"asOf": "2026-10-26", "counts": {"stale": 0, "missing": 0}}}, "generatedAt": "2026-10-27T15:30:00Z"}, now("2026-10-28T19:00:00Z"))["status"], "late")

    def test_publication_grace_and_dst(self):
        # US Oct 27 close at 20Z, +6h availability at Taiwan Oct 28 10:00.
        self.assertEqual(expected_date(self.us, now("2026-10-28T01:59:00Z")), "2026-10-26")
        self.assertEqual(expected_date(self.us, now("2026-10-28T02:00:00Z")), "2026-10-27")
        self.assertEqual(expected_date(self.us, now("2026-11-04T02:59:00Z")), "2026-11-02")
        self.assertEqual(expected_date(self.us, now("2026-11-04T03:00:00Z")), "2026-11-03")
        self.assertEqual(expected_date(self.tw, now("2026-10-28T07:29:00Z")), "2026-10-27")
        self.assertEqual(expected_date(self.tw, now("2026-10-28T07:30:00Z")), "2026-10-28")

    def test_early_close_uses_calendar(self):
        self.assertEqual(expected_date(self.us, now("2026-11-28T00:01:00Z")), "2026-11-27")

    def test_sec_generated_utc_date_at_new_york_midnight_boundary(self):
        sec = next(s for s in SOURCES if s.id == "sec")
        # data-status-history: first observation, then lastSuccessAt on same file.
        for produced, observed, expected in [
            ("2026-12-11T02:01:08Z", "2026-12-11T04:36:10.842165Z", "2026-12-10"),
            ("2026-12-12T01:56:42Z", "2026-12-12T04:40:11.922318Z", "2026-12-11"),
        ]:
            row = evaluate(sec, {"asOf": produced[:10], "generatedAt": produced}, now(observed))
            self.assertEqual((row["status"], row["dataDate"]), ("ok", expected))
        future = evaluate(sec, {"asOf": "2026-12-13", "generatedAt": produced}, now(observed))
        self.assertEqual(future["status"], "missing")

    def test_index_freshness_uses_each_exchange_and_own_date(self):
        observed = now("2026-11-03T20:00:00Z")
        doc = {"generatedAt": observed.isoformat(), "worldIndices": [
            {"symbol": symbol, "asOf": "2026-11-02"} for symbol in ("^N225", "^KS11")]}
        rows = {s.id: evaluate(s, doc, observed) for s in SOURCES if s.id.startswith("index-")}
        self.assertEqual(rows["index-jp"]["status"], "ok")
        self.assertEqual(rows["index-kr"]["status"], "late")
        self.assertEqual(rows["index-au"]["status"], "missing")

    def test_stale_research_sources_override_recent_dates_without_poisoning_other_assets(self):
        observed = now("2026-12-12T10:42:17Z")
        doc = {"series": {"usdtwd": {"asOf": "2026-12-10", "status": "stale"},
                          "gold": {"asOf": "2026-12-11", "status": "ok"},
                          "btcusdt": {"asOf": "2026-12-09", "status": "ok"}}}
        rows = {s.id: evaluate(s, doc, observed) for s in SOURCES if s.id.startswith("world-")}
        self.assertEqual(rows["world-usdtwd"]["status"], "stale")
        self.assertEqual(rows["world-gold"]["status"], "ok")
        self.assertEqual(rows["world-btcusdt"]["status"], "late")
        self.assertEqual(rows["world-eurusd"]["status"], "missing")
        radar = next(s for s in SOURCES if s.id == "sec-radar")
        history = []
        retained = evaluate(radar, {"asOf": "2026-12-11", "status": "stale"}, observed, history=history)
        self.assertEqual((retained["status"], retained["lagTradingDays"]), ("retained", 0))
        self.assertEqual((history[0]["status"], history[0]["reasonCode"]), ("retained", "upstream-retained"))
        self.assertIn("沿用有效資料", retained["reason"])
        self.assertNotIn("已達正常更新範圍", retained["reason"])
        self.assertEqual(evaluate(radar, {"asOf": "2026-12-04", "status": "stale"}, observed)["status"], "stale")
        self.assertEqual(evaluate(radar, {"asOf": "2026-12-11", "status": "ok"}, observed)["status"], "ok")
        band = next(s for s in SOURCES if s.id == "jp-band")
        row = evaluate(band, {"generatedAt": observed.isoformat(), "monthlyFit": {
            "asOf": "2026-11-17", "status": "stale", "reason": "waiting"}}, observed)
        self.assertEqual(row["status"], "stale")
        self.assertIn("FRED", row["reason"])

    def test_fred_grace(self):
        source = next(s for s in SOURCES if s.id == "rates")
        row = evaluate(source, {"asOf": "2026-10-23", "generatedAt": "2026-10-28T09:00:00Z"}, now("2026-10-28T12:00:00Z"))
        self.assertEqual((row["status"], row["lagTradingDays"]), ("late", 2))
        row = evaluate(source, {"asOf": "2026-10-26", "generatedAt": "2026-10-28T09:00:00Z"}, now("2026-10-28T12:00:00Z"))
        self.assertEqual((row["status"], row["lagTradingDays"]), ("ok", 1))
        # 08:43 in Taipei: the runs that bring the 21st, which FRED posted hours ago, have not started
        row = evaluate(source, {"asOf": "2026-12-18", "generatedAt": "2026-12-22T09:37:34Z"}, now("2026-12-23T00:43:58Z"))
        self.assertEqual((row["status"], row["lagTradingDays"]), ("ok", 1))
        row = evaluate(source, {"asOf": "2026-12-18", "generatedAt": "2026-12-22T09:37:34Z"}, now("2026-12-23T10:35:00Z"))
        self.assertEqual((row["status"], row["lagTradingDays"]), ("late", 2))

    def test_fred_unpublished_observation_is_explained_without_changing_lag_thresholds(self):
        source = next(s for s in SOURCES if s.id == "rates")
        at = now("2026-12-28T12:00:00Z")
        report = {
            "asOf": "2026-12-22", "generatedAt": "2026-12-28T09:34:00Z",
            "fredDgs10Observation": {"latestObservation": "2026-12-22", "latestUsable": "2026-12-22"},
        }
        row = evaluate(source, report, at)
        self.assertEqual((row["status"], row["lagTradingDays"]), ("late", 2))
        self.assertIn("FRED 來源尚未公布 2026-12-24", row["reason"])
        self.assertIn("最後有效資料日 2026-12-22", row["reason"])
        stale = evaluate(source, {**report, "asOf": "2026-12-21", "fredDgs10Observation": {
            "latestObservation": "2026-12-24", "latestUsable": "2026-12-21",
        }}, at)
        self.assertEqual((stale["status"], stale["lagTradingDays"]), ("stale", 3))
        self.assertIn("來源尚未公布", stale["reason"])

    def test_fred_does_not_infer_pending_from_legacy_older_or_malformed_metadata(self):
        source = next(s for s in SOURCES if s.id == "rates")
        at = now("2026-12-28T12:00:00Z")
        base = {"asOf": "2026-12-22", "generatedAt": "2026-12-28T09:34:00Z"}
        proof = {"latestObservation": "2026-12-22", "latestUsable": "2026-12-22"}
        cases = (
            base,
            base | {"generatedAt": "2026-12-23T09:34:00Z", "fredDgs10Observation": proof},
            base | {"generatedAt": "2026-12-28T13:00:00Z", "fredDgs10Observation": proof},
            base | {"fredDgs10Observation": proof | {"latestObservation": "2026-12-99"}},
            base | {"fredDgs10Observation": proof | {"latestUsable": "2026-12-21"}},
        )
        for report in cases:
            with self.subTest(report=report):
                row = evaluate(source, report, at)
                self.assertEqual((row["status"], row["lagTradingDays"]), ("late", 2))
                self.assertNotIn("來源尚未公布", row["reason"])
        unavailable = evaluate(source, base | {"fredDgs10Observation": proof}, at, error="來源未能取得")
        self.assertEqual(unavailable["status"], "missing")
        self.assertNotIn("來源尚未公布", unavailable["reason"])

    def test_insider_missing_is_not_evidence_of_zero_purchases(self):
        at = now("2026-12-16T12:00:00Z")
        with tempfile.TemporaryDirectory() as folder:
            def insider():
                return next(row for row in build(folder, at)["sources"] if row["id"] == "us-insider-buys")
            missing = insider()
            self.assertEqual(missing["status"], "missing")
            self.assertIn("尚未取得", missing["reason"])
            self.assertIn("不代表沒有買進", missing["reason"])
            path = Path(folder) / "docs/report/insider-buys-us.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"asOf": "2026-12-15", "generatedAt": at.isoformat(), "stocks": {}}))
            self.assertNotIn("尚未取得", insider()["reason"])
            path.write_text(json.dumps({**json.loads(path.read_text()), "permanentlySkipped404": ["0001090001-26-000002"]}))
            self.assertIn("1 份 Form 4 申報超過 7 天仍回傳 404，已永久略過", insider()["reason"])

    def test_insider_collection_progress_visible_without_claiming_delivery(self):
        at = now("2026-12-23T13:00:00Z")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "docs/report"
            out.mkdir(parents=True)
            progress = {"state": "collecting", "targetDate": "2026-12-22", "coveredTradingDays": 18,
                        "expectedTradingDays": 21, "through": "2026-12-22"}
            def row():
                return next(r for r in build(folder, at)["sources"] if r["id"] == "us-insider-buys")
            p = out / "insider-buys-us-progress.json"
            p.write_text(json.dumps(progress))
            source = row()
            self.assertEqual(source["status"], "missing")
            self.assertIn("收集中", source["reason"])
            self.assertIn("18/21 個交易日", source["reason"])
            self.assertIsNone(source["dataDate"])
            p.write_text(json.dumps({**progress, "coveredTradingDays": 22}))
            self.assertNotIn("收集中", row()["reason"])
            p.write_text(json.dumps({**progress, "targetDate": "2027-12-22"}))
            self.assertNotIn("收集中", row()["reason"])

    def test_insider_partial_reason_counts_filings_not_dates_and_matches_history(self):
        # 12/28 snapshot: only one session late (within tolerance), yet four
        # known filing defects. 19/21 is index session coverage, not two filings.
        at = now("2026-12-28T04:08:15Z")
        base = {"asOf": "2026-12-23", "generatedAt": "2026-12-26T08:34:59Z", "incomplete": True}
        skipped = {"malformed": 1, "notFound": 3}
        cases = (
            ({"filingsSkipped": skipped, "recentIndexCoverage": {"coveredTradingDays": 19, "expectedTradingDays": 21}},
             "部分 Form 4 申報尚未取得（已知缺 4 筆）"),
            ({"filingsSkipped": skipped, "filterCoverage": {"unavailableFilings": 5, "unattributedFilings": 2},
              "permanentlySkipped404": ["accession"]}, "部分 Form 4 申報尚未取得（已知缺 5 筆）"),
            ({"coverage": {"partialWindow": True}}, "部分交易日的 Form 4 索引尚未完成核對"),
            ({"filingsSkipped": {"malformed": True, "notFound": -1}}, "部分 Form 4 申報尚未核實"),
        )
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "docs/report/insider-buys-us.json"
            report.parent.mkdir(parents=True)
            for patch_values, expected in cases:
                with self.subTest(expected=expected):
                    report.write_text(json.dumps(base | patch_values))
                    history = []
                    rows = build(folder, at, history=history)["sources"]
                    row = next(r for r in rows if r["id"] == "us-insider-buys")
                    self.assertEqual((row["status"], row["lagTradingDays"]), ("late", 1))
                    self.assertTrue(row["reason"].startswith(expected + "，已核實資料更新至 12/23"))
                    self.assertNotIn("已達正常更新範圍", row["reason"])
                    self.assertIn("未列出不代表沒有買進", row["reason"])
                    journal = next(r for r in history if r["id"] == row["id"])
                    self.assertEqual((journal["status"], journal["reasonCode"]), ("late", "late-source"))

            # Stale dates remain stale; a filing warning must not hide the
            # independent lag. A complete fresh report must still be normal.
            report.write_text(json.dumps(base | {"asOf": "2026-12-07", "filingsSkipped": skipped}))
            row = next(r for r in build(folder, at)["sources"] if r["id"] == "us-insider-buys")
            self.assertEqual(row["status"], "stale")
            self.assertIn("已知缺 4 筆", row["reason"])
            self.assertIn("最後有效資料日 2026-12-07，落後", row["reason"])
            report.write_text(json.dumps(base | {"incomplete": False}))
            row = next(r for r in build(folder, at)["sources"] if r["id"] == "us-insider-buys")
            self.assertEqual(row["status"], "ok")
            self.assertIn("已達正常更新範圍", row["reason"])
            self.assertNotIn("申報尚未", row["reason"])

    def test_partial_filing_only_when_data_current_and_index_complete(self):
        at = now("2026-12-29T11:04:00Z")
        base = {"asOf": "2026-12-28", "generatedAt": at.isoformat(), "incomplete": True,
                "filingsSkipped": {"malformed": 1}, "filterCoverage": {"unavailableFilings": 3, "missingIndexDates": []}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report/insider-buys-us.json"
            path.parent.mkdir(parents=True)
            for doc, expected in [(base, "partial"), (base | {"asOf": "2026-12-23"}, "late"),
                                  (base | {"coverage": {"partialWindow": True}}, "late")]:
                path.write_text(json.dumps(doc))
                history = []
                snap = build(folder, at, history=history)
                row = next(r for r in snap["sources"] if r["id"] == "us-insider-buys")
                self.assertEqual(row["status"], expected)
                self.assertIn("已知缺 3 筆", row["reason"])
                self.assertEqual(snap["summary"]["partial"], int(expected == "partial"))
                if expected == "partial":
                    self.assertEqual(row["lagTradingDays"], 0)
                    obs = next(r for r in history if r["id"] == row["id"])
                    self.assertEqual((obs["status"], obs["reasonCode"]), ("partial", "partial-input"))

    def test_insider_pending_filing_is_incomplete_not_zero_or_current(self):
        at = now("2026-12-23T13:00:00Z")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "docs/report"
            out.mkdir(parents=True)
            pending = {"accession": "0001090001-26-000002", "indexDate": "2026-12-22"}
            doc = {"asOf": "2026-12-22", "generatedAt": at.isoformat(), "stocks": {}}
            report, progress = (out / name for name in ("insider-buys-us.json", "insider-buys-us-progress.json"))
            report.write_text(json.dumps({**doc, "incomplete": True, "pendingFilings": [pending]}))
            progress.write_text(json.dumps({"state": "pending-filings", "targetDate": "2026-12-22", "pendingFilings": 1}))
            source = next(row for row in build(folder, at)["sources"] if row["id"] == "us-insider-buys")
            self.assertEqual(source["status"], "partial")
            self.assertIn("未列出不代表沒有買進", source["reason"])
            self.assertIn("1 份 Form 4 因暫時連線問題待補", source["reason"])
            self.assertTrue(source["reason"].startswith("部分 Form 4 申報尚未取得（待補 1 筆）"))
            self.assertNotIn("已達正常更新範圍", source["reason"])
            # A newer collection receipt alone also supersedes the date-only verdict.
            report.write_text(json.dumps(doc))
            source = next(row for row in build(folder, at)["sources"] if row["id"] == "us-insider-buys")
            self.assertEqual(source["status"], "partial")
            self.assertTrue(source["reason"].startswith("尚有 1 份 Form 4"))
            self.assertNotIn("已達正常更新範圍", source["reason"])
            progress.write_text(json.dumps({"state": "finished", "targetDate": "2026-12-22"}))
            source = next(row for row in build(folder, at)["sources"] if row["id"] == "us-insider-buys")
            self.assertEqual(source["status"], "ok")
            self.assertNotIn("待補", source["reason"])

    def test_missing_field_invalid_date_and_unreadable_file(self):
        for doc in [{}, {"asOf": "2026-02-30"}, {"asOf": "20261027"}, {"asOf": "2027-01-01"}]:
            row = evaluate(self.tw, doc, now("2026-10-28T12:00:00Z"))
            self.assertEqual(row["status"], "missing")
            self.assertTrue(row["reason"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report"
            path.mkdir(parents=True)
            (path / "latest.json").mkdir()  # EISDIR, not just ENOENT
            (path / "growth.json").write_text("broken JSON")
            report = build(folder, now("2026-10-28T12:00:00Z"))
            self.assertEqual(report["summary"]["missing"], len(SOURCES))
            self.assertIn("latest.json", report["sources"][0]["reason"])

    def test_chips_partial_refresh_uses_each_source_not_bundle_timestamp(self):
        at = now("2026-10-28T14:00:00Z")  # Taiwan 22:00, after the chips run window
        doc = {"generatedAt": at.isoformat(), "sources": {
            "twse": {"asOf": "2026-10-28", "status": "ok"},
            "tpex": {"asOf": "2026-10-27", "status": "stale"},
            "tdcc": {"asOf": "2026-10-23", "status": "ok"},
        }}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report"
            path.mkdir(parents=True)
            body = json.dumps(doc)
            (path / "tw-chips.json").write_text(body)
            report = build(folder, at)
            rows = {row["id"]: row for row in report["sources"] if row["path"] == "tw-chips.json"}
            self.assertEqual(set(rows), {"chips-twse", "chips-tpex", "chips-tdcc"})
            twse, tpex, tdcc = (rows[f"chips-{key}"] for key in ("twse", "tpex", "tdcc"))
            self.assertEqual((twse["status"], twse["dataDate"], twse["lagTradingDays"]), ("ok", "2026-10-28", 0))
            self.assertEqual((tpex["status"], tpex["dataDate"], tpex["lagTradingDays"]), ("stale", "2026-10-27", 1))
            self.assertIn("沿用舊資料", tpex["reason"])
            self.assertEqual((tdcc["status"], tdcc["dataDate"], tdcc["ageCalendarDays"]), ("ok", "2026-10-23", 5))
            self.assertEqual(tdcc["expectedDate"], "2026-10-23")
            self.assertEqual(tdcc["lagWeeklyObservationsAtLeast"], 0)
            self.assertIsNone(tdcc["lagTradingDays"])
            self.assertTrue(all(row["generatedAt"] is None for row in rows.values()))
            self.assertEqual((path / "tw-chips.json").read_text(), body)
            self.assertEqual(sum(report["summary"].values()), len(SOURCES))
            self.assertEqual(report["summary"]["ok"], 2)

    def test_chips_source_status_and_cadence_boundaries(self):
        chips = {s.id: s for s in SOURCES if s.path == "tw-chips.json"}
        at = now("2026-10-28T14:00:00Z")
        def row(key, day, status, stamp=at):
            return evaluate(chips[f"chips-{key}"], {"generatedAt": stamp.isoformat(), "sources": {
                key: {"asOf": day, "status": status}
            }}, stamp)
        # An upstream OK is not proof that its data date advanced; errors never become OK.
        self.assertEqual(row("tpex", "2026-10-27", "ok")["status"], "late")
        self.assertEqual(row("twse", "2026-10-28", "stale")["status"], "stale")
        self.assertEqual(row("twse", "2026-10-28", "unavailable")["status"], "missing")
        self.assertEqual(row("twse", "2026-10-28", "unknown")["status"], "missing")
        self.assertEqual(row("twse", "2026-10-27", "ok", now("2026-10-28T10:35:00Z"))["status"], "ok")
        self.assertEqual(row("twse", "2026-10-27", "ok", now("2026-10-28T13:29:00Z"))["status"], "ok")
        self.assertEqual(row("twse", "2026-10-27", "ok", now("2026-10-28T13:30:00Z"))["status"], "ok")
        self.assertEqual(row("twse", "2026-10-27", "ok", now("2026-10-28T14:30:00Z"))["status"], "late")
        for day in (None, "2026-02-30", "2026-10-29", "2026-10-28T10:00:00Z"):
            self.assertEqual(row("twse", day, "ok")["status"], "missing")

    def test_twse_chips_evening_grace_keeps_real_lag_and_holidays_distinct(self):
        twse = next(source for source in SOURCES if source.id == "chips-twse")

        def row(day, stamp, status="ok"):
            return evaluate(twse, {"sources": {"twse": {"asOf": day, "status": status}}}, now(stamp))

        waiting = row("2026-12-28", "2026-12-29T22:29:59+08:00")
        self.assertEqual((waiting["status"], waiting["expectedDate"], waiting["lagTradingDays"]),
                         ("ok", "2026-12-28", 0))
        self.assertIn("今日資料約晚上公布", waiting["reason"])
        late = row("2026-12-28", "2026-12-29T22:30:00+08:00")
        self.assertEqual((late["status"], late["expectedDate"], late["lagTradingDays"]),
                         ("late", "2026-12-29", 1))
        self.assertNotIn("今日資料約晚上公布", late["reason"])
        self.assertEqual(row("2026-12-29", "2026-12-29T22:30:00+08:00")["status"], "ok")
        self.assertEqual(row("2026-12-24", "2026-12-29T21:40:00+08:00")["status"], "late")
        self.assertEqual(row("2026-12-28", "2026-12-29T21:40:00+08:00", "stale")["status"], "stale")
        holiday = row("2026-12-24", "2026-12-25T23:30:00+08:00")
        self.assertEqual((holiday["status"], holiday["expectedDate"], holiday["lagTradingDays"]),
                         ("ok", "2026-12-24", 0))
        self.assertNotIn("今日資料約晚上公布", holiday["reason"])

    def test_tdcc_weekly_deadlines_use_last_exchange_session_including_holidays(self):
        tdcc = next(s for s in SOURCES if s.id == "chips-tdcc")
        def row(day, stamp, status="ok"):
            at = now(stamp)
            return evaluate(tdcc, {"generatedAt": at.isoformat(), "sources": {
                "tdcc": {"asOf": day, "status": status}
            }}, at)

        # A normal week followed by a shortened week (Friday 10/09 is closed).
        # Never expect a midweek observation or one before the capture deadline.
        cases = [
            ("2026-10-02", "2026-10-07T23:35:00+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T13:29:00+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T13:30:00+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T19:40:00+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T19:41:00+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T21:29:59+08:00", "2026-10-02", "ok", 0),
            ("2026-10-02", "2026-10-08T21:30:00+08:00", "2026-10-08", "late", 1),
            ("2026-10-08", "2026-10-08T21:30:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-09T23:35:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-11T23:35:00+08:00", "2026-10-08", "ok", 0),
            # Shortened week followed by normal week: 8 calendar days is not late.
            ("2026-10-08", "2026-10-16T08:35:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-16T13:30:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-16T19:41:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-16T21:29:59+08:00", "2026-10-08", "ok", 0),
            ("2026-10-08", "2026-10-16T21:30:00+08:00", "2026-10-16", "late", 1),
            ("2026-10-02", "2026-10-16T21:30:00+08:00", "2026-10-16", "stale", 2),
            ("2026-10-16", "2026-10-16T21:00:00+08:00", "2026-10-08", "ok", 0),
            ("2026-10-16", "2026-10-16T21:30:00+08:00", "2026-10-16", "ok", 0),
        ]
        for day, stamp, expected, status, missed in cases:
            with self.subTest(day=day, stamp=stamp):
                weekly = row(day, stamp)
                self.assertEqual((weekly["expectedDate"], weekly["status"], weekly["lagWeeklyObservationsAtLeast"]),
                                 (expected, status, missed))
                self.assertIsNone(weekly["lagTradingDays"])
        morning = row("2026-10-08", "2026-10-16T08:35:00+08:00")
        self.assertEqual((morning["ageCalendarDays"], morning["status"]), (8, "ok"))
        # Producer-declared failures override even a current observation.
        for stamp in ("2026-10-16T08:35:00+08:00", "2026-10-16T21:30:00+08:00"):
            with self.subTest(stamp=stamp):
                stale = row("2026-10-08", stamp, "stale")
                self.assertEqual(stale["status"], "stale")
                self.assertIn("沿用舊資料", stale["reason"])
                self.assertEqual(row("2026-10-08", stamp, "unavailable")["status"], "missing")
                self.assertEqual(row(None, stamp, "unavailable")["status"], "missing")
        self.assertEqual(row("2026-10-16", "2026-10-16T21:30:00+08:00", "stale")["status"], "stale")
        self.assertEqual(row("2026-10-16", "2026-10-16T21:30:00+08:00", "unavailable")["status"], "missing")

    def test_chips_legacy_or_partial_metadata_never_fabricates_freshness(self):
        at = now("2026-10-28T14:00:00Z")
        chips = [s for s in SOURCES if s.path == "tw-chips.json"]
        legacy = {"generatedAt": at.isoformat(), "stocks": {"2330.TW": {"foreign": {"asOf": "2026-10-28"}}}}
        for source in chips:
            row = evaluate(source, legacy, at)
            self.assertEqual((row["status"], row["dataDate"], row["generatedAt"]), ("missing", None, None))
            self.assertIn("舊版籌碼快照", row["reason"])
        partial = dict(legacy, sources={"twse": {"asOf": "2026-10-28", "status": "ok"}})
        for source in chips:
            row = evaluate(source, partial, at)
            self.assertEqual(row["status"], "ok" if source.id == "chips-twse" else "missing")
        no_status = dict(legacy, sources={"twse": {"asOf": "2026-10-28"}})
        twse = evaluate(chips[0], no_status, at)
        self.assertEqual((twse["status"], twse["dataDate"]), ("missing", "2026-10-28"))

    def test_tw_warning_uses_its_own_date_and_waits_for_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "docs/report/breakout-warning.json"
            report.parent.mkdir(parents=True)

            def tw_row(at, markets):
                report.write_text(json.dumps({"generatedAt": "2026-12-28T04:17:00Z", "markets": markets}))
                sources = build(directory, now(at))["sources"]
                return next(row for row in sources if row["id"] == "breakout-warning-tw")

            markets = {"tw": {"asOf": "2026-12-24"}, "us": {"asOf": "2026-12-28"}}
            # Dec 25 was an exchange holiday; Monday's market close alone is
            # not the expected publication time for universe-full.yml.
            for at in ("2026-12-28T05:29:59Z", "2026-12-28T05:30:00Z", "2026-12-28T11:59:59Z"):
                with self.subTest(at=at):
                    before = tw_row(at, markets)
                    self.assertEqual((before["expectedDate"], before["status"]), ("2026-12-24", "ok"))
            expired = tw_row("2026-12-28T12:00:00Z", markets)
            self.assertEqual((expired["dataDate"], expired["expectedDate"], expired["lagTradingDays"], expired["status"]),
                             ("2026-12-24", "2026-12-28", 1, "late"))
            self.assertIn("2026-12-24", expired["reason"])
            # A genuinely missing run continues aging even with a new status snapshot.
            stale = tw_row("2026-12-30T12:00:00Z", markets)
            self.assertEqual((stale["expectedDate"], stale["lagTradingDays"], stale["status"]),
                             ("2026-12-30", 3, "stale"))
            markets["tw"]["asOf"] = "2026-12-28"
            for at, expected, status in (
                ("2026-12-28T09:56:00Z", "2026-12-24", "ok"),
                ("2026-12-29T07:06:00Z", "2026-12-28", "ok"),
                ("2026-12-29T12:30:00Z", "2026-12-29", "late"),
            ):
                with self.subTest(at=at):
                    row = tw_row(at, markets)
                    self.assertEqual((row["expectedDate"], row["status"]), (expected, status))
            self.assertEqual(tw_row("2026-12-28T09:56:00Z", {"us": markets["us"]})["status"], "missing")

    def test_us_themes_and_warning_use_their_distinct_producer_windows(self):
        sources = {s.id: s for s in SOURCES}
        for key, deadline in (("themes-us", "11:00:00"), ("breakout-warning-us", "06:00:00")):
            source = sources[key]
            self.assertEqual((source.calendar, source.normal_delay), ("XNYS", 0))

            def observation(day, at, source=source):
                document = {"generatedAt": "2026-11-25T23:00:00Z", "asOf": day, "markets": {"us": {"asOf": day}}}
                row = evaluate(source, document, now(at))
                return row["expectedDate"], row["lagTradingDays"], row["status"]

            # Friday's close is due on Saturday even though TW is not traded.
            due = now(f"2026-12-12T{deadline}Z")
            self.assertEqual(observation("2026-12-10", (due - timedelta(seconds=1)).isoformat()), ("2026-12-10", 0, "ok"))
            self.assertEqual(observation("2026-12-10", due.isoformat()), ("2026-12-11", 1, "late"))
            self.assertEqual(observation("2026-12-11", due.isoformat()), ("2026-12-11", 0, "ok"))
            # Thanksgiving closed; Friday early close cannot bring publication forward.
            for at in ("2026-11-27T17:59:59Z", "2026-11-27T18:00:00Z"):
                self.assertEqual(observation("2026-11-25", at), ("2026-11-25", 0, "ok"))
            self.assertEqual(observation("2026-11-25", f"2026-11-28T{deadline}Z"), ("2026-11-27", 1, "late"))
            # Christmas was closed; the prior early-close session remains due until Tuesday.
            self.assertEqual(observation("2026-12-24", "2026-12-28T22:00:00Z"), ("2026-12-24", 0, "ok"))
            due = now(f"2026-12-29T{deadline}Z")
            self.assertEqual(observation("2026-12-24", (due - timedelta(seconds=1)).isoformat()), ("2026-12-24", 0, "ok"))
            self.assertEqual(observation("2026-12-24", due.isoformat()), ("2026-12-28", 1, "late"))
        themes = sources["themes-us"]
        document = {"asOf": "2026-12-24", "generatedAt": "2026-12-28T09:34:20Z"}
        self.assertEqual(evaluate(themes, document, now("2026-12-29T07:06:00Z"))["status"], "ok")
        self.assertEqual(evaluate(themes, document, now("2026-12-29T12:30:00Z"))["status"], "late")
        warning = evaluate(sources["breakout-warning-us"], {"generatedAt": "2026-12-12T04:34:11Z"},
                           now("2026-12-12T10:42:17Z"))
        self.assertEqual(warning["status"], "missing")

    def test_world_indices_follow_report_publication_not_market_close(self):
        sources = {s.id: s for s in SOURCES}
        for key in ("index-us-sp500", "index-us-nasdaq", "index-us-dow"):
            source = sources[key]
            symbol = source.date_field.split(".")[1]
            document = {"generatedAt": "2026-12-28T09:34:20Z", "worldIndices": [{"symbol": symbol, "asOf": "2026-12-24"}]}
            for at, expected, status in (
                ("2026-12-29T04:33:00Z", "2026-12-24", "ok"),
                ("2026-12-29T10:59:59Z", "2026-12-24", "ok"),
                ("2026-12-29T11:00:00Z", "2026-12-28", "late"),
                ("2026-12-29T12:30:00Z", "2026-12-28", "late"),
                ("2026-12-31T11:00:00Z", "2026-12-30", "stale"),
            ):
                with self.subTest(key=key, at=at):
                    row = evaluate(source, document, now(at))
                    self.assertEqual((row["expectedDate"], row["status"]), (expected, status))
        dax = sources["index-de-dax"]
        document = {"generatedAt": "2026-12-28T09:34:20Z", "worldIndices": [{"symbol": "^GDAXI", "asOf": "2026-12-23"}]}
        before = evaluate(dax, document, now("2026-12-29T00:43:00Z"))
        self.assertEqual((before["expectedDate"], before["status"]), ("2026-12-23", "ok"))
        after = evaluate(dax, document, now("2026-12-29T12:30:00Z"))
        self.assertEqual((after["expectedDate"], after["status"]), ("2026-12-28", "late"))

        # Saturday's independent publication only updates US rows; a Friday
        # European session is due on Sunday when the normal producer resumes.
        self.assertEqual(expected_date(dax, now("2026-12-12T11:00:00Z")), "2026-12-10")
        self.assertEqual(expected_date(dax, now("2026-12-13T11:00:00Z")), "2026-12-11")

        # Asian exchanges close before the daily slot, so use today's deadline.
        for key in ("index-jp", "index-kr", "index-hk", "index-au"):
            with self.subTest(key=key):
                self.assertEqual(expected_date(sources[key], now("2026-12-16T10:59:59Z")), "2026-12-15")
                self.assertEqual(expected_date(sources[key], now("2026-12-16T11:00:00Z")), "2026-12-16")

    def test_producer_deadlines_stay_in_utc_across_dst(self):
        sources = {s.id: s for s in SOURCES}
        for key, deadline in (("themes-us", "11:00:00"), ("index-us-sp500", "11:00:00"),
                              ("breakout-warning-us", "06:00:00")):
            for day, previous, session in (("2026-10-28", "2026-10-26", "2026-10-27"),
                                          ("2026-11-04", "2026-11-02", "2026-11-03")):
                with self.subTest(key=key, day=day):
                    due = now(f"{day}T{deadline}Z")
                    self.assertEqual(expected_date(sources[key], due - timedelta(seconds=1)), previous)
                    self.assertEqual(expected_date(sources[key], due), session)

    def test_saturday_overdue_slot_excludes_previews_but_preserves_unknown_and_failures(self):
        file = "schedule-us-saturday.yml"
        def lookup(at, runs):
            def request(path, repository, token):
                if runs is None:
                    raise OSError("unavailable")
                return {"workflow_runs": [] if "status=success" in path else runs}
            history = []
            with patch.dict(WORKFLOWS, {file: "週六美股報告"}, clear=True):
                row = workflow_status("a/b", "", request, now(at), history)[0]
            with tempfile.TemporaryDirectory() as directory:
                self.assertEqual(update_history(Path(directory) / FILENAME, now(at), history), 0)
            return row

        at = "2026-12-19T09:42:33Z"
        for before in ("2026-12-12T08:47:00Z", "2026-12-13T00:42:33Z", "2026-12-19T08:46:59Z"):
            self.assertEqual(lookup(before, [])["status"], "not_due")
        self.assertEqual(lookup(at, None)["status"], "unknown")
        late = lookup(at, [])
        self.assertEqual((late["status"], late["cadence"]["status"]), ("late", "late"))
        self.assertIn("2026-12-19 08:47 UTC", late["reason"])
        with tempfile.TemporaryDirectory() as directory:
            status = build(directory, now(at), workflows=[late])
            self.assertEqual(status["summary"]["late"], 1)
        preview = {"display_title": "Saturday US preview", "status": "completed", "conclusion": "success",
                   "created_at": "2026-12-19T09:00:00Z", "updated_at": "2026-12-19T09:30:00Z"}
        earlier_preview = {**preview, "created_at": "2026-12-13T09:00:00Z", "updated_at": "2026-12-13T09:30:00Z"}
        waiting = lookup("2026-12-19T08:46:59Z", [earlier_preview])
        self.assertEqual((waiting["status"], waiting["cadence"]["status"]), ("not_due", "not_due"))
        self.assertEqual(waiting["reason"], "尚未到首次排程（下次 2026-12-19）")
        self.assertEqual(lookup(at, [earlier_preview])["status"], "late")
        self.assertEqual(lookup(at, [preview])["status"], "late")
        run = {**preview, "display_title": "Saturday US publication"}
        self.assertEqual(lookup(at, [preview, run])["conclusion"], "success")
        self.assertEqual(lookup(at, [{**run, "conclusion": "failure"}])["conclusion"], "failure")
        self.assertEqual(lookup("2026-12-26T09:00:00Z", [run])["status"], "late")

    def test_us_warning_waiting_for_archive_then_rebuild(self):
        at = now("2026-12-13T00:42:33Z")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "docs/report/breakout-warning.json"
            path.parent.mkdir(parents=True)
            def warning(day, archive_day):
                path.write_text(json.dumps({"generatedAt": "2026-12-12T04:34:00Z", "markets": {"us": {"asOf": day}}}))
                archive = {"markets": {"us": {"lastDate": archive_day}}}
                rows = build(directory, at, archive, "2026-12-12T05:30:00Z")["sources"]
                return next(row for row in rows if row["id"] == "breakout-warning-us")
            stale = warning("2026-12-10", "2026-12-10")
            self.assertEqual(stale["status"], "late")
            self.assertIn("等待美股 K 線封存", stale["reason"])
            self.assertIn("已至 2026-12-11", warning("2026-12-10", "2026-12-11")["reason"])
            self.assertNotIn("等待", warning("2026-12-10", None)["reason"])
            fresh = warning("2026-12-11", "2026-12-11")
            self.assertEqual(fresh["status"], "ok")
            self.assertNotIn("等待", fresh["reason"])

    def test_quarterly_calibration_only_waits_if_no_runs_and_before_launch(self):
        name = "breadth-calibration.yml"
        def lookup(at, runs):
            def request(path, repository, token):
                if runs is None:
                    raise OSError("unavailable")
                return {"workflow_runs": [] if "status=success" in path else runs}

            history = []
            with patch.dict(WORKFLOWS, {name: "市場寬度參數校準"}, clear=True):
                row = workflow_status("a/b", "", request, now(at), history)[0]
            with tempfile.TemporaryDirectory() as directory:
                self.assertEqual(update_history(Path(directory) / FILENAME, now(at), history), 0)
            return row

        before = "2027-01-01T07:59:59Z"
        waiting = lookup(before, [])
        self.assertEqual((waiting["status"], waiting["cadence"]["status"]), ("not_due", "not_due"))
        self.assertEqual(waiting["reason"], "尚未到首次排程（下次 2027-01-01）")
        self.assertIsNone(waiting["cadence"]["lastSuccessAt"])
        crossed = lookup("2027-01-01T08:00:00Z", [])
        self.assertEqual(crossed["cadence"]["status"], "missing")
        self.assertIn("已到首次排程（2027-01-01 16:00 台北）", crossed["reason"])
        self.assertEqual(lookup(before, None)["cadence"]["status"], "unknown")
        failed = lookup(before, [{"status": "completed", "conclusion": "failure"}])
        self.assertEqual((failed["conclusion"], failed["cadence"]["status"]), ("failure", "missing"))

    def test_japan_fit_warns_after_policy_review_even_if_the_fit_is_fresh(self):
        source = next(s for s in SOURCES if s.id == "jp-band")
        data = {"generatedAt": "2026-12-17T04:00:00Z",
                "monthlyFit": {"asOf": "2026-12-17", "status": "ok"},
                "policyReview": {"verifiedThrough": "2026-10-30", "reviewOn": "2026-12-18", "status": "ok"}}
        self.assertEqual(evaluate(source, data, now("2026-12-17T06:00:00Z"))["status"], "ok")
        # A retained snapshot's status field is still 'ok' but its review date is past.
        after = evaluate(source, data, now("2026-12-18T06:00:00Z"))
        self.assertEqual(after["status"], "stale")
        self.assertTrue(after["reason"].startswith("日銀政策利率需複核"))
        self.assertNotIn("已達正常更新範圍", after["reason"])
        self.assertIn("日銀政策利率需複核", after["reason"])
        self.assertIn("2026-10-30", after["reason"])

    def test_real_shapes_and_conservative_fetch_coverage(self):
        at = now("2026-10-28T12:00:00Z")
        docs = {
            "universe-tw": {"generatedAt": at.isoformat(), "markets": {"TW": {"asOf": "2026-10-27", "counts": {"stale": 2, "missing": 3}}}},
            "breadth-us": {"generatedAt": at.isoformat(), "markets": {"us": {"asOf": "2026-10-26"}}},
            "tw-financials": {"fetch": {"2025Q4": {"sii": {"at": "2026-01-01"}}, "2026Q2": {"sii": {"at": "2026-10-26"}, "otc": {"at": "2026-10-27"}}}},
        }
        expected = {"universe-tw": "2026-10-27", "breadth-us": "2026-10-26", "tw-financials": "2026-10-26"}
        for source in SOURCES:
            if source.id in docs:
                row = evaluate(source, docs[source.id], at)
                self.assertEqual(row["dataDate"], expected[source.id])
                self.assertNotEqual(row["status"], "missing", row)
                if source.id == "universe-tw":
                    self.assertEqual(row["counts"], {"stale": 2, "missing": 3})
                if source.id == "tw-financials":
                    self.assertEqual(row["generatedAt"], "2026-10-26")

    def test_finmind_coverage_uses_due_season_and_active_roster_not_fetch_age(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = root / "docs/report"
            (report / "fundamentals").mkdir(parents=True)
            universe = {"fields": ["symbol"], "markets": {"TW": {"rows": [["2330.TW"], ["8299.TWO"]]}}}
            # A delisted symbol in persistent history is not part of the current producer roster.
            fetch = {code: ["2026-10-30", season, 40] for code, season in (
                ("2330", "2026Q3"), ("8299", "2026Q3"), ("2933", "2024Q4"))}
            store = {"version": 1, "fetch": fetch, "data": {}}
            (report / "universe.json").write_text(json.dumps(universe))
            (report / "fundamentals/tw-finmind.json").write_text(json.dumps(store))
            statuses = (
                ("2027-01-05", "2026-09-30", "ok", "未到應有季別 0 檔", "within-window"),
                ("2027-04-06", "2026-09-30", "ok", "未到應有季別 0 檔", "within-window"),
                ("2027-04-07", "2026-12-31", "late", "未到應有季別 2 檔", "late-source"),
                ("2027-05-22", "2027-03-31", "stale", "未到應有季別 2 檔", "stale-source"),
            )
            for day, due, status, detail, reason_code in statuses:
                with self.subTest(day=day):
                    history = []
                    rows = build(root, now(day + "T12:00:00Z"), history=history)["sources"]
                    row = next(row for row in rows if row["id"] == "tw-finmind")
                    self.assertEqual((row["dataSeason"], row["dataDate"], row["expectedDate"], row["status"]),
                                     ("2026Q3", "2026-09-30", due, status))
                    self.assertIn(detail, row["reason"])
                    self.assertIsNone(row["generatedAt"])
                    self.assertIsNone(row["lagTradingDays"])
                    self.assertNotIn("staleAfterTradingDays", row)
                    journal = next(entry for entry in history if entry["id"] == "tw-finmind")
                    self.assertEqual((journal["status"], journal["reasonCode"], journal["lastSuccessAt"]),
                                     (status, reason_code, "2026-10-30"))

    def test_finmind_98_percent_boundary_and_no_data_are_distinct_from_unchecked(self):
        source = next(source for source in SOURCES if source.id == "tw-finmind")
        at = now("2027-01-05T12:00:00Z")
        active = [str(n) for n in range(100)]
        fetch = {code: ["2026-10-30", "2026Q3" if int(code) < 98 else "2026Q2", 1] for code in active}
        fetch["empty"] = ["2026-12-29", None, 0]
        store = {"version": 1, "fetch": fetch, "data": {}}
        row = evaluate(source, store, at, finmind_codes=[*active, "empty"])
        self.assertEqual(row["status"], "ok")
        self.assertIn("已達 98/100 檔", row["reason"])
        self.assertIn("已查但 FinMind 無財報 1 檔", row["reason"])
        late = evaluate(source, store, at, finmind_codes=[*active, "empty", "unchecked"])
        self.assertEqual(late["status"], "late")
        self.assertIn("未到應有季別 2 檔，尚無有效擷取紀錄 1 檔", late["reason"])

    def test_finmind_future_or_unreadable_period_cannot_claim_market_coverage(self):
        source = next(source for source in SOURCES if source.id == "tw-finmind")
        at = now("2027-01-05T12:00:00Z")
        store = {"version": 1, "fetch": {"2330": ["2026-12-30", "2027Q1", 1]}, "data": {}}
        for doc, codes in [(store, ["2330"]), (store, None), (None, ["2330"])]:
            row = evaluate(source, doc, at, finmind_codes=codes)
            self.assertEqual(row["status"], "missing")
            self.assertIsNone(row["dataSeason"])

    @staticmethod
    def _tw_signal_prices_fixture():
        pending = {"count": 1, "symbols": ["6108.TW"], "reasons": {"nonpositive-or-nonfinite-price": 1}}

        def cohort():
            record = {"count": pending["count"], "symbols": list(pending["symbols"]), "reasons": dict(pending["reasons"])}
            window = {"samples": 24, "pendingVerification": record,
                      "unverifiable": {"count": 0, "symbols": [], "reasons": {}},
                      "horizons": {"1": {"mature": 23, "pending": 1, "mean": 1.4, "median": 0, "benchmarkMean": -0.4}}}
            return {"pendingVerification": record, "windows": {"6": window}}

        return {"version": 1, "generatedAt": "2026-12-15T09:15:00Z", "markets": {
            "TW": {"observedThrough": "2026-12-15", "asOf": "2026-12-15",
                   "signals": {k: cohort() for k in ("ambush-v1", "daily-scan-v1")}},
            "US": {"observedThrough": "2026-12-14", "asOf": "2026-12-14", "signals": {"daily-scan-v1": cohort()}},
        }}

    def test_signal_price_warning_does_not_override_available_outcomes_or_mislabel_mixed_reasons(self):
        source = next(s for s in SOURCES if s.id == "signal-prices-tw")
        doc = self._tw_signal_prices_fixture()
        at = now("2026-12-15T10:30:00Z")
        row = evaluate(source, doc, at)
        self.assertEqual((row["status"], row["dataDate"], row["lagTradingDays"]), ("ok", "2026-12-15", 0))
        self.assertIn("已排除缺價訊號，其餘已核實資料照常統計", row["reason"])
        self.assertIn("潛伏 v1 1 檔（6108.TW）", row["reason"])
        self.assertIn("每日掃描 1 檔（6108.TW）", row["reason"])
        pending = doc["markets"]["TW"]["signals"]["daily-scan-v1"]["pendingVerification"]
        pending["reasons"]["archiveAdjustmentBlocked"] = 1
        pending.update(count=2, symbols=["6108.TW", "2330.TW"])
        mixed = evaluate(source, doc, at)
        self.assertEqual(mixed["status"], "ok")
        self.assertNotIn("2330.TW", mixed["reason"])
        self.assertIn("待查證", mixed["reason"])
        future = evaluate(source, doc, now("2026-12-22T10:30:00Z"))
        self.assertEqual(future["status"], "stale")
        self.assertIn("已排除缺價訊號", future["reason"])

    def test_signal_prices_remain_missing_without_coverage_in_each_affected_taiwan_cohort(self):
        source = next(s for s in SOURCES if s.id == "signal-prices-tw")
        at = now("2026-12-15T10:30:00Z")
        for failure in ("missing-window", "no-mature", "no-coverage", "nonfinite", "malformed-count",
                        "future-data", "malformed-data-date", "future-anchor", "future-produced"):
            with self.subTest(failure=failure):
                doc = self._tw_signal_prices_fixture()
                tw = doc["markets"]["TW"]
                bad = tw["signals"]["daily-scan-v1"]
                window = bad["windows"]["6"]
                horizon = window["horizons"]["1"]
                if failure == "missing-window":
                    bad.pop("windows")
                elif failure == "no-mature":
                    horizon.update(mature=0, pending=24)
                elif failure == "no-coverage":
                    window["samples"] = 1
                    horizon.update(mature=1, pending=0)
                elif failure == "nonfinite":
                    horizon["mean"] = float("nan")
                elif failure == "malformed-count":
                    horizon.update(mature=True, pending=23)
                elif failure == "future-data":
                    tw["observedThrough"] = "2026-12-16"
                elif failure == "malformed-data-date":
                    tw["observedThrough"] = "2026-12-15T00:00:00Z"
                elif failure == "future-anchor":
                    tw["asOf"] = "2026-12-16"
                else:
                    doc["generatedAt"] = "2026-12-15T10:30:01Z"
                row = evaluate(source, doc, at)
                self.assertEqual(row["status"], "missing")
                self.assertNotIn("其餘已核實資料照常統計", row["reason"])

    def test_missing_archive_isolated_and_inputs_not_written(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report"
            path.mkdir(parents=True)
            body = '{"reportDate":"2026-10-28","generatedAt":"2026-10-28T09:00:00Z"}'
            (path / "latest.json").write_text(body)
            report = build(folder, now("2026-10-28T12:00:00Z"))
            self.assertEqual(report["sources"][0]["status"], "ok")
            self.assertEqual((path / "latest.json").read_text(), body)
            self.assertTrue(all(r["status"] == "missing" for r in report["sources"] if r["path"] == "@archive"))
            self.assertEqual(sum(report["summary"].values()), len(SOURCES))

    def test_stale_archive_snapshot_reconciles_before_publication(self):
        audit = {"version": 1, "observedAt": "2026-12-17T03:00:00Z", "count": 436, "signalOnly": 4,
                 "unknownIndex": 3, "scanSessions": 19, "ignored": "private",
                 "reasonCounts": {"us-source-revision": 413, "unknown": 6, "insufficient-budget": 7,
                                  "nonpositive-or-nonfinite-price": 2, "incomplete-history": 7,
                                  "nonpositive-or-nonfinite-price; alpaca:no-bar": 1}}
        audit["sourceRevision"] = {"reasonCounts": {"legacy-ohl": 259, "close-mismatch": 88,
                                                    "invalid-row": 63, "history-gap": 3},
                                   "cooldown": 335, "due": 78, "legacyEligible": 199}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report"
            path.mkdir(parents=True)
            def snapshot(**kwargs):
                us = {"scope": "full", "archiveStaleUS": {**audit, **kwargs}}
                (path / "universe.json").write_text(json.dumps({"markets": {"US": us}}))
                return build(folder, now("2026-12-17T04:00:00Z"))["archiveStaleUS"]

            self.assertEqual(snapshot()["reasonCounts"], audit["reasonCounts"])
            self.assertNotIn("ignored", snapshot())
            self.assertEqual(snapshot()["sourceRevision"], audit["sourceRevision"])
            for invalid_details in ({"cooldown": 413}, {"legacyEligible": 260}, {"due": False},
                                    {"reasonCounts": {"private": 413}}, {"reasonCounts": {"legacy-ohl": 1}}):
                self.assertNotIn("sourceRevision", snapshot(sourceRevision=audit["sourceRevision"] | invalid_details))
            for invalid in ({"count": 435}, {"signalOnly": 437}, {"unknownIndex": False},
                            {"observedAt": "2026-12-18T03:00:00Z"}, {"scanSessions": 22},
                            {"reasonCounts": {"private": 436}}):
                self.assertIsNone(snapshot(**invalid))

    def test_archive_blocks_publish_only_listed_symbols_and_allowlisted_reasons(self):
        fixture = {
            "2317.TW": {"archiveAdjustmentBlocked": True, "archiveAdjustmentBlockReason": "incomplete-history",
                        "failReason": "https://user:password@example.invalid/secret"},
            "2330.TW": {"archiveAdjustmentBlocked": True, "failReason": "private-detail"},
            "2454.TW": {"archiveAdjustmentBlocked": False, "archiveAdjustmentBlockReason": "insufficient-budget"},
            **{f"{symbol}.TW": {"archiveAdjustmentBlocked": True, "archiveAdjustmentBlockReason": "private-url"}
               for symbol in range(3001, 3007)},
        }
        result = archive_blocks(fixture, "2026-10-27T15:01:00+00:00")
        self.assertEqual(result["count"], 8)
        self.assertEqual(result["reasonCounts"], {"incomplete-history": 1, "verification-required": 7})
        self.assertEqual(len(result["samples"]), 5)
        self.assertEqual(result["samples"][0], {"symbol": "2317.TW", "reason": "incomplete-history"})
        text = json.dumps(result)
        for forbidden in ("private", "password", "failReason", "2454.TW"):
            self.assertNotIn(forbidden, text)
        self.assertIsNone(archive_blocks({"invalid/secret": {"archiveAdjustmentBlocked": True}},
                                         "2026-10-27T15:01:00+00:00"))

    def test_holds_keep_comparison_across_missing_rounds_and_do_not_report_legacy_as_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs/report"
            (path / "financials").mkdir(parents=True)
            status_path, universe_path = path / "data-status.json", path / "universe.json"
            fin_path = path / "financials/index.json"

            def publish(date, tw=None, fin=None, scope="full"):
                markets = {"TW": {"scope": scope}}
                if tw is not None:
                    markets["TW"]["archiveAdjustmentBlocks"] = tw
                universe_path.write_text(json.dumps({"markets": markets}))
                fin_path.write_text(json.dumps(fin))
                report = build(folder, now(date))
                status_path.write_text(json.dumps(report))
                return report

            first = publish("2026-10-27T15:05:00Z",
                            archive_blocks({}, "2026-10-27T15:01:00Z"),
                            {"generatedAt": "2026-10-27T15:01:00Z"})
            before = first["heldInputs"]
            self.assertEqual(before["archiveTW"]["count"], 0)
            self.assertIsNone(before["archiveTW"]["change"])
            self.assertIsNone(before["archiveUS"])
            self.assertIsNone(before["financialCurrency"])
            absent = publish("2026-10-28T15:05:00Z",
                             archive_blocks({}, "2026-10-28T15:01:00Z"),
                             {"generatedAt": "2026-10-28T15:01:00Z", "currencyObservations": {}},
                             scope="legacy")
            self.assertIsNone(absent["heldInputs"]["archiveTW"])
            self.assertEqual(absent["heldInputLastValid"]["archiveTW"]["count"], 0)
            self.assertEqual(absent["heldInputs"]["financialCurrency"]["count"], 0)
            blocked = archive_blocks({"2330.TW": {"archiveAdjustmentBlocked": True}},
                                     "2026-10-29T15:01:00Z")
            fin = {"generatedAt": "2026-10-29T15:01:00Z", "currencyObservations": {
                "ASML": {"reason": "awaiting a second qualifying observation at least 24h apart"},
                "ARGX": {"reason": "latest quarterly also has complete income in the active currency"},
                "CINT": {"reason": "private:secret?url"},
            }}
            fresh = publish("2026-10-29T15:05:00Z", blocked, fin)
            self.assertEqual(fresh["heldInputs"]["archiveTW"]["change"], {
                "previousObservedAt": "2026-10-27T15:01:00+00:00", "previousCount": 0, "delta": 1,
            })
            self.assertEqual(fresh["heldInputs"]["financialCurrency"]["count"], 3)
            self.assertEqual(fresh["heldInputs"]["financialCurrency"]["reasonCounts"], {
                "awaiting-confirmation": 1, "conflicting-currency": 1, "verification-required": 1,
            })
            self.assertEqual(fresh["heldInputs"]["financialCurrency"]["change"]["delta"], 3)
            self.assertNotIn("private:secret", json.dumps(fresh))
            # Rebuilding status against an unchanged source cannot reset the comparison.
            same = publish("2026-10-29T16:00:00Z", blocked, fin)
            self.assertEqual(same["heldInputs"], fresh["heldInputs"])
            # Older or invalid source contents are unavailable, not an observed drop.
            replay = publish("2026-10-29T16:03:00Z",
                             archive_blocks({}, "2026-10-26T15:01:00Z"),
                             {"generatedAt": "2026-10-29T15:01:00Z", "currencyObservations": "invalid"})
            self.assertIsNone(replay["heldInputs"]["archiveTW"])
            self.assertIsNone(replay["heldInputs"]["financialCurrency"])
            self.assertEqual(replay["heldInputLastValid"], fresh["heldInputLastValid"])

    def test_workflow_errors_do_not_break_inventory_or_expose_secrets(self):
        def request(path, repository, token):
            if "schedule.yml" in path:
                return {"workflow_runs": [{"status": "completed", "conclusion": "failure", "html_url": "https://github.com/a/b/actions/runs/1", "updated_at": "2026-10-28T01:00:00Z"}]}
            raise OSError("secret-token")
        rows = workflow_status("a/b", "secret-token", request)
        self.assertEqual(rows[0]["conclusion"], "failure")
        self.assertEqual({row["file"] for row in rows}, set(WORKFLOWS))
        self.assertNotIn("secret-token", json.dumps(rows))
        self.assertTrue(all(row.get("cadence", {}).get("status", "unknown") == "unknown" for row in rows))

    def test_last_success_is_separate_from_latest_run_and_exposes_no_metadata(self):
        def request(path, repository, token):
            if "schedule.yml" not in path:
                return {"workflow_runs": []}
            if "status=success" not in path:
                return {"workflow_runs": [{
                    "status": "in_progress", "id": 40, "updated_at": "2026-12-04T19:00:00Z",
                    "html_url": "https://other.example/private", "actor": {"login": "not-public"},
                }]}
            return {"workflow_runs": [{
                "status": "completed", "conclusion": "success", "updated_at": "2026-12-02T09:35:00Z",
                "head_commit": {"message": "private-commit-message"},
            }]}

        rows = workflow_status("a/b", "private-token", request, now("2026-12-04T20:00:00Z"))
        self.assertEqual(rows[0]["status"], "in_progress")
        self.assertEqual(rows[0]["url"], "https://github.com/a/b/actions/runs/40")
        self.assertEqual(rows[0]["cadence"], {
            "cron": ["47 8 * * 0-5"], "expectedIntervalMinutes": 1440,
            "lastSuccessAt": "2026-12-02T09:35:00+00:00", "status": "late",
        })
        self.assertEqual(next(row for row in rows if row["file"] == "dependency-audit.yml")["cadence"]["status"], "missing")
        self.assertNotIn("cadence", next(row for row in rows if row["file"] == "financials.yml"))
        for secret in ("private-token", "not-public", "private-commit-message", "other.example"):
            self.assertNotIn(secret, json.dumps(rows))


class DigestOutcomeInventoryTests(unittest.TestCase):
    def test_offline_inventory_consumes_current_receipt_and_never_guesses(self):
        from build_data_status import main
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, output = root / "receipt.json", root / "inventory.json"
            args = ["build_data_status.py", "--root", tmp, "--output", str(output), "--offline",
                    "--now", "2026-12-05T01:00:00Z", "--stock-digest-outcome", str(receipt)]
            record = {"status": "kept", "checkedAt": "2026-12-05T00:55:00Z",
                      "artifactGeneratedAt": "2026-11-28T00:00:00Z", "reason": "invalid-input"}
            with patch.object(sys, "argv", args), patch("build_data_status.github_json") as network:
                receipt.write_text(json.dumps({**record, "version": 1, "debug": "omit this detail"}))
                main()
                self.assertEqual(json.loads(output.read_text())["artifactOutcomes"]["stockDigest"], record)
                self.assertNotIn("omit this detail", output.read_text())
                receipt.unlink()
                main()
                self.assertIsNone(json.loads(output.read_text())["artifactOutcomes"]["stockDigest"])
                network.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class TestBatch16Status(unittest.TestCase):
    def test_self_row_describes_current_check_and_retains_trusted_run_link(self):
        snapshot = datetime(2026, 12, 15, 9, 36, tzinfo=UTC)

        def fake(path, repository, token):
            if path.startswith("actions/workflows/data-status.yml") and "event=" not in path and "status=" not in path:
                return {"workflow_runs": [{"id": 42, "status": "in_progress", "conclusion": None,
                                            "run_started_at": "2026-12-15T09:35:12Z", "updated_at": "2026-12-15T09:35:12Z"}]}
            return {"workflow_runs": []}

        history = []
        rows = workflow_status("wudn9922/my-stock-screener", "", request=fake, now=snapshot, history=history)
        row = next(row for row in rows if row["file"] == "data-status.yml")
        self.assertEqual(row["status"], "self_check")
        self.assertEqual(row["updatedAt"], snapshot.isoformat())
        self.assertTrue(row["url"].endswith("/actions/runs/42"))
        self.assertEqual(next(row for row in history if row["id"] == "data-status.yml")["status"], "self_check")

    def test_source_session_dates_come_from_actual_published_theme_and_breadth_documents(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "docs/report"
            report.mkdir(parents=True)
            def write(name, body):
                (report / name).write_text(json.dumps(body))
            write("themes-tw.json", {"asOf": "2026-12-15", "generatedAt": "2026-12-15T09:36:00Z"})
            write("breadth.json", {"generatedAt": "2026-12-15T09:36:00Z", "markets": {"tw": {"asOf": "2026-12-14"}}})
            write("data-status.json", {"sources": [{"id": "themes-tw", "dataDate": "2026-12-14"}]})
            cutoff = datetime(2026, 12, 15, 10, 20, tzinfo=UTC)
            rows = {row["id"]: row for row in build(directory, cutoff)["sources"]}
            self.assertEqual(rows["themes-tw"]["dataDate"], "2026-12-15")
            self.assertEqual(rows["breadth-tw"]["dataDate"], "2026-12-14")
            self.assertNotEqual(rows["breadth-us"]["dataDate"], "2026-12-15")
