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
