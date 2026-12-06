"""Compatibility smoke tests for the root Dow states module relocation."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DowStatesCompatibilityTest(unittest.TestCase):
    def test_imports_share_implementation_in_either_order(self):
        for first, second in [
            ("dow_states", "stock_screener.market.dow_states"),
            ("stock_screener.market.dow_states", "dow_states"),
        ]:
            with self.subTest(first=first):
                code = f"""
import importlib
from unittest.mock import patch
a, b = importlib.import_module({first!r}), importlib.import_module({second!r})
assert a is b
from dow_states import compute_dow_states, DOW_SWING_PIVOT_BARS
assert compute_dow_states is b.compute_dow_states
assert DOW_SWING_PIVOT_BARS == 5
with patch.object(a, 'DOW_SWING_PIVOT_BARS', 9):
    assert b.DOW_SWING_PIVOT_BARS == 9
"""
                subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, check=True)

    def test_legacy_script_is_still_a_noop_from_another_directory(self):
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "dow_states.py")], cwd=cwd,
                capture_output=True, check=True,
            )
            self.assertEqual((result.stdout, result.stderr), (b"", b""))
            self.assertEqual(list(Path(cwd).iterdir()), [])
