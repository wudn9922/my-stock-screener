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
        queue.restore_reason(entry, target, ledger["SPAC"])
        self.assertEqual(entry["gaps"], {"predecessor": [target], "conflict": ["unrelated"]})
        self.assertFalse(queue.due(ledger, "SPAC", [target], day))
