"""Scheduled data defaults must follow the exchange clock, not CI's UTC date."""

from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import _test_paths  # noqa: F401
import pandas as pd

import build_research
import build_sec_radar
import build_world_assets
import tpex_otc
from universe_cache import iso_now


AFTER_TAIPEI_MIDNIGHT = datetime(2026, 12, 31, 16, 5, tzinfo=timezone.utc)


def now(zone):
    return AFTER_TAIPEI_MIDNIGHT.astimezone(zone)


class MarketClockDefaultsTest(unittest.TestCase):
    def test_tpex_uses_taipei_month_and_handles_aware_instant_with_naive_close(self):
        with patch.object(tpex_otc, "datetime") as clock:
            clock.now.side_effect = now
            self.assertEqual(tpex_otc.plan_tpex_months(pd.DataFrame(), bootstrap_months=1), [(2027, 1)])
        close = pd.DataFrame({"Close": [300.0]}, index=pd.to_datetime(["2026-12-21"]))
        with patch.object(tpex_otc, "get_tpex_otc_full_history", return_value=close):
            # 1 January in Taipei, so 21 December is 11 calendar days old.
            self.assertTrue(tpex_otc.get_tpex_otc_history(AFTER_TAIPEI_MIDNIGHT).empty)
            self.assertFalse(tpex_otc.get_tpex_otc_history(datetime(2026, 12, 31)).empty)

    def test_world_ytd_changes_calendar_year_at_taipei_midnight(self):
        points = [["2025-12-31", 80], ["2026-12-30", 100]]
        with patch.object(build_world_assets, "datetime") as clock:
            clock.now.side_effect = now
            self.assertIsNone(build_world_assets.changes(points, "daily")["ytd"])
        self.assertEqual(build_world_assets.changes(points, "daily", today=date(2026, 12, 31))["ytd"], 25)

    def test_research_and_sec_cli_use_separate_market_dates_and_accept_override(self):
        for module, argv, receiver, expected in (
            (build_research, ["research", "alerts"], "alerts", date(2027, 1, 1)),
            (build_sec_radar, ["sec-radar"], "build", date(2026, 12, 31)),
        ):
            with self.subTest(module=module.__name__), patch.object(module, "datetime") as clock, \
                    patch.object(module, receiver) as cli_entry:
                clock.now.side_effect = now
                with patch("sys.argv", argv):
                    module.main()
                self.assertEqual(cli_entry.call_args.args[0].as_of, expected)
                with patch("sys.argv", [*argv, "--as-of", "2026-12-30"]):
                    module.main()
                self.assertEqual(cli_entry.call_args.args[0].as_of, date(2026, 12, 30))

    def test_universe_freshness_timestamp_is_unambiguously_utc(self):
        self.assertEqual(iso_now(AFTER_TAIPEI_MIDNIGHT), "2026-12-31T16:05:00+00:00")
        self.assertEqual(iso_now(now(ZoneInfo("Asia/Taipei"))), "2026-12-31T16:05:00+00:00")
        self.assertEqual(iso_now(datetime(2026, 12, 31, 16, 5)), "2026-12-31T16:05:00+00:00")
        self.assertIsNotNone(datetime.fromisoformat(iso_now()).utcoffset())
