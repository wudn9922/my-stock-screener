"""Offline PostgreSQL integration tests. Run directly with ATLAS_PG_BIN set."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import unittest

if __package__:
    from .test_account_storage_permissions import _PostgresFixture
else:
    from test_account_storage_permissions import _PostgresFixture


MIGRATION = Path(__file__).resolve().parents[1] / "manual/atlas_realtime_grants.sql"
CLAIM = "select public.atlas_claim_fugle_request()"
QUOTA = "atlas_private.atlas_fugle_quota"
GRANTS = "public.atlas_realtime_grants"
USER = "U" + "1" * 32


class FugleGrantTests(_PostgresFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Exercise even the case where the exposed schema initially grants browser access.
        cls.run_sql("alter default privileges grant all on tables to anon, authenticated, service_role;")
        cls.run_sql(MIGRATION.read_text(encoding="utf-8"))

    def setUp(self):
        self.run_sql(f"truncate {GRANTS}, {QUOTA}; insert into {QUOTA}(singleton) values (true);")

    def service_scalar(self, query):
        return self.run_sql(f"set role service_role; {query}").splitlines()[-1]

    def test_only_operator_can_grant_and_only_service_can_read_or_claim(self):
        self.assertEqual(self.service_scalar(f"select count(*) from {GRANTS}"), "0")
        for relation in (GRANTS, QUOTA):
            self.assertEqual(self.run_sql(f"select relrowsecurity from pg_class where oid='{relation}'::regclass"), "t")
        insert = f"insert into {GRANTS}(line_user_id) values ('{USER}')"
        for role in ("anon", "authenticated"):
            for query in (f"select * from {GRANTS}", insert, f"select * from {QUOTA}", CLAIM):
                with self.subTest(role=role, query=query):
                    error = self.run_sql(f"set role {role}; {query}", success=False)
                    self.assertIn("permission denied", error)
        for query in (insert, f"delete from {GRANTS}"):
            self.assertIn("permission denied", self.run_sql("set role service_role; " + query, success=False))
        # Linked email account keys are never grantable LINE identities.
        invalid = self.run_sql(f"insert into {GRANTS}(line_user_id) values ('E' || repeat('1',32))", success=False)
        self.assertIn("violates check constraint", invalid)
        self.run_sql(insert)
        self.assertEqual(self.service_scalar(f"select line_user_id from {GRANTS}"), USER)
        self.run_sql(f"delete from {GRANTS} where line_user_id='{USER}'")
        self.assertEqual(self.service_scalar(f"select count(*) from {GRANTS}"), "0")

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

    def test_reapply_retains_grants_and_rolling_quota(self):
        self.run_sql(f"insert into {GRANTS}(line_user_id) values ('{USER}')")
        self.assertEqual(self.service_scalar(f"{CLAIM} from generate_series(1,47)"), "t")
        self.run_sql(MIGRATION.read_text(encoding="utf-8"))
        self.assertEqual(self.service_scalar(CLAIM), "f")
        self.assertEqual(self.service_scalar(f"select line_user_id from {GRANTS}"), USER)
        # Simulate just one expiry without changing wall time, introducing sleeps or resetting the quota.
        self.run_sql(f"update {QUOTA} set claims[1]=clock_timestamp()-interval '61 seconds'")
        self.assertEqual(self.service_scalar(CLAIM), "t")
        self.assertEqual(self.service_scalar(CLAIM), "f")

    def test_missing_singleton_refuses_request(self):
        self.run_sql(f"delete from {QUOTA}")
        self.assertEqual(self.service_scalar(CLAIM), "f")


if __name__ == "__main__":
    unittest.main()
