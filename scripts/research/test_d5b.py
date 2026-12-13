"""Run from scripts/research with python -m unittest test_d5b."""

import unittest
import numpy as np
import pandas as pd
from scipy.stats import rankdata

from d5b_panel import panel_events, scale, monthly, surprises, residual_momentum
from d5b_stats import holm, regression, backtest, split


class FactorTests(unittest.TestCase):
    def test_event_day_expiry_and_missing_report(self):
        dates = pd.bdate_range("2025-01-03", periods=330).strftime("%Y-%m-%d")
        c = pd.DataFrame(index=dates, columns=["A"])
        data = panel_events(
            [
                ("A", "2025-01-03", "REV", 4.0),
                ("A", "2025-01-03", "shares", 10.0),
                ("A", "2025-01-03", "GP", 1.0),
                ("A", "2025-01-08", "GP", np.nan),
            ],
            c,
        )
        self.assertTrue(np.isnan(data["REV"].iloc[0, 0]))
        self.assertEqual(data["REV"].iloc[25, 0], 4.0)
        self.assertTrue(np.isnan(data["REV"].iloc[26, 0]))
        self.assertEqual(data["GP"].loc["2025-01-08", "A"], 1.0)
        self.assertTrue(np.isnan(data["GP"].loc["2025-01-09", "A"]))
        self.assertEqual(data["shares"].loc["2025-07-02", "A"], 10.0)
        self.assertTrue(np.isnan(data["shares"].loc["2025-07-03", "A"]))

    def test_publication_and_scale(self):
        rows = [
            dict(month=f"2025-{k:02d}", reported=True, revenue=k, priorYearRevenue=1)
            for k in range(6, 13)
        ]
        self.assertEqual(list(monthly(rows))[0][0], "2026-01-10")
        rows[3]["reported"] = False
        self.assertEqual(list(monthly(rows)), [])
        self.assertAlmostEqual(
            surprises(list(range(8)), 30, 6), 30 / np.std(range(8), ddof=1)
        )
        self.assertTrue(np.isnan(surprises([1] * 8, 4, 6)))
        self.assertEqual(
            scale("2021-03-01", [("2021-02-01", 5), ("2024-01-01", 10)]), 10
        )

    def test_lagged_model(self):
        rng = np.random.default_rng(27)
        r = rng.normal(size=(500, 2))
        x = np.column_stack((np.ones(500), rng.normal(size=(500, 3))))
        result = residual_momentum(r, x)
        self.assertTrue(np.isfinite(result[-1]).all())
        r[-21:] = 10**5
        x[-21:, 1:] *= 2
        np.testing.assert_allclose(result, residual_momentum(r, x), equal_nan=True)

    def test_regression_and_holm(self):
        rng = np.random.default_rng(20)
        x, rs, y = rng.normal(size=(3, 120))
        _, partial, beta = regression(x, rs, y)
        z = rankdata(x)
        z = (z - z.mean()) / z.std()
        base = np.column_stack((np.ones(len(y)), rankdata(rs)))
        resid = np.eye(len(y)) - base @ np.linalg.pinv(base)
        self.assertAlmostEqual(
            partial, np.corrcoef(resid @ z, resid @ rankdata(y))[0, 1]
        )
        self.assertAlmostEqual(
            beta, np.linalg.lstsq(np.column_stack((base, z)), y, rcond=None)[0][-1]
        )
        np.testing.assert_allclose(
            holm([0.08, 0.02, 0.005, 0.021]), [0.08, 0.06, 0.02, 0.06]
        )

    def test_holding_and_limit(self):
        x = np.tile(np.arange(100, dtype=float), (43, 1))
        data = dict(
            scores={"RS": x},
            dates=np.arange(43),
            b=np.ones(43),
            c=np.ones_like(x),
            buy=x >= 0,
            sell=x >= 0,
            clean=x >= 0,
        )
        result = backtest(data, "RS", False)
        self.assertAlmostEqual(result[0], 100 * ((1 - 0.0005) / (1 + 0.0005) - 1))
        self.assertAlmostEqual(result[1], 0.0)
        data["sell"][-1, 99] = False
        self.assertGreater(backtest(data, "RS", False)[3], 9)
        data["clean"][8, 95] = False
        self.assertGreater(
            backtest(data, "RS", False, neutral=True)[0], backtest(data, "RS", False)[0]
        )
        self.assertEqual(
            split(x[0], np.arange(100), 10)[-1].tolist(), list(range(90, 100))
        )


if __name__ == "__main__":
    unittest.main()
