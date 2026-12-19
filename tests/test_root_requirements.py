"""Keep verified runtime dependencies on their CI-tested major release line."""
from pathlib import Path
import unittest

from packaging.requirements import Requirement
from packaging.version import Version

from tests.test_setup_python_deps import expand_requirements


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
    def test_market_runtime_uses_verified_versions_with_no_unused_browser_dependency(self):
        repo = Path(__file__).resolve().parents[1]

        def rows(path):
            return (repo / path).read_text().splitlines()

        expected = "exchange-calendars==4.13.2"
        self.assertIn(expected, rows("requirements.txt"))
        self.assertIn(expected, rows("sinopac_sync/requirements.txt"))
        pins = rows("requirements/market-workflows.txt")
        self.assertIn(f"yfinance=={CI_VERSIONS['yfinance']}", pins)
        self.assertIn("playwright==1.63.0", pins)
        for workflow in ("schedule", "schedule-us-saturday", "breadth-calibration", "universe-full"):
            with self.subTest(workflow=workflow):
                install = "\n".join(row for row in rows(f".github/workflows/{workflow}.yml") if "pip install" in row)
                self.assertIn("-c requirements/market-workflows.txt", install)
                self.assertEqual("playwright" in install, workflow == "schedule")
        for workflow in ("atlas-review", "kline-archive-tw-gaps", "data-status", "universe-full"):
            for row in rows(f".github/workflows/{workflow}.yml"):
                if "pip install" in row and "exchange-calendars" in row:
                    self.assertIn("-c requirements.txt", row, workflow)
        for profile in ("archive-base", "archive-http", "archive-official", "archive-yahoo", "archive-review"):
            with self.subTest(profile=profile):
                deps, constraints = expand_requirements(repo / f"requirements/{profile}.txt")
                self.assertEqual(deps.count("exchange-calendars"), 1)
                self.assertEqual(constraints, [repo / "requirements.txt"])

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
