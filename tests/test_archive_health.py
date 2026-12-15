"""Read-only archive health metrics over a fixture bounded by the exchange calendar."""
from datetime import datetime, timezone
from unittest.mock import patch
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
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual(ratio["value"], 1 / 19)
        self.assertEqual((ratio["state"], ratio["reason"]), ("unavailable", "scope-insufficient"))
        self.assertEqual((report["knownVolumeRows"], report["flatZeroRows"]), (19, 1))
        self.assertEqual(report["metrics"]["splitCandidates"]["value"], 0)
        self.assertEqual(report["metrics"]["missingSymbols"]["value"], 0)
        self.assertEqual(report["metrics"]["badSegments"]["state"], "ok")
        messages = []
        health.warn(report, messages.append)
        self.assertEqual(messages, [])
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_missing_producers_and_known_zero_are_distinct(self):
        self.seed_baseline()
        report = health.measure(self.archive, NOW, producers=(None,) * 4)
        self.assertTrue(all(v["value"] is None and v["reason"] == "producer-unavailable" for v in report["metrics"].values()))
        report = health.measure(self.archive, NOW, producers=(lambda _: [], lambda _: [], self.coverage, self.no_trade))
        self.assertTrue(all(report["metrics"][k]["value"] == 0 and report["metrics"][k]["state"] == "ok"
                            for k in health.THRESHOLDS))
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual((ratio["value"], ratio["state"], ratio["reason"], ratio["threshold"]),
                         (0, "unavailable", "baseline-insufficient", None))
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

    def seed_cross_year(self, current_flats, baseline_flats, *, missing_annual=False, corrupt_annual=False, ipo=False):
        now = datetime(2026, 3, 17, 14, tzinfo=timezone.utc)
        days = [d for d in health.completed_days("tw", "2025-09-01", now)
                if d not in health._verified_tw()][-100:]
        prior, period = days[:80], days[80:]
        active = period if ipo else days
        zero = set(prior[:baseline_flats] + period[:current_flats])
        self.seed("2330.TW", rows=[ka.normalize([d, 100, 100, 100, 100, 0])
                                   if d in zero else row(d) for d in active])
        if missing_annual:
            (self.archive / "tw/2330.TW/2025.csv").unlink()
        if corrupt_annual:
            (self.archive / "tw/2330.TW/2025.csv").write_text("invalid CSV")
        probes = (lambda _: [], lambda _: [], self.coverage, self.no_trade)
        return now, prior, period, probes

    def test_baseline_never_overlaps_monitor_and_cross_year_files_are_read_once(self):
        now, prior, period, probes = self.seed_cross_year(current_flats=2, baseline_flats=12)
        with patch.object(health, "_sample_year", wraps=health._sample_year) as read:
            report = health.measure(self.archive, now, producers=probes)
        self.assertEqual([call.args[1] for call in read.call_args_list], ["2025", "2026"])
        self.assertEqual(report["window"]["start"], period[0])
        self.assertGreater(report["window"]["start"], prior[-1])
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual(ratio["baseline"], {"start": prior[0], "through": prior[-1], "sessions": 80, "rate": .15})
        self.assertEqual(ratio["value"], .1)
        self.assertEqual(ratio["state"], "ok")
        self.assertAlmostEqual(ratio["threshold"], .225)
        messages = []
        health.warn(report, messages.append)
        self.assertEqual(messages, [])

    def test_spike_warns_against_comparable_baseline_and_zero_is_valid(self):
        now, prior, period, probes = self.seed_cross_year(current_flats=4, baseline_flats=0)
        report = health.measure(self.archive, now, producers=probes)
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual(ratio["baseline"]["rate"], 0)
        self.assertEqual((ratio["value"], ratio["threshold"], ratio["state"]), (.2, .005, "warning"))
        messages = []
        health.warn(report, messages.append)
        self.assertEqual(len(messages), 1)
        self.assertIn("::warning::TW archive health: noTradeFlatFraction", messages[0])

    def test_missing_year_leaves_observed_ratio_without_a_comparison(self):
        now, prior, period, probes = self.seed_cross_year(current_flats=4, baseline_flats=2, missing_annual=True)
        report = health.measure(self.archive, now, producers=probes)
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual((ratio["value"], ratio["threshold"], ratio["state"], ratio["reason"]),
                         (.2, None, "unavailable", "baseline-coverage-unavailable"))
        self.assertIsNone(ratio["baseline"]["rate"])
        self.assertEqual(report["metrics"]["badSegments"]["state"], "ok")

    def test_unusable_historical_year_does_not_mask_current_metrics(self):
        now, prior, period, probes = self.seed_cross_year(current_flats=4, baseline_flats=2, corrupt_annual=True)
        report = health.measure(self.archive, now, producers=probes)
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual((ratio["value"], ratio["state"], ratio["reason"]),
                         (.2, "unavailable", "baseline-coverage-unavailable"))
        self.assertEqual(report["metrics"]["splitCandidates"]["value"], 0)

    def test_new_listing_history_is_unavailable_not_zero(self):
        now, prior, period, probes = self.seed_cross_year(current_flats=4, baseline_flats=0, ipo=True)
        report = health.measure(self.archive, now, producers=probes)
        ratio = report["metrics"]["noTradeFlatFraction"]
        self.assertEqual((ratio["value"], ratio["threshold"], ratio["state"], ratio["reason"]),
                         (.2, None, "unavailable", "baseline-insufficient"))
        self.assertIsNone(ratio["baseline"]["rate"])

    def test_relative_and_absolute_boundaries_are_strict(self):
        period = [f"today:{i}" for i in range(20)]
        prior = [f"previous:{i}" for i in range(80)]
        current = dict.fromkeys(period, 100)
        past = dict.fromkeys(prior, 100)
        def compare(recent, old, observed=None, prior_observed=None):
            return health.flat_comparison(period, prior, current, past, recent, old, True, True,
                                          observed or current, prior_observed or past)
        self.assertEqual(compare(10, 0)["state"], "ok")  # exactly .5%
        self.assertEqual(compare(11, 0)["state"], "warning")
        self.assertEqual(compare(30, 80)["state"], "ok")  # exactly 1.5 times 1%
        self.assertEqual(compare(31, 80)["state"], "warning")
        # Equally sparse windows must not appear comparable when known volume
        # covers only half of the otherwise valid rows in both.
        self.assertEqual(compare(31, 80, dict.fromkeys(period, 200), dict.fromkeys(prior, 200))["reason"],
                         "scope-insufficient")
        self.assertEqual(compare(31, 80, prior_observed=dict.fromkeys(prior, 200))["reason"],
                         "baseline-insufficient")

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
        self.assertEqual(inventory["if"], "always() && !cancelled() && steps.inputs.outcome == 'success' "
                         "&& steps.refresh.outputs.refresh == 'true'")
        self.assertNotIn("steps.signal_archive", inventory["if"])
        self.assertIn("steps.signal_archive.outcome == 'success'", outcomes["if"])
