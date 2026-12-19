"""Offline calendar checks for the exact completed session used by Atlas rule lists."""
from datetime import datetime
import os
import unittest
from unittest.mock import Mock, patch

from breakout_alert.list_notifications import (
    drawing_allowed_tickers, parse_ready_v2_settings, parse_settings, v2_allowed_tickers,
)
from breakout_alert.market_clock import completed_market_sessions, US_CALENDAR_NAME
from breakout_alert.supabase_store import SupabaseStore, rule_watchlist_snapshot

OWNER = "U" + "3" * 32
OTHER = "U" + "4" * 32
RULE_LIST = "60000000-0000-4000-8000-000000000006"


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

    def test_post_close_accepts_latest_previous_snapshot_without_lookahead(self):
        completed = completed_market_sessions(
            datetime.fromisoformat("2026-12-17T05:35:00+00:00"), ["TW"], include_rule_history=True)
        days = completed["TW"]
        self.assertEqual(days[:2], ("2026-12-17", "2026-12-16"))
        # V1's seven-day tolerance, anchored at the last completed session.
        self.assertEqual(days, ("2026-12-17", "2026-12-16", "2026-12-15", "2026-12-14", "2026-12-11", "2026-12-10"))
        self.assertNotIn("2026-12-13", days)  # Sunday is not charged as a missing session.
        previous = {"date": days[1], "members": [{"symbol": "2330.TW"}]}
        rows = [{"date": "2026-12-18", "members": [{"symbol": "2317.TW"}]}, previous]
        self.assertEqual(rule_watchlist_snapshot({"market": "TW", "history": rows}, completed), previous["members"])
        self.assertEqual(rule_watchlist_snapshot({"market": "TW", "history": [rows[0], previous, previous]}, completed), None)
        self.assertEqual(rule_watchlist_snapshot({"market": "TW", "history": [
            {"date": days[-1], "members": [{"symbol": "6488.TWO"}]}]}, completed), [{"symbol": "6488.TWO"}])
        for stale in ("2026-12-09", "2026-12-06"):  # eight or more days before the last completed session
            self.assertIsNone(rule_watchlist_snapshot({"market": "TW", "history": [
                {"date": stale, "members": [{"symbol": "6488.TWO"}]}]}, completed))

    def test_unknown_market_calendar_never_guesses_from_browser_date(self):
        stamp = datetime.fromisoformat("2026-12-17T01:30:00+00:00")
        with patch("breakout_alert.market_clock.get_exchange_calendar", side_effect=RuntimeError("fixture")) as source:
            self.assertEqual(completed_market_sessions(stamp, ["US"]), {})
            source.assert_called_once_with(US_CALENDAR_NAME)



class RuleListMonitorRunTests(unittest.TestCase):
    """The monitor never depends on the owner opening Atlas on the session day."""

    def setUp(self):
        self.store = SupabaseStore.__new__(SupabaseStore)
        self.store.user_id = OWNER
        self.store._request = Mock()
        enabled = patch.dict(os.environ, {"ATLAS_WATCHLIST_SYNC_ENABLED": "1"})
        enabled.start()
        self.addCleanup(enabled.stop)

    @staticmethod
    def row(history, owner=OWNER):
        return {"id": RULE_LIST, "line_user_id": owner, "definition": {
            "id": RULE_LIST, "name": "rules", "market": "TW", "kind": "rules",
            "monitorBreakouts": True, "maList": [20], "history": history}}

    def run_at(self, stamp, history):
        self.store.rule_session_dates = completed_market_sessions(
            datetime.fromisoformat(stamp), include_rule_history=True)
        self.store._request.return_value = [self.row(history)]
        tickers = [config["ticker"] for config in self.store.get_watchlist_monitor_configs()]
        return tickers, self.store.watchlists_loaded

    def test_post_close_confirmation_run_uses_last_opened_snapshot(self):
        # 14:00 Taipei on 2026-12-17: today's session has closed, but the owner
        # last opened Atlas on 12-16, so no snapshot is dated today.
        history = [{"date": "2026-12-15", "members": [{"symbol": "2317.TW"}]},
                   {"date": "2026-12-16", "members": [{"symbol": "2330.TW"}]}]
        self.assertEqual(self.run_at("2026-12-17T06:00:00+00:00", history), (["2330.TW"], True))
        # Same after the US close (next Taipei morning) and on the weekend.
        for stamp in ("2026-12-17T23:30:00+00:00", "2026-12-19T02:00:00+00:00"):
            with self.subTest(stamp=stamp):
                self.assertEqual(self.run_at(stamp, history), (["2330.TW"], True))

    def test_owner_not_opened_for_days_is_bounded_by_seven_calendar_days(self):
        stamp = "2026-12-17T06:00:00+00:00"  # last completed TW session: 12-17
        self.assertEqual(self.run_at(stamp, [{"date": "2026-12-10", "members": [{"symbol": "2330.TW"}]}]),
                         (["2330.TW"], True))
        for stale in ("2026-12-09", "2026-12-01"):
            with self.subTest(stale=stale):
                self.assertEqual(self.run_at(stamp, [{"date": stale, "members": [{"symbol": "2330.TW"}]}]),
                                 ([], False))

    def test_intraday_run_ignores_snapshot_newer_than_last_completed_session(self):
        history = [{"date": "2026-12-16", "members": [{"symbol": "2330.TW"}]},
                   {"date": "2026-12-17", "members": [{"symbol": "2454.TW"}]}]
        self.assertEqual(self.run_at("2026-12-17T03:00:00+00:00", history), (["2330.TW"], True))

    def test_v2_and_custom_drawing_lists_use_the_same_window_without_crossing_owner(self):
        sessions = completed_market_sessions(datetime.fromisoformat("2026-12-17T06:00:00+00:00"),
                                             include_rule_history=True)
        mine = self.row([{"date": "2026-12-16", "members": [{"symbol": "2330.TW"}]}])
        theirs = self.row([{"date": "2026-12-17", "members": [{"symbol": "2454.TW"}]}], owner=OTHER)
        flags = {"ma": True, "drawing": True, "muted": []}
        revision = "2026-12-17T01:00:00+00:00"
        lists = parse_ready_v2_settings({"version": 2, "ready": True, "legacyUpdatedAt": revision,
                                         "lists": {f"watchlist:{RULE_LIST}": flags}}, revision)
        self.assertEqual(v2_allowed_tickers(lists, [], [mine, theirs], sessions, owner=OWNER),
                         {"ma": {"2330.TW"}, "drawing": {"2330.TW"}})
        custom = parse_settings({"version": 1, "mode": "custom", "lists": {f"watchlist:{RULE_LIST}": {"ma": True, "drawing": True}}})
        self.assertEqual(drawing_allowed_tickers(custom, [], [mine], sessions), {"2330.TW"})


if __name__ == "__main__":
    unittest.main()
