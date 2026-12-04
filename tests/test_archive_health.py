"""Read-only archive health metrics over a fixture bounded by the exchange calendar."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase

import yaml

from scripts import archive_health as health
from test_kline_archive import _ArchiveCase, ka, row

NOW = datetime(2026, 12, 4, 14, tzinfo=timezone.utc)


class ArchiveHealthTests(_ArchiveCase):
    def setUp(self):
        super().setUp()
        self.days = [day for day in health.completed_days("tw", "2026-10-01", NOW)
                     if day not in health._verified_tw()][-30:]

    def seed_baseline(self, flats=(), unknown=(), closed=()):
        rows = [ka.normalize([d, 100, 101, 99, 100, None]) if d in unknown
                else ka.normalize([d, 100, 100, 100, 100, 0]) if d in flats
                else row(d) for d in self.days]
        rows.extend(ka.normalize([d, 100, 100, 100, 100, 0]) for d in closed)
        self.seed("2330.TW", rows=sorted(rows))

    @staticmethod
    def coverage(archive, dates, start, end, state="ok", files=0, active=0, all_missing=0, indexes=0):
        return {"status": state, "symbolsWithGaps": active,
                "symbolsMissingAllIndexedFilesInWindow": all_missing,
                "indexesMissingFromManifestRoster": indexes, "missingIndexedFiles": files}, {}

    @staticmethod
    def no_trade(bar):
        return bar[5] == "0" and len(set(bar[1:5])) == 1

    def test_open_and_closed_days_with_unknown_volume(self):
        self.seed_baseline(flats={self.days[-2]}, unknown={self.days[-1]}, closed={"2026-11-28"})
        probes = (lambda _: [], lambda _: [], self.coverage, self.no_trade)
        before = {p: p.read_bytes() for p in self.archive.rglob("*") if p.is_file()}
        report = health.measure(self.archive, NOW, producers=probes)
        self.assertEqual(report["window"]["sessions"], 20)
        self.assertEqual(report["window"]["through"], self.days[-1])
        self.assertEqual(report["metrics"]["noTradeFlatFraction"]["value"], 1 / 19)
        self.assertEqual((report["knownVolumeRows"], report["flatZeroRows"]), (19, 1))
        self.assertEqual(report["metrics"]["splitCandidates"]["value"], 0)
        self.assertEqual(report["metrics"]["missingSymbols"]["value"], 0)
        self.assertEqual(report["metrics"]["badSegments"]["state"], "ok")
        messages = []
        health.warn(report, messages.append)
        self.assertEqual(len(messages), 1)
        self.assertIn("::warning::TW archive health: noTradeFlatFraction", messages[0])
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_missing_producers_and_known_zero_are_distinct(self):
        self.seed_baseline()
        report = health.measure(self.archive, NOW, producers=(None,) * 4)
        self.assertTrue(all(v["value"] is None and v["reason"] == "producer-unavailable" for v in report["metrics"].values()))
        report = health.measure(self.archive, NOW, producers=(lambda _: [], lambda _: [], self.coverage, self.no_trade))
        self.assertTrue(all(v["value"] == 0 and v["state"] == "ok" for v in report["metrics"].values()))
        self.assertEqual(report["flatZeroRows"], 0)
        self.assertEqual(report["knownVolumeRows"], 20)

    def test_counts_candidate_positions_only_in_monitoring_window_and_partial_coverage(self):
        self.seed_baseline()
        def partial(root, days, start, end):
            return self.coverage(root, days, start, end, state="partial", files=2, active=10, all_missing=10, indexes=1)
        def splits(rows):
            return [(0, 5), (11, 5), (12, 5), (13, 5), (14, 5)]
        def segments(rows):
            return [(11, 11), (12, 23)]  # second returns after more than ten exchange sessions
        report = health.measure(self.archive, NOW, producers=(splits, segments, partial, self.no_trade))
        self.assertEqual(report["metrics"]["splitCandidates"]["value"], 4)
        self.assertEqual(report["metrics"]["badSegments"]["value"], 1)
        self.assertEqual(report["metrics"]["missingSymbols"], {"value": 21, "threshold": 20,
                         "state": "warning", "reason": "coverage-partial"})
        self.assertEqual(report["missingIndexedFiles"], 2)
        messages = []
        health.warn(report, messages.append)
        self.assertEqual(len(messages), 3)

    def test_cli_publishes_unavailable_on_missing_local_checkout_without_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            script = Path(__file__).resolve().parents[1] / "scripts/build_data_status.py"
            target = directory / "data-status.json"
            proc = subprocess.run([sys.executable, str(script), "--root", str(directory), "--output", str(target),
                                   "--offline", "--archive-dir", str(directory / "missing"), "--now", NOW.isoformat()],
                                  check=True, capture_output=True, text=True)
            self.assertIn("Data status:", proc.stdout)
            report = json.loads(target.read_text())
            self.assertEqual(report["archiveHealth"]["version"], 1)
            self.assertIsNone(report["archiveHealth"]["window"])
            self.assertEqual(report["archiveHealth"]["metrics"]["missingSymbols"]["reason"], "archive-unavailable")


class ArchiveHealthWorkflowTests(TestCase):
    def test_archive_checkout_does_not_block_independent_producers_or_inventory(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/data-status.yml"
        steps = yaml.load(workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]["build"]["steps"]
        by_name = {step["name"]: i for i, step in enumerate(steps) if "name" in step}
        sequence = [by_name[name] for name in (
            "Restore rolling daily bars read-only",
            "Build industry comparison without changing daily bars",
            "Capture public screener inputs for date comparisons",
            "Capture permanent public signal cohorts",
            "Checkout validated permanent K-line archive (read only)",
            "Build read-only data inventory",
            "Calculate public signal outcomes",
        )]
        self.assertEqual(sequence, sorted(sequence))
        archive, inventory, outcomes = (steps[i] for i in sequence[-3:])
        self.assertIn(f"--archive-dir {archive['with']['path']}", inventory["run"])
        self.assertEqual(inventory["if"], "always() && !cancelled() && steps.inputs.outcome == 'success'")
        self.assertIn("steps.signal_archive.outcome == 'success'", outcomes["if"])
