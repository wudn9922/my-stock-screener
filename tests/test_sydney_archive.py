"""Offline ASX cash session tests: use the same XASX calendar as publication."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401
from scripts import kline_instruments as instruments
import universe_cache as cache
import universe_sources as sources


class SydneyArchiveTest(unittest.TestCase):
    def test_uses_sydney_cash_session_not_new_york(self):
        at = datetime.fromisoformat
        symbol = instruments.SYDNEY_INDEX
        self.assertEqual(instruments.session_market(symbol), "AU")
        self.assertEqual(instruments.bucket(symbol), "global")
        self.assertEqual(instruments.session_market("^N225"), "US")
        self.assertEqual(instruments.session_market("^TWII"), "TW")
        self.assertEqual(instruments.session_market(instruments.SHANGHAI_INDEX), "CN")
        self.assertFalse(cache.session_done("2026-12-18", "AU", at("2026-12-18T05:29:59+00:00")))
        self.assertTrue(cache.session_done("2026-12-18", "AU", at("2026-12-18T05:30:00+00:00")))
        natural_publish = at("2026-12-18T19:22:00+00:00")
        self.assertTrue(cache.session_done("2026-12-18", "AU", natural_publish))
        self.assertFalse(cache.session_done("2026-12-18", "US", natural_publish))
        self.assertEqual(
            sources.local_day(int(at("2026-12-17T23:00:00+00:00").timestamp()), "Australia/Sydney").isoformat(),
            "2026-12-18",
        )

    def test_scheduled_early_close_holiday_and_unavailable_calendar(self):
        at = datetime.fromisoformat
        for day in ("2026-12-24", "2026-12-31"):
            self.assertFalse(cache.session_done(day, "AU", at(day + "T03:39:59+00:00")))
            self.assertTrue(cache.session_done(day, "AU", at(day + "T03:40:00+00:00")))
        for day in ("2026-12-25", "2026-12-26", "2026-12-28"):
            self.assertFalse(cache.session_done(day, "AU", datetime(2026, 12, 31, tzinfo=timezone.utc)))
        self.assertFalse(cache.session_done("2026-12-18", "AU", at("2026-12-18T19:22:00")))
        with patch.object(instruments, "sydney_calendar", side_effect=ImportError):
            self.assertFalse(cache.session_done("2026-12-18", "AU", at("2026-12-18T19:22:00+00:00")))
