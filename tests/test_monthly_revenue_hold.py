"""Offline replay of a recoverable TPEx interruption and exact old-file hold."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import requests
import yaml

from scripts import build_data_status, build_tw_monthly_revenue as monthly, monthly_revenue_outcome as outcome

NOW = datetime(2026, 12, 17, 15, 26, tzinfo=timezone.utc)


def data(month="11511"):
    def row(code):
        return {"公司代號": code, "資料年月": month, "營業收入-當月營收": "120",
                "營業收入-上月營收": "105", "營業收入-去年當月營收": "100"}
    return {"TW": [row("2330"), row("2317"), row("1101")],
            "TWO": [row(str(6488 + i)) for i in range(20)]}


def http_error(code):
    response = requests.Response()
    response.status_code = code
    response.url = monthly.SOURCES["TWO"]
    response.headers["Retry-After"] = "900"
    response.raise_for_status()


class MonthlyRevenueHold(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.report = self.root / "docs/report"
        self.report.mkdir(parents=True)
        self.output = self.report / outcome.ARTIFACT
        self.note = self.report / outcome.OUTCOME
        self.prior = monthly.build(data(), now=NOW - timedelta(hours=5))
        self.output.write_text(json.dumps(self.prior), encoding="utf-8")
        self.previous = self.output.read_bytes()

    def outage(self, otc, *, listed=None):
        calls = []

        def fetch(url):
            calls.append(url)
            if url == monthly.SOURCES["TW"]:
                return data()["TW"] if listed is None else listed
            return otc()

        return fetch, calls

    def test_transport_exhaustion_holds_verified_bytes_and_marks_status(self):
        def timeout():
            raise requests.ReadTimeout("fixture transport")
        fetch, calls = self.outage(timeout)
        waits = []
        result = monthly.run(self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append)
        self.assertIsNone(result)
        self.assertEqual(calls, [monthly.SOURCES["TW"], *([monthly.SOURCES["TWO"]] * 3)])
        self.assertEqual(waits, [2, 5])
        self.assertEqual(self.output.read_bytes(), self.previous)
        checked = outcome.verified_hold(self.report, NOW)
        self.assertEqual(checked, {"month": "2026-11", "generatedAt": self.prior["generatedAt"],
                                   "checkedAt": NOW.isoformat()})
        status = build_data_status.build(self.root, now=NOW)
        row = next(s for s in status["sources"] if s["id"] == "tw-monthly-revenue-held")
        self.assertEqual(row["status"], "retained")
        self.assertEqual(row["name"], "上櫃月營收沿用")
        self.assertIn("資料月 2026-11", row["reason"])
        self.assertIn("12/17 23:26 台北", row["reason"])
        self.assertIn("不是新的月營收交付", row["reason"])

    def test_direct_requests_connection_error_retries_then_publishes_without_exception_text(self):
        results = iter((requests.ConnectionError("private-exception-fixture"), data()["TWO"]))

        def read():
            result = next(results)
            if isinstance(result, Exception):
                raise result
            return result

        fetch, calls = self.outage(read)
        waits, log = [], io.StringIO()
        with redirect_stdout(log):
            result = monthly.run(
                self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append)
        self.assertEqual(result["generatedAt"], NOW.isoformat())
        self.assertEqual(calls, [monthly.SOURCES["TW"], monthly.SOURCES["TWO"], monthly.SOURCES["TWO"]])
        self.assertEqual(waits, [2])
        self.assertFalse(self.note.exists())
        self.assertNotIn("private-exception-fixture", log.getvalue())

    def test_direct_requests_connection_error_exhaustion_uses_unchanged_snapshot_and_hold(self):
        def read():
            raise requests.ConnectionError("private-exception-fixture")

        fetch, calls = self.outage(read)
        waits, log = [], io.StringIO()
        with redirect_stdout(log):
            self.assertIsNone(monthly.run(
                self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append))
        self.assertEqual(calls, [monthly.SOURCES["TW"], *([monthly.SOURCES["TWO"]] * 3)])
        self.assertEqual(waits, [2, 5])
        self.assertEqual(self.output.read_bytes(), self.previous)
        expected = {"month": "2026-11", "generatedAt": self.prior["generatedAt"], "checkedAt": NOW.isoformat()}
        self.assertEqual(outcome.verified_hold(self.report, NOW), expected)
        self.assertEqual(json.loads(self.note.read_bytes())["reason"], "tpex-read-interrupted")
        self.assertNotIn("private-exception-fixture", log.getvalue())
        self.assertNotIn(b"private-exception-fixture", self.note.read_bytes())

    def test_direct_requests_connection_error_cannot_hide_ineligible_prior_or_listed_failure(self):
        def read():
            raise requests.ConnectionError("private-exception-fixture")

        for case in ("ineligible-prior", "listed-invalid"):
            with self.subTest(case=case):
                prior = json.loads(self.previous)
                if case == "ineligible-prior":
                    prior["coverageByMarket"]["TWO"]["reported"] = 16
                    self.output.write_text(json.dumps(prior), encoding="utf-8")
                else:
                    self.output.write_bytes(self.previous)
                before = self.output.read_bytes()
                fetch, calls = self.outage(read, listed=[] if case == "listed-invalid" else None)
                waits = []
                with self.assertRaises(monthly.OutputRejected) as raised:
                    monthly.run(self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append)
                self.assertEqual(waits, [2, 5])
                self.assertEqual(calls, [monthly.SOURCES["TW"], *([monthly.SOURCES["TWO"]] * 3)])
                self.assertEqual(self.output.read_bytes(), before)
                self.assertFalse(self.note.exists())
                if case == "listed-invalid":
                    self.assertIn("TW empty or invalid response", str(raised.exception))
                else:
                    self.assertIsInstance(raised.exception, monthly.TpexUnavailable)

    def test_requests_ssl_and_proxy_errors_still_fail_without_retry_or_hold(self):
        for kind in (requests.exceptions.SSLError, requests.exceptions.ProxyError):
            with self.subTest(kind=kind.__name__):
                def read(kind=kind):
                    raise kind("private-exception-fixture")

                fetch, calls = self.outage(read)
                waits = []
                with self.assertRaises(monthly.OutputRejected) as raised:
                    monthly.run(self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append)
                self.assertIn(kind.__name__, str(raised.exception))
                self.assertNotIn("private-exception-fixture", str(raised.exception))
                self.assertEqual(waits, [])
                self.assertEqual(calls, [monthly.SOURCES["TW"], monthly.SOURCES["TWO"]])
                self.assertEqual(self.output.read_bytes(), self.previous)
                self.assertFalse(self.note.exists())

    def test_http_525_retries_and_recovered_source_publishes_normally(self):
        queue = [525, None]

        def read():
            code = queue.pop(0)
            if code:
                http_error(code)
            return data()["TWO"]

        fetch, calls = self.outage(read)
        waits = []
        result = monthly.run(self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append)
        self.assertEqual(result["generatedAt"], NOW.isoformat())
        self.assertEqual(calls, [monthly.SOURCES["TW"], *([monthly.SOURCES["TWO"]] * 2)])
        self.assertEqual(waits, [2])
        self.assertFalse(self.note.exists())

    def test_429_does_not_retry_and_cannot_write_fresh_artifact(self):
        fetch, calls = self.outage(lambda: http_error(429))
        waits = []
        self.assertIsNone(monthly.run(
            self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=waits.append))
        self.assertEqual(calls, [monthly.SOURCES["TW"], monthly.SOURCES["TWO"]])
        self.assertEqual(waits, [])
        self.assertEqual(self.output.read_bytes(), self.previous)
        self.assertEqual(json.loads(self.note.read_bytes())["reason"], "tpex-rate-limit")

    def test_no_trusted_prior_or_unknown_error_remains_hard_failure(self):
        for kind in ("missing", "untrusted", "short", "old", "future", "404", "malformed", "listed-invalid"):
            with self.subTest(kind=kind):
                self.output.write_bytes(self.previous)
                checked = NOW
                listed = []
                if kind == "missing":
                    self.output.unlink()
                elif kind == "untrusted":
                    self.output.write_text('{"version":1,"asOf":"2026-11","unit":"TWD","items":{}}')
                elif kind == "short":
                    bad = json.loads(self.previous)
                    bad["coverageByMarket"]["TWO"]["reported"] = 16
                    self.output.write_text(json.dumps(bad))
                elif kind == "old":
                    checked = NOW + timedelta(days=95)
                elif kind == "future":
                    checked = NOW - timedelta(hours=6)

                def read(kind=kind):
                    if kind == "404":
                        http_error(404)
                    if kind == "malformed":
                        return {"message": "unexpected envelope"}
                    http_error(525)

                before = self.output.read_bytes() if self.output.exists() else None
                fetch, calls = self.outage(read, listed=listed if kind == "listed-invalid" else None)
                waits = []
                with self.assertRaises(monthly.OutputRejected):
                    monthly.run(self.output, fetch=fetch, hold_output=self.note, now=checked, wait=waits.append)
                self.assertEqual(len(calls), 2 if kind in {"404", "malformed"} else 4)
                self.assertEqual(waits, [] if kind in {"404", "malformed"} else [2, 5])
                self.assertFalse(self.note.exists())
                self.assertEqual(self.output.read_bytes() if self.output.exists() else None, before)

    def test_status_does_not_claim_hold_on_new_or_wrong_data_or_future_check(self):
        fetch, _ = self.outage(lambda: http_error(525))
        self.assertIsNone(monthly.run(
            self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=lambda _: None))
        self.assertIsNone(outcome.verified_hold(self.report, NOW - timedelta(seconds=1)))
        self.output.write_bytes(self.previous + b"\n")
        self.assertIsNone(outcome.verified_hold(self.report, NOW))
        self.output.write_bytes(self.previous)
        recovered, _ = self.outage(lambda: data()["TWO"])
        monthly.run(self.output, fetch=recovered, hold_output=self.note,
                    now=NOW + timedelta(hours=1), wait=lambda _: None)
        self.assertIsNone(outcome.verified_hold(self.report, NOW + timedelta(hours=1)))

    def test_workflow_only_claims_delivery_for_published_monthly_artifact(self):
        repo = Path(__file__).resolve().parents[1]
        settings = json.loads((repo / ".github/generated-paths.json").read_text())
        path = f"docs/report/{outcome.OUTCOME}"
        owners = {owner for owner, paths in settings["owners"].items() if path in paths}
        self.assertEqual(owners, {"fundamentals"})
        doc = yaml.safe_load((repo / ".github/workflows/fundamentals.yml").read_text())
        steps = doc["jobs"]["build"]["steps"]
        monthly_step = next(step for step in steps if step.get("id") == "taiwan_monthly_revenue")
        self.assertIn("--keep-verified-previous", monthly_step["run"])
        self.assertFalse(monthly_step.get("continue-on-error", False))
        for target in ("publish_generated", "publish_legacy"):
            step = next(step for step in steps if step.get("id") == target)
            self.assertIn("always()", step["if"])
            self.assertNotIn("taiwan_monthly_revenue", step["if"])
        report = next(step for step in steps if step.get("id") == "collect_notification_outcomes")
        self.assertIn("outcome') == 'held'", report["run"])
        self.assertIn("本次未發布新月營收", report["run"])
        receipt = next(step for step in steps if step.get("name", "").startswith("Scheduled delivery receipt"))
        self.assertIn("steps.taiwan_monthly_revenue.outputs.outcome == 'published'", receipt["if"])

    def test_no_receipt_with_wrong_month_or_tracking_file_path(self):
        fetch, _ = self.outage(lambda: http_error(525))
        with self.assertRaises(monthly.TpexUnavailable):
            monthly.run(self.output, fetch=fetch, hold_output=self.output, now=NOW, wait=lambda _: None)
        self.assertEqual(self.output.read_bytes(), self.previous)
        monthly.run(self.output, fetch=fetch, hold_output=self.note, now=NOW, wait=lambda _: None)
        hold = json.loads(self.note.read_bytes())
        hold["month"] = "2026-10"
        self.note.write_text(json.dumps(hold))
        self.assertIsNone(outcome.verified_hold(self.report, NOW))


if __name__ == "__main__":
    unittest.main()
