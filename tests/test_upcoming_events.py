"""Offline event timeline tests; no upstream requests or user records."""
from datetime import datetime, timezone
from pathlib import Path
import json
import tempfile
import subprocess
import os
import sys
import yaml
import unittest

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from scripts import build_upcoming_events as ue
from scripts import check_data_freshness as health
from scripts.output_guard import OutputRejected
import build_events_us as eu
import tw_stock_dividends as dividends


class UpcomingEventsTests(unittest.TestCase):
    def test_only_recent_proven_tpex_disposal_history_can_be_retained(self):
        key = "TWO:disposal"
        normal = {f"{m}:{k}": {"status": "ok"}
                  for m in ("TW", "TWO") for k in ("notice", "disposal")}
        proof = {"checkedOn": "2026-12-08", "latestAsOf": "2026-12-08", "through": "2026-12-07"}
        retained = {**normal, key: {"status": "stale", "latestWithRetainedHistory": proof}}
        self.assertFalse(ue.alert_coverage(normal, "2026-12-09"))
        self.assertTrue(ue.alert_coverage(retained, "2026-12-09"))
        for data, day in (
            (retained, "2026-12-10"),
            (retained, "2026-12-07"),
            ({**normal, key: {"status": "stale"}}, "2026-12-09"),
            ({**retained, "TW:disposal": retained[key]}, "2026-12-09"),
            ({**normal, key: {"status": "stale", "latestWithRetainedHistory":
               {**proof, "latestAsOf": "2026-12-10"}}}, "2026-12-09"),
        ):
            with self.subTest(data=data, day=day), self.assertRaises(OutputRejected):
                ue.alert_coverage(data, day)

    def test_bmo_amc_and_holiday(self):
        start, end = "2026-07-01", "2026-07-10"
        sessions = sorted(d for d in ue.exchange_sessions("us", start, end) if start <= d <= end)
        self.assertNotIn("2026-07-03", sessions)
        bars = {d: (100., 110., 90., 100.) for d in sessions}
        bars["2026-07-02"] = (105., 110., 100., 102.)
        bars["2026-07-06"] = (112.2, 120., 90., 91.8)
        bmo = ue.earnings_moves({"2026-07-02": "bmo"}, bars, sessions, end)
        self.assertEqual((bmo["samples"], bmo["gapPct"], bmo["dayPct"], bmo["last"]),
                         (1, 5., 2., "2026-07-02"))
        amc = ue.earnings_moves({"2026-07-02": "amc"}, bars, sessions, end)
        self.assertEqual((amc["samples"], amc["gapPct"], amc["dayPct"], amc["last"]),
                         (1, 10., 10., "2026-07-06"))
        del bars["2026-07-06"]
        self.assertEqual(ue.earnings_moves({"2026-07-02": "amc"}, bars, sessions, end)["samples"], 0)

    def test_max_eight_and_pending(self):
        sessions = sorted(d for d in ue.exchange_sessions("us", "2024-01-01", "2026-11-25")
                          if "2024-01-01" <= d <= "2026-11-25")
        bars = {d: (50., 60., 40., 50.) for d in sessions}
        history = {d: "amc" for d in sessions[10:400:40]}
        history[sessions[-1]] = "amc"
        result = ue.earnings_moves(history, bars, sessions, sessions[-1])
        self.assertEqual(result["samples"], 8)
        self.assertEqual(result["gapPct"], 0)
        self.assertLess(result["last"], sessions[-1])

    def test_history_only_past_confirmed_timestamp(self):
        now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
        at = datetime(2026, 10, 29, 17, tzinfo=eu.EASTERN).timestamp()
        raw = {"quoteType": "EQUITY", "estimate": False, "at": at}
        old = {"history": {"AAPL": {"2026-07-29": "amc"}}}
        result = eu.observed_history(old, {"AAPL": raw, "NVDA": {**raw, "estimate": True},
                                          "MSFT": {**raw, "at": now.timestamp() + 86400}}, now)
        self.assertEqual(result, {"AAPL": {"2026-07-29": "amc", "2026-10-29": "amc"}})
        self.assertEqual(eu.observed_history({"history": result}, {}, now), result)

    def test_cash_only_does_not_change_stock_eps_events(self):
        rows = [{"CashExDividendTradingDate": "2026-12-01", "CashEarningsDistribution": 3,
                 "CashStatutorySurplus": 0.5, "CashDividendPaymentDate": "2026-12-30", "StockEarningsDistribution": 0, "StockStatutorySurplus": 0}]
        self.assertEqual(dividends.parse_events(rows), [])
        self.assertEqual(dividends.parse_cash_events(rows)[0]["perShare"], 3.5)
        self.assertEqual(dividends.parse_cash_events(rows)[0]["paymentDate"], "2026-12-30")
        self.assertNotIn("paymentDate", dividends.parse_cash_events([dict(rows[0], CashDividendPaymentDate="")])[0])

    def test_bad_input_preserves_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "docs/report/upcoming-events.json"
            target.parent.mkdir(parents=True)
            target.write_text('{"version":1,"coverage":{}}')
            previous = target.read_bytes()
            earnings = root / "docs/atlas/valuation/us-events.json"
            earnings.parent.mkdir(parents=True)
            earnings.write_text(json.dumps({"version": 1, "market": "US", "generatedAt": "2020-01-01T00:00:00Z", "items": {}}))
            with self.assertRaises(OutputRejected):
                ue.build(root, root / "archive", datetime(2026, 11, 28, tzinfo=timezone.utc))
            self.assertEqual(target.read_bytes(), previous)

    def test_inventory_mode_missing_source_keeps_events_separate_from_status_and_pages(self):
        workflows = ROOT / ".github/workflows"
        status = yaml.safe_load((workflows / "data-status.yml").read_text())
        pages = yaml.safe_load((workflows / "generated-pages.yml").read_text())
        jobs = status["jobs"]
        steps = jobs["build"]["steps"]
        keyed = {step["id"]: step for step in steps if "id" in step}
        self.assertLess(steps.index(keyed["upcoming"]), steps.index(keyed["status"]))
        self.assertLess(steps.index(keyed["status"]), steps.index(keyed["publish_status"]))
        self.assertNotIn("steps.upcoming", keyed["status"]["if"] + keyed["publish_status"]["if"])
        signal = jobs["notify-system-failure"]
        self.assertIn("failure() || cancelled()", signal["if"])
        self.assertNotIn("events_partial", signal["if"])
        self.assertIn("suppress_failure_notice", jobs["deploy-nightly-status"]["with"])
        watchdog = yaml.safe_load((workflows / "daily-watchdog.yml").read_text())
        steps = watchdog["jobs"]["check"]["steps"]
        receipt = next(step for step in steps if step.get("name", "").startswith("Upcoming events notice accepted "))
        self.assertIn("steps.health.outputs.upcoming_notice_receipt != ''", receipt["if"])
        self.assertIn("steps.health_notice.outputs.delivered == 'true'", receipt["if"])
        self.assertLess(steps.index(receipt), next(i for i, step in enumerate(steps) if step.get("id") == "commit_health_state"))
        self.assertIn("Data status", pages[True]["workflow_run"]["workflows"])
        self.assertIn("needs.build.outputs.status_published", jobs["deploy-nightly-status"]["if"])
        self.assertEqual(jobs["deploy-nightly-status"]["permissions"],
                         pages["permissions"] | pages["jobs"]["notify-system-failure"]["permissions"])
        owned = json.loads((ROOT / ".github/generated-paths.json").read_text())["owners"]["status"]
        self.assertIn("docs/report/upcoming-events-status.json", owned)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            report = root / "docs/report"
            output = root / "job-output"
            cmd = keyed["upcoming"]["run"].split()
            subprocess.run([sys.executable, *cmd[1:], "--root", temp], cwd=ROOT, check=True,
                           env={**os.environ, "GITHUB_OUTPUT": str(output)})
            self.assertEqual(output.read_text(), "partial=true\n")
            self.assertFalse((report / "upcoming-events.json").exists())
            self.assertEqual(ue.load(report / "upcoming-events-status.json")["status"], "refused")
            path = report / "data-status.json"
            subprocess.run([sys.executable, "scripts/build_data_status.py", "--root", temp, "--offline",
                            "--output", str(path)], cwd=ROOT, check=True)
            row = next(r for r in ue.load(path)["sources"] if r["id"] == "upcoming-events")
            self.assertEqual((row["status"], row["generatedAt"]), ("missing", None))

    def test_complete_fixture_replay_and_missing_bar_retains_good_report(self):
        from scripts.build_market_calendar import build as build_calendar
        now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "archive"

            def put(relative, value):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value), encoding="utf-8")

            put("docs/atlas/valuation/us-events.json", {
                "version": 1, "market": "US", "generatedAt": now.isoformat(),
                "items": {"AAPL": {"earningsDate": "2026-12-02", "estimate": False, "session": "amc"}},
                "history": {"AAPL": {"2026-11-25": "bmo"}},
            })
            put("docs/report/market-calendar.json", build_calendar(now))
            put("docs/report/research/alerts.json", {
                "version": 1, "generatedAt": now.isoformat(),
                "sources": {f"{m}:{k}": {"status": "ok"}
                            for m in ("TW", "TWO") for k in ("notice", "disposal")},
                "events": [{"market": "TW", "kind": "disposal", "symbol": "2330.TW",
                            "date": "2026-11-27", "start": "2026-11-30", "end": "2026-12-10"}],
            })
            put("docs/report/financials/2330.TW.json", {"stockDividends": {
                "events": [{"exDate": "2026-12-01", "perShare": 1.5}],
                "checked": "2026-11-28",
                "cashEvents": [{"exDate": "2026-12-01", "perShare": 3.5},
                               {"exDate": "2027-02-01", "perShare": 4, "paymentDate": "2027-03-01"},
                               {"exDate": "2026-04-01", "perShare": 2}],
            }})
            put("config/fomc-decisions.json", {
                "version": 1, "validThrough": "2027-12-31", "dates": ["2026-12-09", "2026-12-10"],
                "timedDecisions": {"2026-12-09": {"startsAt": "2026-12-09T14:00:00-05:00",
                                                  "source": "https://www.federalreserve.gov/newsevents/2026-December.htm"}},
                "source": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
            })
            put(str(Path("archive") / ue.LOG), {"version": 1, "quarantined": [], "events": []})
            price = archive / "us/AAPL/2026.csv"
            price.parent.mkdir(parents=True)
            price.write_text("Date,Open,High,Low,Close,Volume\n"
                             "2026-11-24,50.0000,52.0000,49.0000,50.0000,100\n"
                             "2026-11-25,55.0000,56.0000,52.0000,54.0000,100\n")
            doc = ue.build(root, archive, now)
            decisions = {row["date"]: row for row in doc["events"] if row["kind"] == "fomc"}
            self.assertEqual(decisions["2026-12-09"]["startsAt"], "2026-12-09T14:00:00-05:00")
            self.assertNotIn("startsAt", decisions["2026-12-10"])
            self.assertEqual(doc["moves"]["AAPL"]["samples"], 1)
            self.assertEqual(doc["moves"]["AAPL"]["gapPct"], 10)
            self.assertEqual(doc["moves"]["AAPL"]["dayPct"], 8)
            kinds = {row["kind"] for row in doc["events"]}
            self.assertTrue({"earnings", "stock-dividend", "cash-dividend",
                             "disposal-start", "disposal-end", "fomc"} <= kinds)
            self.assertEqual(set(doc), {"version", "generatedAt", "coverage", "events", "moves"})
            self.assertFalse((root / "docs/report/tw-cash-dividends.json").exists())
            report = root / "docs/report/upcoming-events.json"
            alerts_path = root / "docs/report/research/alerts.json"
            alerts = json.loads(alerts_path.read_text())
            alerts["sources"]["TWO:disposal"] = {
                "status": "stale", "latestWithRetainedHistory": {
                    "through": "2026-11-27", "latestAsOf": "2026-11-27", "checkedOn": "2026-11-28",
                },
            }
            put("docs/report/research/alerts.json", alerts)
            partial = ue.build(root, archive, now)
            self.assertEqual(partial["coverage"]["retainedAlertHistories"], 1)
            self.assertEqual(partial["retainedAlertHistoryThrough"], "2026-11-27")
            self.assertEqual(partial["events"], doc["events"])
            good = report.read_bytes()
            alerts["sources"]["TWO:disposal"].pop("latestWithRetainedHistory")
            put("docs/report/research/alerts.json", alerts)
            with self.assertRaisesRegex(OutputRejected, "official alert source unavailable"):
                ue.build(root, archive, now)
            self.assertEqual(report.read_bytes(), good)
            alerts["sources"]["TWO:disposal"] = {"status": "ok"}
            put("docs/report/research/alerts.json", alerts)
            # Dec 16 failure: stale TPEx notice, not the separately allowed disposal proof.
            from scripts.build_data_status import build as inventory
            from datetime import timedelta
            checked = now + timedelta(hours=1)
            alerts["sources"]["TWO:notice"] = {"status": "stale"}
            put("docs/report/research/alerts.json", alerts)
            with self.assertRaisesRegex(OutputRejected, "official alert source unavailable"):
                ue.build(root, archive, checked)
            result = ue.build_for_status(root, archive, checked)
            self.assertEqual((result["status"], result["reason"]), ("partial", "tpex-notice"))
            pruned = json.loads(report.read_bytes())
            self.assertEqual(pruned["generatedAt"], checked.isoformat())
            self.assertEqual(pruned["alertSourceUpdates"]["TWO:notice"], {"status": "unavailable"})
            self.assertEqual(pruned["events"], doc["events"])
            snapshot = inventory(root, checked)
            self.assertEqual(snapshot["generatedAt"], checked.isoformat())
            row = next(r for r in snapshot["sources"] if r["id"] == "upcoming-events")
            self.assertEqual((row["status"], row["generatedAt"]), ("stale", checked.isoformat()))
            self.assertIn("櫃買注意股來源未核實", row["reason"])
            self.assertTrue({"name", "market", "dataDate", "expectedDate", "lagTradingDays"} <= row.keys())
            alerts["sources"]["TWO:notice"]["latestWithRetainedHistory"] = {
                "through": "2026-11-27", "latestAsOf": "2026-11-27", "checkedOn": "2026-11-28",
            }
            put("docs/report/research/alerts.json", alerts)
            result = ue.build_for_status(root, archive, checked)
            self.assertEqual(result["sourceUpdate"], {"status": "retained", "through": "2026-11-27"})
            retained = ue.load(report)
            calendar = ue.load(root / "docs/report/market-calendar.json")
            issues, checked_sources = health.upcoming_events_receipt_issue(retained, result, checked, calendar)
            self.assertEqual(issues, {})
            self.assertNotIn("upcoming-events/TWO:notice", checked_sources)
            self.assertEqual(health.plan(None, issues, checked_sources, checked)[1], [])
            warning = next(r for r in inventory(root, checked)["sources"] if r["id"] == "upcoming-events")
            self.assertEqual((warning["status"], warning["dataDate"], warning["lagTradingDays"]), ("partial", "2026-11-27", 0))
            self.assertIn("沿用至 11/27 的已驗證資料；其他事件已更新", warning["reason"])
            # The very same verified receipt becomes stale after the next Taiwan session closes.
            later = next(r for r in inventory(root, checked + timedelta(days=2))["sources"] if r["id"] == "upcoming-events")
            self.assertEqual((later["status"], later["lagTradingDays"]), ("stale", 1))
            self.assertTrue(any(row["kind"] == "earnings" for row in retained["events"]))
            alerts["sources"]["TWO:notice"] = {"status": "ok"}
            put("docs/report/research/alerts.json", alerts)
            self.assertEqual(ue.build_for_status(root, archive, checked)["status"], "updated")
            self.assertNotIn("upcoming-events", [r["id"] for r in inventory(root, checked)["sources"]])
            old = report.read_bytes()
            price.write_text("Date,Open,High,Low,Close,Volume\n"
                             "2026-11-24,50.0000,52.0000,49.0000,50.0000,100\n")
            with self.assertRaises(OutputRejected):
                ue.build(root, archive, now)
            self.assertEqual(report.read_bytes(), old)
