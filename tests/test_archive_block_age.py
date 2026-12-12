"""Offline block lifecycle, exact trading-session age, and public diagnostics."""

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from test_kline_archive import _ArchiveCase, bu, frame, ka, row, uc

from scripts import archive_block_age as age
from scripts import build_data_status


def instant(iso):
    return datetime.fromisoformat(iso + "+00:00")


def held(at):
    return {"archiveAdjustmentBlocked": True, age.BLOCKED_AT: age.stamp(at),
            "failReason": "Untrusted raw details must not escape"}


class SessionAgeTests(TestCase):
    def test_us_thanksgiving_and_early_close_tw_normal_sessions(self):
        first = instant("2026-11-20T22:00:00")
        # 23/24/25 count, Thanksgiving doesn't. Nov 27 is a half day ending at 18Z.
        entries = {"AAPL": held(first)}
        self.assertEqual(age.measure(entries, "US", instant("2026-11-27T17:59:00"))["overdueCount"], 0)
        report = age.measure(entries, "US", instant("2026-11-27T18:00:00"))
        self.assertEqual((report["overdueCount"], report["samples"][0]["overdueSessions"]), (1, 4))
        self.assertEqual(age.measure(entries, "US", instant("2026-11-28T22:00:00"))["samples"], report["samples"])
        # Same UTC range, Taiwan had a normal session on Nov 26 and closed by 05:30Z on Nov 27.
        tw = {"2330.TW": held(first)}
        self.assertEqual(age.measure(tw, "TW", instant("2026-11-27T05:29:00"))["samples"][0]["overdueSessions"], 4)
        self.assertEqual(age.measure(tw, "TW", instant("2026-11-27T05:30:00"))["samples"][0]["overdueSessions"], 5)
        self.assertEqual(age.measure(tw, "TW", instant("2026-11-27T05:30:00"), {"2026-11-26"})["samples"][0]["overdueSessions"], 4)

    def test_real_tw_holiday_is_excluded(self):
        # Oct. 26 is the observed Taiwan Retrocession Day closure in 2026.
        data = {"2330.TW": held(instant("2026-10-20T06:00:00"))}
        result = age.measure(data, "TW", instant("2026-10-27T06:00:00"), {"2026-10-26"})
        self.assertEqual(result["samples"][0]["overdueSessions"], 4)

    def test_samples_capped_and_unknown_age_not_reported_as_overdue(self):
        first = instant("2026-11-20T22:00:00")
        entries = {f"S{i}": held(first) for i in range(9)}
        entries["UNKNOWN"] = {"archiveAdjustmentBlocked": True, age.BLOCKED_AT: "invalid"}
        entries["RESOLVED"] = {age.BLOCKED_AT: age.stamp(first)}
        report = age.measure(entries, "US", instant("2026-11-27T18:00:00"))
        self.assertEqual((report["overdueCount"], report["unknownAgeCount"], len(report["samples"])), (9, 1, 5))
        summary = age.markdown({"US": report})
        self.assertIn("S0：4 個交易日", summary)
        self.assertNotIn("Untrusted", summary)
        self.assertNotIn("S8", summary)

    def test_universe_report_retains_market_rows_and_status_publishes_only_safe_fields(self):
        now = instant("2026-11-28T00:00:00")
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "docs/report"
            report.mkdir(parents=True)
            path = report / "universe.json"
            fields = list(bu.report_metrics.UNIVERSE_FIELDS)
            old = ["AAPL"] + [None] * (len(fields) - 1)
            path.write_text(json.dumps({"version": bu.report_metrics.UNIVERSE_VERSION, "fields": fields,
                                        "reportDate": "2026-11-25",
                                        "markets": {"US": {"asOf": "2026-11-25", "scope": "full", "rows": [old]}}}))
            observed = age.measure({"AAPL": held(instant("2026-11-20T22:00:00"))}, "US", now)
            observed["samples"][0]["reason"] = "Untrusted raw details"
            observed["samples"][0]["extraneous"] = "Do not propagate"
            bu.write_markets(str(report), {}, "2026-11-27", ages={"US": observed})
            saved = json.loads(path.read_text())
            self.assertEqual(saved["markets"]["US"]["rows"], [old])
            self.assertEqual(saved["markets"]["US"]["asOf"], "2026-11-25")
            inventory = build_data_status.build(directory, now=now)
            rows = {entry["id"]: entry for entry in inventory["sources"]}
            shown = rows["archive-us"][age.FIELD]
            self.assertEqual(shown["overdueCount"], 1)
            self.assertEqual(shown["samples"][0]["reason"], age.REASON)
            self.assertNotIn("extraneous", shown["samples"][0])
            self.assertNotIn(age.FIELD, rows["archive-tw"])


