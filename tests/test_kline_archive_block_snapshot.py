"""Offline workflow artifact contract; never read a production state or upload anything."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from scripts.us_revision_evidence import MARK, STATE_KEY


ROOT = Path(__file__).resolve().parents[1]
SENSITIVE = "bogus-secret-never-export-this"


class BlockSnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "cache" / "state.json"
        self.state.parent.mkdir()
        self.dest = Path(tmp.name) / "artifact" / "before.json"

    def invoke(self):
        proc = subprocess.run(
            [sys.executable, "-m", "scripts.archive_block_snapshot", str(self.state), str(self.dest)],
            cwd=ROOT, capture_output=True, text=True, env={**os.environ, "BOGUS_CREDENTIAL": SENSITIVE})
        self.assertNotIn(SENSITIVE, proc.stdout + proc.stderr)
        return proc

    def test_blocked_only_strict_projection_preserves_presence_not_values(self):
        self.state.write_text(json.dumps({"version": 1, "apiKey": SENSITIVE, "symbols": {
            "BLRX": {"archiveAdjustmentBlocked": True, "fails": 4, "retryAfter": "2026-12-11",
                     "archiveAdjustmentBlockReason": "us-source-revision",
                     "archiveAdjustmentBlockedAt": "2026-12-01T10:00:00+00:00",
                     MARK: False, STATE_KEY: SENSITIVE, "failReason": SENSITIVE, "account": SENSITIVE},
            "AAPL": {"full": SENSITIVE, MARK: True, STATE_KEY: SENSITIVE},
            "3714.TW": {"archiveAdjustmentBlocked": True, "archiveAdjustmentBlockReason": SENSITIVE,
                        "archiveAdjustmentBlockedAt": SENSITIVE, "fails": SENSITIVE, "retryAfter": SENSITIVE}}}))
        before = self.state.read_bytes()
        proc = self.invoke()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])
        self.assertNotIn(SENSITIVE, self.dest.read_text())
        self.assertEqual(json.loads(self.dest.read_text()), [
            {"symbol": "3714.TW", "fails": None, "retryAfter": None, "blockReason": "unclassified",
             "blockedAt": None, "hasMark": False, "hasStateKey": False},
            {"symbol": "BLRX", "fails": 4, "retryAfter": "2026-12-11", "blockReason": "us-source-revision",
             "blockedAt": "2026-12-01T10:00:00+00:00", "hasMark": True, "hasStateKey": True}])

    def test_missing_or_corrupt_not_reported_as_verified_empty_or_previous_snapshot(self):
        for raw in (None, SENSITIVE, '{"version":9,"symbols":{}}', json.dumps({"version": 1,
                    "symbols": {SENSITIVE: {"archiveAdjustmentBlocked": True}}})):
            with self.subTest(case=raw is None):
                if raw is not None:
                    self.state.write_text(raw)
                self.dest.parent.mkdir(exist_ok=True)
                self.dest.write_text("[]")
                self.assertNotEqual(self.invoke().returncode, 0)
                self.assertFalse(self.dest.exists())
        self.state.write_text('{"version":1,"symbols":{}}')
        self.assertEqual(self.invoke().returncode, 0)
        self.assertEqual(json.loads(self.dest.read_text()), [])

    def test_workflow_handoff_only_two_named_files_and_diagnostic_failures_not_silent(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/universe-full.yml").read_text())
        steps = workflow["jobs"]["build"]["steps"]
        ids = [s.get("id") for s in steps]
        before, collect, after, save, upload, notice = [ids.index(i) for i in (
            "blocked_snapshot_before", "universe_collect", "blocked_snapshot_after", "cache_save",
            "blocked_snapshot_upload", "collect_notification_outcomes")]
        self.assertEqual([before, collect, after, save, upload, notice], sorted([before, collect, after, save, upload, notice]))
        self.assertEqual(steps[before]["if"], steps[collect]["if"])
        names = json.loads(steps[notice]["env"]["NOTIFY_STEP_NAMES"])
        for i in (before, after, upload):
            self.assertIn(steps[i]["id"], names)
        for i, phase in ((before, "before"), (after, "after")):
            self.assertEqual(steps[i]["run"], 'python -m scripts.archive_block_snapshot .cache/universe-full/state.json '
                             f'"$RUNNER_TEMP/blocked-state-audit/{phase}.json"')
        action = steps[upload]
        self.assertTrue(action["uses"].startswith("actions/upload-artifact@"))
        self.assertEqual(action["with"]["name"], "universe-blocked-state-${{ github.run_id }}-${{ github.run_attempt }}")
        self.assertEqual(action["with"]["retention-days"], 14)
        self.assertEqual(action["with"]["if-no-files-found"], "error")
        self.assertEqual(action["with"]["path"].splitlines(), [
            "${{ runner.temp }}/blocked-state-audit/before.json", "${{ runner.temp }}/blocked-state-audit/after.json"])
