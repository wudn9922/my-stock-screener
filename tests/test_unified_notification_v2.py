"""Phase-1 list alert contracts; every source is an isolated local fixture."""
import os
import unittest
from unittest.mock import patch

from breakout_alert.list_notifications import (
    drawing_allowed_tickers,
    filter_ma_configs,
    parse_ready_v2_settings,
    parse_settings,
    v2_allowed_tickers,
    v2_ma_configs,
)
from breakout_alert.supabase_store import SupabaseRequestError, SupabaseStore

OWNER = "U" + "0" * 32
MANUAL = "10000000-0000-4000-8000-000000000001"
RULES = "20000000-0000-4000-8000-000000000002"
ORPHAN_DRAWINGS = "30000000-0000-4000-8000-000000000003"
TW_COPY = "40000000-0000-4000-8000-000000000004"
US_COPY = "50000000-0000-4000-8000-000000000005"
TODAY = "2026-12-02"
REVISION = "2026-12-02T09:00:00+00:00"


def flags(ma, drawing, muted=()):
    return {"ma": ma, "drawing": drawing, "muted": list(muted)}


def v2(lists, **override):
    return {"version": 2, "ready": True, "legacyUpdatedAt": REVISION, "lists": lists, **override}


def watchlist(list_id, **definition):
    return {"id": list_id, "line_user_id": OWNER,
            "definition": {"id": list_id, "name": "test", "market": "US",
                           "maList": [20], "monitorBreakouts": False, **definition}}


def stock(id_, ticker, group_id, *periods):
    return {"id": id_, "ticker": ticker, "group_id": group_id, "line_user_id": OWNER,
            **{f"ma{i}": (periods + (0,) * 4)[i-1] for i in range(1, 5)}}


def config(ticker, group, market, *periods):
    return {"ticker": ticker, "group_id": group, "raw_group_id": group,
            "market": market, "ma_list": list(periods)}


