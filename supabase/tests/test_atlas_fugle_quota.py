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


if __name__ == "__main__":
    unittest.main()
