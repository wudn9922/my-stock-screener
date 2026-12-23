"""A baseline frozen while its list was off must not be alerted as today's breakout."""
import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from breakout_alert.breakout_engine import BreakoutEngine
from breakout_alert.list_notifications import filter_ma_configs, parse_settings, v2_ma_configs
from breakout_alert.market_clock import is_state_stale

OWNER = "U" + "1" * 32


class Store:
    def __init__(self):
        self.rows = {}

    def get_states_for_stock(self, group_id, ticker):
        row = self.rows.get((group_id, ticker))
        return [dict(row)] if row else []

    def upsert_alert_state(self, **state):
        self.rows[(state["group_id"], state["ticker"])] = state


class Notifier:
    def __init__(self):
        self.sent = []

    def send_breakout(self, **alert):
        self.sent.append(alert["direction"])
        return True


class StaleStateTests(unittest.TestCase):
    def test_only_a_whole_missed_session_makes_a_baseline_stale(self):
        for market, saved, session, expected in (
            ("TW", "2026-12-22", "2026-12-22", False),  # outage within the session
            ("TW", "2026-12-21", "2026-12-22", False),  # overnight
            ("TW", "2026-12-18", "2026-12-21", False),  # weekend
            ("TW", "2026-12-17", "2026-12-21", True),
            ("TW", "2026-02-11", "2026-02-23", False),  # Lunar New Year closure
            ("US", "2026-12-24", "2026-12-28", False),  # Christmas and a weekend
            ("US", "2026-12-23", "2026-12-28", True),
            ("US", "2026-11-02", "2026-12-22", True),
        ):
            with self.subTest(market=market, saved=saved, session=session):
                self.assertEqual(is_state_stale(market, session, {"metadata": {"session_date": saved}}), expected)

    def test_old_rows_use_the_market_local_check_time_and_undated_rows_keep_today_behaviour(self):
        # 20:30 UTC on the 18th is still Friday in New York and Saturday in Taipei.
        checked = {"last_checked_at": "2026-12-18T20:30:00+00:00", "metadata": {}}
        self.assertFalse(is_state_stale("US", "2026-12-21", checked))
        self.assertTrue(is_state_stale("US", "2026-12-22", checked))
        for state in (None, {}, {"metadata": None}, {"last_checked_at": "bad"}, {"metadata": {"session_date": 3}}):
            with self.subTest(state=state), redirect_stdout(io.StringIO()):
                self.assertFalse(is_state_stale("TW", "2026-12-22", state))
        old = {"metadata": {"session_date": "2026-01-05"}}
        with redirect_stdout(io.StringIO()):
            self.assertFalse(is_state_stale("JP", "2026-12-22", old))
            self.assertFalse(is_state_stale("TW", "2026-12-20", old))  # not a session: no guess

    def test_the_stocks_own_last_session_covers_unscheduled_closures_and_short_halts(self):
        state = {"metadata": {"session_date": "2026-12-17"}}
        self.assertTrue(is_state_stale("TW", "2026-12-21", state, "2026-12-18"))
        self.assertFalse(is_state_stale("TW", "2026-12-21", state, "2026-12-17"))
        self.assertTrue(is_state_stale("TW", "2026-12-21", {"metadata": {"session_date": "2026-11-02"}}, "2026-12-17"))


class MutedListTests(unittest.TestCase):
    def setUp(self):
        self.store, self.notifier = Store(), Notifier()
        self.engine = BreakoutEngine(self.store, self.notifier)

    def step(self, configs, day, price, own_previous=None):
        analysis = SimpleNamespace(
            ma_values={"20": 100.0}, volume_ratio=1.0, volume_source=None, volume_cutoff_minute=None,
            current_cumulative_volume=None, previous_cumulative_volume=None,
            current_session_date=day, previous_session_date=own_previous)
        quote = SimpleNamespace(price=price, source="fixture", display_name="", quoted_at="")
        decision = SimpleNamespace(session_type="regular", session_date=day, slot_key="k", interval_minutes=5)
        actions = []
        for config in configs:
            with redirect_stdout(io.StringIO()):
                actions += [r.action for r in self.engine.process_config(
                    config=config, quote=quote, analysis=analysis, decision=decision)]
        return actions

    def v1(self, on):
        config = {"ticker": "2330.TW", "group_id": "tw_g1", "raw_group_id": "tw_g1", "group_name": "g",
                  "market": "TW", "ma_list": [20]}
        return filter_ma_configs([config], parse_settings(
            {"version": 1, "mode": "custom", "lists": {"group:tw_g1": {"ma": on, "drawing": False}}}))

    def v2(self, on):
        stocks = [{"id": 1, "ticker": "2330.TW", "group_id": "ungrouped", "line_user_id": OWNER, "ma1": 20}]
        return v2_ma_configs({"2330.TW"} if on else set(), stocks, OWNER, [], parse_settings(None))

    def test_reenabling_a_list_weeks_later_is_silent_and_then_alerts_new_breakouts(self):
        for path in (self.v1, self.v2):
            with self.subTest(path=path.__name__):
                self.setUp()
                self.assertEqual(self.step(path(True), "2026-11-02", 90), ["initialized"])
                self.assertEqual(self.step(path(False), "2026-11-10", 110), [])  # the real, muted breakout
                self.assertEqual(self.step(path(True), "2026-12-22", 113), ["initialized"])
                self.assertEqual(self.notifier.sent, [])
                self.assertEqual(self.step(path(True), "2026-12-22", 97), ["alert_sent"])
                self.assertEqual(self.step(path(True), "2026-12-23", 102), ["alert_sent"])
                self.assertEqual(self.notifier.sent, ["breakout_down", "breakout_up"])

    def test_breakout_after_ordinary_gaps_is_still_sent(self):
        for before, after, own_previous in (
            ("2026-12-22", "2026-12-22", "2026-12-21"),  # monitor down for hours today
            ("2026-12-21", "2026-12-22", "2026-12-21"),  # down since yesterday's session
            ("2026-12-18", "2026-12-21", None),          # weekend
            ("2026-12-17", "2026-12-21", "2026-12-17"),  # Friday had no trading for this stock
        ):
            with self.subTest(before=before, after=after):
                self.setUp()
                self.step(self.v1(True), before, 90)
                self.assertEqual(self.step(self.v1(True), after, 110, own_previous), ["alert_sent"])


if __name__ == "__main__":
    unittest.main()
