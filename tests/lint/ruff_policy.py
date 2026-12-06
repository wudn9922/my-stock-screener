"""Run with the pinned Ruff installed: python tests/lint/ruff_policy.py."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


def unused_exceptions(root, exceptions):
    """Report exact (file, rule) pairs that no longer hide a real diagnostic."""
    expected = set()
    paths = []
    problems = []
    for pattern, codes in exceptions.items():
        path = root / pattern
        if not path.is_file():
            problems.append(f"{pattern}: file deleted/renamed; update pyproject.toml")
            continue
        paths.append(pattern)
        expected.update((path, code) for code in codes)
    if paths:
        # Clear only the exemption map. Retain Ruff's discovered, per-package
        # target version, enabled rules, inline noqa handling and all other policy.
        result = subprocess.run(
            ["ruff", "check", "--config", "lint.per-file-ignores = {}",
             "--output-format", "json", "--exit-zero", "--", *paths],
            cwd=root, capture_output=True, text=True, check=True,
        )
        seen = {(Path(row["filename"]), row["code"]) for row in json.loads(result.stdout)}
        for path, code in sorted(expected - seen):
            problems.append(f"{path.relative_to(root)}: remove unused {code} from pyproject.toml")
    return problems


class RuffPolicyTest(unittest.TestCase):
    def test_existing_exceptions_are_exact_files_and_individual_bugbear_rules(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        lint = config["tool"]["ruff"]["lint"]
        self.assertEqual(set(lint["select"]), {"F", "E9", "B"})
        for pattern, codes in lint.get("per-file-ignores", {}).items():
            with self.subTest(pattern=pattern):
                self.assertIn("/", pattern)  # bare basename globs would affect other directories
                self.assertRegex(pattern, r"^(?:\./)?[\w./-]+\.py$")
                self.assertTrue(codes and all(re.fullmatch(r"B\d{3}", c) for c in codes))

    def test_all_exceptions_still_match_at_least_one_diagnostic(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        problems = unused_exceptions(ROOT, config["tool"]["ruff"]["lint"]["per-file-ignores"])
        self.assertFalse(problems, "\n".join(problems))

    def test_unused_rule_and_removed_file_report_actionable_config_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "ruff.toml").write_text(
                'target-version = "py312"\n[lint]\nselect = ["B"]\n'
                '[lint.per-file-ignores]\n"./example.py" = ["B007", "B905"]\n',
                encoding="utf-8",
            )
            (root / "example.py").write_text("pairs = zip([1], [2])\n", encoding="utf-8")
            self.assertEqual(unused_exceptions(root, {
                "./example.py": ["B007", "B905"], "./gone.py": ["B905"],
            }), [
                "./gone.py: file deleted/renamed; update pyproject.toml",
                "example.py: remove unused B007 from pyproject.toml",
            ])

    def test_alert_package_disallows_python_312_only_syntax(self):
        for path, status in [("breakout_alert/probe.py", 1), ("scripts/probe.py", 0)]:
            with self.subTest(path=path):
                result = subprocess.run(
                    ["ruff", "check", "--stdin-filename", path, "-"],
                    input="type Sample = int\n", cwd=ROOT, text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                if status:
                    self.assertIn("Python 3.10", result.stdout)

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
