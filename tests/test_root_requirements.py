"""Keep verified runtime dependencies on their CI-tested major release line."""
from pathlib import Path
import unittest

from packaging.requirements import Requirement
from packaging.version import Version


# Research Python verification #623, jobs 145672162349 and 145672162526.
CI_VERSIONS = {
    "lxml": "6.2.1",
    "plotly": "7.2.0",
    "flask": "3.1.3",
    "flask-cors": "6.0.5",
    "yfinance": "1.8.0",
    "supabase": "2.34.1",
    "requests": "2.34.2",
}


class RootRequirementsTest(unittest.TestCase):
    def test_current_major_line_accepts_ci_and_does_not_freeze_minor_updates(self):
        path = Path(__file__).resolve().parents[1] / "requirements.txt"
        requirements = [Requirement(line) for line in path.read_text(encoding="utf-8").splitlines()
                        if line.strip() and not line.lstrip().startswith("#")]
        for name, observed in CI_VERSIONS.items():
            with self.subTest(dependency=name):
                (requirement,) = [r for r in requirements if r.name == name]
                bounds = requirement.specifier
                major = Version(observed).major
                self.assertIn(observed, bounds)
                self.assertIn(str(major), bounds)
                self.assertIn(f"{major}.999", bounds)
                self.assertNotIn(f"{major - 1}.999", bounds)
                self.assertNotIn(str(major + 1), bounds)
