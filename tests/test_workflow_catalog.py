"""Offline consistency checks for the workflow catalog and documented upstreams."""

from collections import Counter
from pathlib import Path
import re
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CATALOG = ROOT / "docs" / "WORKFLOWS.md"
ROW = re.compile(r"^\| \[\x60([^\x60]+\.ya?ml)\x60\]", re.MULTILINE)


def cron_differences(document, folder=WORKFLOWS):
    """Compare the trigger cell only (never historical prose or external dispatch slots)."""
    documented = {}
    for line in document.splitlines():
        if match := ROW.match(line):
            trigger = line.split("|")[4]
            # Read labelled spans and grouped cron literals; ignore code spans
            # containing paths, branch names and workflow_dispatch inputs.
            documented[match[1]] = Counter(
                " ".join(expr.split())
                for label, expr in re.findall(r"(?:\b(cron)\s+)?`([^`]+)`", trigger)
                if label or re.fullmatch(r"[0-9*/,-]+(?:\s+[A-Za-z0-9*/,-]+){4}", expr)
            )

    errors = []
    for file in sorted(folder.iterdir()):
        if file.suffix not in {".yml", ".yaml"}:
            continue
        events = yaml.load(file.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["on"]
        entries = events.get("schedule", []) if isinstance(events, dict) else []
        for entry in entries:
            if entry.get("timezone", "UTC") not in {"UTC", "Etc/UTC"}:
                errors.append(f'{file.name}: catalog assumes UTC, YAML sets {entry["timezone"]}')
        expected = Counter(" ".join(entry["cron"].split()) for entry in entries)
        actual = documented.get(file.name, Counter())
        if expected != actual:
            missing = sorted((expected - actual).elements())
            extra = sorted((actual - expected).elements())
            errors.append(f"{file.name}: missing={missing}; extra={extra}")
    return errors


class WorkflowCatalogTest(unittest.TestCase):
    def setUp(self):
        self.document = CATALOG.read_text(encoding="utf-8")

    def assert_same_names(self, expected, actual, label):
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        self.assertFalse(
            missing or extra,
            f"{label}: missing={missing}; extra={extra}",
        )

    def test_catalog_rows_match_workflow_files(self):
        expected = {p.name for p in WORKFLOWS.iterdir() if p.suffix in {".yml", ".yaml"}}
        rows = ROW.findall(self.document)
        self.assert_same_names(expected, set(rows), "Workflow catalog filenames")
        duplicates = sorted(name for name in set(rows) if rows.count(name) > 1)
        self.assertFalse(duplicates, f"Duplicate workflow catalog rows: {duplicates}")

    def test_documented_crons_match_yaml(self):
        errors = cron_differences(self.document)
        self.assertFalse(errors, "\n".join(errors))

    def test_cron_drift_identifies_the_workflow(self):
        # Include a commented-out cron, a non-scheduled workflow, and a
        # duplicate in docs: comparing only sets or grepping YAML would miss drift.
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "ticks.yml").write_text(
                "on:\n  schedule:\n    - cron: '41 1 * * 2-6'\n"
                "    - cron: '17 9 * * 1-5'\n    # - cron: '41 1 * * 1-6'\n"
            )
            (folder / "manual.yml").write_text("on: [workflow_dispatch]\n")
            (folder / "local.yml").write_text(
                "on:\n  schedule:\n    - cron: '0 8 * * *'\n      timezone: America/New_York\n"
            )
            docs = (
                "| [`ticks.yml`](ticks.yml) | Ticks | jobs | cron `41 1 * * 1-6`; "
                "cron `17 9 * * 1-5`、`17 9 * * 1-5` | purpose | no |\n"
                "| [`manual.yml`](manual.yml) | Manual | jobs | cron `0 8 * * *` | purpose | no |\n"
                "| [`local.yml`](local.yml) | Local | jobs | cron `0 8 * * *` | purpose | no |"
            )
            self.assertEqual(cron_differences(docs, folder), [
                "local.yml: catalog assumes UTC, YAML sets America/New_York",
                "manual.yml: missing=[]; extra=['0 8 * * *']",
                "ticks.yml: missing=['41 1 * * 2-6']; extra=['17 9 * * 1-5', '41 1 * * 1-6']",
            ])

    def test_removed_row_fails_with_filename(self):
        # Mutate a disposable copy, never the tracked catalog.
        match = ROW.search(self.document)
        self.assertIsNotNone(match, "Catalog must contain a workflow row")
        removed = match.group(1)
        line = self.document[match.start():].splitlines()[0]
        with TemporaryDirectory() as directory:
            catalog = Path(directory) / "WORKFLOWS.md"
            catalog.write_text(self.document.replace(line + "\n", "", 1), encoding="utf-8")
            check = WorkflowCatalogTest("test_catalog_rows_match_workflow_files")
            with patch(__name__ + ".CATALOG", catalog):
                check.setUp()
                with self.assertRaisesRegex(AssertionError, re.escape(f"missing={[removed]}")):
                    check.test_catalog_rows_match_workflow_files()

    def assert_upstream_matches(self, heading, filename):
        match = re.search(
            rf"^### {re.escape(heading)}[ \t]*\n(.*?)(?=^#{{1,6}} |\Z)",
            self.document,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match, f"Missing catalog heading: {heading}")
        documented = {
            name.strip()
            for name in match.group(1).strip().removesuffix("。").split("、")
            if name.strip()
        }
        config = yaml.load(
            (WORKFLOWS / filename).read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        expected = set(config["on"]["workflow_run"]["workflows"])
        self.assert_same_names(expected, documented, heading)

    def test_failure_fallback_upstreams(self):
        self.assert_upstream_matches(
            "故障通知備援的上游", "failure-notice-fallback.yml"
        )

    def test_pages_upstreams(self):
        self.assert_upstream_matches("Pages 組裝的上游", "generated-pages.yml")

    def test_advisory_failures_have_steps_and_a_reviewable_summary(self):
        research = yaml.load((WORKFLOWS / "research-review.yml").read_text(), Loader=yaml.BaseLoader)
        steps = [step for job in research["jobs"].values() for step in job.get("steps", [])]
        audit = next(step for step in steps if step.get("id") == "tw_coverage_audit")
        self.assertEqual(audit["run"], "python atlas/scripts/audit_tw_financials.py --check 2317:2018 --strict")
        self.assertEqual(audit["continue-on-error"], "true")
        summary = next(step for step in steps if step.get("name") == "Summarize Taiwan financial coverage audit")
        self.assertIn("steps.tw_coverage_audit.outcome == 'failure'", summary["if"])
        self.assertIn("GITHUB_STEP_SUMMARY", summary["run"])

        fallback = yaml.load((WORKFLOWS / "failure-notice-fallback.yml").read_text(), Loader=yaml.BaseLoader)
        steps = fallback["jobs"]["fallback"]["steps"]
        self.assertEqual(
            {step["id"] for step in steps if step.get("continue-on-error") == "true"},
            {"source", "receipt", "send_fallback"},
        )
        summary = steps[-1]
        self.assertIn("always()", summary["if"])
        for key in ("source.outcome", "receipt.outcome", "receipt.outputs.receipt_unavailable", "send_fallback.outcome"):
            self.assertIn(f"steps.{key}", summary["if"])
        self.assertIn("GITHUB_STEP_SUMMARY", summary["run"])
        self.assertNotIn("secrets.", repr(summary))

    def test_generated_pages_observes_status_warrants_breadth_and_nightly_slices_by_actual_name(self):
        pages = yaml.load((WORKFLOWS / "generated-pages.yml").read_text(), Loader=yaml.BaseLoader)
        trigger = pages["on"]["workflow_run"]
        self.assertEqual(trigger["types"], ["completed"])
        self.assertEqual(trigger["branches"], ["main"])
        for filename in ("data-status.yml", "warrant-data.yml", "breadth-calibration.yml", "nightly-market-slices.yml"):
            with self.subTest(filename=filename):
                producer = yaml.load((WORKFLOWS / filename).read_text(), Loader=yaml.BaseLoader)
                self.assertEqual(trigger["workflows"].count(producer["name"]), 1)
        gate = pages["jobs"]["settle"]["if"]
        self.assertIn("vars.GENERATED_BRANCH_MODE == '1'", gate)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", gate)
        self.assertIn("github.event.workflow_run.event != 'pull_request'", gate)
        self.assertNotIn("workflow_run.conclusion", gate)  # May have published a partial snapshot.


if __name__ == "__main__":
    unittest.main()
