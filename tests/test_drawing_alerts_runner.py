"""Runner integration for Atlas drawing alerts.

The real price provider, market clock and market data provider import
yfinance / exchange_calendars and talk to the network, so they are replaced
with stub modules before breakout_alert.runner is imported and removed again
afterwards.
"""

import os
import sys
import types
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

STUBBED = (
    "breakout_alert.market_clock",
    "breakout_alert.price_provider",
    "breakout_alert.market_data_provider",
)
_saved_modules = {}
runner = None
drawing_alerts = None

NOW_TS = 1791504000


def setUpModule():
    global runner, drawing_alerts
    for name in STUBBED + ("breakout_alert.runner", "breakout_alert.breakout_engine"):
        _saved_modules[name] = sys.modules.pop(name, None)
    clock = types.ModuleType("breakout_alert.market_clock")
    clock.get_market_decisions = lambda now=None: {}
    clock.completed_market_sessions = lambda now=None, **_options: {"TW": "2026-10-08", "US": "2026-10-08"}
    clock.is_state_stale = lambda *_args: False
    price = types.ModuleType("breakout_alert.price_provider")
    price.PriceProvider = object
    market_data = types.ModuleType("breakout_alert.market_data_provider")
    market_data.MarketDataProvider = object
    sys.modules["breakout_alert.market_clock"] = clock
    sys.modules["breakout_alert.price_provider"] = price
    sys.modules["breakout_alert.market_data_provider"] = market_data
    import breakout_alert.runner as runner_module
    import breakout_alert.drawing_alerts as drawing_module
    runner = runner_module
    drawing_alerts = drawing_module


def tearDownModule():
    for name in STUBBED + ("breakout_alert.runner", "breakout_alert.breakout_engine"):
        sys.modules.pop(name, None)
        if _saved_modules.get(name) is not None:
            sys.modules[name] = _saved_modules[name]


def decision(market, should_run=True):
    return SimpleNamespace(
        market=market,
        session_type="regular" if should_run else "closed",
        should_run=should_run,
        reason="test",
        session_date="2026-10-09",
    )


def horizontal(symbol, drawing_id, price):
    return {
        "id": drawing_id, "symbol": symbol, "type": "horizontal", "visible": True,
        "points": [{"time": NOW_TS, "logical": 1, "price": price, "timeframe": "1D"}],
        "scope": {"timeframes": ["1D"]}, "style": {},
    }


