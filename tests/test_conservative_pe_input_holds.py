"""Read-only fixture replay: short news/name deferral before provider calls."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import yaml

from scripts import conservative_pe_input_holds as cooldown
from scripts import scheduled_workflow_guard as guard
from test_conservative_pe_ai import NOW, PUBLIC, m, response


class EvidenceBackoff(unittest.TestCase):
    @patch("scripts.conservative_pe_quantitative.newest_quarters", return_value=False)  # the symbols have real statements
    def test_missing_name_empty_rss_and_bad_feed_are_separate(self, _):
        current = NOW
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            holds = cooldown.InputHolds(path, current.date())
            sec, session = Mock(), Mock()
            sec.segments.return_value = None
            sec.row.return_value = None
            sec.company_name.side_effect = m.Invalid("No verified issuer name")
            company = PUBLIC | {"symbol": "CBZ", "companyName": None}
            with self.assertRaises(m.MissingCompanyName):
                m.public_evidence_with_hold(company, session, sec, current, holds)
            session.get.assert_not_called()
            sec.company_name.side_effect = None
            sec.company_name.return_value = "Test Name"
            for symbol in ("CCZ", "CMTV", "FNLC", "SSD", "YORW"):
                session.get.return_value = response()
                session.get.return_value.content = b"<rss><channel/></rss>"
                with self.assertRaises(m.NoEvidence):
                    m.public_evidence_with_hold(PUBLIC | {"symbol": symbol}, session, sec, current, holds)
            session.get.return_value.content = b"<html>corrupt upstream data</html>"
            with self.assertRaises(m.Invalid):
                m.public_evidence_with_hold(PUBLIC | {"symbol": "OTHER"}, session, sec, current, holds)
            same = cooldown.InputHolds(path, current.date())
            self.assertIsNone(same.active(PUBLIC | {"symbol": "OTHER"}, current.date(), sec))
            self.assertEqual(same.active(company, current.date(), sec), ("missing-name", current.date() + timedelta(days=3)))
            self.assertIsNone(same.active(company | {"companyName": "CBIZ"}, current.date(), sec))
            sec.row.return_value = {"name": "CBIZ, Inc."}
            self.assertIsNone(same.active(company, current.date(), sec))
            sec.row.return_value = None
            for symbol in ("CCZ", "CMTV", "FNLC", "SSD", "YORW"):
                self.assertTrue(same.active(PUBLIC | {"symbol": symbol}, current.date(), sec))
                self.assertIsNone(same.active(PUBLIC | {"symbol": symbol}, current.date() + timedelta(days=3), sec))
            sec.segments.return_value = {"facts": {"audited segment": .2}, "riskFactors": ["audited risk"]}
            self.assertIsNone(same.active(PUBLIC | {"symbol": "CCZ"}, current.date(), sec))

    def test_probe_or_offline_not_enabled_never_creates_a_cache(self):
        with patch.dict("os.environ", {}, clear=True):
            holds = m.load_input_holds(NOW)
        holds.remember("TEST", "empty-public-evidence", NOW.date())
        self.assertIsNone(holds.path)
        self.assertEqual(holds.rows, {})

    def test_cache_is_shared_only_between_live_job_paths_without_a_free_fill_schedule(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        for workflow, job in (("conservative-pe-ai.yml", "refresh"), ("conservative-pe-free-fill.yml", "fill")):
            with self.subTest(workflow=workflow):
                doc = yaml.safe_load((workflows / workflow).read_text())
                steps = doc["jobs"][job]["steps"]
                by_name = {s.get("name"): s for s in steps}
                stored = (by_name["Restore public evidence cooldown"], by_name["Save public evidence cooldown"])
                for _step in stored:
                    self.assertEqual(_step["with"]["path"], ".cache/conservative-pe-input-holds.json")
                    self.assertIn("mode", _step["if"])
                self.assertEqual(stored[0]["with"]["key"], stored[1]["with"]["key"])
                if job == "fill":
                    # #915 retired the native hourly cron. Owner dispatches,
                    # including `delivery` deduplicated by the 37-minute slot,
                    # are the only free-fill runs that read or write the cache.
                    self.assertNotIn("schedule", doc[True])
                    self.assertEqual(guard.DISPATCH_ONLY_SLOTS["conservative-pe-free-fill.yml"], ("37 * * * *",))
                    for _step in stored:
                        self.assertIn("(inputs.mode || 'fill') == 'fill'", _step["if"])
                    fill = by_name["Compare or fill on the free routes"]
                    self.assertEqual(fill["env"]["PE_INPUT_HOLDS"], "${{ (inputs.mode || 'fill') == 'fill' && '1' || '0' }}")


if __name__ == "__main__":
    unittest.main()
