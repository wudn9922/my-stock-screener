from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_aa as aa
from scripts import conservative_pe_replacement as rep


STAMP = datetime(2026, 12, 17, tzinfo=timezone.utc)


class LegacyAuditTests(unittest.TestCase):
    def test_alias_does_not_borrow_current_route_effort_snapshot_or_0910_rating(self):
        route = rep.load().routes["orca-v41-1214"]
        configured = rep.Book("2026-12-17", {"orca": route}, rep.Snapshot("2026-12-17", {
            aa.ORCA_1214_ECHO: 41, "deepseek-v4.1-flash": 41}))
        ranking = aa.Ranking(entries=(aa.Entry("deepseek-v4-1-flash-1214-max", "max", "", "max", 41),
                                      aa.Entry("deepseek-v4-1-flash-0910-high", "high", "", "high", 36)))
        for record in (
                {"provider": "orcarouter-aa", "model": aa.ORCA_1214_ECHO},
                {"provider": "zro-aa", "model": "deepseek-v4.1-flash", "modelEffort": "max", "modelRevision": "1214"},
                {"provider": "orcarouter-aa", "model": aa.ORCA_1214_ECHO, "modelEffort": "high", "modelRevision": "1214"},
                {"provider": "orcarouter-aa", "model": aa.ORCA_1214_ID, "modelEffort": "max", "modelRevision": "0910"},
        ):
            with self.subTest(record=record):
                self.assertIsNone(aa.report_score(ranking, record, {
                    "orcarouter-aa": {"model": aa.ORCA_1214_ID, "reasoning_effort": "max"}}))
                self.assertIsNone(rep.report_score(configured, record))
        proven = {"provider": "orcarouter-aa", "model": aa.ORCA_1214_ECHO,
                  "modelEffort": "max", "modelRevision": "1214"}
        self.assertEqual(aa.report_score(ranking, proven, {}), 41)
        self.assertIsNone(rep.report_score(configured, proven))  # Registered route only enables high, unscored.

    def test_scenario_is_withdrawn_while_sec_already_shows_a_newer_quarter(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            report, output = root / "docs/report", root / "out"
            for path in (report / "fundamentals", report / "financials", output):
                path.mkdir(parents=True)
            self.assertEqual(pe.lagging_quarters(root), set())
            (report / "fundamentals/us-sec.json").write_text(json.dumps({"fields": ["symbol", "cik", "qEnd"], "rows": [
                ["SFBS", 1, "2026-09-30"], ["SAME", 2, "2026-09-30"], ["LABEL", 3, "2026-09-30"], ["NONE", 4, None]]}))
            stored = {"SFBS": "2026-06-30", "SAME": "2026-09-30", "LABEL": "2026-08-31", "NONE": "2026-03-31", "2330.TW": "2026-06-30"}
            (report / "financials/index.json").write_text(json.dumps({
                "items": {symbol: {"latestQuarter": end} for symbol, end in stored.items()}}))
            for symbol in stored:
                (output / f"{symbol}.json").write_text("{}")
            self.assertEqual(pe.withdraw_lagging_reports(output, root), ["SFBS"])
            self.assertEqual({path.stem for path in output.glob("*.json")}, set(stored) - {"SFBS"})
            selected = {symbol: {"symbol": symbol, "market": "US", "companyName": symbol} for symbol in stored}
            with patch.object(pe.subprocess, "run", return_value=Mock(stdout="{}")), \
                    patch.object(pe, "public_symbols", return_value=list(stored)), \
                    patch.object(pe, "validate_selection", return_value=selected):
                self.assertEqual(set(pe.select_public("selector", STAMP, root=root)), set(stored) - {"SFBS"})

    def test_cleanup_needs_positive_recent_fiscal_proof_and_preserves_current_or_recent(self):
        with TemporaryDirectory() as folder:
            output = Path(folder)
            def report(symbol, *, age=31, version=None, fiscal="2025-12-31"):
                path = output / f"{symbol}.json"
                row = {"symbol": symbol, "version": 1, "baseline": {"annualEnd": fiscal},
                       "generatedAt": (STAMP - timedelta(days=age)).isoformat()}
                if version:
                    row["promptVersion"] = version
                path.write_text(json.dumps(row))
                return path
            retired = report("OLD")
            short = report("NEW", age=24)
            previous = report("PRE")
            missing = report("MISSING")
            current = report("CURRENT", version=pe.PROMPT_VERSION)
            selected = report("VALID")
            facts = [{"symbol": "OLD", "annualEnd": "2025-12-31"},
                     {"symbol": "PRE", "annualEnd": "2024-12-31"}]
            with patch.object(pe.subprocess, "run", return_value=Mock(stdout=json.dumps(facts))) as runner:
                got = pe.retire_legacy_reports({"VALID": {}}, "selector", output, STAMP)
            self.assertEqual(got, ["OLD"])
            self.assertEqual(json.loads(runner.call_args.kwargs["input"]), ["MISSING", "OLD", "PRE"])
            self.assertFalse(retired.exists())
            for path in (short, previous, missing, current, selected):
                self.assertTrue(path.exists())
            with patch.object(pe.subprocess, "run", side_effect=subprocess.TimeoutExpired("selector", 45)):
                self.assertEqual(pe.retire_legacy_reports({}, "selector", output, STAMP), [])
            self.assertTrue(missing.exists())


if __name__ == "__main__":
    unittest.main()