class V2RulesTest(unittest.TestCase):
    def test_exact_session_dedup_mutes_no_defaults_and_index(self):
        rows = [
            watchlist(MANUAL, kind="manual", symbols=["aapl", "2330", "2330.TWO", "BRK.B", "NOSET"]),
            watchlist(RULES, kind="rules", market="US", history=[
                {"date": "2026-12-01", "members": [{"symbol": "OLD"}]},
                {"date": TODAY, "members": [{"symbol": "AAPL"}, {"symbol": "SAME"}, {"symbol": "2303.TW"}]},
                {"date": "2026-12-03", "members": [{"symbol": "FUTURE"}]},
            ]),
        ]
        lists = parse_ready_v2_settings(v2({
            f"watchlist:{MANUAL}": flags(True, True, ["AAPL", "2330.tw", "brk-b", "BRK.B"]),
            f"watchlist:{RULES}": flags(True, False),
            "group:us_g1": flags(True, True, ["AAPL"]),
        }), REVISION)
        stocks = [stock(1, "AAPL", "us_g1", 8), stock(2, "BRK.B", "ungrouped", 23),
                  stock(3, "2330.TWO", "ungrouped", 44), stock(4, "NOSET", "us_g1"),
                  stock(5, "SAME", "ungrouped", 32), stock(6, "FUTURE", "ungrouped", 55)]
        allowed = v2_allowed_tickers(lists, stocks, rows, {"TW": TODAY, "US": TODAY})
        self.assertEqual(allowed["ma"], {"AAPL", "2330.TWO", "NOSET", "SAME"})
        self.assertEqual(allowed["drawing"], {"2330.TWO", "NOSET"})
        self.assertNotIn("AAPL", v2_allowed_tickers(lists, stocks, rows, {"US": "2026-12-04"})["ma"])
        index = config("^TWII", "admin_index", "TW", 20)
        legacy = [config("AAPL", "us_g1", "US", 8),
                  config("AAPL", f"watchlist_{RULES}", "US", 20),
                  config("NOSET", "us_g1", "US", 20), index]
        picked = v2_ma_configs(allowed["ma"], stocks, OWNER, legacy, parse_settings(None))
        self.assertEqual([(c["ticker"], c["ma_list"]) for c in picked],
                         [("^TWII", [20]), ("2330.TWO", [44]), ("AAPL", [8]), ("SAME", [32])])
        self.assertIs(picked[0], index)
        self.assertEqual(picked[2]["group_id"], "us_g1")

    def test_completed_rules_do_not_cross_owner_even_with_the_same_list_key(self):
        lists = parse_ready_v2_settings(v2({f"watchlist:{RULES}": flags(True, True)}), REVISION)
        completed = {"date": TODAY, "members": [{"symbol": "AAPL"}]}
        future = {"date": "2026-12-03", "members": [{"symbol": "MSFT"}]}
        allowed_row = watchlist(RULES, kind="rules", history=[completed, future])
        another_owner = {**watchlist(RULES, kind="rules", history=[
            {"date": TODAY, "members": [{"symbol": "NVDA"}]},
        ]), "line_user_id": "U" + "9" * 32}
        result = v2_allowed_tickers(lists, [], [allowed_row, another_owner], {"US": TODAY}, owner=OWNER)
        self.assertEqual(result, {"ma": {"AAPL"}, "drawing": {"AAPL"}})
        after = v2_allowed_tickers(lists, [], [allowed_row], {"US": "2026-12-04"}, owner=OWNER)
        self.assertEqual(after, {"ma": set(), "drawing": set()})

    def test_version_readiness_and_canonical_rules(self):
        lists = {f"watchlist:{MANUAL.upper()}": flags(True, False, ["2330", "2330.TW", "2330.TWO", "brk.b"])}
        parsed = parse_ready_v2_settings(v2(lists), REVISION)
        self.assertEqual(parsed[f"watchlist:{MANUAL}"]["muted"], {"2330.TW", "2330.TWO", "BRK-B"})
        self.assertEqual(parse_ready_v2_settings(v2({}), REVISION), {})
        for raw in [None, {"version": 1}, v2({}, ready=False), v2({}, legacyUpdatedAt="outdated"),
                    v2({"group:xxx": flags(True, True)}), v2({"group:tw_g1": flags(True, True, ["^TWII"])}),
                    v2({"group:us_g1": {"ma": True, "drawing": 0, "muted": []}}),
                    v2({"group:us_g1": {"ma": True, "drawing": True}}),
                    v2({"group:tw_g1": flags(True, True, ["AAPL"] * 501)})]:
            with self.subTest(raw=repr(raw)[:80]):
                self.assertIsNone(parse_ready_v2_settings(raw, REVISION))

    def test_v1_to_v2_notification_parity_with_migration_fixture(self):
        v1_stocks = [stock(1, "2330.TW", "tw_g1"), stock(2, "NVDA", "us_g1", 8), stock(3, "NOSET", "us_g1")]
        draw_symbols = {"2330.TW", "NVDA", "ORDRAW", "NOGROUP"}
        old_rows = [
            watchlist(MANUAL, kind="manual", monitorBreakouts=True, symbols=["ORDRAW"]),
            watchlist(RULES, kind="rules", history=[{"date": TODAY, "members": [{"symbol": "RULE"}]}]),
        ]
        index = config("^TWII", "admin_index", "TW", 50)
        grouped = [config("2330.TW", "tw_g1", "TW", 7, 22), config("NVDA", "us_g1", "US", 8)]
        manual = config("ORDRAW", f"watchlist_{MANUAL}", "US", 20)
        rules = config("RULE", f"watchlist_{RULES}", "US", 20)

        cases = [
            # V1 no/invalid row and all mode have the same legacy drawing behavior,
            # including actual drawings outside any list; the migration must place
            # recovered drawing-only symbols in a distinct opt-in compatibility list.
            (raw, grouped + [manual, index], {
                f"watchlist:{TW_COPY}": flags(True, True), f"watchlist:{US_COPY}": flags(True, True),
                f"watchlist:{MANUAL}": flags(True, True), f"watchlist:{ORPHAN_DRAWINGS}": flags(False, True),
            }) for raw in (None, {"version": 1, "mode": "all", "lists": {}}, {"version": 1, "mode": "broken"})
        ]
        cases += [
            ({"version": 1, "mode": "custom", "lists": {
                "group:tw_g1": {"ma": True},
                f"watchlist:{RULES}": {"ma": True, "drawing": True},
                f"watchlist:{MANUAL}": {"drawing": True},
            }}, grouped + [manual, rules, index], {
                f"watchlist:{TW_COPY}": flags(True, False), f"watchlist:{RULES}": flags(True, True),
                f"watchlist:{MANUAL}": flags(False, True),
            }),
            ({"version": 1, "mode": "custom", "lists": {}}, grouped + [manual, index], {}),
        ]
        for raw, old_configs, settings in cases:
            with self.subTest(raw=raw):
                legacy = parse_settings(raw)
                old_ma = filter_ma_configs(old_configs, legacy)
                old_draw = drawing_allowed_tickers(legacy, v1_stocks, old_rows)
                v2_stocks = [{**v1_stocks[0], "ma1": 7, "ma2": 22}, *v1_stocks[1:],
                             stock(4, "ORDRAW", "ungrouped", 20), stock(5, "RULE", "ungrouped", 20)]
                v2_rows = [*old_rows, watchlist(ORPHAN_DRAWINGS, kind="manual", symbols=["NOGROUP"]),
                           watchlist(TW_COPY, kind="manual", market="TW", symbols=["2330.TW"]),
                           watchlist(US_COPY, kind="manual", symbols=["NVDA", "NOSET"])]
                allowed = v2_allowed_tickers(parse_ready_v2_settings(v2(settings), REVISION),
                                             v2_stocks, v2_rows, {"TW": TODAY, "US": TODAY})
                new_ma = v2_ma_configs(allowed["ma"], v2_stocks, OWNER, old_configs, legacy)
                def identities(items):
                    return {(c["ticker"], c["group_id"], p) for c in items for p in c["ma_list"]}
                self.assertEqual(identities(old_ma), identities(new_ma))
                self.assertEqual(draw_symbols if old_draw is None else draw_symbols & old_draw,
                                 draw_symbols & allowed["drawing"])


