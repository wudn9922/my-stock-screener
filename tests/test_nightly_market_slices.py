import tempfile
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import yaml

from scripts import nightly_market_slices as nightly
from scripts.status_refresh_gate import timestamp

DAY = "2026-12-15"
AT = "2026-12-15T10:00:00Z"
REPO = "wudn9922/my-stock-screener"
HEAD = "bcb33c631fa28070660dd4548c441c772ea17a4d"
ROOT = Path(__file__).resolve().parents[1]


def event(**overrides):
    project = {"full_name": REPO}
    return {"action": "completed", "workflow_run": {
        "id": 41, "run_attempt": 2, "name": "Full-Market Universe", "path": ".github/workflows/universe-full.yml",
        "head_branch": "main", "status": "completed", "conclusion": "success", "event": "workflow_run",
        "created_at": "2026-12-15T09:34:12Z", "head_repository": project, "repository": project,
        "head_sha": HEAD, **overrides,
    }}


def actions_sources(payload, *, built):
    run = payload["workflow_run"]
    run_id, attempt = run["id"], run["run_attempt"]
    path = f"actions/runs/{run_id}"
    expected = f"{nightly.BASENAME}-{run_id}-{attempt}"
    jobs_path = f"{path}/attempts/{attempt}/jobs?per_page=100"
    artifact_path = f"{path}/artifacts?name={expected}&per_page=100"

    def job(name, conclusion, steps=()):
        return {
            "name": name, "status": "completed", "conclusion": conclusion, "run_id": run_id, "head_sha": HEAD,
            "steps": [{"name": step, "status": "completed", "conclusion": "success"} for step in steps],
        }

    jobs = [
        job("upstream / check", "success", ["Check that the upstream attempt published"]),
        job("delivery-slot", "skipped"),
        (job("build", "success", [
            "Publish owned outputs to generated and durable records to main",
            "Pin the public nightly Taiwan inputs to this universe attempt",
            "Transfer the exact nightly market inputs",
        ]) if built else job("build", "skipped")),
        job("archive", "success" if built else "skipped"),
        job("notify-system-failure", "skipped"),
    ]
    artifacts = [{
        "id": 17101254450, "name": expected, "expired": False,
        "workflow_run": {"id": run_id, "head_sha": HEAD, "head_branch": "main"},
    }] if built else []
    return ({
        f"{path}/attempts/{attempt}": deepcopy(run),
        jobs_path: {"total_count": len(jobs), "jobs": jobs},
        artifact_path: {"total_count": len(artifacts), "artifacts": artifacts},
    }, jobs_path, artifact_path)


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
        check = next(step for step in job_steps if step.get("id") == "inputs")
        download = next(step for step in job_steps if step.get("id") == "download")
        self.assertEqual(check["if"], "steps.session.outputs.open == 'true'")
        self.assertEqual(check["run"], "python -m scripts.nightly_market_slices upstream")
        self.assertNotIn("continue-on-error", check)
        self.assertEqual(download["if"], "steps.inputs.outputs.artifact_id != ''")
        self.assertEqual(download["with"]["artifact-ids"], "${{ steps.inputs.outputs.artifact_id }}")
        self.assertNotIn("name", download["with"])
        self.assertEqual(next(step for step in job_steps if step.get("id") == "slices")["if"],
                         "steps.download.outcome == 'success'")
        owner = nightly.read_json(ROOT / ".github/generated-paths.json")["owners"]["nightlyMarketSlices"]
        self.assertEqual(owner, ["docs/report/nightly-market-slices.json"])
        parent = yaml.safe_load((workflows / "universe-full.yml").read_text())
        capture = next(step for step in parent["jobs"]["build"]["steps"] if step.get("id") == "nightly_inputs")
        self.assertTrue(set(nightly.PRODUCER_STEPS).issubset(
            {step.get("name") for step in parent["jobs"]["build"]["steps"]}))
        guard = yaml.safe_load((workflows / "upstream-publication.yml").read_text())
        self.assertIn(nightly.UPSTREAM_CHECK, {step.get("name") for step in guard["jobs"]["check"]["steps"]})
        for producer in ("universe_collect", "archive_stage", "archive_instrument_stage", "breadth_full", "publish_generated"):
            self.assertIn(f"steps.{producer}.outcome == 'success'", capture["if"])
        self.assertNotIn("notice_soft_07", capture["if"])
        self.assertEqual(capture["env"]["WARNING_OUTCOME"], "${{ steps.notice_soft_07.outcome }}")
        self.assertIn('--warning-outcome "$WARNING_OUTCOME"', capture["run"])
        by_id = {s.get("id"): s for s in parent["jobs"]["build"]["steps"]}
        self.assertEqual(nightly.PRODUCER_STEPS, tuple(by_id[k]["name"] for k in
                         ("publish_generated", "nightly_inputs", "nightly_inputs_transfer")))
        self.assertTrue(by_id["notice_soft_07"]["continue-on-error"])
        self.assertIn("steps.nightly_inputs.outputs.staged == 'true'", by_id["nightly_inputs_transfer"]["if"])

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

    def test_guard_only_real_incident_is_a_reasoned_skip_at_the_workflow_entry_point(self):
        incident = event(id=50087469912, run_attempt=1, created_at="2026-12-17T15:21:42Z")
        sources, _, _ = actions_sources(incident, built=False)
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()) as output:
            payload, actions_output = Path(temp) / "event.json", Path(temp) / "output"
            nightly.write_json(payload, incident)
            env = {"GITHUB_EVENT_PATH": str(payload), "GITHUB_OUTPUT": str(actions_output), "GITHUB_REPOSITORY": REPO}
            with (patch.dict("os.environ", env), patch("sys.argv", ["nightly_market_slices", "upstream"]),
                  patch.object(nightly, "github_request", return_value=sources.__getitem__)):
                nightly.main()
            self.assertEqual(actions_output.read_text(), "artifact_id=\n")
        self.assertIn("50087469912 attempt 1", output.getvalue())
        self.assertIn("build and archive were skipped", output.getvalue())

    def test_current_built_inputs_are_resolved_to_the_verified_artifact_id(self):
        payload = event(id=50022668874, run_attempt=1, created_at="2026-12-17T09:34:00Z")
        sources, _, _ = actions_sources(payload, built=True)
        self.assertEqual(nightly.upstream_artifact(payload, REPO, sources.__getitem__), 17101254450)

    def test_built_workflow_cannot_skip_missing_wrong_expired_or_duplicate_artifact(self):
        payload = event()
        sources, _, path = actions_sources(payload, built=True)
        good = sources[path]["artifacts"][0]
        for rows in ([], [{**good, "name": "nightly-market-inputs-41-1"}], [{**good, "expired": True}],
                     [{**good, "workflow_run": {**good["workflow_run"], "id": 42}}], [good, good]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "exact verified nightly artifact"):
                sources[path] = {"total_count": len(rows), "artifacts": rows}
                nightly.upstream_artifact(payload, REPO, sources.__getitem__)

    def test_wrong_attempt_truncated_listing_and_unavailable_actions_are_not_a_skip(self):
        payload = event()
        sources, jobs_path, artifact_path = actions_sources(payload, built=False)
        for path, mutate, message in (
            ("actions/runs/41/attempts/2", lambda data: data.update(run_attempt=1), "requested universe run"),
            (jobs_path, lambda data: data["jobs"][2].update(run_attempt=1), "mismatched jobs"),
            (jobs_path, lambda data: data.update(total_count=6), "Incomplete Actions jobs"),
            (jobs_path, lambda data: data["jobs"].pop(2), "Incomplete Actions jobs"),
            (artifact_path, lambda data: data.update(total_count=2), "Incomplete Actions artifacts"),
        ):
            with self.subTest(path=path, message=message), self.assertRaisesRegex(ValueError, message):
                bad = deepcopy(sources)
                mutate(bad[path])
                nightly.upstream_artifact(payload, REPO, bad.__getitem__)
        with self.assertRaises(TimeoutError):
            nightly.upstream_artifact(payload, REPO, lambda _: (_ for _ in ()).throw(TimeoutError()))

    def test_other_skipped_or_non_publishing_builds_are_not_guard_only(self):
        payload = event()
        sources, jobs_path, _ = actions_sources(payload, built=False)
        sources[jobs_path]["jobs"][0]["steps"][0]["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "Missing successful publication guard"):
            nightly.upstream_artifact(payload, REPO, sources.__getitem__)
        sources, jobs_path, _ = actions_sources(payload, built=True)
        sources[jobs_path]["jobs"][2]["steps"][-1]["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "did not verify publication"):
            nightly.upstream_artifact(payload, REPO, sources.__getitem__)

    def test_guard_only_with_a_conflicting_artifact_is_not_a_normal_skip(self):
        payload = event()
        sources, _, path = actions_sources(payload, built=False)
        built, _, _ = actions_sources(payload, built=True)
        sources[path] = built[path]
        with self.assertRaisesRegex(ValueError, "exact verified nightly artifact"):
            nightly.upstream_artifact(payload, REPO, sources.__getitem__)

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

    def test_failed_optional_warning_still_transfers_and_publishes_current_breadth_and_rs(self):
        parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            active, inputs, output = root / "active", root / "pinned", root / "output"
            docs = reports()
            # A fresh bundle (e.g. US advanced) must not re-date an old TW warning.
            docs["breakout-warning.json"]["markets"]["tw"]["asOf"] = "2026-12-14"
            fill(active, docs)
            old_warning = (active / "breakout-warning.json").read_bytes()
            payload = root / "event.json"
            env = {"GITHUB_EVENT_PATH": str(payload), "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": REPO,
                   "GITHUB_RUN_ID": "41", "GITHUB_RUN_ATTEMPT": "2"}
            args = ["--source", str(inputs), "--report-dir", str(active)]
            nightly.write_json(payload, parent)
            with (patch.dict("os.environ", env),
                  patch("sys.argv", ["nightly", "stage", *args, "--warning-outcome", "failure"])):
                nightly.main()
            self.assertEqual(output.read_text(), "staged=true\n")
            self.assertFalse((inputs / "breakout-warning.json").exists())
            self.assertIs(nightly.read_json(inputs / "inputs.json")["includesBreakoutWarning"], False)
            sources, jobs_path, _ = actions_sources(event(), built=True)
            sources[jobs_path]["jobs"][2]["steps"].append({"name": "Build breakout achievement-rate warning",
                                                           "status": "completed", "conclusion": "failure"})
            self.assertEqual(nightly.upstream_artifact(event(), REPO, sources.__getitem__), 17101254450)
            nightly.write_json(payload, event())
            with (patch.dict("os.environ", env), patch("sys.argv", ["nightly", "publish", *args]),
                  patch.object(nightly, "datetime", wraps=nightly.datetime) as clock):
                clock.now.return_value = timestamp("2026-12-15T10:01:00Z")
                nightly.main()
            self.assertEqual(output.read_text().splitlines(), ["staged=true", "ready=true"])
            result = nightly.read_json(active / "nightly-market-slices.json")
            self.assertIsNone(result["breakoutWarning"])
            self.assertEqual(result["breadth"]["markets"]["tw"]["asOf"], DAY)
            self.assertEqual(result["rs"]["ranks"]["6488.TWO"], 96)
            self.assertEqual((active / "breakout-warning.json").read_bytes(), old_warning)

    def test_optional_warning_never_waives_other_inputs_or_a_promised_warning(self):
        parent = event(name="Daily Stock Screener", path=".github/workflows/schedule.yml", event="schedule")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            active, inputs = root / "active", root / "inputs"
            docs = reports()
            for name, alter in (
                ("breadth.json", lambda d: d["markets"]["tw"]["segments"]["all"].update(count=7)),
                ("universe.json", lambda d: d["markets"]["TW"].update(rows=[])),
            ):
                with self.subTest(name=name):
                    damaged = deepcopy(docs)
                    alter(damaged[name])
                    fill(active, damaged)
                    with self.assertRaisesRegex(ValueError, "[Cc]omplete"):
                        nightly.stage(parent, REPO, 41, 2, active, inputs, include_warning=False)
                    self.assertFalse(inputs.exists())
            fill(active, docs)
            nightly.stage(parent, REPO, 41, 2, active, inputs)
            (inputs / "breakout-warning.json").unlink()
            now = timestamp("2026-12-15T10:01:00Z")
            with self.assertRaisesRegex(ValueError, "pinned manifest"):
                nightly.deliver(inputs, root / "new.json", event(), REPO, now, active)
            self.assertFalse((root / "new.json").exists())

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

    def test_nightly_only_excludes_proven_low_and_validates_all_taiwan_receipts(self):
        docs = reports()
        b = docs["breadth.json"]["markets"]["tw"]
        w = docs["breakout-warning.json"]["markets"]["tw"]
        u = docs["universe.json"]["markets"]["TW"]
        expected = {"market": "tw", "asOf": DAY, "rule": "prior-completed-sessions-v1",
                    "windowSessions": 20, "minObservations": 16, "minAverageShares": 5000,
                    "excludedLow": 1, "unknown": 1, "qualified": 10, "listed": 12, "coverageUniverse": 11}
        b["liquidity"] = dict(expected)
        b["segments"]["all"]["count"] = 10
        w["liquidity"] = {**expected, "evaluated": 10}
        u["rsLiquidity"] = {**expected, "evaluated": 10}
        docs["universe.json"]["fields"].append("rsRank")
        for i, row in enumerate(u["rows"]):
            row.append(i + 1 if i < 10 else None)
        docs["breadth.json"]["markets"]["us"] = {"update": {"status": "retained"}}
        _, _, rs = nightly.validate_taiwan(docs["breadth.json"], docs["breakout-warning.json"], docs["universe.json"], DAY)
        self.assertEqual(len(rs["ranks"]), 10)
        b["liquidity"]["coverageUniverse"] = 10  # Would wrongly remove the unknown-volume name.
        with self.assertRaisesRegex(ValueError, "liquidity"):
            nightly.validate_taiwan(docs["breadth.json"], docs["breakout-warning.json"], docs["universe.json"], DAY)
        b["liquidity"]["coverageUniverse"] = 11
        w["liquidity"]["evaluated"] = 9  # 9/11 still fails the unchanged coverage gate.
        with self.assertRaisesRegex(ValueError, "complete"):
            nightly.validate_taiwan(docs["breadth.json"], docs["breakout-warning.json"], docs["universe.json"], DAY)
        w["liquidity"]["evaluated"] = 10
        u["rows"][0][-1] = "1"
        with self.assertRaisesRegex(ValueError, "liquidity rank"):
            nightly.validate_taiwan(docs["breadth.json"], docs["breakout-warning.json"], docs["universe.json"], DAY)
        u["rows"][0][-1] = 1
        u["rsLiquidity"]["market"] = "us"
        with self.assertRaisesRegex(ValueError, "liquidity"):
            nightly.validate_taiwan(docs["breadth.json"], docs["breakout-warning.json"], docs["universe.json"], DAY)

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
