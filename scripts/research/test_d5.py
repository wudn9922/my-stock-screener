"""Run from this directory with python -m unittest test_d5."""

import unittest

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from composite_score import ci, groups, nw, rank_ic, walk
from d5_panel import asof, features


class BacktestTest(unittest.TestCase):
    def test_disclosure(self):
        events = pd.DataFrame(
            [("A", "20250103", "rev", 7.0), ("A", "20250107", "rev", np.nan)],
            columns=["symbol", "date", "field", "value"],
        )
        days = ["2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08"]
        rev = next(asof(events, days, ["A"]))
        np.testing.assert_allclose(rev.A, [np.nan, 7, 7, np.nan])

    def test_execution_and_no_future_ranking(self):
        days = pd.bdate_range("2024-01-01", periods=275).strftime("%Y-%m-%d")
        names = list("ABCDEFGHIJ")
        b = pd.Series(100.0, index=days)
        c = pd.DataFrame(100.0, index=days, columns=names)
        v = c.copy()
        events = pd.DataFrame(
            [("A", "2024-01-03", field, 1.0) for field in ("eps", "rev", "industry")],
            columns=["symbol", "date", "field", "value"],
        )
        original, _ = features(b, c, c, c, v, events, True)
        c.iloc[254:256, :3] = [[102, 110, 100], [104, 111, 90]]
        b.iloc[255] = 101
        scores, out = features(b, c, c, c, v, events, True)
        for name in scores:
            pd.testing.assert_frame_equal(
                scores[name].iloc[:254], original[name].iloc[:254]
            )
        self.assertAlmostEqual(out[1].iloc[253, 0], 100 * (104 / 102 - 1.01))
        self.assertTrue(out[1].iloc[253, 1:3].isna().all())
        self.assertTrue(out[20].iloc[-21:].isna().all(axis=None))

    def test_walk_purges_boundary(self):
        dates = pd.bdate_range("2024-10-01", "2026-01-09").strftime("%Y-%m-%d")
        ranks = pd.DataFrame(np.tile(np.arange(10), (len(dates), 1)), index=dates)
        y = ranks.copy()
        y.iloc[np.flatnonzero(dates < "2025")[-21:]] *= -1
        test, fits = walk({"Astra": ranks, "RS": -ranks}, {20: y})
        self.assertEqual(fits[0][2], dates[dates < "2025"][-22])
        self.assertEqual(fits[0][3], 1.0)
        self.assertEqual(test.index[0], "2025-01-01")

    def test_inference(self):
        x = np.arange(20, dtype=float)
        x[2] = 1
        y = x**2 % 13
        self.assertAlmostEqual(rank_ic(x, y), spearmanr(x, y).statistic)
        self.assertEqual(groups(x)[-1].tolist(), [18, 19])
        self.assertEqual(ci(pd.Series([2.0] * 50), 5), "[2.000, 2.000]")
        # Direct Bartlett covariance quadratic form.
        kernel = np.maximum(
            0, 1 - np.abs(np.subtract.outer(np.arange(20), np.arange(20))) / 6
        )
        u = x - x.mean()
        self.assertAlmostEqual(
            nw(pd.Series(x), 5)[-1], x.sum() / np.sqrt(u @ kernel @ u)
        )


if __name__ == "__main__":
    unittest.main()