class World:
    """Shared fakes for one runner.main() call."""

    def __init__(self, configs, drawing_rows):
        self.configs = configs
        self.drawing_rows = drawing_rows
        self.drawings_error = None
        self.quote_calls = []
        self.quote_error_with_drawings = False
        self.analytics_calls = []
        self.engine_calls = []
        self.pruned_drawing_states = []
        self.state_rows = {}
        self.messages = []
        self.closed = []
        from breakout_alert.list_notifications import DEFAULT_SETTINGS
        self.notification_settings = DEFAULT_SETTINGS
        world = self

        class Store:
            user_stocks = ()
            watchlist_rows = ()

            def get_list_notification_settings(self):
                return world.notification_settings

            def get_monitor_configs(self, notification_settings=None):
                return list(world.configs)

            def prune_orphan_states(self, configs):
                return 0

            def get_atlas_drawings(self):
                if world.drawings_error:
                    raise world.drawings_error
                return world.drawing_rows

            def prune_drawing_states(self, valid):
                world.pruned_drawing_states.append(set(valid))
                return 0

            def get_drawing_states(self):
                return list(world.state_rows.values())

            def get_drawing_state_fallback(self):
                return None

            def upsert_drawing_states(self, payloads):
                for payload in payloads:
                    world.state_rows[payload["ticker"]] = payload

            def save_drawing_state_fallback(self, state):
                raise AssertionError("fallback not expected")

            def close(self):
                world.closed.append("store")

        class Prices:
            def get_due_quotes(self, configs, decisions):
                tickers = [c["ticker"] for c in configs]
                world.quote_calls.append(tickers)
                ma_tickers = {c["ticker"] for c in world.configs}
                if world.quote_error_with_drawings and set(tickers) - ma_tickers:
                    raise RuntimeError("quote batch exploded")
                return {
                    t: SimpleNamespace(price=100.0, display_name="", source="test")
                    for t in tickers
                }

            def close(self):
                world.closed.append("prices")

        class MarketData:
            def build_analytics(self, configs, quotes, decisions):
                world.analytics_calls.append([c["ticker"] for c in configs])
                return {c["ticker"]: object() for c in configs}

        class Engine:
            def __init__(self, store, notifier, volume_reader):
                pass

            def process_all(self, *, monitor_configs, quotes, analytics, due_decisions):
                world.engine_calls.append([c["ticker"] for c in monitor_configs])
                return []

        class Notifier:
            def send_drawing_breakout(self, content):
                world.messages.append(content)
                return True

            def close(self):
                world.closed.append("notifier")

        self.patches = {
            "get_market_decisions": lambda now=None: {"TW": decision("TW"), "US": decision("US", False)},
            "SupabaseStore": Store,
            "PriceProvider": Prices,
            "MarketDataProvider": MarketData,
            "BreakoutEngine": Engine,
            "DiscordNotifier": Notifier,
        }


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.originals = {}

    def tearDown(self):
        for name, value in self.originals.items():
            setattr(runner, name, value)

    def patch(self, world):
        for name, value in world.patches.items():
            self.originals.setdefault(name, getattr(runner, name))
            setattr(runner, name, value)

    def patch_drawing(self, name, value):
        original = getattr(drawing_alerts, name)
        setattr(drawing_alerts, name, value)
        self.addCleanup(setattr, drawing_alerts, name, original)

    def ma_config(self, ticker="2330.TW", market="TW"):
        return {"ticker": ticker, "market": market, "group_id": "tw_g1", "group_name": "x", "ma_list": [20]}

    def test_denied_storage_skips_private_monitor_and_all_writes(self):
        from breakout_alert.account_permissions import CloudStorageDenied

        world = World([self.ma_config()], [])
        def denied(_store, notification_settings=None):
            raise CloudStorageDenied("not cloud-authorized")
        world.patches["SupabaseStore"].get_monitor_configs = denied
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [])
        self.assertEqual(world.analytics_calls, [])
        self.assertEqual(world.engine_calls, [])
        self.assertEqual(world.pruned_drawing_states, [])
        self.assertEqual(world.state_rows, {})
        self.assertEqual(world.messages, [])
        self.assertEqual(sorted(world.closed), ["notifier", "prices", "store"])

    def test_unverifiable_storage_grant_fails_the_run_instead_of_a_successful_skip(self):
        from breakout_alert.account_permissions import CloudStorageUnavailable

        world = World([self.ma_config()], [])
        def outage(_store, notification_settings=None):
            raise CloudStorageUnavailable("offline fixture")
        world.patches["SupabaseStore"].get_monitor_configs = outage
        self.patch(world)
        with self.assertRaises(CloudStorageUnavailable):
            runner.main()
        self.assertEqual((world.quote_calls, world.engine_calls, world.state_rows, world.messages), ([], [], {}, []))
        self.assertEqual(sorted(world.closed), ["notifier", "prices", "store"])

    def test_unreadable_list_settings_keep_index_alerts_and_touch_no_list_state(self):
        from breakout_alert.list_notifications import UNAVAILABLE_SETTINGS

        for index in (True, False):
            with self.subTest(index=index):
                stock = dict(self.ma_config(), raw_group_id="tw_g1")
                configs = [stock, dict(self.ma_config("^TWII"), group_id="admin_index")] if index else [stock]
                world = World(configs, [{"ticker": "2330.TW", "drawings": [horizontal("2330.TW", "a", 100)]}])
                world.notification_settings = UNAVAILABLE_SETTINGS
                store = world.patches["SupabaseStore"]
                # Lists enabled only by the settings are absent this round; they are not orphans.
                store.prune_orphan_states = lambda *_: self.fail("must not prune without settings")
                store.user_stocks = [{"ticker": "2330", "group_id": "tw_g1"}]
                self.patch(world)
                self.assertTrue(runner.main()["partial"])
                self.assertEqual(world.engine_calls, [["^TWII"]] if index else [])
                self.assertEqual((world.state_rows, world.messages), ({}, []))

    def test_drawing_engine_crash_does_not_break_ma_flow(self):
        world = World([self.ma_config()], [{"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "a", 100)]}])
        self.patch(world)

        class Exploding:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("boom")

        self.patch_drawing("DrawingAlertEngine", Exploding)
        runner.main()
        self.assertEqual(world.engine_calls, [["2330.TW"]])
        self.assertEqual(world.analytics_calls, [["2330.TW"]])
        self.assertEqual(world.quote_calls, [["2330.TW", "2317.TW"]])
        self.assertEqual(sorted(world.closed), ["notifier", "prices", "store"])

    def test_drawing_load_failure_keeps_ma_flow(self):
        world = World([self.ma_config()], [])
        world.drawings_error = RuntimeError("supabase down")
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [["2330.TW"]])
        self.assertEqual(world.engine_calls, [["2330.TW"]])
        self.assertEqual(world.pruned_drawing_states, [])

    def test_custom_list_settings_filter_ma_and_drawings_but_keep_pruning(self):
        from breakout_alert.list_notifications import parse_settings

        group_b = dict(self.ma_config("2317.TW"), group_id="tw_g2", raw_group_id="tw_g2")
        world = World(
            [dict(self.ma_config(), raw_group_id="tw_g1"), group_b],
            [
                {"ticker": "2330.TW", "drawings": [horizontal("2330.TW", "a", 100)]},
                {"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "b", 100)]},
            ],
        )
        world.notification_settings = parse_settings({"version": 1, "mode": "custom", "lists": {
            "group:tw_g1": {"ma": True, "drawing": False},
            "group:tw_g2": {"ma": False, "drawing": True},
        }})
        world.patches["SupabaseStore"].user_stocks = [
            {"ticker": "2330", "group_id": "tw_g1"}, {"ticker": "2317.TW", "group_id": "tw_g2"},
        ]
        self.patch(world)
        runner.main()
        self.assertEqual(world.engine_calls, [["2330.TW"]])
        self.assertEqual(sorted(world.state_rows), ["2317.TW"])
        # Baselines of disabled lists are not pruned.
        self.assertEqual(world.pruned_drawing_states, [{"2330.TW", "2317.TW"}])

    def test_ready_v2_suppresses_muted_stock_without_pruning_and_keeps_index(self):
        from breakout_alert.list_notifications import parse_ready_v2_settings

        world = World([self.ma_config(), self.ma_config("^TWII")],
                      [{"ticker": "2330.TW", "drawings": [horizontal("2330.TW", "mute", 100)]}])
        world.configs[1]["group_id"] = "admin_index"
        self.patch(world)
        store = world.patches["SupabaseStore"]
        store.user_id = "U" + "0" * 32
        store.user_stocks = [{"id": 1, "line_user_id": store.user_id, "ticker": "2330.TW",
                              "group_id": "tw_g1", "ma1": 20}]
        store.watchlist_rows_complete = True
        store.unified_notification_lists = parse_ready_v2_settings({
            "version": 2, "ready": True, "legacyUpdatedAt": "fixture-revision",
            "lists": {"group:tw_g1": {"ma": True, "drawing": True, "muted": ["2330"]}},
        }, "fixture-revision")

        def no_prune(*_):
            self.fail("V2 must not prune V1 MA state")

        store.prune_orphan_states = no_prune
        runner.main()
        self.assertEqual(world.engine_calls, [["^TWII"]])
        self.assertEqual(world.quote_calls, [["^TWII"]])
        self.assertEqual(world.pruned_drawing_states, [{"2330.TW"}])
        self.assertEqual(world.state_rows, {})
        self.assertEqual(world.messages, [])

    def test_unavailable_v2_membership_preserves_legacy_scope(self):
        world = World([self.ma_config()], [])
        self.patch(world)
        store = world.patches["SupabaseStore"]
        store.unified_notification_lists = {}  # A valid ready document, not missing.
        store.watchlist_rows_complete = False  # Source did not load, so it cannot be used.
        runner.main()
        self.assertEqual(world.engine_calls, [["2330.TW"]])
        self.assertEqual(world.quote_calls, [["2330.TW"]])
        self.assertEqual(world.messages, [])

    def test_only_drawings_still_runs(self):
        world = World([], [{"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "a", 100)]}])
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [["2317.TW"]])
        self.assertEqual(world.engine_calls, [])
        self.assertEqual(world.analytics_calls, [])
        self.assertIn("2317.TW", world.state_rows)
        self.assertEqual(world.pruned_drawing_states, [{"2317.TW"}])

    def test_combined_quote_failure_falls_back_to_ma_quotes(self):
        world = World([self.ma_config()], [{"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "a", 100)]}])
        world.quote_error_with_drawings = True
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [["2330.TW", "2317.TW"], ["2330.TW"]])
        self.assertEqual(world.engine_calls, [["2330.TW"]])
        self.assertEqual(world.state_rows, {})

    def test_markets_not_due_are_not_quoted(self):
        world = World([self.ma_config()], [{"ticker": "AAPL", "drawings": [horizontal("AAPL", "a", 100)]}])
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [["2330.TW"]])
        # Pruning uses every market's tickers, not just the due ones.
        self.assertEqual(world.pruned_drawing_states, [{"AAPL"}])

    def test_no_prune_without_drawing_rows(self):
        world = World([self.ma_config()], [])
        self.patch(world)
        runner.main()
        self.assertEqual(world.pruned_drawing_states, [])

    def test_disabled_switch(self):
        world = World([self.ma_config()], [{"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "a", 100)]}])
        self.patch(world)
        self.patch_drawing("DRAWING_ALERTS_ENABLED", False)
        runner.main()
        self.assertEqual(world.quote_calls, [["2330.TW"]])
        self.assertEqual(world.state_rows, {})
        self.assertEqual(world.pruned_drawing_states, [])

    def test_ma_failure_still_propagates_after_drawings_run(self):
        world = World([self.ma_config()], [{"ticker": "2317.TW", "drawings": [horizontal("2317.TW", "a", 100)]}])
        self.patch(world)

        class BrokenMarketData:
            def build_analytics(self, configs, quotes, decisions):
                raise RuntimeError("analytics down")

        runner.MarketDataProvider = BrokenMarketData
        with self.assertRaises(RuntimeError):
            runner.main()
        self.assertIn("2317.TW", world.state_rows)
        self.assertEqual(sorted(world.closed), ["notifier", "prices", "store"])

    def test_nothing_to_do_returns_early(self):
        world = World([], [])
        self.patch(world)
        runner.main()
        self.assertEqual(world.quote_calls, [])
        self.assertEqual(sorted(world.closed), ["notifier", "prices", "store"])


if __name__ == "__main__":
    unittest.main()
