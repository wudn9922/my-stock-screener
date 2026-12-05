"""Research installs and audit inventory share checked selectors; no live audit."""
from fnmatch import fnmatchcase
from pathlib import Path
import re
import shlex
import sys
import unittest
from unittest.mock import patch

import yaml

from scripts import audit_dependencies, research_publication_guard

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/research-data.yml"
INSTALL_JOBS = {
    "institutional": "http",
    "refresh": "collect",
    "recollect": "collect",
    "publish": "pandas",
    "publish-recollection": "pandas",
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
                for line in step.get("run", "").splitlines():
                    if not re.search(r"\bpip(?:3(?:\.[0-9]+)?)?\s+install\b", line):
                        continue
                    args = shlex.split(line)
                    self.assertEqual(args[:5], ["python", "-m", "pip", "install", "-r"])
                    self.assertEqual(len(args), 6)
                    self.assertNotIn(job, installs, f"Multiple install steps for {job}")
                    installs[job] = args[-1]
        self.assertEqual(installs, {job: f"requirements.research-{profile}.txt"
                                    for job, profile in INSTALL_JOBS.items()})
        root_lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        constrained = {match[0] for line in root_lines if (match := re.match(r"[A-Za-z0-9_.-]+", line.strip()))}
        for profile, packages in DIRECT.items():
            self.assertTrue(set(packages) <= constrained)
            filename = f"requirements.research-{profile}.txt"
            lines = (ROOT / filename).read_text(encoding="utf-8").splitlines()
            entries = [line for line in lines if line and not line.startswith("#")]
            self.assertEqual(entries, ["-c requirements.txt", *packages])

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
        self.assertIn("requirements.txt", research_publication_guard.IMPLEMENTATION)
