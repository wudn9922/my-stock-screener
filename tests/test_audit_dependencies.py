"""Offline scanner-output tests; never call external advisory services."""
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from unittest.mock import patch

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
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

    def pillow_audit(self, *, path="statement_sync/requirements.txt", name="pillow",
                     version="13.0.0", vulns=None, today=date(2026, 12, 28)):
        # Replay the weekly command's actual pip-audit shape and exit 1,
        # without globally ignoring an ID or requiring advisory network access.
        if vulns is None:
            vulns = [{"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": []}]
        data = {"dependencies": [{"name": name, "version": version, "vulns": vulns}]}
        output = StringIO()
        with patch.object(audit.subprocess, "check_output", return_value=(path + "\0").encode()), patch.object(
            audit, "audit_json", side_effect=[(data, 1), ({"vulnerabilities": {}}, 0)]
        ), redirect_stdout(output):
            status = audit.main([], today=today)
        return status, output.getvalue()

    def test_exact_unfixed_pillow_finding_remains_visible_until_review(self):
        status, out = self.pillow_audit(today=date(2027, 2, 25))
        self.assertEqual(status, 0)
        self.assertIn('PYTHON AUDIT statement_sync/requirements.txt: [["pillow", "13.0.0", "GHSA-rr9w-vmjp-9cg9", []]]', out)
        self.assertIn("DEFERRED statement_sync/requirements.txt: GHSA-rr9w-vmjp-9cg9", out)
        self.assertIn("2027-02-26 UTC", out)
        for today in (date(2027, 2, 26), date(2027, 2, 27)):
            with self.subTest(today=today):
                status, out = self.pillow_audit(today=today)
                self.assertEqual(status, 1)
                self.assertNotIn("DEFERRED", out)

    def test_changed_scope_or_available_or_unknown_fix_fails_closed(self):
        ghsa = "GHSA-rr9w-vmjp-9cg9"
        for override in ({"path": "requirements.txt"}, {"name": "other"}, {"version": "13.1.0"},
                         {"vulns": [{"id": "GHSA-other", "fix_versions": []}]},
                         {"vulns": [{"id": ghsa, "fix_versions": ["13.0.1"]}]},
                         {"vulns": [{"id": ghsa}]}, {"vulns": [{"id": ghsa, "fix_versions": None}]}):
            with self.subTest(override=override):
                status, out = self.pillow_audit(**override)
                self.assertEqual(status, 1)
                self.assertNotIn("DEFERRED", out)

    def test_other_finding_in_same_dependency_still_fails(self):
        status, out = self.pillow_audit(vulns=[
            {"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": []},
            {"id": "GHSA-other", "fix_versions": []}])
        self.assertEqual(status, 1)
        self.assertEqual(out.count("DEFERRED"), 1)
        self.assertIn("GHSA-other", out)
