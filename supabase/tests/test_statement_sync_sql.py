"""Exercise atlas_statement_sync.sql on a disposable native PostgreSQL cluster.

Run: ATLAS_PG_BIN=/path/to/postgres/bin python supabase/tests/test_statement_sync_sql.py -v
Skips when PostgreSQL binaries are unavailable (same fixture as the storage-policy suite).
"""

import json
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_account_storage_permissions import OWNER, USER, _PostgresFixture  # noqa: E402

MIGRATION = Path(__file__).resolve().parents[1] / "manual/atlas_statement_sync.sql"
ACCOUNT = str(uuid.UUID(int=1, version=4))


class StatementSyncSqlTests(_PostgresFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_sql(MIGRATION.read_text())

    def setUp(self):
        super().setUp()
        self.run_sql("truncate public.atlas_statement_links, public.atlas_statement_trades, public.atlas_statement_messages, public.atlas_statement_snapshots, public.atlas_statement_layouts;")

    def call(self, sql, role="service_role", success=True):
        result = self.run_sql(f"set role {role}; {sql}", success=success)
        return result.splitlines()[-1] if success else result

    def holdings(self, operation, payload, revision=None, owner=OWNER):
        body = json.dumps(payload).replace("'", "''")
        rev = "null" if revision is None else str(revision)
        return json.loads(self.call(f"select public.atlas_holdings_action('{operation}','{owner}','{body}'::jsonb,{rev});"))

    def account(self, kind="us-broker", holdings=(), revision=None, principal=None):
        currency = {"us-broker": "USD", "tw-broker": "TWD"}[kind]
        definition = {"id": ACCOUNT, "name": "國泰美股", "kind": kind, "currency": currency, "broker": "cathay"}
        if principal is not None:
            definition["principal"] = principal
        return self.holdings("replaceAccount", {"account": definition, "holdings": list(holdings)}, revision)

    def link(self, market="US", owner=OWNER, broker="cathay", account_id=ACCOUNT):
        self.call(f"insert into public.atlas_statement_links(line_user_id,account_id,broker,market) values ('{owner}','{account_id}','{broker}','{market}');")

    def trade(self, key, side, quantity, price, amount, day="2026-11-19", symbol="UHS", owner=OWNER, broker="cathay", market="US", message="m1"):
        currency = "TWD" if market == "TW" else "USD"
        self.call(
            "insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id) "
            f"values ('{owner}','{broker}','{market}','{key}','{day}','{symbol}','{side}',{quantity},{price},{amount},'{currency}','{message}') on conflict do nothing;"
        )

    def snapshot(self, day, positions, message="m1"):
        body = json.dumps(positions)
        self.call("insert into public.atlas_statement_snapshots(line_user_id,broker,market,report_date,positions,message_id) "
                  f"values ('{OWNER}','sinopac','TW','{day}','{body}'::jsonb,'{message}') on conflict do nothing;")

    def message(self, name, status, owner=OWNER, broker="cathay", trades=1):
        self.call("insert into public.atlas_statement_messages(line_user_id,message_id,broker,status,trades,processed_at) "
                  f"values ('{owner}','{name}','{broker}','{status}',{trades},'2026-11-23T03:00:00Z') "
                  f"on conflict(line_user_id,message_id) do update set status=excluded.status;")

    def message_state(self, name, owner=OWNER):
        return self.call(f"select status from public.atlas_statement_messages where line_user_id='{owner}' and message_id='{name}';")

    def apply(self, owner=OWNER, role="service_role", success=True, broker="cathay", market="US"):
        result = self.call(f"select public.atlas_statement_apply('{owner}','{broker}','{market}');", role=role, success=success)
        return json.loads(result) if success else result

    def current(self):
        document = self.holdings("list", {})["document"]
        entry = next(e for e in document["accounts"] if e["account"]["id"] == ACCOUNT)
        return entry, {h["symbol"]: h for h in entry["holdings"]}

    def test_browsers_cannot_reach_tables_or_function(self):
        for role in ("anon", "authenticated"):
            self.assertIn("permission denied", self.apply(role=role, success=False))
            for table in ("links", "trades", "messages", "snapshots", "layouts"):
                self.assertIn("permission denied", self.call(f"select count(*) from public.atlas_statement_{table};", role=role, success=False))

    def test_unlinked_or_missing_account_keeps_trades_pending(self):
        self.trade("2026-11-19:00000001", "buy", 2, 100, 200.3)
        self.assertEqual(self.apply()["status"], "no-account")
        self.link()
        self.assertEqual(self.apply()["status"], "no-account")  # linked, but the account was never created
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "1")

    def test_statement_application_preserves_principal(self):
        self.account(principal="1234.567")
        self.link()
        self.trade("2026-11-19:00000001", "buy", 2, 100, 200.3)
        self.assertEqual(self.apply()["status"], "ok")
        self.assertEqual(self.current()[0]["account"]["principal"], "1234.567")

    def test_buys_and_sells_update_weighted_cost_once(self):
        self.account()
        self.link()
        self.trade("2026-11-18:00000001", "buy", 4, 60, 240.4, day="2026-11-18")
        self.trade("2026-11-18:00000002", "buy", 2, 70, 140.2, day="2026-11-18")
        self.trade("2026-11-19:00000003", "sell", 3, 80, 239.8)
        self.assertEqual(self.apply(), {"status": "ok", "applied": 3, "snapshots": 0, "missingCost": 0})
        entry, rows = self.current()
        self.assertEqual(entry["revision"], 2)  # creating the account was revision 1
        self.assertEqual(float(rows["UHS"]["quantity"]), 3)
        self.assertAlmostEqual(float(rows["UHS"]["averageCost"]), 380.6 / 6, places=10)  # sell keeps the average
        self.assertEqual(rows["UHS"]["source"], "api")
        # A second run, or a re-sent e-mail with the same trade keys, changes nothing.
        self.trade("2026-11-19:00000003", "sell", 3, 80, 239.8)
        self.assertEqual(self.apply(), {"status": "ok", "applied": 0})
        self.assertEqual(self.current()[0]["revision"], 2)

    def test_selling_everything_removes_the_holding_and_keeps_manual_rows(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "AAPL", "market": "US",
                  "quantity": "5", "averageCost": "150", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        self.trade("2026-11-18:00000001", "buy", 1, 180, 180.15, day="2026-11-18")
        self.trade("2026-11-19:00000002", "sell", 1, 181.3152, 181.16)
        self.trade("2026-11-19:00000003", "buy", 1, 200, 200.2, symbol="AAPL")
        self.assertEqual(self.apply()["status"], "ok")
        _, rows = self.current()
        self.assertEqual(set(rows), {"AAPL"})
        self.assertEqual(rows["AAPL"]["id"], manual["id"])
        self.assertEqual(rows["AAPL"]["source"], "manual")
        self.assertAlmostEqual(float(rows["AAPL"]["averageCost"]), (750 + 200.2) / 6, places=10)

    def test_oversell_writes_nothing(self):
        self.account()
        self.link()
        self.trade("2026-11-19:00000001", "sell", 1, 181, 181.16)
        result = self.apply()
        self.assertEqual(result["status"], "oversell")
        self.assertEqual(result["symbol"], "UHS")
        self.assertEqual(self.current()[0]["revision"], 1)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "1")

    def test_completed_earlier_buy_clears_old_oversell_in_only_its_exact_scope(self):
        self.account()
        self.link()
        other_market = str(uuid.UUID(int=2, version=4))
        other_broker = str(uuid.UUID(int=3, version=4))
        old_account = str(uuid.UUID(int=4, version=4))
        self.link(market="TW", account_id=other_market)
        self.link(market="TW", broker="sinopac", account_id=other_broker)
        self.link(owner=USER)

        self.trade("sell", "sell", 2, 100, 200, message="settles")
        self.assertEqual(self.apply()["status"], "oversell")
        self.message("settles", "oversell")
        # The same mail ID is independent for another tenant.
        self.trade("sell", "sell", 2, 100, 200, owner=USER, message="settles")
        self.message("settles", "oversell", owner=USER)
        # Inconsistent metadata in unrelated accounts is not a side effect of this apply.
        for key, broker, market, account_id in [
            ("other-market", "cathay", "TW", other_market),
            ("other-broker", "sinopac", "TW", other_broker),
            ("former-account", "cathay", "US", old_account),
        ]:
            self.trade(key, "sell", 1, 100, 100, broker=broker, market=market, message=key)
            self.message(key, "oversell", broker=broker)
            self.call(f"update public.atlas_statement_trades set account_id='{account_id}', applied_at=now() where trade_key='{key}';")

        self.trade("buy", "buy", 3, 100, 300, day="2026-11-18", message="late-buy")
        self.assertEqual(self.apply()["applied"], 2)
        self.assertEqual(float(self.current()[1]["UHS"]["quantity"]), 1)
        self.assertEqual(self.message_state("settles"), "ok")
        self.assertEqual(self.message_state("settles", USER), "oversell")
        for name in ("other-market", "other-broker", "former-account"):
            self.assertEqual(self.message_state(name), "oversell")
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades "
                                   "where trade_key in ('buy','sell') and disposition='applied';"), "2")
        # Ingest writes after applying; an older failure arriving late can't replace success.
        self.message("settles", "conflict")
        self.assertEqual(self.message_state("settles"), "ok")
        self.message("late-buy", "oversell")
        self.assertEqual(self.message_state("late-buy"), "ok")
        self.assertEqual(self.apply()["applied"], 0)

    def test_one_message_stays_pending_when_another_market_row_is_not_settled(self):
        self.account()
        self.link()
        self.link(market="TW", account_id=str(uuid.UUID(int=5, version=4)))
        self.trade("us", "buy", 3, 100, 300, message="split-market")
        self.trade("tw", "sell", 2, 100, 200, market="TW", symbol="2330.TW", message="split-market")
        self.message("split-market", "oversell", trades=2)
        self.assertEqual(self.apply()["applied"], 1)
        self.assertEqual(self.message_state("split-market"), "oversell")

    def test_message_skip_and_cutoff_remain_distinct_from_applied_even_after_reingest(self):
        self.account()
        self.link()
        self.trade("buy-first", "buy", 4, 100, 400, day="2026-11-18", message="accepted")
        self.trade("sell-later", "sell", 1, 100, 100, day="2026-11-20", message="accepted")
        self.message("accepted", "no-account", trades=2)
        self.assertEqual(self.apply()["applied"], 2)
        self.assertEqual(self.message_state("accepted"), "ok")
        before = self.current()

        self.trade("late-buy", "buy", 9, 100, 900, day="2026-11-19", message="skip-this")
        # Only one of the two parsed keys is associated with this message
        # after deduplication. A proven partial skip is still not "applied".
        self.message("skip-this", "out-of-order", trades=2)
        self.assertEqual(self.skip()["status"], "skipped")
        self.assertEqual(self.message_state("skip-this"), "skipped")
        self.assertEqual(self.message_state("accepted"), "ok")
        self.message("skip-this", "ok")  # Exact resend must not erase the recorded skip.
        self.assertEqual(self.message_state("skip-this"), "skipped")

        self.trade("covered", "buy", 7, 100, 700, day="2026-11-20", message="covered-later")
        self.message("covered-later", "oversell")
        self.assertEqual(self.apply()["reconciled"], 1)
        self.assertEqual(self.message_state("covered-later"), "skipped")
        self.assertEqual(self.current(), before)

    def test_skip_refreshes_snapshot_only_messages(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        self.trade("first", "buy", 1, 100, 100, symbol="2330.TW", **tw)
        self.assertEqual(self.apply(**tw)["applied"], 1)
        self.snapshot("2026-11-18", {"2330.TW": "2"}, message="only-snapshot")
        self.message("only-snapshot", "out-of-order", broker="sinopac", trades=0)
        self.assertEqual(self.skip(**tw)["snapshots"], 1)
        self.assertEqual(self.message_state("only-snapshot"), "skipped")

    def test_successful_settlement_preserves_partial_and_parse_error_semantics(self):
        self.account()
        self.link()
        self.trade("parsed-buy", "buy", 1, 100, 100, message="parsed-partially")
        self.message("parsed-partially", "oversell")
        self.call(f"insert into public.atlas_statement_layouts(line_user_id,message_id,code,pages) "
                  f"values ('{OWNER}','parsed-partially','partial','[]'::jsonb);")
        self.message("unreadable", "password", trades=0)
        self.assertEqual(self.apply()["applied"], 1)
        self.assertEqual(self.message_state("parsed-partially"), "partial")
        self.assertEqual(self.message_state("unreadable"), "password")

    def test_manual_sql_repair_only_changes_confirmed_legacy_oversell_metadata(self):
        self.account()
        self.link()
        self.call("update public.atlas_statement_links set reconciled_through = '2026-11-18';")
        self.trade("confirmed", "sell", 1, 100, 100, day="2026-11-20", message="confirmed")
        self.trade("ambiguous", "sell", 1, 100, 100, day="2026-11-18", message="ambiguous")
        self.trade("pending", "sell", 1, 100, 100, day="2026-11-20", message="pending")
        self.trade("partly-matched", "sell", 1, 100, 100, day="2026-11-20", message="partly-matched")
        self.message("partly-matched", "oversell", trades=2)  # One parsed trade has no matching mail ID.
        self.trade("actually-skipped", "sell", 1, 100, 100, day="2026-11-18", message="actually-skipped")
        for name, status in [("confirmed", "oversell"), ("ambiguous", "oversell"), ("pending", "oversell"),
                             ("no-rows", "oversell"), ("actually-skipped", "skipped")]:
            self.message(name, status)
        self.call(f"update public.atlas_statement_trades set account_id='{ACCOUNT}', applied_at='2026-11-24T01:00:00Z' "
                  "where trade_key <> 'pending';")
        self.call("update public.atlas_statement_trades set disposition='skipped' where trade_key='actually-skipped';")
        before = self.call("select jsonb_agg(t order by t.trade_key) from public.atlas_statement_trades t;")
        holdings_before = self.current()
        for _ in range(2):  # Both DDL and the historical data repair are idempotent.
            self.run_sql(MIGRATION.read_text())
            self.assertEqual(self.message_state("confirmed"), "ok")
            for name in ("ambiguous", "pending", "no-rows", "partly-matched"):
                self.assertEqual(self.message_state(name), "oversell")
            self.assertEqual(self.message_state("actually-skipped"), "skipped")
            self.assertEqual(self.call("select processed_at::text from public.atlas_statement_messages "
                                       "where message_id='confirmed';"), "2026-11-23 03:00:00+00")
            self.assertEqual(self.call("select jsonb_agg(t order by t.trade_key) from public.atlas_statement_trades t;"), before)
            self.assertEqual(self.current(), holdings_before)

    def test_late_opposing_trade_does_not_change_existing_cost_or_mark_pending_applied(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "UHS", "market": "US",
                  "quantity": "100", "averageCost": "100", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        self.trade("2026-11-19:00000002", "buy", 40, 200, 8000)
        self.assertEqual(self.apply()["status"], "ok")
        before = self.current()
        self.trade("2026-11-18:00000001", "sell", 40, 150, 6000, day="2026-11-18")
        self.trade("2026-11-17:00000003", "buy", 1, 150, 150, day="2026-11-17", symbol="OTHER")
        self.assertEqual(self.apply(), {"status": "out-of-order", "symbol": "UHS", "tradeDate": "2026-11-18"})
        self.assertEqual(self.current(), before)
        self.assertEqual(self.apply()["status"], "out-of-order")  # a retry is safe, not an acknowledgement
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "2")

    def test_chronological_rebuild_has_the_expected_weighted_basis(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "UHS", "market": "US",
                  "quantity": "100", "averageCost": "100", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        # Same inputs as the reversed-delivery test, but both are staged before applying.
        self.trade("2026-11-19:00000002", "buy", 40, 200, 8000)
        self.trade("2026-11-18:00000001", "sell", 40, 150, 6000, day="2026-11-18")
        self.assertEqual(self.apply()["applied"], 2)
        row = self.current()[1]["UHS"]
        self.assertEqual((float(row["quantity"]), float(row["averageCost"])), (100, 140))

    def test_same_day_late_trade_uses_the_existing_trade_key_order(self):
        self.account()
        self.link()
        self.trade("02", "buy", 8, 100, 800)
        self.assertEqual(self.apply()["applied"], 1)
        self.trade("03", "sell", 2, 100, 200)  # follows the buy in canonical order
        self.assertEqual(self.apply()["applied"], 1)
        before = self.current()
        self.trade("01", "sell", 1, 100, 100)  # precedes the applied buy on the same day
        self.assertEqual(self.apply()["status"], "out-of-order")
        self.assertEqual(self.current(), before)

    def test_quantity_snapshot_cannot_erase_later_trades(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        self.trade("02", "buy", 5, 100, 500, symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["applied"], 1)
        before = self.current()
        self.snapshot("2026-11-18", {"1234.TW": "2"})
        self.assertEqual(self.apply(**tw), {"status": "out-of-order", "tradeDate": "2026-11-18"})
        self.assertEqual(self.current(), before)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_snapshots where applied_at is null;"), "1")

    def test_snapshot_and_trade_in_separate_attachments_on_same_day(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        self.snapshot("2026-11-19", {"1234.TW": "10"})
        self.assertEqual(self.apply(**tw)["missingCost"], 1)
        before = self.current()
        # End-of-day inventory is ordered after the day's trades, not proof of their cost.
        self.trade("01", "buy", 10, 30, 300, symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["status"], "out-of-order")
        self.assertEqual(self.current(), before)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "1")

    def test_empty_or_previous_account_snapshots_do_not_swallow_trades(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        self.snapshot("2026-11-19", {})
        self.assertEqual(self.apply(**tw)["snapshots"], 1)
        self.snapshot("2026-11-20", {"1234.TW": "40"})
        old = str(uuid.UUID(int=23, version=4))
        self.call(f"update public.atlas_statement_snapshots set account_id = '{old}', applied_at = now() "
                  "where report_date = '2026-11-20';")
        self.trade("01", "buy", 2, 10, 20, day="2026-11-18", symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["applied"], 1)
        self.assertEqual(float(self.current()[1]["1234.TW"]["averageCost"]), 10)
        self.snapshot("2026-11-25", {})
        self.trade("02", "sell", 10, 10, 100, day="2026-11-22", symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["status"], "oversell")  # an empty snapshot cannot cover it

    def test_newer_trade_and_late_noninterfering_trades_remain_supported(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "OTHER", "market": "US",
                  "quantity": "2", "averageCost": "100", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        self.trade("2026-11-19:00000002", "buy", 2, 100, 200)
        self.assertEqual(self.apply()["status"], "ok")
        # Older purchase on the same symbol commutes with the applied buy. The older sale
        # belongs to another symbol; a later row for that symbol applied to a former account
        # must not block it either.
        old_account = str(uuid.UUID(int=23, version=4))
        self.trade("2026-11-20:00000004", "buy", 1, 110, 110, day="2026-11-20", symbol="OTHER")
        self.call(f"update public.atlas_statement_trades set account_id = '{old_account}', applied_at = now() "
                  "where trade_key = '2026-11-20:00000004';")
        self.trade("2026-11-18:00000001", "buy", 1, 70, 70, day="2026-11-18")
        self.trade("2026-11-18:00000003", "sell", 1, 150, 150, day="2026-11-18", symbol="OTHER")
        self.trade("2026-11-21:00000005", "sell", 1, 150, 150, day="2026-11-21")
        self.assertEqual(self.apply()["applied"], 3)
        _, rows = self.current()
        self.assertEqual(float(rows["UHS"]["quantity"]), 2)
        self.assertEqual(float(rows["UHS"]["averageCost"]), 90)
        self.assertEqual(float(rows["OTHER"]["quantity"]), 1)
        self.assertEqual(float(rows["OTHER"]["averageCost"]), 100)

    def test_snapshot_sets_quantities_and_guards_late_unseen_trades(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "2330.TW", "market": "TW",
                  "quantity": "100", "averageCost": "500", "costCurrency": "TWD", "source": "manual"}
        sold = dict(manual, id=str(uuid.UUID(int=8, version=4)), symbol="2603.TW")
        self.account(kind="tw-broker", holdings=[manual, sold])
        self.link(market="TW", broker="sinopac")
        tw = {"broker": "sinopac", "market": "TW"}
        # 031863 bought today; the inventory also lists 2308 (no known cost) and a 2330 stock dividend; 2603 is gone.
        self.trade("2026-11-23:X-21JF:1", "buy", 14000, 0.11, 1542, day="2026-11-23", symbol="031863.TW", **tw)
        self.trade("2026-11-23:X-21JG:2", "sell", 300, 50, 14950, day="2026-11-23", symbol="2308.TW", **tw)  # covered by the snapshot
        self.snapshot("2026-11-23", {"031863.TW": "14000", "2308.TW": "30", "2330.TW": "110"})
        self.assertEqual(self.apply(**tw), {"status": "ok", "applied": 2, "snapshots": 1, "missingCost": 1})
        _, rows = self.current()
        self.assertEqual({k: float(v["quantity"]) for k, v in rows.items()}, {"031863.TW": 14000, "2308.TW": 30, "2330.TW": 110})
        self.assertAlmostEqual(float(rows["031863.TW"]["averageCost"]), 1542 / 14000, places=10)
        self.assertEqual(float(rows["2308.TW"]["averageCost"]), 0)
        self.assertAlmostEqual(float(rows["2330.TW"]["averageCost"]), 50000 / 110, places=10)
        self.assertEqual((rows["2330.TW"]["id"], rows["2330.TW"]["source"]), (manual["id"], "manual"))
        # An empty snapshot (nothing could be read) changes nothing.
        self.snapshot("2026-11-24", {})
        self.assertEqual(self.apply(**tw)["status"], "ok")
        self.assertEqual(len(self.current()[1]), 3)
        # An exact duplicate of an applied trade is still harmless; a new older trade isn't:
        # a quantity-only snapshot cannot prove whether its cost has already been reconciled.
        self.trade("2026-11-23:X-21JF:1", "buy", 14000, 0.11, 1542, day="2026-11-23", symbol="031863.TW", **tw)
        self.assertEqual(self.apply(**tw), {"status": "ok", "applied": 0})
        before = self.current()
        # The omitted stock could have lost its entire basis and been reacquired: a later
        # quantity-only snapshot cannot establish that this unseen old one was immaterial.
        self.snapshot("2026-11-21", {"2884.TW": "1000"})
        self.assertEqual(self.apply(**tw), {"status": "out-of-order", "tradeDate": "2026-11-21"})
        self.assertEqual(self.current(), before)
        self.trade("2026-11-20:Y-1:1", "buy", 1000, 10, 10020, day="2026-11-20", symbol="2884.TW", **tw)
        self.snapshot("2026-11-20", {"2884.TW": "1000"})
        self.assertEqual(self.apply(**tw), {"status": "out-of-order", "symbol": "2884.TW", "tradeDate": "2026-11-20"})
        self.assertEqual(self.current(), before)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "1")
        self.assertEqual(self.call("select count(*) from public.atlas_statement_snapshots where applied_at is null;"), "2")

    def skip(self, owner=OWNER, role="service_role", success=True, broker="cathay", market="US"):
        result = self.call(f"select public.atlas_statement_skip('{owner}','{broker}','{market}');", role=role, success=success)
        return json.loads(result) if success else result

    def test_skip_releases_a_blocked_account_without_touching_holdings(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "UHS", "market": "US",
                  "quantity": "100", "averageCost": "100", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        self.trade("2026-11-19:00000002", "buy", 40, 200, 8000)
        self.assertEqual(self.apply()["status"], "ok")
        before = self.current()
        # A late opposing trade blocks the account, and a newer statement queues up behind it.
        self.trade("2026-11-18:00000001", "sell", 40, 150, 6000, day="2026-11-18")
        self.trade("2026-11-20:00000003", "buy", 1, 210, 210, day="2026-11-20")
        self.assertEqual(self.apply()["status"], "out-of-order")
        self.assertEqual(self.skip(), {"status": "skipped", "trades": 2, "snapshots": 0, "through": "2026-11-20"})
        self.assertEqual(self.current(), before)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "0")
        self.assertEqual(self.call(f"select count(*) from public.atlas_statement_trades where account_id = '{ACCOUNT}';"), "3")
        # A re-sent e-mail is harmless, a newer statement applies on top of the manual correction,
        # and data on or before the reconciled date that shows up later is never counted.
        self.trade("2026-11-18:00000001", "sell", 40, 150, 6000, day="2026-11-18")
        self.assertEqual(self.apply(), {"status": "ok", "applied": 0})
        self.trade("2026-11-21:00000004", "sell", 10, 220, 2200, day="2026-11-21")
        self.assertEqual(self.apply()["applied"], 1)
        self.assertEqual(float(self.current()[1]["UHS"]["quantity"]), 130)
        self.trade("2026-11-17:00000005", "sell", 1, 150, 150, day="2026-11-17")
        self.assertEqual(self.apply(), {"status": "ok", "applied": 0, "snapshots": 0, "missingCost": 0, "reconciled": 1})
        self.assertEqual(float(self.current()[1]["UHS"]["quantity"]), 130)

    def test_skip_covers_late_snapshots_and_applies_normally_when_nothing_is_late(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        # Nothing late: skip is an ordinary apply and marks nothing as skipped.
        self.trade("02", "buy", 5, 100, 500, symbol="1234.TW", **tw)
        self.assertEqual(self.skip(**tw), {"status": "ok", "applied": 1, "snapshots": 0, "missingCost": 0})
        self.assertEqual(self.skip(**tw), {"status": "ok", "applied": 0})
        before = self.current()
        self.snapshot("2026-11-18", {"1234.TW": "2"})
        self.assertEqual(self.apply(**tw)["status"], "out-of-order")
        self.assertEqual(self.skip(**tw), {"status": "skipped", "trades": 0, "snapshots": 1, "through": "2026-11-19"})
        self.assertEqual(self.current(), before)
        self.assertEqual(self.call("select count(*) from public.atlas_statement_snapshots where applied_at is null;"), "0")

    def test_rows_on_or_before_the_reconciled_date_are_never_counted_again(self):
        manual = {"id": str(uuid.UUID(int=9, version=4)), "accountId": ACCOUNT, "symbol": "UHS", "market": "US",
                  "quantity": "100", "averageCost": "100", "costCurrency": "USD", "source": "manual"}
        self.account(holdings=[manual])
        self.link()
        self.trade("2026-11-19:00000002", "buy", 40, 200, 8000)
        self.assertEqual(self.apply()["status"], "ok")
        self.trade("2026-11-18:00000001", "sell", 40, 150, 6000, day="2026-11-18")
        self.assertEqual(self.skip()["through"], "2026-11-19")
        # The owner corrects the account to the broker's figures at the end of 2026-11-19.
        entry, _ = self.current()
        corrected = dict(manual, quantity="100", averageCost="140")
        self.account(holdings=[corrected], revision=entry["revision"])
        before = self.current()
        # Same-day and same-direction older trades that show up afterwards are already in those
        # figures: they are marked handled without being recounted.
        self.trade("2026-11-19:00000009", "buy", 5, 210, 1050)
        self.trade("2026-11-17:00000003", "buy", 3, 90, 270, day="2026-11-17")
        self.assertEqual(self.apply(), {"status": "ok", "applied": 0, "snapshots": 0, "missingCost": 0, "reconciled": 2})
        self.assertEqual(self.current(), before)  # not even a new revision
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "0")
        # The day after the reconciled date applies normally.
        self.trade("2026-11-20:00000004", "buy", 10, 220, 2200, day="2026-11-20")
        self.assertEqual(self.apply()["applied"], 1)
        self.assertEqual(float(self.current()[1]["UHS"]["quantity"]), 110)

    def test_reconciled_date_also_covers_late_snapshots_and_survives_a_second_skip(self):
        self.account(kind="tw-broker")
        tw = {"broker": "sinopac", "market": "TW"}
        self.link(**tw)
        self.trade("02", "buy", 5, 100, 500, symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["applied"], 1)
        self.snapshot("2026-11-18", {"1234.TW": "2"})
        self.assertEqual(self.skip(**tw)["through"], "2026-11-19")
        before = self.current()
        self.snapshot("2026-11-19", {"1234.TW": "7"})
        self.assertEqual(self.apply(**tw), {"status": "ok", "applied": 0, "snapshots": 0, "missingCost": 0, "reconciled": 1})
        self.assertEqual(self.current(), before)
        # Another late row before the reconciled date no longer blocks, and a second skip
        # (after a later block) only ever moves the date forward.
        self.trade("2026-11-25:B", "sell", 9, 100, 900, day="2026-11-25", symbol="1234.TW", **tw)
        self.assertEqual(self.apply(**tw)["status"], "oversell")
        self.snapshot("2026-11-26", {"1234.TW": "1"})
        self.assertEqual(self.apply(**tw)["applied"], 1)
        self.snapshot("2026-11-24", {"1234.TW": "3"})
        self.assertEqual(self.skip(**tw)["through"], "2026-11-26")
        self.assertEqual(self.call("select reconciled_through from public.atlas_statement_links;"), "2026-11-26")

    def test_skip_is_service_only_and_follows_the_same_owner_rules(self):
        for role in ("anon", "authenticated"):
            self.assertIn("permission denied", self.skip(role=role, success=False))
        self.assertEqual(self.skip(owner="not-a-line-id")["status"], "invalid")
        self.assertEqual(self.skip()["status"], "no-account")
        self.account(kind="tw-broker")
        self.link(owner=USER)  # a non-owner without a cloud grant
        self.trade("2026-11-19:00000001", "buy", 1, 10, 10, owner=USER)
        self.assertEqual(self.skip(owner=USER)["status"], "forbidden")
        self.assertEqual(self.call("select count(*) from public.atlas_statement_trades where applied_at is null;"), "1")

    def test_market_mismatch_and_revoked_cloud_grant_are_refused(self):
        self.account(kind="tw-broker")
        self.link()
        self.trade("2026-11-19:00000001", "buy", 1, 10, 10)
        self.assertEqual(self.apply()["status"], "no-account")
        self.link(owner=USER)  # a non-owner without a cloud grant
        self.trade("2026-11-19:00000001", "buy", 1, 10, 10, owner=USER)
        self.assertEqual(self.apply(owner=USER)["status"], "forbidden")


if __name__ == "__main__":
    unittest.main()
