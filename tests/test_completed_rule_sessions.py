"""Offline calendar checks for the exact completed session used by Atlas rule lists."""
from datetime import datetime
import unittest
from unittest.mock import patch

from breakout_alert.market_clock import completed_market_sessions, US_CALENDAR_NAME


class CompletedRuleSessionTests(unittest.TestCase):
    def test_taiwan_before_and_after_close_uses_exchange_trading_day(self):
        for stamp, expected in (
            ("2026-12-17T01:30:00+00:00", "2026-12-16"),  # 09:30 Taipei
            ("2026-12-17T05:29:59+00:00", "2026-12-16"),
            ("2026-12-17T05:30:00+00:00", "2026-12-17"),
            ("2026-12-20T02:00:00+00:00", "2026-12-18"),  # Sunday
        ):
            with self.subTest(stamp=stamp):
                self.assertEqual(completed_market_sessions(datetime.fromisoformat(stamp), ["TW"]),
                                 {"TW": expected})

    def test_us_thanksgiving_and_early_close_follow_xnys(self):
        for stamp, expected in (
            ("2026-11-26T19:00:00+00:00", "2026-11-25"),  # Thanksgiving
            ("2026-11-27T17:59:59+00:00", "2026-11-25"),
            ("2026-11-27T18:00:00+00:00", "2026-11-27"),  # 13:00 NY early close
            ("2026-11-28T01:01:00+00:00", "2026-11-27"),  # next Taipei day, still US Fri
        ):
            with self.subTest(stamp=stamp):
                self.assertEqual(completed_market_sessions(datetime.fromisoformat(stamp), ["US"]),
                                 {"US": expected})

    def test_unknown_market_calendar_never_guesses_from_browser_date(self):
        stamp = datetime.fromisoformat("2026-12-17T01:30:00+00:00")
        with patch("breakout_alert.market_clock.get_exchange_calendar", side_effect=RuntimeError("fixture")) as source:
            self.assertEqual(completed_market_sessions(stamp, ["US"]), {})
            source.assert_called_once_with(US_CALENDAR_NAME)


if __name__ == "__main__":
    unittest.main()