class BlockRecoveryTests(_ArchiveCase):
    def job(self, at):
        args = bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                              "--markets", "US", "--budget", "120"])
        job = bu.Run(args, now=at, clock=lambda: 0, sleep=lambda _: None, log=lambda _: None)
        job.listing = {"US": {"AAPL": {}}}
        return job

    def test_legacy_held_symbol_starts_from_first_observation_not_last_bar(self):
        start = instant("2026-11-25T22:00:00")
        state = uc.load_state(str(self.cache))
        state["symbols"]["AAPL"] = {"archiveAdjustmentBlocked": True, "last": "2025-12-01", "full": "2025-12-03"}
        uc.save_state(str(self.cache), state)
        job = self.job(start)
        self.assertEqual(job.entry("AAPL")[age.BLOCKED_AT], age.stamp(start))
        job.save()
        self.assertEqual(self.job(instant("2026-11-28T22:00:00")).entry("AAPL")[age.BLOCKED_AT], age.stamp(start))

    def test_workflow_summary_warns_even_when_market_rows_are_not_rebuilt(self):
        at = instant("2026-11-28T00:00:00")
        job = self.job(at)
        job.args.report_dir = str(self.root)
        job.state["symbols"]["AAPL"] = {
            **held(instant("2026-11-20T22:00:00")), "seen": "2026-11-27",
        }
        job.save()
        bu.write_markets(str(self.root), {"US": {"asOf": "2026-11-25", "scope": "full", "rows": []}}, "2026-11-25")
        summary = self.root / "step-summary.md"
        logs = []
        dummy_network = object()
        with (
            patch.object(bu.Run, "load_lists"),
            patch.object(bu.Run, "connect_yahoo"),
            patch.object(bu.Run, "load_quote_snapshots"),
            patch.object(bu.Run, "load_benchmarks"),
            patch.object(bu.Run, "closed_dates", return_value=frozenset()),
            patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
        ):
            result, _ = bu.run(job.args, net=dummy_network, now=at, clock=lambda: 0, sleep=lambda _: None, log=logs.append)
        self.assertEqual(result, 0)
        self.assertTrue(any(line.startswith("::warning::US") and "1 檔" in line for line in logs))
        self.assertTrue(any(line.startswith("::warning::US") and "AAPL" in line for line in logs))
        self.assertIn("AAPL：4 個交易日", summary.read_text())
        market = json.loads((self.root / "universe.json").read_text())["markets"]["US"]
        self.assertEqual(market["asOf"], "2026-11-25")
        self.assertEqual(market[age.FIELD]["overdueCount"], 1)

    def test_hold_blocks_all_staging_until_retry_recovers_every_observed_session(self):
        start = instant("2026-11-25T22:00:00")
        current = [row(d) for d in ("2026-11-23", "2026-11-24")]
        missed = [row(d, 101) for d in ("2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02")]
        self.seed(rows=current)
        self.cache_rows("AAPL", current + missed[:1], now=start)
        self.cache_rows("MSFT", [row("2026-11-25")], now=start)
        baseline = self.root / "baseline"
        plan = ka.stage_cache(self.cache, self.archive, baseline, start)
        self.assertEqual({entry["symbol"] for entry in plan["symbols"]}, {"AAPL", "MSFT"})
        self.assertFalse(any(entry.get("correction") for entry in plan["symbols"]))

        incomplete = frame([row("2026-11-24", 55), row("2026-11-25", 55)])
        candidates = [("AAPL", "full", "adjusted")]
        job = self.job(start)
        with patch.object(job, "fetch_chart", return_value=incomplete):
            job.execute(candidates)
        self.assertTrue(job.entry("AAPL")["archiveAdjustmentBlocked"])
        self.assertEqual(job.entry("AAPL")[age.BLOCKED_AT], age.stamp(start))
        self.assertEqual(job.plan(), [])
        ka.stage_cache(self.cache, self.archive, self.payload, start, previous=baseline)
        result = ka.apply_operations(self.archive, self.payload, now=start)
        self.assertEqual((result["added"], result["corrected"]), (1, 0))  # only MSFT
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), current)

        for day, retry in (("2026-11-26", "2026-11-28"), ("2026-11-28", "2026-12-02")):
            job = self.job(instant(f"{day}T22:00:00"))
            self.assertEqual(job.plan(), candidates)
            with patch.object(job, "fetch_chart", return_value=incomplete) as fetch:
                job.execute(job.plan())
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(job.entry("AAPL")[age.BLOCKED_AT], age.stamp(start))
            self.assertEqual(job.entry("AAPL")["retryAfter"], retry)
            self.assertEqual(job.plan(), [])
        self.assertEqual(self.job(instant("2026-12-01T22:00:00")).plan(), [])
        later = instant("2026-12-02T22:00:00")
        job = self.job(later)
        self.assertEqual(age.measure(job.state["symbols"], "US", later)["samples"][0]["overdueSessions"], 4)
        with patch.object(job, "fetch_chart", return_value=frame(current + missed)) as fetch:
            job.execute(job.plan())
        self.assertEqual(fetch.call_count, 1)
        self.assertNotIn("archiveAdjustmentBlocked", job.entry("AAPL"))
        self.assertNotIn(age.BLOCKED_AT, job.entry("AAPL"))
        self.assertNotIn("retryAfter", job.entry("AAPL"))
        self.assertEqual(age.measure(job.state["symbols"], "US", later)["overdueCount"], 0)
        resolved = self.root / "resolved"
        ka.stage_cache(self.cache, self.archive, resolved, later)
        result = ka.apply_operations(self.archive, resolved, now=later)
        self.assertEqual((result["added"], result["corrected"]), (5, 0))
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), current + missed)
        self.assertEqual(ka.apply_operations(self.archive, resolved, now=later)["added"], 0)
