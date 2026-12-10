"""Offline PostgreSQL integration tests. Run directly with ATLAS_PG_BIN set."""

from concurrent.futures import ThreadPoolExecutor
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


if __name__ == "__main__":
    unittest.main()
