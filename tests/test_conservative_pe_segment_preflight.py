from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import build_us_segments as us
from scripts import conservative_pe_quantitative as quantitative
from test_conservative_pe_ai import BASELINE, NEWS, PUBLIC


NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


class SegmentPreflightTest(unittest.TestCase):
    def test_taiwan_without_sec_segments_can_publish_and_rejoin_a_due_queue(self):
        company = PUBLIC | {"symbol": "2330.TW", "market": "TW", "baseline": BASELINE | {
            "currency": "TWD", "shareBasis": "tw-restated"}}
        providers, sec = Mock(), Mock()
        providers.extra_only = False
        sec.segments.return_value = None
        state, persist = pe.empty_budget(NOW), Mock()
        raw = json.dumps(dict(concern="風險", evidence="僅有標題，未量化。",
                              affectedEarningsRatio=.8, confidence="high",
                              news=[{k: NEWS[0][k] for k in ("url", "date")}],
                              segmentEvidence=None, riskEvidence=None, quantitativeEvidence=[]))
        providers.analyze.side_effect = lambda _, news, filing: pe.validate_answer(raw, news, filing)
        with TemporaryDirectory() as folder, patch.object(pe, "evidence_for",
                return_value=(company, quantitative.EvidenceNews(NEWS), None)):
            output = Path(folder)
            selected = {company["symbol"]: company}
            self.assertEqual(pe.plan_reports(selected, state, 1, output, NOW, sec=sec), [company])
            counts = pe.refresh_reports([company], output, state, Mock(), sec, providers, persist, current=lambda: NOW)
            self.assertEqual((counts["written"], counts["unquantified"]), (1, 1))
            result = json.loads((output / "2330.TW.json").read_text())
            self.assertIsNone(result["affectedEarningsRatio"])
            self.assertIsNone(result["scenarioEps"])
            self.assertEqual(result["concern"], "風險")
            self.assertFalse(pe.plan_reports(selected, state, 1, output, NOW, sec=sec))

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
            verified = quantitative.prompt_facts([], sec.segments(company, NOW.date()))
            self.assertEqual([(row["kind"], row["cap"], row["number"]) for row in verified], [("segment", 1, "100")])
            self.assertEqual(quantitative.prompt_facts([], sec.segments(company | {"symbol": "OTHER"}, NOW.date())), [])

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
