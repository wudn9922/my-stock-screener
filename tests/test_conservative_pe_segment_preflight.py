from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import build_us_segments as us


NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


class SegmentPreflightTest(unittest.TestCase):
    def test_scenario_cannot_book_a_model_request_without_auditable_segment_evidence(self):
        company = {"symbol": "SYM", "market": "US", "baseline": {"annualEnd": "2025-12-31"}}
        providers = Mock()
        providers.extra_only = False
        sec = Mock()
        sec.segments.return_value = None
        state, persist = pe.empty_budget(NOW), Mock()
        with TemporaryDirectory() as folder, patch.object(pe, "evidence_for") as evidence:
            counts = pe.refresh_reports([company], Path(folder), state, Mock(), sec,
                                        providers, persist, current=lambda: NOW, require_segments=True)
            self.assertEqual(counts["missing_segment_evidence"], 1)
            self.assertEqual(counts["skipped"], 1)
            self.assertEqual(counts["failed"], 0)
            self.assertFalse(list(Path(folder).glob("*.json")))
            providers.analyze.assert_not_called()
            evidence.assert_not_called()
            persist.assert_not_called()
            self.assertEqual((state["used"], state["attempted"]), (0, {}))
        self.assertTrue(pe.has_scenario_evidence({"facts": {"verified cited component": .2}}))
        self.assertFalse(pe.has_scenario_evidence({"facts": {}}))
        self.assertFalse(pe.has_scenario_evidence({"facts": {"invalid component": 1.1}}))
        sec.segments.side_effect = lambda row, d: {"facts": {"verified": .2}} if row["symbol"] == "VALID" else None
        valid = company | {"symbol": "VALID"}
        tw = company | {"symbol": "2330.TW", "market": "TW"}
        selected = {"SYM": company, "VALID": valid, "2330.TW": tw}
        self.assertEqual(pe.scenario_candidates(selected, sec, NOW.date()),
                         ({"VALID": valid}, {"US": 1, "TW": 1}))

    def test_issuer_reported_single_segment_is_evidence_not_a_missing_ratio(self):
        accession = "0000000123-26-000001"
        row = dict(cik=123, accession=accession, name="Test",
                   url="https://www.sec.gov/Archives/edgar/data/123/000000012326000001/test.htm",
                   periodEnd="2025-12-31", filed="2026-02-15", parser=pe.SEGMENT_PARSER_VERSION,
                   facts={"single reportable segment; consolidated operating income 100 USD": 1.0},
                   reason="single-segment", metric="operating-income", riskFactors=[],
                   riskReason="risk-section-not-found")
        company = {"symbol": "TEST", "market": "US", "baseline": {"annualEnd": "2025-12-31"}}
        with TemporaryDirectory() as folder:
            receipt = Path(folder) / "segments.json"
            receipt.write_text(json.dumps({"version": 1, "rows": {"TEST": row}}))
            sec = pe.SecSegments(receipt)
            self.assertTrue(pe.has_scenario_evidence(sec.segments(company, NOW.date())))
            self.assertFalse(pe.has_scenario_evidence(sec.segments(company | {"symbol": "OTHER"}, NOW.date())))

    def test_segment_builder_prioritizes_absent_and_fiscal_outdated_before_seeding_current(self):
        row = {"filed": "2026-04-01", "periodEnd": "2025-12-31", "parser": 3}
        company = {"baseline": {"annualEnd": "2025-12-31"}}
        last_year = {"baseline": {"annualEnd": "2024-12-31"}}
        with patch.object(pe, "valid_segment_row", side_effect=lambda data: isinstance(data, dict)), \
             patch.object(pe, "usable_segment_facts", return_value={"component": .4}):
            rows = {"OLD": row, "CURRENT": row}
            selected = {"CURRENT": company, "OLD": last_year, "MISSING": company}
            self.assertEqual(sorted(selected, key=lambda s: us.refresh_priority(s, selected[s], rows)),
                             ["MISSING", "OLD", "CURRENT"])
