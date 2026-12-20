"""Offline contract for the archive workflows' dependency groups."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ACTION = "./.github/actions/setup-python-deps"
ACTION_PATH = ROOT / ACTION
GROUPS = {
    "archive-base": ["pandas", "exchange-calendars"],
    "archive-review": ["pandas", "exchange-calendars", "requests", "curl_cffi>=0.7,<1", "pyyaml", "yfinance"],
    "archive-http": ["pandas", "exchange-calendars", "requests"],
    "archive-yahoo": ["pandas", "exchange-calendars", "requests", "curl_cffi>=0.7,<1"],
    "archive-official": ["pandas", "exchange-calendars", "requests"],
}
CALLERS = {
    "kline-alpaca-us-compare": {"compare": "archive-http"},
    "kline-alpaca-us-repair": {"prepare": "archive-http", "publish": "archive-base"},
    "kline-archive-backfill": {
        "initialize": "archive-base", "fetch": "archive-yahoo", "publish": "archive-base",
    },
    "kline-archive-five-years": {"fetch": "archive-yahoo", "publish": "archive-base"},
    "kline-archive-official-repair": {"prepare": "archive-official", "publish": "archive-base"},
}


def expand_requirements(path):
    packages, constraints = [], []
    for line in path.read_text().splitlines():
        if line.startswith("-r "):
            dependencies, linked = expand_requirements(path.parent / line[3:])
            packages.extend(dependencies)
            constraints.extend(linked)
        elif line.startswith("-c "):
            constraints.append((path.parent / line[3:]).resolve())
        elif line and not line.startswith("#"):
            packages.append(line)
    return packages, constraints


class SetupPythonDepsTest(unittest.TestCase):
    def test_jobs_checkout_action_before_installing_their_group(self):
        for workflow, expected in CALLERS.items():
            source = ROOT / ".github/workflows" / (workflow + ".yml")
            found = {}
            for job, body in yaml.safe_load(source.read_text())["jobs"].items():
                steps = body.get("steps", [])
                for i, step in enumerate(steps):
                    if step.get("uses") != ACTION:
                        continue
                    with self.subTest(workflow=workflow, job=job):
                        self.assertNotIn(job, found)
                        found[job] = step["with"]["group"]
                        root_checkouts = [s for s in steps[:i]
                                          if s.get("uses", "").startswith("actions/checkout@")
                                          and not s.get("with", {}).get("path")]
                        self.assertTrue(root_checkouts)
                        self.assertEqual(root_checkouts[-1]["with"]["ref"], "${{ github.sha }}")
            self.assertEqual(found, expected)

    def test_archive_writers_require_dispatch_from_main(self):
        expected_writers = {
            ("kline-alpaca-us-repair", "publish"),
            ("kline-archive-backfill", "initialize"),
            ("kline-archive-backfill", "publish"),
            ("kline-archive-five-years", "publish"),
            ("kline-archive-official-repair", "publish"),
        }
        writers = set()
        for workflow in CALLERS:
            spec = yaml.safe_load((ROOT / ".github/workflows" / (workflow + ".yml")).read_text())
            for job, body in spec["jobs"].items():
                if body.get("permissions", spec.get("permissions", {})).get("contents") != "write":
                    continue
                writers.add((workflow, job))
                with self.subTest(workflow=workflow, job=job):
                    # Require a mandatory conjunction, not merely a main check in an OR branch.
                    condition = body.get("if", "")
                    self.assertTrue(condition.startswith("github.ref == 'refs/heads/main' && "))
                    self.assertNotIn("||", condition)
        self.assertEqual(writers, expected_writers)

    def test_review_runs_contract_with_yahoo_transport_and_tracks_its_inputs(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/kline-archive-review.yml").read_text())
        triggers = workflow.get("on", workflow.get(True))  # PyYAML 1.1 reads 'on' as True
        self.assertTrue({"requirements/archive-*.txt", ".github/actions/setup-python-deps/**",
                         "tests/test_setup_python_deps.py"} <= set(triggers["pull_request"]["paths"]))
        steps = workflow["jobs"]["verify"]["steps"]
        install = next(i for i, s in enumerate(steps) if s.get("uses") == ACTION)
        self.assertEqual(steps[install]["with"]["group"], "archive-review")
        self.assertTrue(any("unittest discover -s tests -p 'test_setup_python_deps.py'" in s.get("run", "")
                            for s in steps[install + 1:]))

    def test_install_uses_exact_dependencies_from_any_working_directory(self):
        setup, install = yaml.safe_load((ACTION_PATH / "action.yml").read_text())["runs"]["steps"]
        self.assertRegex(setup["uses"], r"^actions/setup-python@[0-9a-f]{40}$")
        self.assertEqual(setup["with"], {"python-version": "3.12"})
        self.assertEqual(install["env"], {"DEPENDENCY_GROUP": "${{ inputs.group }}"})
        with tempfile.TemporaryDirectory() as tmp:
            pip = Path(tmp) / "pip"
            pip.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
            pip.chmod(0o755)
            for group in [*GROUPS, "../requirements", "", "archive-base;exit 0"]:
                with self.subTest(group=group):
                    result = subprocess.run(
                        ["bash", "-eo", "pipefail", "-c", install["run"]], cwd=tmp,
                        env={**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"],
                             "GITHUB_ACTION_PATH": str(ACTION_PATH), "DEPENDENCY_GROUP": group},
                        text=True, capture_output=True, check=False,
                    )
                    if group not in GROUPS:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertNotIn("install", result.stdout)
                        continue
                    self.assertEqual(result.returncode, 0, result.stderr)
                    args = result.stdout.splitlines()
                    self.assertEqual(args[:3], ["install", "--quiet", "-r"])
                    self.assertEqual(len(args), 4)
                    packages, constraints = expand_requirements(Path(args[3]))
                    self.assertEqual(packages, GROUPS[group])
                    shared = ROOT / "requirements.txt"
                    self.assertEqual(packages.count("exchange-calendars"), 1)
                    self.assertEqual(constraints, [shared])
                    self.assertEqual([line for line in shared.read_text().splitlines()
                                      if line.startswith("exchange-calendars")], ["exchange-calendars==4.13.2"])
