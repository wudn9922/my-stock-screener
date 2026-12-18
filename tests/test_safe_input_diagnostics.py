"""Read failures should retain the old fallback and not publish input details."""

import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401
import build_breadth
import git_publish


class SafeDiagnosticsTest(unittest.TestCase):
    def test_csv_tail_failure_logs_only_exception_type(self):
        with patch("builtins.open", side_effect=PermissionError("private-path-placeholder")), \
                self.assertLogs(git_publish.__name__, level="WARNING") as logs:
            self.assertIsNone(git_publish.get_csv_last_date("input.csv"))
        self.assertIn("PermissionError", logs.output[0])
        self.assertNotIn("private-path-placeholder", logs.output[0])

    def test_breadth_parse_failure_logs_only_exception_type(self):
        with patch.object(build_breadth.pd, "read_csv", side_effect=ValueError("private-row-placeholder")), \
                self.assertLogs(build_breadth.__name__, level="WARNING") as logs:
            self.assertIsNone(build_breadth.load_daily_bars("input.csv"))
        self.assertIn("ValueError", logs.output[0])
        self.assertNotIn("private-row-placeholder", logs.output[0])
