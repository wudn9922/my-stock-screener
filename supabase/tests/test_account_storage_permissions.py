"""Exercise the manual storage-policy migration in a disposable native PostgreSQL cluster.

Run: ATLAS_PG_BIN=/path/to/postgres/bin python supabase/tests/test_account_storage_permissions.py -v
Requires PostgreSQL 15+ server/client binaries. No database URL, secrets or production database
are accepted: this suite creates its own trust-authenticated cluster under a temporary directory.
"""

import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

OWNER = "Ua0037dbd5037b64fc76804c60520ad76"
USER = "U11111111111111111111111111111111"
OTHER = "U22222222222222222222222222222222"
TABLES = (
    "groups",
    "stocks",
    "chart_drawings",
    "atlas_watchlists",
    "breakout_alert_state",
)
MIGRATION = (
    Path(__file__).resolve().parents[1] / "manual/account_storage_permissions.sql"
)


class _PostgresFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configured = os.environ.get("ATLAS_PG_BIN")
        cls.bin = (
            Path(configured)
            if configured
            else Path(shutil.which("initdb") or "/missing").parent
        )
        if not (cls.bin / "initdb").is_file() or not (cls.bin / "psql").is_file():
            if configured:
                raise RuntimeError("ATLAS_PG_BIN must contain both initdb and psql")
            raise unittest.SkipTest(
                "PostgreSQL binaries unavailable; set ATLAS_PG_BIN to run SQL integration tests"
            )
        cls.temporary = tempfile.TemporaryDirectory(prefix="atlas-policy-pg-")
        cls.root = Path(cls.temporary.name)
        cls.data = cls.root / "data"
        cls.socket = cls.root / "socket"
        cls.socket.mkdir()
        cls.log = cls.root / "postgres.log"
        cls.port = "55439"  # Socket lives in a fresh private directory; no TCP listener is used.
        subprocess.run(
            [
                str(cls.bin / "initdb"),
                "-D",
                str(cls.data),
                "-A",
                "trust",
                "--locale=C",
                "-E",
                "UTF8",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                str(cls.bin / "pg_ctl"),
                "-D",
                str(cls.data),
                "-l",
                str(cls.log),
                "-o",
                f"-k {cls.socket} -h '' -p {cls.port}",
                "start",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.psql = [
            str(cls.bin / "psql"),
            "-X",
            "-h",
            str(cls.socket),
            "-p",
            cls.port,
            "-U",
            getpass.getuser(),
            "-d",
            "postgres",
            "-At",
            "-v",
            "ON_ERROR_STOP=1",
        ]
        fixture = """
            create role anon;
            create role authenticated;
            create role service_role bypassrls;
        """
        for table in TABLES:
            fixture += f"""
                create table public.{table} (id serial primary key, line_user_id text not null, value text);
                grant all on public.{table} to anon, authenticated, service_role;
            """
        fixture += """
            create table public.index_configs (ticker text primary key, value text);
            grant all on public.index_configs to anon, authenticated, service_role;
            grant usage, select on all sequences in schema public to service_role;
        """
        cls.run_sql(fixture)
        cls.run_sql(MIGRATION.read_text())
        cls.run_sql((MIGRATION.parent / 'line_login_handoff.sql').read_text())
        # Real-PostgreSQL parse/apply guard (PL/pgSQL bodies are only compiled on a real server).
        cls.run_sql((MIGRATION.parent / 'atlas_holdings.sql').read_text())
        cls.run_sql((MIGRATION.parent / 'device_sessions.sql').read_text())
        cls.run_sql((MIGRATION.parent / 'web_push_subscriptions.sql').read_text())

    @classmethod
    def tearDownClass(cls):
        subprocess.run(
            [str(cls.bin / "pg_ctl"), "-D", str(cls.data), "-m", "immediate", "stop"],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.temporary.cleanup()

    @classmethod
    def run_sql(cls, text, success=True):
        result = subprocess.run(cls.psql, input=text, capture_output=True, text=True)
        if success and result.returncode:
            raise AssertionError(result.stderr)
        if not success and not result.returncode:
            raise AssertionError("SQL unexpectedly succeeded: " + text)
        return result.stdout.strip() if success else result.stderr

    def setUp(self):
        self.run_sql('truncate atlas_private.line_login_handoffs;')
        self.run_sql('truncate public.atlas_holdings, public.atlas_holding_accounts, atlas_private.device_sessions, atlas_private.web_push_subscriptions;')
        self.run_sql(
            "truncate public.atlas_storage_access, public.index_configs, "
            + ", ".join("public." + table for table in TABLES)
            + " restart identity;"
        )

    def grant(self, mode, user=USER):
        return self.run_sql(
            f"insert into public.atlas_storage_access(line_user_id,storage_mode,updated_by) values ('{user}','{mode}','{OWNER}') on conflict(line_user_id) do update set storage_mode=excluded.storage_mode,updated_by=excluded.updated_by;"
        )

class MexcHistorySqlTests(_PostgresFixture):
    def test_private_position_history_replay_partial_to_closed_and_owner_scope(self):
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        self.run_sql((MIGRATION.parent / "atlas_mexc_holdings.sql").read_text())
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_mexc_position_history.sql")
        self.run_sql(migration.read_text())
        self.run_sql(Path(__file__).with_name("mexc_position_history.sql").read_text())


class EventDigestSqlTests(_PostgresFixture):
    def test_cover_foreign_keys_without_exposing_digest_rows(self):
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_event_digest_foreign_key_indexes.sql")
        sql = migration.read_text()
        self.run_sql(sql)  # Both opt-in digest tables missing: applies as a no-op.
        self.assertEqual(self.run_sql("select to_regclass('public.atlas_event_digest_scans_owner_fk_idx') is null;"), 't')
        self.run_sql("create table public.atlas_event_digest_scans(line_user_id text);")
        self.run_sql(sql)  # Only one of the two tables exists.
        self.assertEqual(self.run_sql("select to_regclass('public.atlas_event_digest_scans_owner_fk_idx') is not null;"), 't')
        self.assertEqual(self.run_sql("select to_regclass('public.atlas_event_digest_receipts_owner_fk_idx') is null;"), 't')
        self.run_sql("drop table public.atlas_event_digest_scans;")
        self.run_sql((MIGRATION.parent / "atlas_event_digest.sql").read_text())
        self.run_sql(sql)
        self.run_sql(sql)
        self.run_sql(Path(__file__).with_name("event_digest_foreign_keys.sql").read_text())

    def test_cron_limits_opportunities_and_retains_recent_job_details(self):
        root = Path(__file__).parent
        self.run_sql((root / "event_digest_cron_fixture.sql").read_text())
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_event_digest_cron_budget.sql")
        sql = migration.read_text()
        # Every run_sql opens a new psql session. A setting executed by the
        # fixture connection cannot satisfy the migration's real session guard.
        guard = "Cron must already use UTC/GMT; no global setting is changed"
        self.assertIn(guard, self.run_sql(sql, success=False))
        self.assertIn(guard, self.run_sql("set cron.timezone='Asia/Taipei';\n" + sql, success=False))
        self.assertEqual(self.run_sql("select schedule from cron.job where jobid=1;"), '5-59 12 * * *')
        for timezone in ('UTC', 'GMT'):
            self.run_sql(f"set cron.timezone='{timezone}';\n" + sql)
        self.run_sql((root / "event_digest_cron.sql").read_text())

    def test_retry_budget_fairness_claims_receipts_and_next_day(self):
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        self.run_sql("create function public.digest_test_clock() returns timestamptz "
                     "language sql stable as $$ select current_setting('test.digest_now')::timestamptz $$")
        sql = (MIGRATION.parent / "atlas_event_digest.sql").read_text().replace(
            "pg_catalog.clock_timestamp()", "public.digest_test_clock()")
        self.run_sql(sql)
        self.run_sql(sql)  # manual migration is idempotent
        self.run_sql(Path(__file__).with_name("event_digest_delivery.sql").read_text())


class WebPushSqlTests(_PostgresFixture):
    P256DH = "B" + "A" * 86
    AUTH = "A" * 22

    def push(self, operation, account=USER, payload=None, role="service_role", success=True):
        body = json.dumps(payload or {}).replace("'", "''")
        result = self.run_sql(
            f"set role {role}; select public.atlas_web_push('{operation}', '{account}', '{body}'::jsonb);",
            success=success,
        )
        # psql prints the SET command tag first; the function result is the last line.
        return result.splitlines()[-1] if success else result

    def subscribe(self, endpoint, account=USER, limit=10):
        return json.loads(self.push("subscribe", account, {
            "endpoint": endpoint, "p256dh": self.P256DH, "auth": self.AUTH, "label": "iPhone", "limit": limit,
        }))

    def test_foreground_inbox(self):
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        self.subscribe("https://web.push.apple.com/test")
        migration = (MIGRATION.parent / "atlas_notification_inbox.sql").read_text()
        self.run_sql(migration)
        self.run_sql(migration)
        followup, = (MIGRATION.parent.parent / "migrations").glob("*_inbox_read_claim_retention.sql")
        self.run_sql(followup.read_text())
        self.run_sql(followup.read_text())
        self.run_sql(Path(__file__).with_name("notification_inbox.sql").read_text())

    def test_browsers_cannot_reach_the_table_or_function(self):
        for role in ("anon", "authenticated"):
            self.assertIn("permission denied", self.push("list", role=role, success=False))
            self.assertIn("permission denied", self.run_sql(
                f"set role {role}; select count(*) from atlas_private.web_push_subscriptions;", success=False))
        self.assertEqual(self.run_sql(
            "select relrowsecurity from pg_class where oid = 'atlas_private.web_push_subscriptions'::regclass;"), "t")

    def test_cap_keeps_newest_devices_and_reassigns_a_reused_endpoint(self):
        for index in range(12):
            result = self.subscribe(f"https://fcm.googleapis.com/fcm/send/{index}")
        self.assertEqual(result["count"], 10)
        listed = json.loads(self.push("list", payload={"endpoint": "https://fcm.googleapis.com/fcm/send/11"}))
        self.assertEqual(len(listed), 10)
        self.assertNotIn("endpoint", listed[0])
        self.assertEqual([row["current"] for row in listed].count(True), 1)
        self.assertEqual(listed[0]["host"], "fcm.googleapis.com")
        # The same browser logged in to another LINE account now belongs to that account only.
        self.subscribe("https://fcm.googleapis.com/fcm/send/11", account=OTHER)
        self.assertEqual(len(json.loads(self.push("targets"))), 9)
        self.assertEqual(len(json.loads(self.push("targets", account=OTHER))), 1)

    def test_report_marks_success_deletes_gone_and_drops_repeated_failures(self):
        ok = self.subscribe("https://web.push.apple.com/ok")["id"]
        gone = self.subscribe("https://web.push.apple.com/gone")["id"]
        failing = self.subscribe("https://web.push.apple.com/failing")["id"]
        foreign = self.subscribe("https://web.push.apple.com/foreign", account=OTHER)["id"]
        self.push("report", payload={"ok": [ok], "gone": [gone, foreign], "failed": [failing]})
        rows = {row["id"]: row for row in json.loads(self.push("list"))}
        self.assertEqual(set(rows), {ok, failing})
        self.assertIsNotNone(rows[ok]["last_success_at"])
        self.assertEqual(rows[failing]["failure_count"], 1)
        self.assertEqual(len(json.loads(self.push("targets", account=OTHER))), 1)
        for _ in range(19):
            self.push("report", payload={"failed": [failing]})
        self.assertEqual([row["id"] for row in json.loads(self.push("list"))], [ok])
        removed = json.loads(self.push("unsubscribe", payload={"id": ok}))
        self.assertEqual(removed["removed"], 1)

    def test_rejects_non_https_endpoints_and_malformed_keys(self):
        self.push("subscribe", payload={"endpoint": "http://fcm.googleapis.com/x", "p256dh": self.P256DH, "auth": self.AUTH}, success=False)
        self.push("subscribe", payload={"endpoint": "https://fcm.googleapis.com/x", "p256dh": "bad", "auth": self.AUTH}, success=False)
        self.push("list", account="not-a-line-id", success=False)


class AccountStorageSqlTests(_PostgresFixture):
    def test_owner_default_and_explicit_modes(self):
        for table in TABLES:
            self.run_sql(
                f"set role service_role; insert into public.{table}(line_user_id,value) values ('{OWNER}','owner');"
            )
        self.grant("device", OWNER)
        error = self.run_sql(
            f"set role service_role; insert into public.stocks(line_user_id) values ('{OWNER}');",
            success=False,
        )
        self.assertIn("Supabase persistence is not granted", error)
        self.assertEqual(self.run_sql("select count(*) from public.stocks;"), "1")

    def test_non_owner_default_cannot_write_any_personal_table(self):
        for table in TABLES:
            with self.subTest(table=table):
                error = self.run_sql(
                    f"set role service_role; insert into public.{table}(line_user_id) values ('{USER}');",
                    success=False,
                )
                self.assertIn("Supabase persistence is not granted", error)

    def test_none_and_device_block_insert_update_delete_without_deleting_existing_data(
        self,
    ):
        for mode in ("none", "device"):
            with self.subTest(mode=mode):
                self.grant("cloud")
                for table in TABLES:
                    self.run_sql(
                        f"set role service_role; insert into public.{table}(line_user_id,value) values ('{USER}','retained');"
                    )
                self.grant(mode)
                for table in TABLES:
                    for operation in (
                        f"insert into public.{table}(line_user_id) values ('{USER}')",
                        f"update public.{table} set value='changed' where line_user_id='{USER}'",
                        f"delete from public.{table} where line_user_id='{USER}'",
                    ):
                        error = self.run_sql(
                            "set role service_role; " + operation, success=False
                        )
                        self.assertIn("Supabase persistence is not granted", error)
                    self.assertEqual(
                        self.run_sql(
                            f"select count(*) from public.{table} where value='retained';"
                        ),
                        "1",
                    )
                self.run_sql(
                    "truncate " + ", ".join("public." + table for table in TABLES) + ";"
                )

    def test_cloud_account_can_insert_update_delete_but_cannot_transfer_row_ownership(
        self,
    ):
        self.grant("cloud")
        self.grant("cloud", OTHER)
        for table in TABLES:
            self.run_sql(
                f"set role service_role; insert into public.{table}(line_user_id,value) values ('{USER}','a'); update public.{table} set value='b' where line_user_id='{USER}';"
            )
            error = self.run_sql(
                f"set role service_role; update public.{table} set line_user_id='{OTHER}' where line_user_id='{USER}';",
                success=False,
            )
            self.assertIn("Personal data account cannot be changed", error)
            self.run_sql(
                f"set role service_role; delete from public.{table} where line_user_id='{USER}';"
            )
            self.assertEqual(self.run_sql(f"select count(*) from public.{table};"), "0")

    def test_direct_anon_and_authenticated_rest_paths_are_closed(self):
        for role in ("anon", "authenticated"):
            for table in (*TABLES, "atlas_storage_access"):
                for operation in (
                    f"select * from public.{table}",
                    f"delete from public.{table}",
                ):
                    error = self.run_sql(f"set role {role}; {operation}", success=False)
                    self.assertIn("permission denied", error)
            # Public market/index reads keep their pre-existing privilege.
            self.run_sql(f"set role {role}; select * from public.index_configs;")
            error = self.run_sql(
                f"set role {role}; insert into public.index_configs values ('^GSPC','x');",
                success=False,
            )
            self.assertIn("permission denied", error)

    def test_index_configuration_mutations_follow_owner_storage_policy(self):
        self.run_sql(
            "set role service_role; insert into public.index_configs values ('^GSPC','owner');"
        )
        self.grant("none", OWNER)
        for operation in (
            "update public.index_configs set value='changed'",
            "delete from public.index_configs",
            "insert into public.index_configs values ('^TWII','new')",
        ):
            error = self.run_sql("set role service_role; " + operation, success=False)
            self.assertIn("Supabase persistence is not granted", error)
        self.assertEqual(
            self.run_sql("select value from public.index_configs;"), "owner"
        )

    def test_policy_metadata_is_owner_marked_bounded_and_validated(self):
        error = self.run_sql(
            f"set role service_role; insert into public.atlas_storage_access(line_user_id,storage_mode,updated_by) values ('{USER}','cloud','{USER}');",
            success=False,
        )
        self.assertIn("owner does not match", error)
        self.grant("device")
        error = self.run_sql(
            f"update public.atlas_storage_access set line_user_id='{OTHER}' where line_user_id='{USER}';",
            success=False,
        )
        self.assertIn("Storage policy account cannot be changed", error)
        for field, value in (
            ("storage_mode", "paid"),
            ("line_user_id", "not-a-line-id"),
            ("label", "x" * 81),
        ):
            statement = f"insert into public.atlas_storage_access(line_user_id,storage_mode,label,updated_by) values ('{OTHER}','none','','{OWNER}');"
            error = self.run_sql(
                statement
                + f"update public.atlas_storage_access set {field}='{value}' where line_user_id='{OTHER}';",
                success=False,
            )
            self.assertIn("ERROR", error)
            self.run_sql(
                f"delete from public.atlas_storage_access where line_user_id='{OTHER}';"
            )
        self.run_sql(
            f"insert into public.atlas_storage_access(line_user_id,storage_mode,updated_by) select 'U' || lpad(to_hex(n),32,'0'),'device','{OWNER}' from generate_series(1,1999) n;"
        )
        self.assertEqual(
            self.run_sql("select count(*) from public.atlas_storage_access;"), "2000"
        )
        error = self.run_sql(
            f"insert into public.atlas_storage_access(line_user_id,storage_mode,updated_by) values ('{OTHER}','none','{OWNER}');",
            success=False,
        )
        self.assertIn("account limit reached", error)

    def test_policy_version_is_server_assigned(self):
        self.grant("device")
        first = self.run_sql(
            f"select updated_at from public.atlas_storage_access where line_user_id='{USER}';"
        )
        self.run_sql(
            f"update public.atlas_storage_access set updated_at='2000-01-01',storage_mode='cloud' where line_user_id='{USER}';"
        )
        second = self.run_sql(
            f"select updated_at from public.atlas_storage_access where line_user_id='{USER}';"
        )
        self.assertNotEqual(first, second)
        self.assertNotIn("2000-01-01", second)

    def test_reapplying_migration_preserves_existing_rows_and_grants(self):
        self.grant("cloud")
        self.run_sql(
            f"insert into public.stocks(line_user_id,value) values ('{USER}','preserved');"
        )
        self.run_sql(MIGRATION.read_text())
        self.assertEqual(self.run_sql("select value from public.stocks;"), "preserved")
        self.assertEqual(
            self.run_sql("select storage_mode from public.atlas_storage_access;"),
            "cloud",
        )

    def test_writer_waiting_for_revocation_cannot_use_old_permission(self):
        self.grant("cloud")
        # Hold the exact same per-user advisory lock as a policy update, then issue a write
        # from an independent connection. It must wait, reread policy after commit, and fail.
        revoker = subprocess.Popen(
            self.psql,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        writer = None
        try:
            revoker.stdin.write(
                f"begin; update public.atlas_storage_access set storage_mode='device' where line_user_id='{USER}'; select 'locked';\n"
            )
            revoker.stdin.flush()
            self.assertEqual(revoker.stdout.readline().strip(), "BEGIN")
            self.assertEqual(revoker.stdout.readline().strip(), "UPDATE 1")
            self.assertEqual(revoker.stdout.readline().strip(), "locked")
            writer = subprocess.Popen(
                self.psql,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            writer.stdin.write(
                f"set role service_role; insert into public.stocks(line_user_id) values ('{USER}');\n"
            )
            writer.stdin.flush()
            time.sleep(0.1)
            self.assertIsNone(writer.poll(), "writer did not wait for revoke lock")
            revoker.stdin.write("commit;\n")
            revoker.stdin.flush()
            revoker.communicate(timeout=5)
            _, stderr = writer.communicate(timeout=5)
            self.assertNotEqual(writer.returncode, 0)
            self.assertIn("Supabase persistence is not granted", stderr)
            self.assertEqual(self.run_sql("select count(*) from public.stocks;"), "0")
        finally:
            for process in (writer, revoker):
                if process and process.poll() is None:
                    process.kill()
                    process.communicate()


class LineLoginSqlTests(_PostgresFixture):
    def handoff(self, operation, intent='12345678-1234-4234-8234-123456789abc', read='a' * 64,
                write='b' * 64, bucket='c' * 64, ciphertext=None, network='d' * 64, code='e' * 64):
        quoted = lambda value: 'null' if value is None else "'" + value.replace("'", "''") + "'"
        sql = "set role service_role; select public.atlas_line_login_handoff(" + ','.join(
            quoted(v) for v in (operation, intent, read, write, bucket, ciphertext, network, code)) + ');'
        return json.loads(self.run_sql(sql).splitlines()[-1])

    def test_login_one_use_proofs_and_no_personal_rows(self):
        self.assertEqual(self.handoff('begin')['status'], 'pending')
        self.assertEqual(self.handoff('poll', read='d' * 64)['status'], 'missing')
        self.assertEqual(self.handoff('complete', write='d' * 64, ciphertext='encrypted')['status'], 'missing')
        self.assertEqual(self.handoff('complete', ciphertext='encrypted')['status'], 'complete')
        self.assertEqual(self.handoff('complete', ciphertext='replacement')['status'], 'used')
        self.assertEqual(self.handoff('poll'), dict(status='consumed', ciphertext='encrypted'))
        self.assertEqual(self.handoff('poll')['status'], 'missing')
        self.assertEqual(self.run_sql('select count(*) from atlas_private.line_login_handoffs;'), '0')
        self.assertEqual(self.run_sql('select count(*) from public.atlas_storage_access;'), '0')
        for table in TABLES:
            self.assertEqual(self.run_sql(f'select count(*) from public.{table};'), '0')

    def test_login_expiry_cancel_and_cleanup(self):
        self.handoff('begin')
        self.run_sql("update atlas_private.line_login_handoffs set expires_at=clock_timestamp()-interval '1 second';")
        self.assertEqual(self.handoff('complete', ciphertext='encrypted')['status'], 'missing')
        self.handoff('begin')
        self.assertEqual(self.handoff('cancel')['status'], 'consumed')
        self.assertEqual(self.handoff('complete', ciphertext='encrypted')['status'], 'missing')

    def test_login_capacity_and_caller_limit(self):
        for number in range(6):
            result = self.handoff('begin', intent=f'12345678-1234-4234-8234-{number:012d}')
            self.assertEqual(result['status'], 'pending' if number < 5 else 'busy')
        self.run_sql('truncate atlas_private.line_login_handoffs;')
        self.run_sql("""insert into atlas_private.line_login_handoffs(id,read_hash,write_hash,bucket)
          select md5(n::text)::uuid, repeat('a',64), repeat('b',64), md5(n::text)||md5(n::text)
          from generate_series(1,512) n;""")
        self.assertEqual(self.handoff('begin')['status'], 'busy')
        self.assertEqual(self.run_sql('select count(*) from atlas_private.line_login_handoffs;'), '512')

    def test_login_anon_authenticated_cannot_call_or_read_and_rpc_is_invoker(self):
        for role in ('anon', 'authenticated'):
            self.assertIn('permission denied', self.run_sql(f"set role {role}; select public.atlas_line_login_handoff('poll','12345678-1234-4234-8234-123456789abc');", success=False))
            self.assertIn('permission denied', self.run_sql(f'set role {role}; select * from atlas_private.line_login_handoffs;', success=False))
        self.assertEqual(self.run_sql("select prosecdef from pg_proc where oid='public.atlas_line_login_handoff(text,uuid,text,text,text,text,text,text)'::regprocedure;"), 'f')
        self.assertEqual(self.run_sql("select relrowsecurity from pg_class where oid='atlas_private.line_login_handoffs'::regclass;"), 't')

    def test_reverse_code_is_required_wrong_guesses_are_counted_and_fifth_deletes(self):
        self.handoff('begin')
        self.handoff('complete', ciphertext='encrypted')
        for _ in range(8):
            self.assertEqual(self.handoff('poll', code=None), dict(status='code_required'))
        self.assertEqual(self.run_sql('select failed_attempts from atlas_private.line_login_handoffs;'), '0')
        # The read proof remains necessary; its failure cannot consume another user's attempts.
        self.assertEqual(self.handoff('poll', read='f' * 64, code='f' * 64)['status'], 'missing')
        for remaining in (4, 3, 2, 1):
            self.assertEqual(self.handoff('poll', code='f' * 64), dict(status='wrong_code', attemptsRemaining=remaining))
        self.assertEqual(self.handoff('poll', code='f' * 64), dict(status='locked'))
        self.assertEqual(self.run_sql('select count(*) from atlas_private.line_login_handoffs;'), '0')
        self.assertEqual(self.handoff('poll')['status'], 'missing')

    def test_correct_code_after_wrong_code_is_one_use_and_cancel_never_returns_payload(self):
        self.handoff('begin')
        self.handoff('complete', ciphertext='encrypted')
        self.assertEqual(self.handoff('poll', code='f' * 64)['status'], 'wrong_code')
        self.assertEqual(self.handoff('poll'), dict(status='consumed', ciphertext='encrypted'))
        self.assertEqual(self.handoff('poll')['status'], 'missing')
        self.handoff('begin')
        self.handoff('complete', ciphertext='encrypted')
        self.assertEqual(self.handoff('cancel'), dict(status='consumed'))

    def test_different_or_missing_network_cannot_complete_and_never_changes_payload(self):
        self.handoff('begin')
        for network in ('f' * 64, None):
            self.assertEqual(self.handoff('complete', network=network, ciphertext='encrypted'), dict(status='network_mismatch'))
            self.assertEqual(self.handoff('poll', code=None), dict(status='pending'))
            self.assertEqual(self.run_sql('select ciphertext is null and code_hash is null from atlas_private.line_login_handoffs;'), 't')
        self.assertEqual(self.handoff('complete', ciphertext='encrypted')['status'], 'complete')
        self.assertEqual(self.handoff('poll')['ciphertext'], 'encrypted')

    def test_concurrent_wrong_guesses_cannot_exceed_five_or_release_identity(self):
        from concurrent.futures import ThreadPoolExecutor
        self.handoff('begin')
        self.handoff('complete', ciphertext='encrypted')
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: self.handoff('poll', code='f' * 64), range(8)))
        self.assertEqual(sorted(r['status'] for r in results), ['locked'] + ['missing'] * 3 + ['wrong_code'] * 4)
        self.assertTrue(all('ciphertext' not in r for r in results))
        self.assertEqual(self.handoff('poll')['status'], 'missing')

    def test_manual_upgrade_is_idempotent_and_legacy_inflight_rows_fail_closed(self):
        migration = (MIGRATION.parent / 'line_login_handoff.sql').read_text()
        # Recreate the actual prior shape, including its RPC overload and an in-flight row.
        self.run_sql("""alter table atlas_private.line_login_handoffs
          drop column network_hash, drop column code_hash, drop column failed_attempts;
          create function public.atlas_line_login_handoff(text,uuid,text,text,text,text)
          returns jsonb language sql as 'select ''{}''::jsonb';
          insert into atlas_private.line_login_handoffs(id,read_hash,write_hash,bucket,ciphertext)
          values ('12345678-1234-4234-8234-123456789abc',repeat('a',64),repeat('b',64),repeat('c',64),'old-encrypted');""")
        try:
            self.run_sql(migration)
            self.run_sql(migration)
            self.assertEqual(self.run_sql("select to_regprocedure('public.atlas_line_login_handoff(text,uuid,text,text,text,text)') is null;"), 't')
            self.assertEqual(self.handoff('poll')['status'], 'restart_required')
            self.assertEqual(self.run_sql('select count(*) from atlas_private.line_login_handoffs;'), '0')
            self.handoff('begin')
            self.run_sql('update atlas_private.line_login_handoffs set network_hash=null;')
            self.assertEqual(self.handoff('complete', ciphertext='encrypted')['status'], 'restart_required')
        finally:
            self.run_sql(migration)

    def test_login_concurrent_consumers_get_exactly_one_identity(self):
        from concurrent.futures import ThreadPoolExecutor
        self.handoff('begin')
        self.handoff('complete', ciphertext='encrypted')
        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda _: self.handoff('poll')['status'], range(2)))
        self.assertEqual(sorted(statuses), ['consumed', 'missing'])

ACCOUNT = "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"


def holding(identifier, symbol, quantity="1000", market="TW", currency="TWD"):
    return {"id": identifier, "accountId": ACCOUNT, "symbol": symbol, "market": market, "quantity": quantity,
            "averageCost": "612.5", "costCurrency": currency, "source": "import", "updatedAt": "2026-10-28T00:00:00Z"}


class HoldingsSqlTests(_PostgresFixture):
    def action(self, operation, owner=USER, payload=None, revision=None):
        body = json.dumps(payload or {}).replace("'", "''")
        expected = "null" if revision is None else str(revision)
        return json.loads(self.run_sql(
            f"set role service_role; select public.atlas_holdings_action('{operation}', '{owner}', '{body}'::jsonb, {expected});"
        ).splitlines()[-1])

    def replace(self, holdings, owner=USER, revision=None):
        account = {"id": ACCOUNT, "name": "凱基", "kind": "tw-broker", "currency": "TWD", "broker": "kgi"}
        return self.action("replaceAccount", owner, {"account": account, "holdings": holdings}, revision)

    def test_replace_list_revision_and_owner_isolation(self):
        created = self.replace([holding("0a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2330.TW"),
                                holding("1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "0050.TW", "0.5")])
        self.assertEqual(created["status"], "ok")
        account = created["document"]["accounts"][0]
        self.assertEqual((account["revision"], len(account["holdings"])), (1, 2))
        self.assertEqual(self.action("list", OTHER)["document"]["accounts"], [])
        # A stale revision never overwrites; another owner cannot touch the account.
        self.assertEqual(self.replace([], revision=0)["status"], "conflict")
        self.assertEqual(self.action("deleteAccount", OTHER, {"accountId": ACCOUNT}, 1)["status"], "conflict")
        self.assertEqual(self.run_sql("select count(*) from public.atlas_holdings;"), "2")
        replaced = self.replace([holding("2a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2317.TW")], revision=1)
        self.assertEqual([h["symbol"] for h in replaced["document"]["accounts"][0]["holdings"]], ["2317.TW"])

    def test_principal_validation_preservation_and_clear(self):
        account = {"id": ACCOUNT, "name": "凱基", "kind": "tw-broker", "currency": "TWD", "broker": "kgi"}
        for invalid in (None, 12, "0", "-1", "1e3", "0.1234567890123456789"):
            self.assertEqual(self.action("replaceAccount", payload={"account": dict(account, principal=invalid), "holdings": []})["status"], "invalid")
        created = self.action("replaceAccount", payload={"account": dict(account, principal="10000.0001"), "holdings": []})
        self.assertEqual(created["status"], "ok")
        replaced = self.replace([], revision=1)
        self.assertEqual(replaced["document"]["accounts"][0]["account"]["principal"], "10000.0001")
        row = holding("0a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2330.TW")
        upserted = self.action("upsert", payload={"accountId": ACCOUNT, "holding": row}, revision=2)
        self.assertEqual(upserted["document"]["accounts"][0]["account"]["principal"], "10000.0001")
        deleted = self.action("delete", payload={"accountId": ACCOUNT, "holdingId": row["id"]}, revision=3)
        self.assertEqual(deleted["document"]["accounts"][0]["account"]["principal"], "10000.0001")
        self.assertEqual(self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": "0"}, revision=4)["status"], "invalid")
        self.assertEqual(self.action("setPrincipal", payload={"accountId": ACCOUNT}, revision=4)["status"], "invalid")
        self.assertEqual(self.action("setPrincipal", OTHER, {"accountId": ACCOUNT, "principal": "99"}, 4)["status"], "conflict")
        self.assertEqual(self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": "99"}, revision=3)["status"], "conflict")
        edited = self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": "99.12"}, revision=4)
        self.assertEqual(edited["document"]["accounts"][0]["account"]["principal"], "99.12")
        cleared = self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": None}, revision=5)
        self.assertNotIn("principal", cleared["document"]["accounts"][0]["account"])
        self.assertNotIn("principal", self.action("list")["document"]["accounts"][0]["account"])

    def test_cash_ledger_basis_and_adjustment_are_owner_revision_checked(self):
        record = holding("0a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2330.TW")
        entry = self.replace([record])["document"]["accounts"][0]
        self.assertEqual(entry["revision"], 1)

        principal = {"accountId": ACCOUNT, "principal": "1000000"}
        self.assertEqual(self.action("setPrincipal", OTHER, principal, 1)["status"], "conflict")
        self.assertEqual(self.action("setPrincipal", USER, principal, 0)["status"], "conflict")
        reset = self.action("setPrincipal", USER, principal, 1)["document"]["accounts"][0]
        self.assertEqual(reset["revision"], 2)
        self.assertEqual(reset["account"]["principalOpening"], [["2330.TW", "1000", "612.5"]])
        self.assertRegex(reset["account"]["principalSetAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

        correction = {"id": "1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "amount": "-150.25", "note": "手動更正"}
        payload = {"accountId": ACCOUNT, "adjustment": correction}
        for bad in (
            dict(correction, id=correction["id"] + "x"), dict(correction, amount="99junk"),
            dict(correction, amount="0"), dict(correction, amount=50),
            dict(correction, amount="0.1234567890123456789"), dict(correction, note=" "),
            dict(correction, note="line\nbreak"), dict(correction, at="1999-01-01T00:00:00Z"),
        ):
            with self.subTest(bad=bad):
                self.assertEqual(self.action("adjustCash", USER, dict(payload, adjustment=bad), 2)["status"], "invalid")
        self.assertEqual(self.action("adjustCash", OTHER, payload, 2)["status"], "conflict")
        self.assertEqual(self.action("adjustCash", USER, payload, 1)["status"], "conflict")
        adjusted = self.action("adjustCash", USER, payload, 2)["document"]["accounts"][0]
        self.assertEqual(adjusted["revision"], 3)
        self.assertEqual(len(adjusted["account"]["cashAdjustments"]), 1)
        self.assertEqual(adjusted["account"]["cashAdjustments"][0]["amount"], "-150.25")
        self.assertRegex(adjusted["account"]["cashAdjustments"][0]["at"], r"^\d{4}-\d{2}-\d{2}T.*Z$")
        self.assertEqual(self.action("adjustCash", USER, payload, 3)["status"], "conflict")

        legacy = self.replace([dict(record, quantity="500")], revision=3)["document"]["accounts"][0]
        for key in ("principal", "principalSetAt", "principalOpening", "cashAdjustments"):
            self.assertEqual(legacy["account"][key], adjusted["account"][key])
        updated = self.action("setPrincipal", USER, dict(principal, principal="1100000"), 4)
        self.assertEqual(updated["document"]["accounts"][0]["account"]["principalOpening"], [["2330.TW", "500", "612.5"]])
        # The same text keeps the start; the same number written differently restarts it in one update.
        same = self.action("setPrincipal", USER, dict(principal, principal="1100000"), 5)["document"]["accounts"][0]["account"]
        self.assertEqual(same["principalSetAt"], updated["document"]["accounts"][0]["account"]["principalSetAt"])
        time.sleep(0.005)
        again = self.action("setPrincipal", USER, dict(principal, principal="1100000.0"), 6)["document"]["accounts"][0]["account"]
        self.assertGreater(again["principalSetAt"], same["principalSetAt"])
        self.assertEqual((again["principal"], again["principalOpening"]), ("1100000.0", [["2330.TW", "500", "612.5"]]))
        cleared = self.action("setPrincipal", USER, dict(principal, principal=None), 7)
        self.assertNotIn("principalOpening", cleared["document"]["accounts"][0]["account"])

    def test_replace_with_sales_is_one_revision_checked_transaction(self):
        tsm = dict(holding("0a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2330.TW"), averageCost="1900")
        fox = dict(holding("1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2317.TW", "2000"), averageCost="210")
        book = self.replace([tsm, fox])["document"]["accounts"][0]
        funded = self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": "3000000"}, revision=book["revision"])["document"]["accounts"][0]
        sale = {"id": "6a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "basisId": "7a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "symbol": "2317.TW", "price": "229"}
        payload = {"account": funded["account"], "holdings": [tsm], "sales": [sale]}
        self.assertEqual(self.action("replaceWithSales", OTHER, payload, 2)["status"], "conflict")
        self.assertEqual(self.action("replaceWithSales", payload=dict(payload, sales=[sale, sale]), revision=2)["status"], "invalid")
        self.assertEqual(self.action("replaceWithSales", payload=dict(payload, holdings=[tsm, fox]), revision=2)["status"], "invalid")
        self.assertEqual(self.action("list")["document"]["accounts"][0], funded)
        saved = self.action("replaceWithSales", payload=payload, revision=2)["document"]["accounts"][0]
        self.assertEqual(saved["revision"], 3)
        self.assertEqual(len(saved["holdings"]), 1)
        self.assertEqual([r["amount"] for r in saved["account"]["cashAdjustments"]], ["458000", "-420000"])
        self.assertEqual(saved["account"]["principal"], "3000000")
        self.assertEqual(self.action("replaceWithSales", payload=payload, revision=2)["status"], "conflict")
        self.assertEqual(self.action("replaceWithSales", payload=payload, revision=3)["status"], "invalid")
        self.assertEqual(self.action("list")["document"]["accounts"][0], saved)

    def test_principal_edit_keeps_mexc_snapshot_revision_and_sync_preserves_principal(self):
        self.run_sql((MIGRATION.parent / "atlas_mexc_holdings.sql").read_text())
        try:
            account = {"id": ACCOUNT, "name": "MEXC", "kind": "crypto-exchange", "currency": "USDT", "broker": "mexc"}
            self.assertEqual(self.action("replaceAccount", payload={"account": account, "holdings": []})["status"], "ok")
            self.run_sql(f"insert into atlas_private.atlas_mexc_connections(line_user_id,account_id,credential,key_last4,snapshot_id,holding_revision,needs_review,balances,quotes) values ('{USER}','{ACCOUNT}','{{}}','test','{ACCOUNT}',1,false,'[]','{{}}');")
            result = self.action("setPrincipal", payload={"accountId": ACCOUNT, "principal": "2000"}, revision=1)
            self.assertEqual(result["document"]["accounts"][0]["revision"], 2)
            self.assertEqual(self.run_sql("select holding_revision || ':' || needs_review::text from atlas_private.atlas_mexc_connections;"), "2:false")
            def mexc(operation, payload):
                body = json.dumps(payload).replace("'", "''")
                return json.loads(self.run_sql(f"set role service_role; select public.atlas_mexc_action('{operation}','{USER}','{body}'::jsonb);").splitlines()[-1])
            request_id = "1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d"
            args = {"accountId": ACCOUNT, "purpose": "sync", "requestId": request_id}
            self.assertEqual(mexc("claim", args)["status"], "ok")
            sync = mexc("finish", dict(args, expectedRevision=2, balances=[], quotes={}))
            self.assertEqual(sync["status"], "ok")
            self.assertEqual(sync["document"]["accounts"][0]["account"]["principal"], "2000")
            self.assertEqual(sync["connections"][0]["holdingRevision"], 3)
        finally:
            self.run_sql("drop function public.atlas_mexc_action(text,text,jsonb); drop table atlas_private.atlas_mexc_connections,atlas_private.atlas_mexc_rate_limits;")

    def test_invalid_market_and_duplicates_change_nothing(self):
        self.replace([holding("0a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2330.TW")])
        wrong = holding("1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "AAPL", market="US", currency="USD")
        self.assertEqual(self.action("upsert", USER, {"accountId": ACCOUNT, "holding": wrong}, 1)["status"], "invalid")
        twice = [holding("1a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2317.TW"), holding("2a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d", "2317.TW")]
        self.assertEqual(self.replace(twice, revision=1)["status"], "invalid")
        self.assertEqual(self.run_sql("select string_agg(symbol, ',') from public.atlas_holdings;"), "2330.TW")

    def test_browsers_cannot_read_or_call(self):
        for role in ("anon", "authenticated"):
            self.assertEqual(self.run_sql(
                f"select has_table_privilege('{role}','public.atlas_holdings','select')::text"
                f" || has_function_privilege('{role}','public.atlas_holdings_action(text,text,jsonb,bigint)','execute')::text;"), "falsefalse")


class DeviceSessionSqlTests(_PostgresFixture):
    def test_create_use_revoke(self):
        call = lambda op, user="null": json.loads(self.run_sql(
            f"set role service_role; select public.atlas_device_session('{op}', repeat('a',64), {user});").splitlines()[-1])
        self.assertEqual(call("create", f"'{USER}'")["status"], "created")
        self.assertEqual(call("use"), {"status": "active", "userId": USER})
        self.assertEqual(call("revoke")["status"], "revoked")
        self.assertEqual(call("use")["status"], "missing")



class AccountLinksSqlTests(_PostgresFixture):
    def test_upgrade_preserves_legacy_rows_and_enforces_account_link_rules(self):
        auth_a = "a3dc82ec-d1fd-4cb0-8cf0-e1fe1faad7aa"
        auth_b = "b3dc82ec-d1fd-4cb0-8cf0-e1fe1faad7bb"
        email_key = "E" + auth_b.replace("-", "")
        self.run_sql(f'''
          create schema auth;
          create table auth.users (id uuid primary key);
          insert into auth.users values ('{auth_a}'), ('{auth_b}');
          alter table public.atlas_watchlists add constraint existing_owner_check
            check (line_user_id ~ '^U[0-9a-f]{{32}}$');
          insert into public.atlas_watchlists (line_user_id, value) values ('{OWNER}', 'legacy');
        ''')
        quota = (MIGRATION.parent / "atlas_market_chart_quota.sql").read_text()
        self.run_sql(quota.replace("^[UE][0-9a-f]{32}$", "^U[0-9a-f]{32}$"))
        migration = (MIGRATION.parent / "atlas_account_links.sql").read_text()
        self.run_sql(migration)
        self.run_sql(migration)
        self.assertEqual(self.run_sql("select value from public.atlas_watchlists"), "legacy")
        self.assertEqual(self.run_sql('''
          select relrowsecurity from pg_class where oid = 'public.atlas_account_links'::regclass;
        '''), "t")
        for role in ("anon", "authenticated"):
            self.assertIn("permission denied", self.run_sql(
                f"set role {role}; select * from public.atlas_account_links;", success=False,
            ))
            self.assertIn("permission denied", self.run_sql(
                f"set role {role}; select public.atlas_update_account_link('account.createEmailAccount', '{auth_a}', null);",
                success=False,
            ))
        def action(operation, auth, recipient=None):
            line_arg = f"'{recipient}'" if recipient else "null"
            return f"set role service_role; select public.atlas_update_account_link('{operation}', '{auth}', {line_arg});"

        self.assertEqual(json.loads(self.run_sql(action("account.linkLine", auth_a, OWNER)).splitlines()[-1]),
                         {"accountKey": OWNER, "lineUserId": OWNER})
        self.assertIn("duplicate key", self.run_sql(action("account.linkLine", auth_b, OWNER), success=False))
        self.assertEqual(json.loads(self.run_sql(action("account.createEmailAccount", auth_b)).splitlines()[-1]),
                         {"accountKey": email_key, "lineUserId": None})
        self.assertEqual(json.loads(self.run_sql(action("account.linkLine", auth_b, USER)).splitlines()[-1]),
                         {"accountKey": email_key, "lineUserId": USER})
        self.assertEqual(json.loads(self.run_sql(action("account.unlinkLine", auth_b, USER)).splitlines()[-1]),
                         {"accountKey": email_key, "lineUserId": None})
        self.assertEqual(json.loads(self.run_sql(action("account.unlinkLine", auth_a, OWNER)).splitlines()[-1]), {"needsLink": True})
        self.assertEqual(self.run_sql("select line_user_id from public.atlas_watchlists where value = 'legacy'"), OWNER)

        self.run_sql(f'''
          insert into public.atlas_storage_access (line_user_id, storage_mode, updated_by)
            values ('{email_key}', 'cloud', '{OWNER}');
          set role service_role;
          insert into public.atlas_watchlists (line_user_id, value) values ('{email_key}', 'email');
        ''')
        answer = self.run_sql(f'''
          set role service_role;
          select public.atlas_market_chart_quota('{email_key}', 10, 10, 10)::jsonb->>'allowed';
        ''')
        self.assertEqual(answer.splitlines()[-1], "true")



class BreakoutLineAdmissionSqlTests(_PostgresFixture):
    def test_final_snapshot_enforces_generation_owner_consent_and_storage(self):
        address = "d4dc82ec-d1fd-4cb0-8cf0-e1fe1faad7dd"
        native_address = "e4dc82ec-d1fd-4cb0-8cf0-e1fe1faad7ee"
        account = "E" + address.replace("-", "")
        self.run_sql(f'''
            create schema auth;
            create table auth.users (id uuid primary key);
            insert into auth.users values ('{address}'), ('{native_address}');
        ''')
        self.run_sql((MIGRATION.parent / "atlas_account_links.sql").read_text())
        self.run_sql((MIGRATION.parent / "atlas_alert_settings.sql").read_text())
        migration = (MIGRATION.parents[1] / "migrations/20261219032822_breakout_line_admission.sql").read_text()

        def link(operation, auth_id=address, target=None):
            dest = f"'{target}'" if target else "null"
            return self.run_sql(
                f"set role service_role; select public.atlas_update_account_link('account.{operation}', '{auth_id}', {dest});"
            )

        def generation():
            return self.run_sql(
                f"select breakout_line_generation from public.atlas_account_links where account_key = '{account}';"
            )

        def proof(owner, recipient, version, generation=None):
            values = [f"atlas-breakout-line-consent-v{version}", owner, recipient]
            prefix = ""
            if version == 2:
                prefix = "v2:"
                values.append(generation)
            return prefix + hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()

        def save(owner, fingerprint):
            settings = json.dumps({"breakoutLine": fingerprint})
            self.run_sql(f'''
                set role service_role;
                insert into public.atlas_alert_settings(line_user_id, settings) values ('{owner}', '{settings}'::jsonb)
                on conflict(line_user_id) do update set settings = excluded.settings;
            ''')

        def args(owner=account, recipient=USER, generation=None, start="null"):
            value = f"'{generation}'" if generation else "null"
            return f"'{owner}','{recipient}',{value},{start}"

        def admit(owner=account, recipient=USER, generation=None, start="null"):
            return self.run_sql(f'''
                set role service_role; select public.atlas_breakout_line_admit({args(owner, recipient, generation, start)});
            ''').splitlines()[-1]

        self.run_sql(f'''
            insert into public.atlas_storage_access(line_user_id, storage_mode, updated_by)
            values ('{account}','cloud','{OWNER}'), ('{USER}','cloud','{OWNER}');
        ''')
        link("createEmailAccount")
        link("linkLine", target=USER)
        self.run_sql(migration)
        first = generation()
        self.assertRegex(first, r"^[0-9a-f-]{36}$")
        self.run_sql(migration)
        self.assertEqual(generation(), first)
        link("linkLine", target=USER)
        self.assertEqual(generation(), first)

        for role in ("anon", "authenticated"):
            self.assertIn("permission denied", self.run_sql(f'''
                set role {role}; select public.atlas_breakout_line_admit({args(generation=first)});
            ''', success=False))

        self.assertEqual(admit(generation=first), "f")
        save(account, proof(account, USER, 1))
        self.assertEqual(admit(generation=first), "f")
        save(account, proof(account, USER, 2, first))
        self.assertEqual(admit(generation=first), "t")
        self.assertEqual(admit(generation=first, start="'2000-01-01T00:00:00Z'"), "f")
        self.assertEqual(admit(generation=first, start="statement_timestamp()"), "t")
        self.assertEqual(admit(recipient=OTHER, generation=first), "f")
        link("unlinkLine", target=USER)
        self.assertNotEqual(generation(), first)
        self.assertEqual(admit(generation=first), "f")
        link("linkLine", target=USER)
        relinked = generation()
        self.assertNotEqual(relinked, first)
        self.assertEqual(admit(generation=first), "f")
        self.assertEqual(admit(generation=relinked), "f")
        save(account, proof(account, USER, 2, relinked))
        self.assertEqual(admit(generation=relinked), "t")
        link("unlinkLine", target=USER)
        link("linkLine", target=OTHER)
        changed = generation()
        self.assertEqual(admit(generation=relinked), "f")
        self.assertEqual(admit(recipient=OTHER, generation=changed), "f")
        save(account, proof(account, OTHER, 2, changed))
        self.assertEqual(admit(recipient=OTHER, generation=changed), "t")
        self.run_sql(f"update public.atlas_storage_access set storage_mode='device' where line_user_id='{account}';")
        self.assertEqual(admit(recipient=OTHER, generation=changed), "f")

        # Native LINE owner has not changed when adding/removing optional email login.
        link("linkLine", native_address, USER)
        save(USER, proof(USER, USER, 2))
        self.assertEqual(admit(owner=USER), "t")
        self.assertEqual(admit(owner=USER, generation=first), "f")
        link("unlinkLine", native_address, USER)
        self.assertEqual(admit(owner=USER), "t")
        save(USER, None)
        self.assertEqual(admit(owner=USER), "f")


class AccountSearchSqlTests(_PostgresFixture):
    def test_admin_search_restricts_and_joins_linked_email(self):
        auth_user = "c4dc82ec-d1fd-4cb0-8cf0-e1fe1faad7cc"
        account = "E" + auth_user.replace("-", "")
        email = "atlas-search@example.invalid"
        self.run_sql(f'''
          create schema auth;
          create table auth.users (id uuid primary key, email text);
          insert into auth.users values ('{auth_user}', '{email}');
        ''')
        self.run_sql((MIGRATION.parent / "atlas_account_links.sql").read_text())
        sql = (MIGRATION.parent / "atlas_admin_account_search.sql").read_text()
        self.run_sql(sql)
        self.run_sql(sql)
        self.run_sql(f'''
          insert into public.atlas_account_links (auth_user_id, account_key) values ('{auth_user}', '{account}');
          insert into public.atlas_storage_access (line_user_id, storage_mode, updated_by) values ('{USER}', 'device', '{OWNER}');
        ''')
        for role in ("anon", "authenticated"):
            for rpc in ("public.atlas_admin_find_accounts", "atlas_private.find_atlas_accounts"):
                denied = self.run_sql(
                    f"set role {role}; select * from {rpc}('{OWNER}', '{email}');", success=False,
                )
                self.assertIn("permission denied", denied)
        denied = self.run_sql(
            f"set role service_role; select * from public.atlas_admin_find_accounts('{USER}', '{email}');", success=False,
        )
        self.assertIn("Admin account required", denied)
        self.assertEqual(self.run_sql("select has_column_privilege('service_role', 'auth.users', 'email', 'select')"), "f")
        for query in (account, email.upper()):
            found = self.run_sql(
                f"set role service_role; select row_to_json(result) from public.atlas_admin_find_accounts('{OWNER}', '{query}') result;",
            ).splitlines()[-1]
            self.assertEqual(json.loads(found), {"account_key": account, "email": email})
        for key in (OWNER, USER):
            found = self.run_sql(
                f"set role service_role; select row_to_json(result) from public.atlas_admin_find_accounts('{OWNER}', '{key}') result;",
            ).splitlines()[-1]
            self.assertEqual(json.loads(found), {"account_key": key, "email": None})
        invalid = self.run_sql(
            f"set role service_role; select * from public.atlas_admin_find_accounts('{OWNER}', '%');", success=False,
        )
        self.assertIn("Invalid account query", invalid)

class MonitorStateReadTests(_PostgresFixture):
    def test_shares_one_read_with_owner_policy_and_scopes_by_group(self):
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        self.run_sql("grant select on public.breakout_alert_state to service_role;")
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_monitor_state_read_batch.sql")
        self.run_sql(migration.read_text())
        self.run_sql(migration.read_text())
        self.run_sql(Path(__file__).with_name("monitor_state_read.sql").read_text())


class StableAlertClaimsTests(_PostgresFixture):
    def test_concurrent_cloud_alerts_claim_once_and_only_their_own_token_can_release(self):
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        sql, = (MIGRATION.parent.parent / "migrations").glob("*_stable_alert_claim.sql")
        self.run_sql(sql.read_text())
        self.run_sql(sql.read_text())

        event = "8dc7147b-b142-5114-8d03-08a4658bef37"
        first_token = "11111111-1111-4111-8111-111111111111"
        second_token = "22222222-2222-4222-8222-222222222222"
        session = self.run_sql("select date_trunc('day', statement_timestamp());")
        epoch = f"timestamptz '{session}'"

        def call(token, *, account=USER, scope="monitor", operation="claim", day=epoch):
            return f"select public.atlas_stable_alert_claim('{account}','{event}','{scope}',{day},'{token}','{operation}');"

        def wait_event(application, predicate):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                observed = self.run_sql(f"select exists(select 1 from pg_stat_activity where application_name='{application}' and {predicate});")
                if observed == "t":
                    return
                time.sleep(0.02)
            self.fail(f"did not observe the expected separate PostgreSQL transaction: {application}")

        psql = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        one = subprocess.Popen(self.psql, **psql)  # noqa: S603 - fixed local socket fixture argv
        two = None
        try:
            one.stdin.write("set application_name='atlas_claim_first';\n"
                            "begin; set local role service_role;\n" + call(first_token) + "\n")
            one.stdin.flush()
            wait_event("atlas_claim_first", "state='idle in transaction'")
            two = subprocess.Popen(self.psql, **psql)  # noqa: S603 - fixed local socket fixture argv
            two.stdin.write("set application_name='atlas_claim_second';\n"
                            "set role service_role;\n" + call(second_token) + "\n")
            two.stdin.flush()
            wait_event("atlas_claim_second", "wait_event_type='Lock'")
            first_out, first_err = one.communicate("commit;\n", timeout=10)
            self.assertEqual((one.returncode, first_err, first_out.splitlines()[-2:]), (0, "", ["t", "COMMIT"]))
            second_out, second_err = two.communicate(timeout=10)
            self.assertEqual((two.returncode, second_err, second_out.splitlines()[-1:]), (0, "", ["f"]))
        finally:
            for process in (one, two):
                if process is not None and process.poll() is None:
                    process.kill()
                    process.communicate(timeout=10)

        def service(statement):
            return self.run_sql("set role service_role;" + statement).splitlines()[-1]

        self.assertEqual(service(call(second_token, operation="release")), "f")
        self.assertEqual(service(call(second_token, account=OTHER)), "t")
        self.assertEqual(service(call(second_token, scope="edge")), "t")
        self.assertEqual(service(call(first_token, operation="release")), "t")
        self.assertEqual(service(call(second_token)), "t")
        self.assertEqual(service(call(first_token, day="clock_timestamp()-interval '73 hours'")), "f")
        self.assertEqual(service(call(first_token, day="clock_timestamp()+interval '1 hour'")), "f")
        self.assertEqual(service(call(first_token, account="E" + "9" * 32)), "f")
        expired = "d8cbcb72-c91d-508e-b1e0-2cc2631e1a2c"
        self.run_sql(f"insert into atlas_private.stable_alert_claims values ('{USER}','{expired}','edge',"
                     f"'{first_token}',clock_timestamp()-interval '8 days');")
        service(call(first_token))
        self.assertEqual(self.run_sql(f"select count(*) from atlas_private.stable_alert_claims where event_id='{expired}';"), "0")
        for role in ("anon", "authenticated"):
            self.assertEqual(self.run_sql(f"select has_function_privilege('{role}',"
                "'public.atlas_stable_alert_claim(text,uuid,text,timestamptz,uuid,text)','EXECUTE');"), "f")
            self.assertEqual(self.run_sql(f"select has_table_privilege('{role}',"
                "'atlas_private.stable_alert_claims','SELECT,INSERT,UPDATE,DELETE');"), "f")


    def test_repeated_claim_by_the_owning_attempt_is_idempotent_and_nobody_elses_is(self):
        migrations = MIGRATION.parent.parent / "migrations"
        original, = migrations.glob("*_stable_alert_claim.sql")
        idempotent, = migrations.glob("*_stable_alert_claim_idempotent.sql")
        self.run_sql(original.read_text())
        self.run_sql("truncate atlas_private.stable_alert_claims;")
        self.grant("cloud", USER)
        self.grant("cloud", OTHER)
        event = "5a0c1f0e-4b0f-5d43-9f1c-0b9d3f1f7a11"
        mine, theirs = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        day = "date_trunc('day', statement_timestamp())"

        def ask(attempt, *, account=USER, scope="monitor", operation="claim", start=day):
            return self.run_sql("set role service_role; select public.atlas_stable_alert_claim("
                                f"'{account}','{event}','{scope}',{start},'{attempt}','{operation}');").splitlines()[-1]

        self.assertEqual([ask(mine), ask(mine)], ["t", "f"])  # the deployed function
        # Before the migration the owner recovers a lost reply by releasing its own row.
        self.assertEqual([ask(theirs, operation="release"), ask(mine, operation="release"), ask(mine)], ["f", "t", "t"])
        self.run_sql(idempotent.read_text())
        self.run_sql(idempotent.read_text())
        self.assertEqual([ask(mine), ask(mine), ask(theirs), ask(mine)], ["t", "t", "f", "t"])
        self.assertEqual(ask(mine, start=f"{day} - interval '1 day'"), "f")
        self.assertEqual([ask(theirs, scope="edge"), ask(mine, scope="edge")], ["t", "f"])
        self.assertEqual([ask(theirs, account=OTHER), ask(mine, account=OTHER)], ["t", "f"])
        self.assertEqual(self.run_sql("select count(*) from atlas_private.stable_alert_claims;"), "3")
        self.assertEqual([ask(mine, operation="release"), ask(mine, operation="release")], ["t", "f"])
        self.assertEqual([ask(theirs), ask(mine)], ["t", "f"])
        self.grant("none", USER)
        self.assertEqual(ask(theirs), "f")  # a revoked grant also stops the owning attempt
        self.assertEqual(self.run_sql("select string_agg(r, ',' order by r) from unnest(array['anon','authenticated',"
            "'service_role']) r where has_function_privilege(r,"
            "'public.atlas_stable_alert_claim(text,uuid,text,timestamptz,uuid,text)','EXECUTE');"), "service_role")
        self.assertEqual(self.run_sql("select prosecdef::text || ' ' || array_to_string(proconfig, ',') from pg_proc "
            "where proname='atlas_stable_alert_claim';"), 'false search_path=""')


class PublicApiPrivilegesTests(_PostgresFixture):
    def test_project_defaults_commit_under_a_non_owner_of_the_managed_extension(self):
        root = Path(__file__).parent
        self.run_sql((root / "net_http_execute_privileges_fixture.sql").read_text())
        self.run_sql("alter table public.index_configs owner to atlas_public_migration_fixture;")
        as_migration_owner = "set role atlas_public_migration_fixture;\n"
        self.run_sql(as_migration_owner + (root / "public_api_privileges_fixture.sql").read_text())
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_tighten_public_api_privileges.sql")
        sql = as_migration_owner + migration.read_text()
        self.run_sql(sql)
        self.run_sql(sql)
        self.run_sql(as_migration_owner + (root / "public_api_privileges.sql").read_text())
        self.assertEqual(self.run_sql("select has_function_privilege('anon','net.http_post(text)','EXECUTE');"), 't')
        self.run_sql("create role inherited_fixture; grant inherited_fixture to anon;"
                     "grant execute on function public.atlas_alert_settings_updated_at() to inherited_fixture;")
        self.assertIn("retain EXECUTE", self.run_sql(sql, success=False))


class OptionalNetPrivilegesTests(_PostgresFixture):
    def test_optional_extension_revoke_verifies_authority_and_preserves_trusted_callers(self):
        root = Path(__file__).parent
        sql = (MIGRATION.parent / "net_http_execute_privileges.sql").read_text()
        self.run_sql(sql)  # No pg_net schema: there is nothing to change.
        self.run_sql((root / "net_http_execute_privileges_fixture.sql").read_text())
        ordinary = "set role atlas_public_migration_fixture;\n"
        as_extension_owner = "set role pgnet_extension_owner_fixture;\n"
        err = self.run_sql(ordinary + sql, success=False)
        self.assertRegex(err, r"retain EXECUTE|permission denied")
        self.assertEqual(self.run_sql("select has_function_privilege('anon','net.http_post(text)','EXECUTE');"), 't')

        self.run_sql(as_extension_owner + "revoke execute on function net.http_post(text) from service_role;")
        self.assertIn("would remove existing EXECUTE for trusted role service_role",
                      self.run_sql(as_extension_owner + sql, success=False))
        self.assertEqual(self.run_sql("select has_function_privilege('anon','net.http_post(text)','EXECUTE');"), 't')
        self.run_sql(as_extension_owner + "grant execute on function net.http_post(text) to service_role;")
        self.run_sql(as_extension_owner + sql)
        self.run_sql(as_extension_owner + sql)
        for role in ("anon", "authenticated", "service_role"):
            expected = 't' if role == 'service_role' else 'f'
            for method in ("get", "post", "delete"):
                self.assertEqual(self.run_sql(
                    f"select has_function_privilege('{role}','net.http_{method}(text)','EXECUTE');"), expected)
        self.run_sql("create role inherited_net_fixture; grant inherited_net_fixture to anon;"
                     "grant execute on function net.http_post(text) to inherited_net_fixture;")
        self.assertIn("retain EXECUTE", self.run_sql(as_extension_owner + sql, success=False))



class BreakoutPollIndexTests(_PostgresFixture):
    def test_drop_only_plain_poll_index(self):
        self.run_sql("""
          alter table public.breakout_alert_state add column last_checked_at timestamptz,
            add column market text, add column last_alert_at timestamptz,
            add column last_regular_checked_at timestamptz;
          create index breakout_alert_state_checked_at_idx on public.breakout_alert_state(last_checked_at);
          create index breakout_alert_state_market_idx on public.breakout_alert_state(market);
          create index breakout_alert_state_alert_at_idx on public.breakout_alert_state(last_alert_at);
          create index breakout_alert_state_regular_lookup_idx on public.breakout_alert_state(line_user_id,last_regular_checked_at);
        """)
        root = Path(__file__).parent
        migration, = (MIGRATION.parent.parent / "migrations").glob("*_breakout_state_poll_index.sql")
        self.run_sql(migration.read_text())
        self.run_sql(migration.read_text())
        self.run_sql((root / "breakout_poll_index.sql").read_text())
        self.run_sql("create unique index breakout_alert_state_checked_at_idx on public.breakout_alert_state(last_checked_at);")
        self.run_sql(migration.read_text())
        self.assertEqual(self.run_sql(
            "select indisunique from pg_index where indexrelid='public.breakout_alert_state_checked_at_idx'::regclass;"
        ), "t")

if __name__ == "__main__":
    unittest.main()
