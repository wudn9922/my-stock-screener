"""Yahoo dividends become the same restoration factors as the chart's dividendView.ts."""
import unittest
from datetime import date
from unittest.mock import patch

import pandas as pd

from breakout_alert import market_data_provider as provider


class DividendStepsTest(unittest.TestCase):
    index = pd.to_datetime(["2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01"])

    def frame(self, dividends):
        return pd.DataFrame({"Close": [80.0, float("nan"), 79.0, 78.0], "Dividends": dividends}, index=self.index)

    def test_factor_uses_the_last_known_close_before_the_ex_date(self):
        self.assertEqual(provider.dividend_steps(self.frame([0, 0, 0.8, 0])), [(date(2026, 11, 30), 1 - 0.8 / 80)])
        self.assertEqual(provider.dividend_steps(self.frame([0, 0, 0, 0])), [])

    def test_unreadable_symbols_are_left_out(self):
        frames = {"KO": self.frame([0, 0, 0.8, 0]), "XX": None}
        with (patch.object(provider.yf, "download", return_value=self.frame([0, 0, 0, 0])) as download,
              patch.object(provider, "extract_yfinance_ticker", side_effect=lambda _data, ticker: frames[ticker])):
            found = provider.MarketDataProvider().get_dividend_steps(["KO", "XX"], date(2026, 11, 27))
        self.assertEqual(list(found), ["KO"])
        self.assertEqual(download.call_args.kwargs["start"], "2026-11-17")
        self.assertFalse(download.call_args.kwargs["auto_adjust"])


if __name__ == "__main__":
    unittest.main()
