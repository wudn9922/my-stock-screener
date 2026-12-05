"""Run with the pinned Ruff installed: python tests/lint/ruff_policy.py."""
import json
from pathlib import Path
import re
import subprocess
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


class RuffPolicyTest(unittest.TestCase):
    def test_existing_exceptions_are_exact_files_and_individual_bugbear_rules(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        lint = config["tool"]["ruff"]["lint"]
        self.assertEqual(set(lint["select"]), {"F", "E9", "B"})
        for pattern, codes in lint.get("per-file-ignores", {}).items():
            with self.subTest(pattern=pattern):
                self.assertIn("/", pattern)  # bare basename globs would affect other directories
                self.assertRegex(pattern, r"^(?:\./)?[\w./-]+\.py$")
                self.assertTrue((ROOT / pattern).is_file())
                self.assertTrue(codes and all(re.fullmatch(r"B\d{3}", c) for c in codes))

    def test_new_file_with_same_basename_still_fails_lint(self):
        result = subprocess.run(
            ["ruff", "check", "--output-format", "json", "--stdin-filename",
             "new_module/kline_integrity.py", "-"],
            input="for pair in zip([1], [2]):\n    print(undefined_name, pair)\n",
            capture_output=True, text=True, cwd=ROOT, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual({d["code"] for d in json.loads(result.stdout)}, {"F821", "B905"})


if __name__ == "__main__":
    unittest.main()
