import unittest

import pandas as pd

from scripts.index_day_return import checked_index_tail_return


class IndexDayReturnTests(unittest.TestCase):
    def setUp(self):
        self.friday = {"Open": 6076.77, "High": 6076.77, "Low": 5956.32, "Close": 6075.43}
        self.monday = {"Open": 6076.96, "High": 6109.42, "Low": 6073.12, "Close": 6075.1499}

    def return_from(self, previous, current, symbol="^STOXX50E"):
        frame = pd.DataFrame([previous, current], index=pd.to_datetime(["2026-12-11", "2026-12-14"]))
        return checked_index_tail_return(symbol, frame, frame["Close"])

    def test_very_small_loss_is_not_a_duplicate(self):
        value, issue = self.return_from(self.friday, self.monday)
        self.assertIsNone(issue)
        self.assertAlmostEqual(value, -0.004610, places=5)

    def test_evidence_of_copied_candle_is_distinct_from_an_equal_close(self):
        self.assertEqual(self.return_from(self.friday, self.friday, "^BSESN"), (None, "repeated-candle"))
        self.assertEqual(self.return_from(self.friday, self.monday | {"Close": self.friday["Close"]}), (0, None))
        self.assertEqual(self.return_from(self.friday | {"Volume": 0}, self.friday | {"Volume": 1000}), (0, None))
        self.assertEqual(self.return_from(self.friday, self.friday, "^GSPC"), (0, None))


if __name__ == "__main__":
    unittest.main()
