"""Research installs and audit inventory share checked selectors; no live audit."""
from fnmatch import fnmatchcase
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

from scripts import audit_dependencies, research_publication_guard

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/research-data.yml"
BOUNDS = "requirements.research-constraints.txt"
INSTALL_JOBS = {
    "institutional": ["http"],
    "refresh": ["pandas", "collect"],
    "recollect": ["pandas", "collect"],
    "publish": ["pandas"],
    "publish-recollection": ["pandas"],
}
DIRECT = {
    "http": ["pandas", "requests"],
    "collect": ["pandas", "requests", "openpyxl", "xlrd", "lxml"],
    "pandas": ["pandas"],
}


class ResearchRequirementsTests(unittest.TestCase):
    def test_every_research_install_uses_only_the_declared_profile(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        installs = {}
        for job, definition in workflow["jobs"].items():
            for step in definition.get("steps", []):
                profiles = []
                for line in step.get("run", "").splitlines():
                    if not re.search(r"\bpip(?:3(?:\.[0-9]+)?)?\s+install\b", line):
                        continue
                    args = shlex.split(line)
                    self.assertEqual(args[:5], ["python", "-m", "pip", "install", "-r"])
                    self.assertEqual(len(args), 6)
                    profiles.append(args[-1])
                if profiles:
                    self.assertNotIn(job, installs, f"Multiple install steps for {job}")
                    installs[job] = profiles
        self.assertEqual(installs, {
            job: [f"requirements.research-{profile}.txt" for profile in profiles]
            for job, profiles in INSTALL_JOBS.items()
        })
        for profile, packages in DIRECT.items():
            filename = f"requirements.research-{profile}.txt"
            lines = (ROOT / filename).read_text(encoding="utf-8").splitlines()
            entries = [line for line in lines if line and not line.startswith("#")]
            self.assertEqual(entries, [f"-c {BOUNDS}", *packages])

    def test_btc_only_uses_pandas_profile_in_both_collection_paths(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        conditions = {
            "refresh": "${{ matrix.module == 'btc' }}",
            "recollect": """${{ needs.plan.outputs.modules == '["btc"]' }}""",
        }
        for job, condition in conditions.items():
            steps = [step for step in workflow["jobs"][job]["steps"]
                     if "BTC_ONLY" in step.get("env", {})]
            self.assertEqual(len(steps), 1, job)
            self.assertEqual(steps[0]["env"]["BTC_ONLY"], condition)
            for flag, expected in [("true", "pandas"), ("false", "collect")]:
                with self.subTest(job=job, btc_only=flag):
                    stub = 'python() { printf "%s\\n" "$*"; }\n'
                    execution = subprocess.run(
                        ["bash", "-eu", "-c", stub + steps[0]["run"]],
                        env={"BTC_ONLY": flag},
                        capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(
                        execution.stdout.strip(),
                        f"-m pip install -r requirements.research-{expected}.txt",
                    )

    def test_every_selected_package_has_an_explicit_nonempty_version_range(self):
        expected = {package for packages in DIRECT.values() for package in packages}
        bounded = set()
        for line in (ROOT / BOUNDS).read_text(encoding="utf-8").splitlines():
            entry = line.partition("#")[0].strip()
            if not entry:
                continue
            match = re.fullmatch(r"([a-z][a-z0-9-]*)>=([0-9]+(?:\.[0-9]+)*),<([0-9]+(?:\.[0-9]+)*)", entry)
            self.assertIsNotNone(match, f"Expected lower and upper version bounds: {entry}")
            name, low, high = match.groups()
            self.assertLess(tuple(map(int, low.split("."))), tuple(map(int, high.split("."))))
            self.assertNotIn(name, bounded)
            bounded.add(name)
        self.assertEqual(bounded, expected)

    def test_guard_and_push_filter_watch_only_research_requirements(self):
        workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        paths = workflow["on"]["push"]["paths"]
        for patterns in (paths, research_publication_guard.IMPLEMENTATION):
            for name in [BOUNDS, *(f"requirements.research-{p}.txt" for p in DIRECT)]:
                self.assertTrue(any(fnmatchcase(name, pattern) for pattern in patterns), name)
            self.assertFalse(any(fnmatchcase("requirements.txt", pattern) for pattern in patterns))

    def test_real_git_inventory_scans_each_profile_and_publication_guard_tracks_bounds(self):
        def empty(command, _cwd):
            return ({"vulnerabilities": {}} if command[0] == "npm" else {"dependencies": []}, 0)

        # Only mock scanner I/O. Use the real git inventory and audit CLI.
        with patch.object(audit_dependencies, "audit_json", side_effect=empty) as scanner:
            self.assertEqual(audit_dependencies.main([]), 0)
        audited = [call.args[0][4] for call in scanner.call_args_list
                   if call.args[0][:4] == [sys.executable, "-m", "pip_audit", "-r"]]
        for profile in DIRECT:
            filename = f"requirements.research-{profile}.txt"
            self.assertEqual(audited.count(filename), 1)
            self.assertTrue(any(fnmatchcase(filename, pattern)
                                for pattern in research_publication_guard.IMPLEMENTATION))
        self.assertEqual(audited.count(BOUNDS), 1)
