"""clean_ohlcv_dataframe: weekend placeholder bars are dropped (Yahoo served a Sunday bar on 2026-09-20)."""
import os
import unittest

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

from screener_common import clean_ohlcv_dataframe


def frame(dates):
    n = len(dates)
    return pd.DataFrame(
        {"Open": [10.0] * n, "High": [11.0] * n, "Low": [9.0] * n, "Close": [10.5] * n, "Volume": [1000.0] * n},
        index=pd.to_datetime(dates),
    )


class CleanOhlcvWeekendTest(unittest.TestCase):
    def test_weekend_bars_are_dropped_and_weekdays_kept(self):
        # 2026-09-18 Fri, 09-19 Sat, 09-20 Sun, 09-21 Mon
        cleaned = clean_ohlcv_dataframe(frame(["2026-09-18", "2026-09-19", "2026-09-20", "2026-09-21"]))
        self.assertEqual([d.strftime("%Y-%m-%d") for d in cleaned.index], ["2026-09-18", "2026-09-21"])

    def test_timezone_aware_index_keeps_its_local_dates(self):
        data = frame(["2026-09-18", "2026-09-20", "2026-09-21"])
        data.index = data.index.tz_localize("Asia/Taipei")
        cleaned = clean_ohlcv_dataframe(data)
        self.assertEqual([d.strftime("%Y-%m-%d") for d in cleaned.index], ["2026-09-18", "2026-09-21"])

    def test_only_weekend_bars_gives_an_empty_frame(self):
        self.assertTrue(clean_ohlcv_dataframe(frame(["2026-09-19", "2026-09-20"])).empty)


if __name__ == "__main__":
    unittest.main()
