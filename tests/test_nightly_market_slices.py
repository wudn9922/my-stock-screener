from copy import deepcopy
from pathlib import Path
import tempfile
from unittest import TestCase

import yaml

from scripts import nightly_market_slices as nightly
from scripts.status_refresh_gate import timestamp

DAY = "2026-12-15"
AT = "2026-12-15T10:00:00Z"
REPO = "wudn9922/my-stock-screener"
ROOT = Path(__file__).resolve().parents[1]


def event(**overrides):
    project = {"full_name": REPO}
    return {"action": "completed", "workflow_run": {
        "id": 41, "run_attempt": 2, "name": "Full-Market Universe", "path": ".github/workflows/universe-full.yml",
        "head_branch": "main", "status": "completed", "conclusion": "success", "event": "workflow_run",
        "created_at": "2026-12-15T09:34:12Z", "head_repository": project, "repository": project, **overrides,
    }}


def reports(day=DAY):
    return {
        "breadth.json": {"generatedAt": AT, "markets": {"tw": {"scope": "full", "asOf": day, "universeCount": 12,
                         "segments": {"all": {"count": 12}}, "history": {"dates": [day]}}}},
        "breakout-warning.json": {"generatedAt": AT, "markets": {"tw": {"asOf": day, "stocks": 12, "evaluated": 12,
                                  "closes": [{"date": day, "close": 36102.06}]}}},
        "universe.json": {"fields": ["symbol", "asOf", "rsScore"], "markets": {"TW": {
            "scope": "full", "asOf": day, "benchmark": "^TWII", "counts": {"listed": 12},
            "rows": [[f"{2000 + i}.TW", day, i // 2] for i in range(11)] + [["6488.TWO", day, 99]],
        }}},
    }


def fill(directory, docs):
    for name, data in docs.items():
        nightly.write_json(directory / name, data)


class TestNightlyMarketSlices(TestCase):
    def test_pipeline_wires_only_the_nightly_workflow_and_new_owner(self):
        workflows = ROOT / ".github/workflows"
        follower = yaml.safe_load((workflows / "nightly-market-slices.yml").read_text())
        self.assertEqual(follower[True], {"workflow_run": {
            "workflows": ["Full-Market Universe"], "types": ["completed"], "branches": ["main"],
        }})
        self.assertEqual(set(follower["jobs"]), {"refresh", "notify-system-failure"})
        notify = follower["jobs"]["notify-system-failure"]
        self.assertIn("failure() || cancelled()", notify["if"])
        self.assertEqual(notify["uses"], "./.github/workflows/notify-failure.yml")
        job_steps = follower["jobs"]["refresh"]["steps"]
        self.assertEqual(sum("publish nightlyMarketSlices" in step.get("run", "") for step in job_steps), 1)
        self.assertFalse(any("notify" in str(step).lower() for step in job_steps))
        owner = nightly.read_json(ROOT / ".github/generated-paths.json")["owners"]["nightlyMarketSlices"]
        self.assertEqual(owner, ["docs/report/nightly-market-slices.json"])
        parent = yaml.safe_load((workflows / "universe-full.yml").read_text())
        capture = next(step for step in parent["jobs"]["build"]["steps"] if step.get("id") == "nightly_inputs")
        for producer in ("universe_collect", "archive_stage", "archive_instrument_stage", "breadth_full", "notice_soft_07", "publish_generated"):
            self.assertIn(f"steps.{producer}.outcome == 'success'", capture["if"])

    def test_only_verified_nightly_attempt_in_taipei(self):
        self.assertEqual(nightly.resolve_day(event(), REPO), DAY)
        self.assertIsNone(nightly.resolve_day(event(event="schedule"), REPO))
        self.assertIsNone(nightly.resolve_day(event(created_at="2026-12-15T03:17:00Z"), REPO))
        self.assertIsNone(nightly.resolve_day(event(created_at="2026-12-19T09:34:12Z"), REPO))
        for overrides in ({"head_branch": "other"}, {"conclusion": "failure"},
                          {"head_repository": {"full_name": "fork/x"}}, {"run_attempt": None}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                nightly.resolve_day(event(**overrides), REPO)

    def test_delayed_upstream_created_after_taipei_midnight_keeps_its_evening(self):
        for started, expected in [
            ("2026-12-16T15:59:59Z", "2026-12-16"),  # 23:59
            ("2026-12-16T16:00:01Z", "2026-12-16"),  # 00:00
            ("2026-12-16T23:59:59Z", "2026-12-16"),  # 07:59
            ("2026-12-17T00:00:00Z", None),          # 08:00
            ("2026-12-18T16:01:00Z", "2026-12-18"),  # Sat inherits Friday evening
            ("2026-12-20T16:01:00Z", None),          # Mon must not inherit Sunday
        ]:
            with self.subTest(started=started):
                self.assertEqual(nightly.resolve_day(event(created_at=started), REPO), expected)

    def test_explicit_published_taiwan_holiday_is_not_a_collection_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory)
            target = report / "nothing"
            market = {"calendar": "XTAI", "holidays": [DAY], "sessions": {}}
            calendar = {"version": 1, "validFrom": "2026-12-01", "validTo": "2026-12-31", "markets": {"TW": market}}
            nightly.write_json(report / "market-calendar.json", calendar)
            parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
            self.assertFalse(nightly.stage(parent, REPO, 41, 2, report, target))
            self.assertFalse(nightly.deliver(target, report / "nightly-market-slices.json", event(), REPO,
                                             timestamp("2026-12-15T10:01:00Z"), report))
            self.assertFalse(target.exists())
            market["sessions"][DAY] = {"open": 0, "close": 1}
            nightly.write_json(report / "market-calendar.json", calendar)
            self.assertFalse(nightly.known_taiwan_holiday(report, DAY))

    def test_refreshes_only_three_sources_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs, active = root / "pinned", root / "active"
            normal = reports()
            fill(active, normal)
            parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
            self.assertTrue(nightly.stage(parent, REPO, 41, 2, active, inputs))
            nightly.write_json(active / "latest.json", {"reportDate": DAY, "intact": True})
            nightly.write_json(active / "tw-chips.json", {"intact": True})
            before = {path.name: path.read_bytes() for path in active.iterdir()}
            output = active / "nightly-market-slices.json"
            now = timestamp("2026-12-15T10:01:00Z")
            self.assertTrue(nightly.deliver(inputs, output, event(), REPO, now, active))
            self.assertEqual({path.name: path.read_bytes() for path in active.iterdir() if path != output}, before)
            generated = nightly.read_json(output)
            self.assertEqual(generated["asOf"], DAY)
            self.assertEqual(generated["breadth"]["markets"]["tw"]["asOf"], DAY)
            self.assertEqual(generated["breakoutWarning"]["markets"]["tw"]["asOf"], DAY)
            self.assertEqual(generated["rs"]["ranks"]["6488.TWO"], 96)
            self.assertEqual(generated["rs"]["ranks"]["2000.TW"], generated["rs"]["ranks"]["2001.TW"])
            self.assertFalse(nightly.deliver(inputs, output, event(), REPO, now, active))
            self.assertEqual(nightly.read_json(output), generated)

    def test_current_tw_with_retained_us_is_publishable_but_not_same_day_retained_tw(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs, active = root / "pinned", root / "active"
            parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
            docs = reports()
            docs["breadth.json"]["markets"]["us"] = {"asOf": "2026-12-14", "update": {"status": "retained"}}
            fill(active, docs)
            self.assertTrue(nightly.stage(parent, REPO, 41, 2, active, inputs))
            output = active / "nightly-market-slices.json"
            self.assertTrue(nightly.deliver(inputs, output, event(), REPO, timestamp("2026-12-15T10:01:00Z"), active))
            self.assertEqual(set(nightly.read_json(output)["breadth"]["markets"]), {"tw"})
            for name, key in (("breadth.json", "tw"), ("breakout-warning.json", "tw"), ("universe.json", "TW")):
                altered = deepcopy(docs)
                altered[name]["markets"][key]["update"] = {"status": "retained"}
                fill(active, altered)
                with self.assertRaisesRegex(ValueError, "complete"):
                    nightly.stage(parent, REPO, 41, 3, active, root / "bad")
                self.assertFalse((root / "bad").exists())

    def test_cannot_replace_fresher_data_or_publish_old_partial_wrong_attempt_inputs(self):
        now = timestamp("2026-12-15T10:01:00Z")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            active, inputs, output = root / "active", root / "pinned", root / "only-new.json"
            docs = reports()
            fill(active, docs)
            parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
            nightly.stage(parent, REPO, 41, 1, active, inputs)
            with self.assertRaisesRegex(ValueError, "workflow attempt"):
                nightly.deliver(inputs, output, event(), REPO, now, active)

            nightly.stage(parent, REPO, 41, 2, active, inputs)
            for name, mutate in (
                ("breadth.json", lambda data: data["markets"]["tw"].update(asOf="2026-12-14")),
                ("breakout-warning.json", lambda data: data["markets"]["tw"].update(evaluated=8)),
                ("universe.json", lambda data: data["markets"]["TW"]["rows"].pop()),
            ):
                with self.subTest(path=name):
                    altered = deepcopy(docs[name])
                    mutate(altered)
                    if name == "universe.json":
                        altered["markets"]["TW"]["rows"].pop()
                    nightly.write_json(inputs / name, altered)
                    with self.assertRaisesRegex(ValueError, "complete|Incomplete"):
                        nightly.deliver(inputs, output, event(), REPO, now, active)
                    self.assertFalse(output.exists())
                    nightly.write_json(inputs / name, docs[name])
            fill(active, reports("2026-12-16"))
            self.assertFalse(nightly.deliver(inputs, output, event(), REPO, now, active))
            self.assertFalse(output.exists())
