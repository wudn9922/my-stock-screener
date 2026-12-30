import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_stock_digest as digest
from artifact_outcomes import read_digest_outcome

TODAY = date(2026, 11, 28)


def financial(new=39):
    return {"symbol": "AAPL", "market": "US", "quarterly": {
        "end": ["2026-06-30", "2026-09-30"], "fy": [2026, 2026], "fq": [2, 3],
        "values": {"revenue": [100, 100], "grossProfit": [42, new], "operatingIncome": [10, 13]},
    }}


def fixture_inputs(report):
    (report / "financials").mkdir()
    file = report / "financials/AAPL.json"
    doc = financial()
    doc["quality"] = {"revisions": [{
        "kind": "restated", "accn": "new", "originalAccn": "old", "filed": "2026-11-01", "end": "2025-12-31",
    }]}
    file.write_text(json.dumps(doc), encoding="utf-8")
    return file


class DigestTests(unittest.TestCase):
    def test_margin_boundary_and_only_new_quarter(self):
        prev = 2026 * 4 + 2
        rows = digest.margin_events(financial(), prev, TODAY)
        self.assertEqual([r["kind"] for r in rows], ["gross-margin", "operating-margin"])
        self.assertEqual((rows[0]["before"], rows[0]["after"]), (42, 39))
        self.assertEqual([r["kind"] for r in digest.margin_events(financial(39.01), prev, TODAY)], ["operating-margin"])
        self.assertEqual(digest.margin_events(financial(), prev + 1, TODAY), [])
        self.assertEqual(digest.margin_events(financial(), None, TODAY), [])
        doc = financial()
        doc["quarterly"]["fq"][0] = 1
        self.assertEqual(digest.margin_events(doc, prev, TODAY), [])
        doc = financial()
        doc["quarterly"]["values"]["grossProfit"][0] = None
        self.assertEqual([r["kind"] for r in digest.margin_events(doc, prev, TODAY)], ["operating-margin"])

    def test_gross_and_operating_margin_depend_on_sales_only(self):
        prev = 2026 * 4 + 2
        doc = financial()
        doc["quarterly"]["yearBasis"] = [None, {"netIncome": "quarter-versions", "epsDiluted": "incomplete"}]
        self.assertEqual(digest.margin_events(doc, prev, TODAY), digest.margin_events(financial(), prev, TODAY))
        doc["quarterly"]["yearBasis"][0] = {"revenue": "A-recast-annual"}
        self.assertEqual(digest.margin_events(doc, prev, TODAY), [])

    def test_sec_only_actual_restatement_and_effective_date(self):
        doc = financial()
        doc["quality"] = {"revisions": [
            {"kind": "restated", "accn": "new", "originalAccn": "old", "filed": "2026-11-01", "end": "2025-12-31"},
            {"kind": "restated", "seen": "2026-11-28", "end": "2024-12-31"},
            {"kind": "basis-unrestated", "accn": "new", "originalAccn": "old", "filed": "2026-11-01", "end": "2025-09-30"},
        ]}
        rows, _ = digest.restatement_events(doc, None, TODAY)
        self.assertEqual(rows, [{"kind": "sec-restatement", "date": "2026-11-01", "period": "2025-12-31"}])
        doc["quality"]["revisions"][0].pop("filed")
        self.assertEqual(digest.restatement_events(doc, None, TODAY)[0], [])
        rows, state = digest.restatement_events(doc, [], TODAY)
        self.assertEqual(rows[0]["date"], TODAY.isoformat())
        self.assertEqual(digest.restatement_events(doc, state, TODAY)[0], [])

    def test_rebuild_purges_legacy_reversals_without_needing_institutional_or_calendar_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            fixture_inputs(report)
            flow_rows = [{"kind": kind, "direction": direction, "date": "2026-11-27"}
                         for kind, direction in (("foreign-reversal", "buy"), ("trust-reversal", "sell"))]
            margins = [{"kind": "gross-margin", "date": "2026-11-27", "period": "2026Q3", "before": 40, "after": 35},
                       {"kind": "operating-margin", "date": "2026-11-26", "period": "2026Q3", "before": 14, "after": 11}]
            prior = {"version": 1, "generatedAt": "2026-11-27T00:00:00Z",
                     "stocks": {"3105.TWO": flow_rows, "2382.TW": [*flow_rows, *margins]}}
            output, state = report / "stock-digest.json", report / "private/state.json"
            output.write_bytes(digest.serialized(prior))
            self.assertEqual(digest.validated_stamp(prior), prior["generatedAt"])
            self.assertEqual(digest.run_with_outcome(report, TODAY, state_path=state)["status"], "updated")
            self.assertEqual(json.loads(output.read_bytes())["stocks"], {
                "2382.TW": margins,
                "AAPL": [{"kind": "sec-restatement", "date": "2026-11-01", "period": "2025-12-31"}],
            })
            first = output.read_bytes()
            self.assertEqual(digest.run_with_outcome(report, TODAY, state_path=state)["status"], "unchanged")
            self.assertEqual(first, output.read_bytes())

    def test_build_and_keep_output_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            file = fixture_inputs(report)
            state_path = report / "private/state.json"
            initial = digest.run_with_outcome(report, TODAY, state_path=state_path)
            self.assertEqual(initial["status"], "updated")
            output = report / "stock-digest.json"
            old = output.read_bytes()
            doc = json.loads(old)
            self.assertEqual(doc["version"], 1)
            self.assertEqual(set(doc), {"version", "generatedAt", "stocks"})
            state = json.loads(state_path.read_text())
            self.assertEqual(state["latestQuarters"], {"AAPL": 2026 * 4 + 3})
            self.assertNotIn("undatedRestatements", state)
            state_before = state_path.read_bytes()
            self.assertEqual(doc["stocks"], {"AAPL": [
                {"kind": "sec-restatement", "date": "2026-11-01", "period": "2025-12-31"},
            ]})
            self.assertTrue(digest.run(report, TODAY, dry_run=True, state_path=state_path))
            self.assertEqual(output.read_bytes(), old)
            self.assertEqual(state_path.read_bytes(), state_before)
            # Formatting-only changes do not regenerate the public artifact.
            old = json.dumps(doc, indent=2).encode()
            output.write_bytes(old)
            unchanged = digest.run_with_outcome(report, TODAY, state_path=state_path)
            self.assertEqual(output.read_bytes(), old)
            self.assertEqual(unchanged["status"], "unchanged")
            self.assertEqual(unchanged["artifactGeneratedAt"], doc["generatedAt"])
            file.write_text("{")
            kept = digest.run_with_outcome(report, TODAY, state_path=state_path)
            self.assertEqual((kept["status"], kept["artifactGeneratedAt"], kept["reason"]),
                             ("kept", doc["generatedAt"], "invalid-input"))
            self.assertEqual(output.read_bytes(), old)
            self.assertEqual(state_path.read_bytes(), state_before)

    def test_invalid_previous_file_is_not_reported_as_last_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            output = report / "stock-digest.json"
            for contents in [None, "{", json.dumps({
                "version": 1, "generatedAt": "2026-11-28T00:00:00Z", "stocks": {"AAPL": [
                    {"kind": "gross-margin", "date": "2026-11-28", "period": "2026Q3"},
                ]},
            })]:
                with self.subTest(contents=contents):
                    if contents is not None:
                        output.write_text(contents)
                    outcome = digest.run_with_outcome(report, TODAY, state_path=report / "state.json")
                    self.assertEqual((outcome["status"], outcome["artifactGeneratedAt"], outcome["reason"]),
                                     ("refused", None, "invalid-input"))
                    self.assertEqual(digest.optional_bytes(output), contents.encode() if contents else None)

    def test_invalid_prior_rows_do_not_block_a_fresh_independent_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            fixture_inputs(report)
            output, state_path = report / "stock-digest.json", report / "private/state.json"
            for field in ("before", "after"):
                with self.subTest(field=field):
                    row = {"kind": "gross-margin", "date": "2026-11-28", "period": "2026Q3",
                           "before": 5, "after": 20}
                    del row[field]
                    malformed = {"version": 1, "generatedAt": "2026-11-28T00:00:00Z",
                                 "stocks": {"AAPL": [row]}}
                    output.write_bytes(digest.serialized(malformed))
                    outcome = digest.run_with_outcome(report, TODAY, state_path=state_path)
                    candidate = json.loads(output.read_bytes())
                    self.assertEqual(outcome["status"], "updated")
                    self.assertEqual(outcome["artifactGeneratedAt"], digest.validated_stamp(candidate))
                    self.assertEqual(candidate["stocks"], {"AAPL": [
                        {"kind": "sec-restatement", "date": "2026-11-01", "period": "2025-12-31"},
                    ]})
                    self.assertEqual(json.loads(state_path.read_bytes())["latestQuarters"], {"AAPL": 2026 * 4 + 3})

    def test_write_failure_requires_verified_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            output = report / "stock-digest.json"
            state = report / "private.json"
            stamp = "2026-11-28T00:00:00Z"
            old = digest.serialized({"version": 1, "generatedAt": stamp, "stocks": {}})
            output.write_bytes(old)
            candidate = {"version": 1, "generatedAt": stamp,
                         "stocks": {"AAPL": [{"kind": "sec-restatement", "date": "2026-11-28", "period": "2025-12-31"}]}}
            with patch.object(digest, "build", return_value=(candidate, {"version": 1})):
                with patch.object(digest, "publish_pair", side_effect=OSError("no files changed")):
                    kept = digest.run_with_outcome(report, TODAY, state_path=state)
                    self.assertEqual((kept["status"], kept["reason"]), ("kept", "write-failed"))
                    self.assertEqual(output.read_bytes(), old)

                def partially_written(_outputs):
                    output.write_bytes(b"partial")
                    raise OSError("cannot restore")

                with patch.object(digest, "publish_pair", side_effect=partially_written):
                    refused = digest.run_with_outcome(report, TODAY, state_path=state)
                    self.assertEqual((refused["status"], refused["artifactGeneratedAt"], refused["reason"]),
                                     ("refused", None, "write-failed"))
                output.write_bytes(old)
                with patch.object(digest, "publish_pair", side_effect=OSError("write failed")), \
                     patch.object(digest, "optional_bytes", side_effect=[old, None, PermissionError("cannot verify")]):
                    unreadable = digest.run_with_outcome(report, TODAY, state_path=state)
                    self.assertEqual((unreadable["status"], unreadable["artifactGeneratedAt"], unreadable["reason"]),
                                     ("refused", None, "write-failed"))

    def test_outcome_receipt_is_current_allowlisted_and_excludes_arbitrary_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "outcome.json"
            now = datetime(2026, 12, 5, 1, 0, tzinfo=timezone.utc)
            self.assertIsNone(read_digest_outcome(path, now))
            path.write_text("malformed")
            self.assertIsNone(read_digest_outcome(path, now))
            receipt = {"version": 1, "status": "kept", "checkedAt": now.isoformat(),
                       "artifactGeneratedAt": "2026-11-28T00:00:00Z", "reason": "invalid-input"}
            path.write_text(json.dumps({**receipt, "raw": "arbitrary internal detail"}))
            self.assertEqual(read_digest_outcome(path, now), {k: v for k, v in receipt.items() if k != "version"})
            self.assertIsNone(read_digest_outcome(path, now + timedelta(minutes=16)))
            for override in [
                {"reason": "arbitrary"}, {"status": "unknown"}, {"artifactGeneratedAt": None},
                {"status": "refused"}, {"status": "updated"}, {"version": True},
                {"checkedAt": "2026-12-05T02:00:00+00:00"},
            ]:
                path.write_text(json.dumps({**receipt, **override}))
                self.assertIsNone(read_digest_outcome(path, now), override)

    def test_workflow_reads_current_receipt_after_build_and_guards_publication(self):
        path = digest.ROOT / ".github/workflows/data-status.yml"
        steps = yaml.safe_load(path.read_text())["jobs"]["build"]["steps"]
        ids = {step["id"]: index for index, step in enumerate(steps) if "id" in step}
        self.assertLess(ids["stock_digest"], ids["status"])
        self.assertIn('python scripts/build_stock_digest.py --outcome "$RUNNER_TEMP/stock-digest-outcome.json"',
                      steps[ids["stock_digest"]]["run"])
        self.assertIn('--stock-digest-outcome "$RUNNER_TEMP/stock-digest-outcome.json"',
                      steps[ids["status"]]["run"])
        self.assertNotIn("steps.stock_digest", steps[ids["publish_status"]]["if"])
        self.assertIn("steps.status.outcome == 'success'", steps[ids["publish_status"]]["if"])
        review = digest.ROOT / ".github/workflows/atlas-review.yml"
        self.assertIn("python -m unittest discover -s tests -p test_stock_digest.py -v",
                      review.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp)
            receipt = report / "receipt.json"
            receipt.write_text('{"status":"updated"}')  # An old result cannot pass through.
            args = [sys.executable, str(digest.ROOT / "scripts/build_stock_digest.py"),
                    "--report-dir", str(report), "--state-path", str(report / "state.json"),
                    "--outcome", str(receipt)]
            dry_run = subprocess.run([*args, "--dry-run"], capture_output=True, text=True)
            self.assertNotEqual(dry_run.returncode, 0)
            self.assertEqual(json.loads(receipt.read_text()), {"status": "updated"})
            result = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(read_digest_outcome(receipt, datetime.now(timezone.utc))["status"], "refused")
            self.assertFalse((report / "stock-digest.json").exists())

    def test_workflow_clears_receipt_if_digest_process_aborts_without_blocking_status(self):
        workflow = digest.ROOT / ".github/workflows/data-status.yml"
        steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["build"]["steps"]
        command = next(step["run"] for step in steps if step.get("id") == "stock_digest")
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "stock-digest-outcome.json"
            now = datetime.now(timezone.utc)
            receipt.write_bytes(digest.serialized(digest.recorded("updated", now.isoformat())))
            proc = subprocess.run(["bash", "-e", "-c", "python() { return 7; }\n" + command],
                                  cwd=digest.ROOT, env={**os.environ, "RUNNER_TEMP": tmp},
                                  text=True, capture_output=True, check=True)
            self.assertFalse(receipt.exists())
            self.assertIn("status publication will continue", proc.stdout)

    def test_workflow_publishes_status_and_excludes_both_digest_files_without_verified_receipt(self):
        workflow = digest.ROOT / ".github/workflows/data-status.yml"
        steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["build"]["steps"]
        command = next(step["run"] for step in steps if step.get("id") == "publish_status")
        # Exercise the workflow's actual shell and receipt parser, but record the
        # generated publisher arguments instead of connecting to a remote.
        fake_publish = """
python() {
  if [[ "$1" == scripts/generated_branch.py ]]; then
    shift
    printf '%s\n' "$@"
  else
    "$TEST_PYTHON" "$@"
  fi
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "stock-digest-outcome.json"
            now = datetime.now(timezone.utc)
            stamp = (now - timedelta(days=1)).isoformat()
            excluded = ["--exclude-path", "docs/report/stock-digest.json",
                        "--exclude-path", ".cache/stock-digest-state.json"]
            cases = {
                "missing": (None, excluded),
                "malformed": ('{"status":"updated"}', excluded),
                "refused": (json.dumps(digest.recorded("refused", None, "write-failed")), excluded),
                "kept": (json.dumps(digest.recorded("kept", stamp, "write-failed")), excluded),
                "updated": (json.dumps(digest.recorded("updated", stamp)), []),
                "unchanged": (json.dumps(digest.recorded("unchanged", stamp)), []),
            }
            for name, (body, exclusions) in cases.items():
                with self.subTest(name=name):
                    if body is not None:
                        receipt.write_text(body, encoding="utf-8")
                    proc = subprocess.run(["bash", "-e", "-c", fake_publish + command], cwd=digest.ROOT,
                                          env={**os.environ, "RUNNER_TEMP": tmp, "TEST_PYTHON": sys.executable},
                                          text=True, capture_output=True, check=True)
                    self.assertEqual(proc.stdout.splitlines(), ["publish", "status", *exclusions])

    def test_financial_thirty_days_inclusive(self):
        self.assertTrue(digest.recent("2026-10-29", TODAY))
        self.assertFalse(digest.recent("2026-10-28", TODAY))
        self.assertTrue(digest.recent(TODAY.isoformat(), TODAY))
        self.assertFalse(digest.recent("2026-11-29", TODAY))
