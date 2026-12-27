import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))
import filed_quarter_queue as queue


class RecheckWindow(unittest.TestCase):
    def test_unchanged_recent_work_yields_budget_but_new_end_takes_priority(self):
        day = date(2026, 12, 27)
        for legacy, wait in ((False, 14), (True, 90)):
            ledger = {}
            first = [["2020-09-30", "2021-03-31"]]
            self.assertTrue(queue.due(ledger, "ISSUER", first, day))
            queue.checked(ledger, "ISSUER", first, day, legacy)
            self.assertFalse(queue.due(ledger, "ISSUER", first, day + timedelta(days=wait - 1)))
            self.assertTrue(queue.due(ledger, "ISSUER", first, day + timedelta(days=wait)))
            self.assertTrue(queue.due(ledger, "ISSUER", [["new-neighbour"]], day))

    def test_preserve_original_filing_verdict_after_general_rotation(self):
        ledger = {}
        day = date(2026, 12, 27)
        target = "q:2017-09-30/2018-03-31"
        queue.checked(ledger, "SPAC", [target], day, True, reason="predecessor")
        entry = {"gaps": {"filing-list-pending": [target], "conflict": ["unrelated"]}}
        queue.restore_reason(entry, target, ledger["SPAC"], ["changed FY or date"])
        self.assertIn("filing-list-pending", entry["gaps"])
        self.assertTrue(queue.due(ledger, "SPAC", [target], day + timedelta(days=91)))
        queue.restore_reason(entry, target, ledger["SPAC"], [target])
        self.assertEqual(entry["gaps"], {"predecessor": [target], "conflict": ["unrelated"]})
        self.assertFalse(queue.due(ledger, "SPAC", [target], day))

    def test_unmapped_or_ineligible_old_holes_not_advertised_as_queued(self):
        old = "q:2015-09-30/2016-03-31"
        new = "q:2026-03-31/2026-09-30"
        mixed = "q:2024-06-30/2025-03-31"
        unrelated = "q:2022-03-31:epsBasic"
        entry = {"gaps": {"filing-list-pending": [old, new, mixed, unrelated], "year-recast": ["known"]}}
        queue.retire_ineligible(entry, [(("2024-06-30",), ("2025-03-31",))], "2025-01-01")
        self.assertEqual(entry["gaps"], {"filing-list-pending": [new, unrelated], "unproven": [old, mixed],
                                         "year-recast": ["known"]})
