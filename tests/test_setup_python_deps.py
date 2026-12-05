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
    "archive-base": ["pandas"],
    "archive-http": ["pandas", "requests"],
    "archive-yahoo": ["pandas", "requests", "curl_cffi>=0.7,<1"],
    "archive-official": ["pandas", "requests", "exchange-calendars>=4.5,<5.0"],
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
    packages = []
    for line in path.read_text().splitlines():
        if line.startswith("-r "):
            packages.extend(expand_requirements(path.parent / line[3:]))
        elif line and not line.startswith("#"):
            packages.append(line)
    return packages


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
                        self.assertTrue(any(
                            s.get("uses", "").startswith("actions/checkout@")
                            and not s.get("with", {}).get("path")
                            for s in steps[:i]
                        ))
            self.assertEqual(found, expected)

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
                    self.assertEqual(expand_requirements(Path(args[3])), GROUPS[group])
