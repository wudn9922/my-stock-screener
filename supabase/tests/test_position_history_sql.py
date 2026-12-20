"""Real PostgreSQL, synthetic holdings only. Run with the same ATLAS_PG_BIN as statement tests."""
import json
import unittest
from pathlib import Path

from test_account_storage_permissions import OWNER, USER, _PostgresFixture

SQL = Path(__file__).resolve().parents[1] / "manual"
ACCOUNT = "c0000000-0000-4000-8000-000000000001"
OTHER = "c0000000-0000-4000-8000-000000000002"
ASSET = "c0000000-0000-4000-8000-000000000003"


class PositionHistoryTests(_PostgresFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_sql((SQL / "atlas_statement_sync.sql").read_text())
        cls.run_sql((SQL / "atlas_position_history.sql").read_text())

    def setUp(self):
        self.run_sql("truncate public.atlas_holding_accounts cascade; truncate public.atlas_statement_trades, public.atlas_statement_snapshots, public.atlas_statement_links;")
        self.grant('cloud', USER)
        self.account()
        self.capture()

    def capture(self, account=ACCOUNT, owner=OWNER, enabled=True):
        x='true' if enabled else 'false'
        return self.private(f"select public.atlas_position_history_capture('{owner}','{account}',{x})")

    def private(self, sql):
        return self.run_sql("set role service_role; " + sql).splitlines()[-1]

    def account(self, account=ACCOUNT, qty=None, revision=None, owner=OWNER):
        items = [] if qty is None else [dict(id=ASSET, accountId=account, symbol="XYZ", market="US",
                    quantity=str(qty), averageCost="13", costCurrency="USD", source="manual")]
        payload = json.dumps(dict(account=dict(id=account, name="synthetic", kind="us-broker", broker="cathay",currency="USD"),holdings=items))
        rev = "null" if revision is None else str(revision)
        return json.loads(self.private(f"select public.atlas_holdings_action('replaceAccount','{owner}','{payload}',{rev})"))["status"]

    def week(self, owner=OWNER, scope=ACCOUNT, day="'2026-12-07'", cursor="null"):
        scoped = "null" if scope is None else f"'{scope}'"
        return json.loads(self.private(f"select public.atlas_position_history_week('{owner}',{day},{scoped},{cursor})"))

    def trade(self, day, side, qty, key):
        self.run_sql("insert into public.atlas_statement_trades(line_user_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id)"
                     f" values('{OWNER}','cathay','US','{key}','{day}','XYZ','{side}',{qty},10,{qty*10},'USD','synthetic');")

    def apply(self):
        return json.loads(self.private(f"select public.atlas_statement_apply('{OWNER}','cathay','US')"))

    def link(self):
        self.run_sql(f"insert into public.atlas_statement_links(line_user_id,account_id,broker,market) values('{OWNER}','{ACCOUNT}','cathay','US');")

    def test_partial_exit_reentry_retry_out_of_order_and_no_fake_legacy(self):
        self.link()
        for day, side, qty, key in [(7,"buy",10,"a"),(8,"sell",4,"b"),(9,"sell",6,"c"),(10,"buy",2,"d")]:
            self.trade(f"2026-12-{day:02}",side,qty,key)
        self.assertEqual(self.apply()["applied"], 4)
        self.assertEqual(self.apply()["applied"], 0)
        rows=[r for r in self.week()["rows"] if r["kind"]=="trade"]
        self.assertEqual([(r["day"], r["outcome"]) for r in rows],
                         [("2026-12-10","buy"),("2026-12-09","closed"),("2026-12-08","partial"),("2026-12-07","buy")])
        self.trade("2026-12-11","sell",3,"e")
        self.assertEqual(self.apply()["status"],"oversell")
        self.assertEqual(len([r for r in self.week()["rows"] if r["kind"]=="trade"]),4)
        self.run_sql("update public.atlas_statement_trades set book_before=null,book_after=null where trade_key='c';")
        self.assertNotIn("closed",[r.get("outcome") for r in self.week()["rows"]])

    def test_legacy_exit_requires_two_nonempty_adjacent_matching_broker_snapshots(self):
        self.link()
        self.trade("2026-12-08","sell",3,"a")
        self.run_sql(f"update public.atlas_statement_trades set disposition='applied',applied_at=now(),account_id='{ACCOUNT}'")
        def evidence(day,positions):
            value=json.dumps(positions)
            self.run_sql(f"insert into public.atlas_statement_snapshots(line_user_id,account_id,broker,market,report_date,positions,message_id,disposition,applied_at) values('{OWNER}','{ACCOUNT}','cathay','US','{day}','{value}','x','applied',now())")
        evidence("2026-12-07",{"XYZ":3})
        evidence("2026-12-08",{"OTHER":2})
        def result():
            return [r["outcome"] for r in self.week()["rows"] if r["kind"]=="trade"]
        self.assertEqual(result(),["closed-inventory"])
        self.run_sql("update public.atlas_statement_snapshots set positions='{}' where report_date='2026-12-08'")
        self.assertEqual(result(),["unknown"])
        self.run_sql("update public.atlas_statement_snapshots set positions='{\"XYZ\":1}' where report_date='2026-12-08'")
        self.assertEqual(result(),["unknown"])

    def test_mixed_same_day_or_reconciled_cannot_manufacture_a_close(self):
        self.link()
        for side, qty, key in [("buy",5,"a"), ("sell",5,"b")]:
            self.trade("2026-12-08",side,qty,key)
        self.assertEqual(self.apply()["applied"],2)
        self.assertNotIn("closed",[r.get("outcome") for r in self.week()["rows"]])
        self.run_sql("update public.atlas_statement_trades set disposition='skipped' where side='sell';")
        self.assertIn("skipped",[r.get("outcome") for r in self.week()["rows"]])

    def test_snapshots_are_not_trades_and_scoped_and_erased_with_account(self):
        self.assertEqual(self.account(qty=20,revision=1),"ok")
        self.assertEqual(self.account(qty=20,revision=2),"ok")
        self.assertEqual(self.account(qty=15,revision=3),"ok")
        self.assertEqual(self.account(revision=4),"ok")
        self.assertEqual(self.account(qty=1,revision=5),"ok")
        self.assertEqual(self.account(OTHER,7),"ok")
        self.assertEqual(self.capture(OTHER),"t")
        self.assertEqual(self.account(ACCOUNT,77,owner=USER),"ok")
        self.assertEqual(self.run_sql(f"select count(*) from atlas_private.position_history where owner_id='{USER}'"),"0")
        self.assertEqual(self.capture(ACCOUNT,USER),"t")
        # Re-running the manual SQL must not create a new baseline/duplicate event.
        self.run_sql((SQL / "atlas_position_history.sql").read_text())
        week="date_trunc('week',now() at time zone 'Asia/Taipei')::date"
        own=self.week(day=week)["rows"]
        self.assertEqual(len([r for r in own if r["kind"]=="observation"]),4)
        self.assertEqual([float(r["quantity"]) for r in own if r["kind"]=="open"],[1])
        self.assertEqual({r["accountId"] for r in own},{ACCOUNT})
        self.assertFalse(any(r["kind"]=="trade" for r in own))
        mine=self.week(scope=None,day=week)["rows"]
        self.assertEqual({r["accountId"] for r in mine},{ACCOUNT, OTHER})
        self.assertEqual([float(r["quantity"]) for r in self.week(owner=USER,day=week)["rows"] if r["kind"]=="open"],[77])
        self.grant('device', USER)
        self.assertEqual(self.week(owner=USER,day=week)["rows"],[])
        self.assertEqual(self.account(ACCOUNT,88,revision=1,owner=USER),"ok")
        self.assertEqual(self.run_sql(f"select count(*) from atlas_private.position_history where owner_id='{USER}'"),"1")
        for role in ("anon","authenticated"):
            self.assertIn("permission denied",self.run_sql(f"set role {role}; select public.atlas_position_history_week('{OWNER}',current_date,null,null)",success=False))
        self.private(f"select public.atlas_holdings_action('deleteAccount','{OWNER}','{{\"accountId\":\"{ACCOUNT}\"}}',6)")
        self.assertEqual(self.week(day=week)["rows"],[])
        self.assertEqual(self.run_sql(f"select count(*) from atlas_private.position_history where owner_id='{OWNER}' and account_id='{ACCOUNT}'"),"0")

    def test_disabling_erases_only_that_accounts_snapshots_and_no_new_book_evidence(self):
        self.link()
        self.trade("2026-12-07","buy",1,"b")
        self.assertEqual(self.apply()["applied"],1)
        self.assertEqual(self.run_sql("select count(*) from public.atlas_statement_trades where book_before is not null and book_after is not null"),"1")
        self.assertEqual(self.capture(enabled=False),"t")
        self.assertEqual(self.run_sql("select count(*) from public.atlas_statement_trades where book_before is not null or book_after is not null"),"0")
        self.trade("2026-12-08","sell",1,"a")
        self.assertEqual(self.apply()["applied"],1)
        self.assertEqual(self.week()["tracking"],[])
        self.assertEqual([r.get("outcome") for r in self.week()["rows"]],["unknown","buy"])
        self.assertEqual(self.run_sql("select count(*) from atlas_private.position_history"),"0")

    def test_keyset_paging_does_not_hide_101st_fill(self):
        self.link()
        self.run_sql(f"insert into public.atlas_statement_trades(line_user_id,account_id,broker,market,trade_key,trade_date,symbol,side,quantity,price,amount,currency,message_id) select '{OWNER}','{ACCOUNT}','cathay','US',i::text,'2026-12-07','XYZ','buy',1,10,10,'USD','x' from generate_series(1,102) i;")
        first=self.week()
        self.assertEqual(len(first["rows"]),100)
        second=self.week(cursor="'"+first["next"]+"'")
        self.assertIsNone(second["next"])
        self.assertEqual(len({r["key"] for r in first["rows"]+second["rows"]}),102)


class Batch21CashHistoryTests(_PostgresFixture):
    # Keep the original manual SQL regression cases on their historical schema.
    # Its explicit-opt-in expectations must not depend on unittest method order.
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ('atlas_statement_sync.sql', 'atlas_position_history.sql', 'atlas_mexc_holdings.sql'):
            cls.run_sql((SQL / name).read_text())
        migration, = (SQL.parent / 'migrations').glob('*_batch21_cash_basis_and_history.sql')
        cls.run_sql(migration.read_text())
        cls.run_sql(migration.read_text())

    def setUp(self):
        # This scenario is transactional and owns its disposable fixture rows.
        # Keep the parent class's generic truncation away from the new foreign keys.
        pass

    def test_batch21_cash_history_and_owner_isolation(self):
        self.run_sql(Path(__file__).with_name('batch21_cash_history.sql').read_text())


if __name__ == "__main__":
    unittest.main()
