"""Offline scanner-output tests; never call external advisory services."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit_dependencies as audit


class DependencyAuditTest(unittest.TestCase):
    def test_python_and_npm_findings_preserve_advisory_details(self):
        self.assertEqual(audit.python_findings({"dependencies": [
            {"name": "example", "version": "1", "vulns": [{"id": "PYSEC-test", "fix_versions": ["2"]}]}
        ]}), [("example", "1", "PYSEC-test", ["2"])])
        self.assertEqual(audit.npm_findings({"vulnerabilities": {
            "example": {"severity": "high", "via": ["dependency"], "fixAvailable": True}
        }}), [("example", "high", ["dependency"], True)])

    def test_inventory_and_weekly_failure_policy(self):
        empty = {"dependencies": []}
        for severity, expected in [("moderate", 0), ("high", 1), ("critical", 1)]:
            npm = {"vulnerabilities": {"demo": {"severity": severity}}}
            with patch.object(audit.subprocess, "check_output", return_value=b"requirements.txt\0"), patch.object(
                audit, "audit_json", side_effect=[(empty, 0), (npm, expected)]
            ):
                self.assertEqual(audit.main([]), expected)
        python = {"dependencies": [{"name": "demo", "version": "1", "vulns": [{"id": "PYSEC-test"}]}]}
        for args, expected in [([], 1), (["--report-only"], 0)]:
            with patch.object(audit.subprocess, "check_output", return_value=b"requirements.txt\0"), patch.object(
                audit, "audit_json", side_effect=[(python, 1), ({"vulnerabilities": {}}, 0)]
            ):
                self.assertEqual(audit.main(args), expected)

    def test_unavailable_scanner_is_not_a_clean_audit(self):
        with patch.object(audit.subprocess, "check_output", return_value=b"requirements.txt\0"), patch.object(
            audit, "audit_json", side_effect=[RuntimeError("offline"), ({"vulnerabilities": {}}, 0)]
        ):
            self.assertEqual(audit.main(["--report-only"]), 1)
