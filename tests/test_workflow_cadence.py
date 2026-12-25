from datetime import datetime, timedelta
from pathlib import Path
import unittest
from zoneinfo import ZoneInfo

import yaml

from scripts import workflow_cadence


def at(value):
    return datetime.fromisoformat(value)


class WorkflowCadenceTests(unittest.TestCase):
    def test_catalog_has_every_scheduled_workflow_and_matches_its_cron(self):
        folder = Path(__file__).resolve().parents[1] / ".github/workflows"
        triggers = {}
        for path in folder.iterdir():
            if path.suffix not in {".yaml", ".yml"}:
                continue
            trigger = yaml.safe_load(path.read_text())[True]
            if isinstance(trigger, dict) and trigger.get("schedule"):
                triggers[path.name] = tuple(s["cron"] for s in trigger["schedule"])
        self.assertEqual(
            {name: schedule for name, (_, schedule) in workflow_cadence.SCHEDULES.items()},
            triggers,
        )

    def test_workflows_keep_all_previous_ticks_except_non_trading_weekends(self):
        start = at("2026-01-01T00:00:00+00:00").date()
        for name, former_cron in (("data-status.yml", "35 0,10,15 * * *"),
                                  ("market-extras.yml", "41 12,13,21,22,1 * * 1-6"),
                                  ("warrant-data.yml", "24 12 * * *")):
            former = workflow_cadence.parse_cron(former_cron)
            current = [workflow_cadence.parse_cron(cron) for cron in workflow_cadence.SCHEDULES[name][1]]
            for offset in range(365):
                day = start + timedelta(days=offset)
                expected = former.times_for(day)
                if name == "market-extras.yml":
                    # Only 01:41 UTC belongs to the previous US calendar day.
                    expected = {t for t in expected if (t - timedelta(hours=5)).weekday() < 5}
                    expected |= workflow_cadence.parse_cron("17 9 * * 1-5").times_for(day)
                if name == "warrant-data.yml" and day.weekday() >= 5:
                    expected = set()
                self.assertEqual({tick for item in current for tick in item.times_for(day)},
                                 expected, (name, day))

    def test_native_early_quotes_keep_both_later_pre_ticks_and_the_after_hours_tail(self):
        ny = ZoneInfo("America/New_York")
        # Both sides of the US DST transitions; Christmas Eve has the normal premarket open.
        for date, expected in [("2026-03-06", "04:17"), ("2026-03-09", "05:17"),
                               ("2026-10-30", "05:17"), ("2026-11-02", "04:17"), ("2026-12-24", "04:17")]:
            day = at(date).date()
            ticks = {ts for cron in workflow_cadence.SCHEDULES["market-extras.yml"][1]
                     for ts in workflow_cadence.parse_cron(cron).times_for(day)}
            early = next(t for t in ticks if t.hour == 9)
            self.assertEqual(early.astimezone(ny).strftime("%H:%M"), expected)
            self.assertTrue({(12, 41), (13, 41), (21, 41), (22, 41)} <= {(t.hour, t.minute) for t in ticks})
            next_day = day + timedelta(days=1)
            self.assertTrue(workflow_cadence.parse_cron("41 1 * * 2-6").times_for(next_day))

    def test_exact_thresholds_and_missing_vs_unknown(self):
        start = at("2026-12-03T09:00:00+00:00")
        cron = ("0 9 * * *",)
        for elapsed, status in ((36, "ok"), (36.01, "late"), (72, "late"), (72.01, "missing")):
            with self.subTest(elapsed=elapsed):
                row = workflow_cadence.cadence(cron, start + timedelta(hours=elapsed), start, True)
                self.assertEqual((row["expectedIntervalMinutes"], row["status"]), (1440, status))
        self.assertEqual(workflow_cadence.cadence(cron, start, None, True)["status"], "missing")
        self.assertEqual(workflow_cadence.cadence(cron, start, None, False)["status"], "unknown")

    def test_long_scheduled_gaps_do_not_cause_weekend_or_quarterly_false_alarms(self):
        start = at("2026-12-04T11:50:00+00:00")  # Friday.
        row = workflow_cadence.cadence(("41 11 * * 1-5",), start + timedelta(hours=48), start, True)
        self.assertEqual((row["expectedIntervalMinutes"], row["status"]), (3 * 1440, "ok"))
        start = at("2026-10-01T09:00:00+00:00")
        row = workflow_cadence.cadence(("0 8 1 1,4,7,10 *",), start + timedelta(days=80), start, True)
        self.assertEqual((row["expectedIntervalMinutes"], row["status"]), (92 * 1440, "ok"))

    def test_combines_irregular_multiday_schedule_expressions(self):
        cron = ("23 11 * * 1-5", "23 5 * * 2-6")
        for stamp, gap in (("2026-12-04T11:34:00+00:00", 18),
                           ("2026-12-05T05:34:00+00:00", 54),
                           ("2026-12-08T06:00:00+00:00", 6)):
            with self.subTest(stamp=stamp):
                self.assertEqual(workflow_cadence.expected_interval_minutes(cron, at(stamp)), gap * 60)


if __name__ == "__main__":
    unittest.main()