class StoreGateTest(unittest.TestCase):
    def test_schema_absent_ready_revision_and_default_queries(self):
        row = {"line_user_id": OWNER, "updated_at": REVISION,
               "settings": {"version": 1, "mode": "custom", "lists": {"group:tw_g1": {"ma": True}}},
               "settings_v2": v2({})}
        for env, fields, missing, ready in [
            ({}, {}, False, False),
            ({"ATLAS_LIST_NOTIFICATIONS_V2_ENABLED": "1"}, {}, False, False),
            ({"ATLAS_LIST_NOTIFICATIONS_V2_ENABLED": "1", "ATLAS_WATCHLIST_SYNC_ENABLED": "1"}, {}, True, False),
            ({"ATLAS_LIST_NOTIFICATIONS_V2_ENABLED": "1", "ATLAS_WATCHLIST_SYNC_ENABLED": "1"}, {"updated_at": "changed"}, False, False),
            ({"ATLAS_LIST_NOTIFICATIONS_V2_ENABLED": "1", "ATLAS_WATCHLIST_SYNC_ENABLED": "1"}, {}, False, True),
        ]:
            with self.subTest(env=env, missing=missing, fields=fields):
                store = SupabaseStore.__new__(SupabaseStore)
                store.user_id = OWNER
                selections = []

                def request(method, table, params, *, fields=fields, missing=missing, selections=selections):
                    self.assertEqual((method, table, params["line_user_id"]), ("GET", "atlas_alert_settings", f"eq.{OWNER}"))
                    selections.append(params["select"])
                    if missing and "settings_v2" in params["select"]:
                        raise SupabaseRequestError("missing v2 column", 400)
                    return [{**row, **fields}]

                store._request = request
                with patch.dict(os.environ, env, clear=True):
                    self.assertTrue(store.get_list_notification_settings().enabled("group:tw_g1", "ma"))
                self.assertEqual(store.unified_notification_lists is not None, ready)
                self.assertEqual(len(selections), 2 if missing else 1)
                if len(env) < 2 or missing:
                    self.assertEqual(selections[-1], "settings,line_user_id")
