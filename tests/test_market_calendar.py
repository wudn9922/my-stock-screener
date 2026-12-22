import ast
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

import yaml

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from build_market_calendar import build, is_session, utc_now, write_calendar


class MarketCalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = build(utc_now("2026-10-08T12:00:00Z"))

    def test_one_year_and_lookback(self):
        self.assertEqual(self.doc["validFrom"], "2026-08-04")
        self.assertEqual(self.doc["validTo"], "2027-10-09")
        for market in ("TW", "US"):
            self.assertGreater(len(self.doc["markets"][market]["sessions"]), 240)

    def test_lookback_spans_five_minute_feed_windows_across_utc_rollover(self):
        # January 5 UTC is still January 4 in New York. The data windows remain 56 and 45 days.
        doc = build(utc_now("2027-01-05T00:15:00Z"))
        self.assertLessEqual(doc["validFrom"], "2026-11-09")  # January 4 NY minus 56 days
        self.assertIn("2026-11-09", doc["markets"]["US"]["sessions"])
        self.assertIn("2026-11-27", doc["markets"]["US"]["earlyCloses"])
        self.assertIn("2026-11-23", doc["markets"]["TW"]["sessions"])  # first session within TW's 45 days

    def test_asian_exchange_holidays_are_market_specific(self):
        markets = self.doc["markets"]
        for key, name in (("JP", "XTKS"), ("KR", "XKRX"), ("HK", "XHKG"), ("AU", "XASX")):
            self.assertEqual(markets[key]["calendar"], name)
            self.assertIn("2026-12-11", markets[key]["sessions"])
        self.assertIn("2026-11-03", markets["JP"]["holidays"])
        self.assertIn("2026-11-03", markets["KR"]["sessions"])

    def test_tw_holidays_and_weekend(self):
        tw = self.doc["markets"]["TW"]
        for day in ("2026-10-09", "2027-02-08"):
            self.assertIn(day, tw["holidays"])
            self.assertNotIn(day, tw["sessions"])
        self.assertNotIn("2026-10-10", tw["sessions"])
        self.assertIn("2026-10-08", tw["sessions"])

    def test_us_holiday_and_early_close(self):
        us = self.doc["markets"]["US"]
        self.assertIn("2026-11-26", us["holidays"])
        self.assertNotIn("2026-11-26", us["sessions"])
        session = us["sessions"]["2026-11-27"]
        self.assertTrue(session["earlyClose"])
        self.assertIn("2026-11-27", us["earlyCloses"])
        self.assertEqual(session["close"], int(utc_now("2026-11-27T18:00:00Z").timestamp()))

    def test_dst_and_regular_close(self):
        us = self.doc["markets"]["US"]["sessions"]
        for day, hour in [("2026-10-08", 20), ("2026-11-04", 21)]:
            closed = utc_now(f"{day}T{hour}:00:00Z")
            self.assertEqual(us[day]["close"], int(closed.timestamp()))
            self.assertEqual(closed.astimezone(ZoneInfo("America/New_York")).hour, 16)
            self.assertFalse(us[day]["earlyClose"])

    def test_gate_uses_market_date_including_after_hours(self):
        self.assertFalse(is_session("US", utc_now("2026-11-26T22:00:00Z")))
        self.assertTrue(is_session("US", utc_now("2026-11-28T01:41:00Z")))  # Friday in NY
        self.assertFalse(is_session("US", utc_now("2026-11-28T22:00:00Z")))
        self.assertFalse(is_session("TW", utc_now("2026-10-09T02:00:00Z")))

    def test_atomic_derived_file_and_cli_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            permanent = folder / "untouched.csv"
            permanent.write_text("original")
            output = folder / "report/calendar.json"
            write_calendar(output, self.doc)
            self.assertEqual(json.loads(output.read_text()), self.doc)
            self.assertEqual(permanent.read_text(), "original")
            self.assertEqual(list(output.parent.iterdir()), [output])
            github_output = folder / "github-output"
            subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/build_market_calendar.py"),
                            "--now", "2026-11-26T22:00:00Z", "--is-session", "US", "--github-output", str(github_output)], check=True)
            self.assertEqual(github_output.read_text(), "is_session=false\n")

    def test_calendar_respects_repository_generated_mode(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.safe_load((root / ".github/workflows/market-calendar.yml").read_text())
        self.assertEqual(workflow["env"]["GENERATED_BRANCH_MODE"], "${{ vars.GENERATED_BRANCH_MODE }}")
        for job in ("calendar", "delivery-slot"):
            self.assertIn("vars.GENERATED_BRANCH_MODE == '1'", workflow["jobs"][job]["if"])

    def test_market_extras_workflow_publishes_only_qualified_session_outputs(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.safe_load((root / ".github/workflows/market-extras.yml").read_text())
        steps = workflow["jobs"]["refresh"]["steps"]
        session = next(step for step in steps if step.get("id") == "session")
        restore = next(step for step in steps if step.get("run") == "python scripts/generated_branch.py restore")
        collect = next(step for step in steps if step.get("id") == "collect_quotes")
        publish = next(step for step in steps if step.get("id") == "publish_quotes")
        receipt = next(step for step in steps if step.get("name", "").startswith("Scheduled delivery receipt "))
        self.assertEqual([steps.index(step) for step in (session, restore, collect, publish, receipt)],
                         sorted(steps.index(step) for step in (session, restore, collect, publish, receipt)))
        self.assertIn("--is-session US --github-output", session["run"])
        self.assertIn('--github-output "$GITHUB_OUTPUT"', collect["run"])
        self.assertIn("publish marketExtras --exclude-path docs/report/ipo-watch.json", publish["run"])

        def condition(step, inputs):
            # Evaluate this narrow Actions subset without executing arbitrary expressions.
            def comparison(match):
                field, operator, expected = match.groups()
                return str((inputs[field] == expected) == (operator == "=="))

            expr = step["if"].removeprefix("${{").removesuffix("}}").strip()
            expr = re.sub(r"([\w.-]+)\s*(==|!=)\s*'([^']*)'", comparison, expr)
            parsed = ast.parse(expr.replace("&&", " and ").replace("||", " or "), mode="eval")

            def evaluate(node):
                if isinstance(node, ast.Constant) and type(node.value) is bool:
                    return node.value
                if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
                    values = [evaluate(value) for value in node.values]
                    return all(values) if isinstance(node.op, ast.And) else any(values)
                self.fail(f"Unrecognized workflow gate: {step['if']}")

            return evaluate(parsed.body)

        for trading_day, delivery, published, scheduled in product(
                (False, True), ("", "partial", "complete", "invalid"), (False, True), (False, True)):
            with self.subTest(trading_day=trading_day, delivery=delivery, published=published, scheduled=scheduled):
                inputs = {"steps.session.outputs.is_session": str(trading_day).lower(),
                          "steps.collect_quotes.outputs.delivery": delivery,
                          "steps.publish_quotes.outcome": "success" if published else "failure",
                          "needs.delivery-slot.outputs.slot": "2026-12-18T01:41:00Z" if scheduled else ""}
                self.assertEqual(condition(restore, inputs), trading_day)
                self.assertEqual(condition(collect, inputs), trading_day)
                self.assertEqual(condition(publish, inputs), trading_day and delivery in ("partial", "complete"))
                self.assertEqual(condition(receipt, inputs), trading_day and published and scheduled and delivery == "complete")

    def test_only_generated_owner_and_workflow_gates(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / ".github/generated-paths.json").read_text())
        self.assertEqual(config["owners"]["calendar"], ["docs/report/market-calendar.json"])
        self.assertNotIn("calendar", config["records"])
        daily = (root / ".github/workflows/schedule.yml").read_text()
        self.assertNotIn("publish calendar", daily)
        self.assertNotIn("  calendar:", daily)
        workflow = (root / ".github/workflows/market-calendar.yml").read_text()
        self.assertIn("publish calendar", workflow)
        self.assertIn("group: market-calendar-generated", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        pages = (root / ".github/workflows/generated-pages.yml").read_text()
        self.assertIn("- Market trading calendar", pages)


if __name__ == "__main__":
    unittest.main()
