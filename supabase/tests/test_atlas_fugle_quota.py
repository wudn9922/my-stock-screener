"""Offline PostgreSQL integration tests. Run directly with ATLAS_PG_BIN set."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier
import unittest

if __package__:
    from .test_account_storage_permissions import _PostgresFixture
else:
    from test_account_storage_permissions import _PostgresFixture


MIGRATION = Path(__file__).resolve().parents[1] / "manual/atlas_fugle_quota.sql"
CLAIM = "select public.atlas_claim_fugle_request()"
QUOTA = "atlas_private.atlas_fugle_quota"


class FugleQuotaTests(_PostgresFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Exercise even the case where the exposed schema initially grants browser access.
        cls.run_sql("alter default privileges grant all on tables to anon, authenticated, service_role;")
        # Installing the limiter must not create any public account/grant tables.
        cls.public_tables = "select tablename from pg_tables where schemaname='public' order by tablename"
        cls.existing_tables = cls.run_sql(cls.public_tables)
        cls.run_sql(MIGRATION.read_text(encoding="utf-8"))

    def setUp(self):
        self.run_sql(f"truncate {QUOTA}; insert into {QUOTA}(singleton) values (true);")

    def service_scalar(self, query):
        return self.run_sql(f"set role service_role; {query}").splitlines()[-1]

    def test_only_service_may_claim_and_quota_is_not_public(self):
        self.assertEqual(self.run_sql(self.public_tables), self.existing_tables)
        self.assertEqual(self.run_sql(f"select relrowsecurity from pg_class where oid='{QUOTA}'::regclass"), "t")
        for role in ("anon", "authenticated"):
            for query in (f"select * from {QUOTA}", f"update {QUOTA} set claims='{{}}'", CLAIM):
                with self.subTest(role=role, query=query):
                    self.assertIn("permission denied", self.run_sql(f"set role {role}; {query}", success=False))
        self.assertEqual(self.service_scalar(CLAIM), "t")
        # Only claims can be changed by this invoker RPC; the Edge cannot delete or recreate the limiter.
        for stmt in (f"delete from {QUOTA}", f"insert into {QUOTA}(singleton) values (true)"):
            self.assertIn("permission denied", self.run_sql(f"set role service_role; {stmt}", success=False))

    def test_independent_clients_compete_for_one_remaining_slot(self):
        self.assertEqual(self.service_scalar(f"{CLAIM} from generate_series(1,46)"), "t")
        start = Barrier(8)

        def compete(_):
            start.wait()
            # run_sql opens a separate psql connection each time; no in-process counter.
            return self.service_scalar(CLAIM)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(compete, range(8)))
        self.assertCountEqual(results, ["t"] + ["f"] * 7)
        self.assertEqual(self.run_sql(f"select cardinality(claims) from {QUOTA}"), "47")

    def test_reapply_retains_rolling_quota(self):
        self.assertEqual(self.service_scalar(f"{CLAIM} from generate_series(1,47)"), "t")
        self.run_sql(MIGRATION.read_text(encoding="utf-8"))
        self.assertEqual(self.service_scalar(CLAIM), "f")
        # Simulate just one expiry without changing wall time, introducing sleeps or resetting the quota.
        self.run_sql(f"update {QUOTA} set claims[1]=clock_timestamp()-interval '61 seconds'")
        self.assertEqual(self.service_scalar(CLAIM), "t")
        self.assertEqual(self.service_scalar(CLAIM), "f")

    def test_missing_singleton_refuses_request(self):
        self.run_sql(f"delete from {QUOTA}")
        self.assertEqual(self.service_scalar(CLAIM), "f")


class FugleSelfGrantTests(_PostgresFixture):
    table = "public.atlas_fugle_self_grant"
    migration = MIGRATION.with_name("atlas_fugle_self_grant.sql")
    owner_key = "U" + "1" * 32
    line_key = "U" + "2" * 32
    email_key = "E" + "3" * 32

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_sql("alter default privileges grant all on tables to anon, authenticated;")
        cls.run_sql(cls.migration.read_text(encoding="utf-8"))

    def setUp(self):
        self.run_sql(f"truncate {self.table}")

    def test_service_role_owns_access_even_with_inherited_default_grants(self):
        self.assertEqual(self.run_sql(f"select relrowsecurity from pg_class where oid='{self.table}'::regclass"), "t")
        for role in ("anon", "authenticated"):
            for stmt in (f"select * from {self.table}", f"delete from {self.table}",
                         f"insert into {self.table}(owner_key, secondary_key) values ('{self.owner_key}', '{self.line_key}')"):
                with self.subTest(role=role, statement=stmt):
                    self.assertIn("permission denied", self.run_sql(f"set role {role}; {stmt}", success=False))

    def test_one_secondary_and_idempotent_migration_preserve_existing_grant(self):
        self.run_sql(f"set role service_role; insert into {self.table}(owner_key, secondary_key) values ('{self.owner_key}', '{self.line_key}')")
        self.run_sql(self.migration.read_text(encoding="utf-8"))
        self.assertEqual(self.run_sql(f"select secondary_key from {self.table}"), self.line_key)
        duplicate = f"insert into {self.table}(owner_key, secondary_key) values ('{self.owner_key}', '{self.email_key}')"
        self.assertIn("duplicate key", self.run_sql(f"set role service_role; {duplicate}", success=False))
        self.assertIn("check constraint", self.run_sql(
            f"set role service_role; update {self.table} set secondary_key=owner_key", success=False))
        self.run_sql(f"set role service_role; {duplicate} on conflict (owner_key) do update set secondary_key=excluded.secondary_key")
        self.assertEqual(self.run_sql(f"select secondary_key from {self.table}"), self.email_key)
        self.run_sql(f"set role service_role; delete from {self.table} where owner_key='{self.owner_key}'")
        self.assertEqual(self.run_sql(f"select count(*) from {self.table}"), "0")


SQL = MIGRATION.with_name("atlas_fugle_index_cache.sql")
TABLE = "atlas_private.fugle_index_cache"
DAY = "(clock_timestamp() at time zone 'Asia/Taipei')::date"
RPC = "select public.atlas_fugle_index_cache"


class IndexCacheTests(_PostgresFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_sql(SQL.read_text())

    def setUp(self):
        self.run_sql(f"update {TABLE} set expires='-infinity', lease=null, receipt=null")

    def read(self, kind, extra=""):
        query = f"{RPC}('IX0001','{kind}',{DAY}{extra})"
        return json.loads(self.run_sql("set role service_role; " + query).splitlines()[-1])

    def test_browser_cannot_read_or_reserve(self):
        for role in ("anon", "authenticated"):
            for query in (f"select * from {TABLE}", f"{RPC}('IX0001','live',{DAY})"):
                self.assertIn("permission denied", self.run_sql(f"set role {role}; {query}", success=False))

    def test_history_timeout_rate_limit_and_worker_death(self):
        where = "instrument='IX0001' and channel='history'"
        for failure in ("timeout", "rate-limit", "abandoned"):
            with self.subTest(failure=failure):
                self.run_sql(f"update {TABLE} set expires='-infinity' where {where}")
                lease = self.read("history")["lease"]
                if failure != "abandoned":
                    self.assertTrue(self.read("history", f""",'{lease}','{{"reason":"{failure}"}}'"""))
                self.assertEqual(self.run_sql(
                    f"select expires between clock_timestamp()+interval '595 seconds' "
                    f"and clock_timestamp()+interval '600 seconds' from {TABLE} where {where}"
                ), "t")
                self.run_sql(f"update {TABLE} set expires=clock_timestamp()+interval '5 seconds' where {where}")
                expected = "timeout" if failure == "abandoned" else failure
                self.assertEqual(self.read("history"), {"receipt": {"reason": expected}})
                self.assertFalse(self.read("history", f""",'{lease}','{{"value":true}}'"""))
                self.run_sql(f"update {TABLE} set expires='-infinity' where {where}")
                start = Barrier(6)

                def retry(_, start=start):
                    start.wait()
                    return self.read("history")

                with ThreadPoolExecutor(max_workers=6) as pool:
                    replies = list(pool.map(retry, range(6)))
                tokens = [r["lease"] for r in replies if "lease" in r]
                self.assertEqual(len(tokens), 1)
                self.assertFalse(self.read("history", f""",'{lease}','{{"value":false}}'"""))
                self.assertTrue(self.read("history", f""",'{tokens[0]}','{{"value":true}}'"""))
                self.assertEqual(self.read("history"), {"receipt": {"value": True}})
                self.assertEqual(self.run_sql(
                    f"select expires = ({DAY}+1)::timestamp at time zone 'Asia/Taipei' from {TABLE} where {where}"
                ), "t")

    def test_single_lease_per_channel_and_no_replay(self):
        for kind in ("live", "history"):
            start = Barrier(6)

            def compete(_, start=start, kind=kind):
                start.wait()
                return self.read(kind)

            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(compete, range(6)))
            tokens = [r["lease"] for r in results if "lease" in r]
            self.assertEqual(len(tokens), 1)
            self.assertEqual(results.count({"receipt": None}), 5)
            commit = f""",'{tokens[0]}','{{"reason":"timeout"}}'"""
            self.assertTrue(self.read(kind, commit))
            self.assertFalse(self.read(kind, commit))
            self.run_sql(SQL.read_text())
            self.assertEqual(self.read(kind), {"receipt": {"reason": "timeout"}})
            expiry = f"({DAY}+1)::timestamp at time zone 'Asia/Taipei'"
            if kind == "live":
                expiry = f"least({expiry},clock_timestamp()+interval '60 seconds')"
            else:
                # History failure cooldown spans midnight if the failure is near midnight.
                expiry = "clock_timestamp()+interval '10 minutes'"
            where = f"instrument='IX0001' and channel='{kind}'"
            self.assertEqual(self.run_sql(f"select expires <= {expiry} from {TABLE} where {where}"), "t")
            self.run_sql(f"update {TABLE} set expires='-infinity' where {where}")
            self.assertIn("lease", self.read(kind))
            self.assertFalse(self.read(kind, commit))


if __name__ == "__main__":
    unittest.main()
