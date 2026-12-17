"""Moved historical tools retain their operator-facing CLI without running data jobs."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class HistoricalCliTest(unittest.TestCase):
    def test_legacy_tools_can_show_help_from_outside_the_checkout(self):
        with tempfile.TemporaryDirectory() as tempdir:
            for name in ("ocr_sec_q4_eps_poc_assets", "probe_tw_ifrs_history", "rebuild_universe_dates"):
                with self.subTest(tool=name):
                    self.assertFalse((ROOT / "scripts" / (name + ".py")).exists())
                    result = subprocess.run(
                        [sys.executable, str(ROOT / "operations" / (name + ".py")), "--help"],
                        cwd=tempdir, capture_output=True, text=True, timeout=15, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("usage:", result.stdout)
            self.assertEqual(list(Path(tempdir).iterdir()), [])

    def test_universe_rebuild_requires_explicit_application(self):
        with tempfile.TemporaryDirectory() as tempdir:
            result = subprocess.run(
                [sys.executable, str(ROOT / "operations/rebuild_universe_dates.py"), "--report-dir", tempdir],
                cwd=tempdir, capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("use --apply", result.stderr)
            self.assertEqual(list(Path(tempdir).iterdir()), [])
