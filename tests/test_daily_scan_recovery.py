"""Daily scan snapshots and pinned historical source recovery, all offline."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from scripts import build_signal_outcomes as so
from scripts import recover_daily_scan_ledger as recovery
from scripts.output_guard import OutputRejected


DATE = "2026-12-02"
PRIOR = "2026-12-01"
NEWER = "2026-12-03"


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def scan(stamp, symbol="MSFT", close=50):
    return {"symbol": symbol, "asOf": stamp, "close": close}


def report(rows):
    return {"version": 1, "reportDate": NEWER, "generatedAt": "2026-12-03T09:29:00+00:00",
            "groups": [{"key": "us_all", "kind": "scan", "market": "US", "count": len(rows), "items": rows},
                       {"key": "custom_1", "kind": "custom", "market": "US", "count": 1,
                        "items": [scan(DATE, "PRIVATE")]}]}


def snapshot(stamp, rows):
    return {"version": 1, "market": "US", "dataDate": stamp,
            "report": report(rows),
            "universe": {"fields": ["symbol", "close", "asOf", "ma20", "ma20Slope5", "turnover20"],
                         "markets": {"US": {"asOf": stamp, "scope": "full",
                                            "rows": [["V", 100, stamp, 0, 1, 1_000_000]]}}}}


def git(repo, *cmd):
    return subprocess.run(["git", "-C", str(repo), *cmd], check=True, text=True, capture_output=True).stdout.strip()


class CaptureTests(unittest.TestCase):
    def test_lagged_report_recovers_only_exact_scan_after_freeze_without_rewrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_dir = root / "docs/report"
            history = report_dir / "screener-history"
            ledger = report_dir / "signal-ledger"
            frozen = history / f"US-{DATE}.json"
            dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": [DATE]}})
            dump(frozen, snapshot(DATE, [scan(PRIOR)]))
            before = frozen.read_bytes()
            now = datetime(2026, 12, 4, tzinfo=timezone.utc)
            self.assertEqual(so.capture(root, now=now), 1)  # initially only ambush
            ambush = next(ledger.glob("*ambush*"))
            ambush_before = ambush.read_bytes()
            shard = ledger / f"US-{DATE}-daily-scan-v1.json"
            self.assertFalse(shard.exists())
            dump(report_dir / "latest.json", report([scan(DATE), scan(PRIOR, "V")]))
            self.assertEqual(so.capture(root, now=now), 1)
            captured = so.load(shard)
            self.assertEqual(captured["rows"], [["MSFT", 50]])
            self.assertEqual(captured["source"]["kind"], "public-report")
            dump(report_dir / "latest.json", report([scan(DATE, "SHOP")]))
            self.assertEqual(so.capture(root, now=now), 0)
            self.assertEqual(so.load(shard), captured)
            self.assertEqual(frozen.read_bytes(), before)
            self.assertEqual(ambush.read_bytes(), ambush_before)

    def test_newer_report_cannot_make_a_partial_cohort_from_only_a_stale_row(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_dir = root / "docs/report"
            history = report_dir / "screener-history"
            dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": [DATE, NEWER]}})
            for stamp in (DATE, NEWER):
                dump(history / f"US-{stamp}.json", snapshot(stamp, [scan(PRIOR)]))
            dump(report_dir / "latest.json", report([scan(DATE, "STALE"), scan(NEWER)]))
            self.assertEqual(so.capture(root, now=datetime(2026, 12, 4, tzinfo=timezone.utc)), 3)
            self.assertEqual(sorted(p.name for p in (report_dir / "signal-ledger").glob("*daily-scan*")),
                             [f"US-{NEWER}-daily-scan-v1.json"])

    def test_missing_dates_include_holes_and_trailing_sessions_but_not_known_empty_legacy_cohorts(self):
        dates = [PRIOR, DATE, NEWER, "2026-12-04"]
        self.assertEqual(so.missing_daily_scan_dates(dates, PRIOR, dates[-1], [(PRIOR, []), (NEWER, [])]),
                         [DATE, dates[-1]])
        self.assertEqual(so.missing_daily_scan_dates(dates, NEWER, NEWER, [(NEWER, [])]), [])


    def test_generated_outcomes_explicitly_list_unobserved_sessions_until_recovered(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_dir = root / "docs/report"
            ledger = report_dir / "signal-ledger"
            def shard(kind, stamp):
                dump(ledger / f"US-{stamp}-{kind}.json", {
                    "version": 1, "market": "US", "signalType": kind,
                    "triggerDate": stamp, "rows": [],
                })
            shard("ambush-v1", PRIOR)
            shard("ambush-v1", DATE)
            shard("daily-scan-v1", PRIOR)
            with patch.object(so, "archive_reader", return_value=lambda _: {NEWER: (.0, .0, .0, .0)}):
                before = so.build(root, root)
                self.assertEqual(before["markets"]["US"]["missingDailyScanDates"], [DATE, NEWER])
                shard("daily-scan-v1", DATE)
                after = so.build(root, root)
                self.assertEqual(after["markets"]["US"]["missingDailyScanDates"], [NEWER])
                self.assertEqual(after["markets"]["US"]["signals"]["daily-scan-v1"]["capturedSessions"], 2)


class RecoveryTests(unittest.TestCase):
    def test_preview_apply_repeat_on_pinned_git_object_preserves_existing_shards(self):
        with tempfile.TemporaryDirectory() as folder:
            root, repo = Path(folder) / "out", Path(folder) / "git"
            repo.mkdir()
            git(repo, "init", "-q")
            git(repo, "config", "user.email", "unit-test@example.com")
            git(repo, "config", "user.name", "Unit Test")
            src = repo / "docs/report/latest.json"
            dump(src, report([scan(DATE), scan(PRIOR, "V")]))
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "Original report")
            old_commit = git(repo, "rev-parse", "HEAD")
            # Move the branch to a new publication. The recovered output must
            # still read the earlier exact object, not the latest path contents.
            dump(src, report([scan(NEWER, "AMD")]))
            git(repo, "commit", "-qam", "Newer report")
            records = (("US", DATE, old_commit, 1),)
            existing = root / "docs/report/signal-ledger" / f"US-{PRIOR}-daily-scan-v1.json"
            dump(existing, {"old": "immutable bytes"})
            old = existing.read_bytes()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(recovery.recover(root, repo, records=records), 1)
                self.assertEqual(list(existing.parent.iterdir()), [existing])
                self.assertEqual(recovery.recover(root, repo, records=records, apply=True), 1)
                self.assertEqual(recovery.recover(root, repo, records=records, apply=True), 0)
            shard = so.load(existing.with_name(f"US-{DATE}-daily-scan-v1.json"))
            self.assertEqual(shard["rows"], [["MSFT", 50]])
            self.assertEqual(shard["source"]["commit"], old_commit)
            self.assertEqual(shard["source"]["kind"], "published-git-report")
            self.assertEqual(existing.read_bytes(), old)

    def test_all_sources_preflight_before_any_write_and_unknown_is_not_an_empty_shard(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            records = (("US", DATE, "f"*40, 1), ("US", NEWER, "a"*40, 1))
            for failure in (report([scan(DATE)]), report([])):
                with patch.object(recovery, "read_published", side_effect=[report([scan(DATE)]), failure]):
                    with self.assertRaisesRegex(OutputRejected, "published scan count or date mismatch"):
                        recovery.recover(root, root, apply=True, records=records)
                self.assertFalse((root / "docs").exists())


if __name__ == "__main__":
    unittest.main()
