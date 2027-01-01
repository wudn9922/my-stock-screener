"""Offline LINE journey: publish, authoritative receipts, safe retry, scope."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from scripts import report_line_delivery as line
from scripts import report_line_receipts as receipts
from scripts.scheduled_workflow_guard import PUBLISH

REPO = "verified-owner/atlas"
NOW = datetime.fromisoformat("2026-12-17T09:30:00+00:00")
DAY = "2026-12-17"
OK = SimpleNamespace(status_code=200, headers={})
DUPLICATE = SimpleNamespace(status_code=409, headers={"x-line-accepted-request-id": "fake-provider-receipt"})
REJECTED = SimpleNamespace(status_code=503, headers={})


class ReportLineDeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.env = {
            "ATLAS_LINE_OUTBOX": directory.name, "GITHUB_REF": "refs/heads/main",
            "ATLAS_LINE_PUBLISHED": "true", "ATLAS_LINE_SLOT": "2026-12-17T08:47:00+00:00",
            "GITHUB_EVENT_NAME": "schedule", "LINE_USER_ID": "private-mock-owner",
            "LINE_ACCESS_TOKEN": "private-mock-token", "GITHUB_REPOSITORY": REPO,
            "GITHUB_RUN_ID": "90", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_ACTOR": "verified-owner",
        }
        self.resolve = Mock(return_value="test-recipient")
        self.session = Mock()
        self.session.post.return_value = OK
        self.latest = Path(directory.name) / "latest.fixture.json"
        self.write_dates(DAY, "2026-12-16")
        self.rows = []
        self.run_jobs = {}
        self.add_history(50, self.seed())
        self.explicit = {"ATLAS_LINE_EXPLICIT": "true", "GITHUB_EVENT_NAME": "workflow_dispatch",
                         "ATLAS_LINE_SLOT": "", "GITHUB_RUN_ID": "91"}

    def key(self):
        return receipts.recipient_secret(self.env["LINE_ACCESS_TOKEN"], REPO,
                                         self.env["LINE_USER_ID"], "test-recipient")

    def seed(self, *, tw="2026-12-16", us="2026-12-15"):
        return receipts.seal(["s", 50, 1, "2026-12-16", {"TW": tw, "US": us},
                              int(datetime.fromisoformat("2026-12-16T09:30:00+00:00").timestamp()), ""], self.key())

    def add_history(self, run, marker, *, completed="2026-12-17T09:24:00+00:00", actor="verified-owner",
                    event=None, path=receipts.WORKFLOW_PATH, published=None):
        event = event or ("workflow_dispatch" if run == 50 else "schedule")
        pub = run != 50 if published is None else published
        if run not in self.run_jobs:
            self.rows.append({"id": run, "run_attempt": 1, "head_branch": "main", "event": event, "path": path,
                              "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
                              "actor": {"login": actor}})
            self.run_jobs[run] = []
        names = [*([] if not pub else [PUBLISH]), marker]
        self.run_jobs[run].extend({"name": name, "status": "completed", "conclusion": "success",
                                   "completed_at": completed} for name in names)

    def fetch(self, path):
        part = urlparse(path)
        params = parse_qs(part.query)
        self.assertEqual(params["per_page"], ["100"])
        if part.path == "actions/workflows/schedule.yml/runs":
            self.assertEqual(params["branch"], ["main"])
            return {"total_count": len(self.rows), "workflow_runs": self.rows}
        run, attempt = part.path.split("/")[2:5:2]
        self.assertEqual(attempt, "1")
        return {"total_count": 1, "jobs": [{"name": "build", "steps": self.run_jobs[int(run)]}]}

    def write_dates(self, tw, us):
        self.latest.write_text(json.dumps({"scanCoverage": {"TW": {"asOf": tw}, "US": {"asOf": us}},
                                           "reportDate": DAY, "generatedAt": NOW.isoformat()}))

    def prepare(self, now=NOW, **env):
        return line.prepare({**self.env, **env}, now=now, resolve=self.resolve, fetch=self.fetch,
                            report_path=self.latest)

    def send(self, marker, now=NOW, **env):
        return line.publish("daily", {**self.env, "ATLAS_LINE_INTENT_RECORDED": "true",
                                     "ATLAS_LINE_INTENT": marker, **env}, now=now, resolve=self.resolve,
                            session=self.session, report_path=self.latest)

    def test_preview_or_missing_publication_never_resolves_recipient(self):
        line.stage_daily(DAY, ["sample"], env=self.env)
        with self.assertRaisesRegex(receipts.ReceiptError, "publication"):
            self.prepare(ATLAS_LINE_PUBLISHED="false")
        with self.assertRaisesRegex(receipts.ReceiptError, "publication"):
            self.prepare(GITHUB_REF="refs/heads/offline")
        self.assertEqual(self.prepare(ATLAS_LINE_SLOT="", GITHUB_EVENT_NAME="workflow_dispatch"), ("skipped", ""))
        self.assertEqual(self.prepare(ATLAS_LINE_SLOT="", ATLAS_LINE_EXPLICIT="true"), ("skipped", ""))
        self.session.post.assert_not_called()
        self.resolve.assert_not_called()

    def test_saturday_publication_is_not_a_line_receipt_and_sunday_sends_once(self):
        # Friday Taipei push saw the US Thursday close 12/17. Saturday publishes Friday's US close
        # but does not send LINE. Sunday's published sessions are identical to Saturday's latest.json.
        self.rows.clear()
        self.run_jobs.clear()
        fri = "2026-12-18T09:30:00+00:00"
        record = ["i", 60, 1, "2026-12-18", {"TW": "2026-12-18", "US": "2026-12-17"},
                  int(datetime.fromisoformat(fri).timestamp()), receipts.fingerprint(["fake-Friday"], self.key())]
        for evidence in (record, ["a", *record[1:]]):
            self.add_history(60, receipts.seal(evidence, self.key()), completed=fri)
        self.write_dates("2026-12-18", "2026-12-18")  # Saturday's latest file
        self.write_dates("2026-12-18", "2026-12-18")  # Sunday's published file is the same
        sunday = "2026-12-20"
        now = datetime.fromisoformat(sunday + "T08:47:00+00:00")
        env = {"ATLAS_LINE_SLOT": now.isoformat()}
        line.stage_daily(sunday, ["Sunday"], env=self.env)
        result, intent = self.prepare(now=now, **env)
        self.assertEqual(result, "ready")
        self.add_history(90, intent, completed=now.isoformat())
        accepted, receipt = self.send(intent, now=now, **env)
        self.assertEqual(accepted, "accepted")
        self.add_history(90, receipt, completed=now.isoformat())
        self.assertEqual(self.prepare(now=now, **env, GITHUB_RUN_ID="92"), ("skipped", ""))
        self.session.post.assert_called_once()

    def test_partial_publication_keeps_good_market_but_never_delivers_raw_rejected_market(self):
        import report_json
        from tests import test_latest_report_gate

        report_fixture = test_latest_report_gate.LatestReportGateTest().candidate_report
        self.latest = self.latest.with_name("latest.json")
        for rejected in ("TW", "US"):
            with self.subTest(rejected=rejected):
                healthy = "US" if rejected == "TW" else "TW"
                prior = report_fixture(22, session="2026-12-16")
                prior["reportDate"] = "2026-12-16"
                prior["lineMessages"] = {"stocks": "previous accepted content"}
                self.latest.write_text(json.dumps(prior))
                candidate = report_fixture(21, session=DAY)
                candidate["reportDate"] = DAY
                candidate["scanCoverage"][rejected]["evaluable"] = 1
                raw_symbol = f"{rejected}-REJECTED-RAW-FIXTURE"
                raw_line = f"{rejected} scan matched {raw_symbol}"
                candidate["lineMessages"] = {"stocks": raw_line}
                raw_group = next(group for group in candidate["groups"] if group["market"] == rejected)
                raw_group["items"][0]["symbol"] = raw_symbol
                with patch.object(report_json, "is_public_report_owner", return_value=True), \
                        patch.object(report_json, "record_failure"):
                    accepted_path = report_json.write_report_json(
                        candidate, str(self.latest.parent), source_user_id="fixture-owner", allow_partial=True)
                self.assertEqual(Path(accepted_path).name, "latest.json")
                self.latest = Path(accepted_path)
                actual = json.loads(self.latest.read_text())
                self.assertEqual(actual["marketUpdates"][rejected]["status"], "retained")
                self.assertEqual(line.market_dates(actual), {healthy: DAY, rejected: "2026-12-16"})
                # Mirrors main's existing staging from the original combined scan, not the writer's accepted file.
                line.stage_daily(DAY, [raw_line], env=self.env)
                staged = line.read_bundle("daily", line.outbox("daily", self.env))["messages"]
                self.assertIn(raw_symbol, staged[0]["text"])
                self.assertNotIn(raw_symbol, json.dumps(actual))
                with self.assertRaisesRegex(receipts.ReceiptError, rf"{rejected} was retained.*mixed LINE"):
                    self.prepare()
                # An explicit owner resend must not turn the retained market into new content either.
                with self.assertRaisesRegex(receipts.ReceiptError, rf"{rejected} was retained.*mixed LINE"):
                    self.prepare(**self.explicit)
                # An earlier verified intent must not become a send if the live file
                # changes to a mixed publication between prepare and the first POST.
                marker = receipts.seal(["i", 90, 1, DAY, line.market_dates(actual),
                                        int(NOW.timestamp()), receipts.fingerprint(staged, self.key())], self.key())
                with self.assertRaisesRegex(receipts.ReceiptError, rf"{rejected} was retained.*mixed LINE"):
                    self.send(marker)
        self.session.post.assert_not_called()
        self.resolve.assert_not_called()

    def test_partial_then_scheduled_repair_delivers_a_single_original_daily_push(self):
        # At 00:45 Taipei this is *still yesterday's delivery slot*.
        late = datetime.fromisoformat("2026-12-17T16:45:00+00:00")
        self.write_dates("2026-12-16", "2026-12-16")
        held = json.loads(self.latest.read_text())
        held["marketUpdates"] = {"TW": {"status": "retained", "asOf": "2026-12-16"}}
        self.latest.write_text(json.dumps(held))
        line.stage_daily(DAY, ["rejected raw report"], env=self.env)
        with self.assertRaisesRegex(receipts.ReceiptError, "TW was retained"):
            self.prepare()
        self.session.post.assert_not_called()
        self.write_dates(DAY, "2026-12-16")
        line.stage_daily(DAY, ["verified repaired daily report"], env=self.env)
        result, marker = self.prepare(now=late)
        self.assertEqual(result, "ready")
        self.add_history(90, marker, completed=late.isoformat())
        result, accepted = self.send(marker, now=late)
        self.assertEqual(result, "accepted")
        self.add_history(90, accepted, completed=late.isoformat())
        self.assertEqual(self.prepare(now=late, GITHUB_RUN_ID="92"), ("skipped", ""))
        self.session.post.assert_called_once()
        call = self.session.post.call_args.kwargs
        self.assertEqual(call["json"]["messages"][0]["text"], "verified repaired daily report")
        self.assertEqual(call["headers"]["X-Line-Retry-Key"], line.retry_key("daily", f"{DAY}:90:1", 0))

    def test_news_link_fallback_daily_only_and_single_request_even_if_sessions_move_again(self):
        from scripts.report_line_bundle import NEWS_LINK
        line.stage_daily(DAY, ["daily first"], env=self.env)
        # A broken/absent optional producer must not block the day.
        line.outbox("news-part", self.env).write_text("{bad")
        self.assertEqual(line.current_bundle(self.env)["messages"], [{"type": "text", "text": "daily first"}])
        self.assertFalse(line.stage_news(DAY, "", ["https://example.org/x.jpg"], env=self.env))
        self.assertFalse(line.stage_news(DAY, "text only", [], env=self.env))
        line.stage_news(DAY, "long news " * 4000, ["https://example.org/x.jpg"], env=self.env)
        _, marker = self.prepare()
        self.add_history(90, marker, completed=NOW.isoformat())
        result, receipt = self.send(marker)
        self.assertEqual(result, "accepted")
        self.add_history(90, receipt, completed=NOW.isoformat())
        self.session.post.assert_called_once()
        payload = self.session.post.call_args.kwargs["json"]["messages"]
        self.assertEqual(len(payload), 5)
        self.assertEqual(payload[0]["text"], "daily first")
        self.assertTrue(payload[-1]["text"].endswith(NEWS_LINK))
        self.assertTrue(all(row["type"] == "text" for row in payload))
        self.write_dates(DAY, DAY)  # A second publication on the same delivery day.
        self.assertEqual(self.prepare(GITHUB_RUN_ID="92"), ("skipped", ""))
        with self.assertRaisesRegex(receipts.ReceiptError, "standalone"):
            line.publish("dify", self.env, now=NOW, session=self.session)
        self.session.post.assert_called_once()

    def test_five_full_daily_chunks_keep_every_daily_character_and_only_link_to_news(self):
        from scripts.report_line_bundle import combine, NEWS_LINK, TEXT_UNITS, units
        daily = [{"type":"text", "text":"量" * TEXT_UNITS} for _ in range(5)]
        result = combine(daily, [{"type":"text","text":"news"}, {"type":"flex"}])
        self.assertEqual(len(result), 5)
        self.assertEqual(result[:-1], daily[:-1])
        self.assertEqual(result[-1]["text"], daily[-1]["text"] + "\n\n" + NEWS_LINK)
        self.assertLessEqual(units(result[-1]["text"]), 5000)

    def test_private_envelope_refuses_corruption_and_another_recipient(self):
        from scripts import report_line_bundle as bundle
        target = Path(self.env["ATLAS_LINE_OUTBOX"]) / bundle.FILE
        original = {"messages": [{"type": "text", "text": "fixture-private-news"}]}
        bundle.save_frozen(target, original, b"test-owner-A")
        self.assertNotIn(b"fixture-private-news", target.read_bytes())
        self.assertEqual(bundle.restore_frozen(target, b"test-owner-A"), original)
        with self.assertRaises(receipts.ReceiptError):
            bundle.restore_frozen(target, b"test-owner-B")
        target.write_bytes(target.read_bytes()[:-8])
        with self.assertRaises(receipts.ReceiptError):
            bundle.restore_frozen(target, b"test-owner-A")
        self.session.post.assert_not_called()

    def test_delay_crosses_taipei_midnight_but_never_the_next_expected_slot(self):
        delayed = datetime.fromisoformat("2026-12-16T19:07:00+00:00")
        env = {**self.env, "ATLAS_LINE_SLOT": "2026-12-16T08:47:00+00:00"}
        self.assertEqual(line.delivery_day(env, delayed), "2026-12-16")
        before_next = datetime.fromisoformat("2026-12-17T08:46:59+00:00")
        self.assertEqual(line.delivery_day(env, before_next), "2026-12-16")
        boundary = datetime.fromisoformat("2026-12-17T08:47:00+00:00")
        self.assertIsNone(line.delivery_day(env, boundary))
        with self.assertRaisesRegex(receipts.ReceiptError, "window"):
            self.prepare(now=boundary, ATLAS_LINE_SLOT=env["ATLAS_LINE_SLOT"])
        friday = {**env, "ATLAS_LINE_SLOT": "2026-12-18T08:47:00+00:00"}
        self.assertEqual(line.delivery_day(friday, datetime.fromisoformat("2026-12-19T09:00:00+00:00")), "2026-12-18")
        self.assertIsNone(line.delivery_day(friday, datetime.fromisoformat("2026-12-20T08:47:00+00:00")))

    def reset_history(self, *, tw, us, completed):
        self.rows.clear()
        self.run_jobs.clear()
        stamp = int(datetime.fromisoformat(completed).timestamp())
        seed = receipts.seal(["s", 50, 1, completed[:10], {"TW": tw, "US": us}, stamp, ""], self.key())
        self.add_history(50, seed, completed=completed)

    def keys(self):
        return [item.kwargs["headers"]["X-Line-Retry-Key"] for item in self.session.post.call_args_list]

    def test_late_native_run_across_taipei_midnight_still_sends_once_for_its_slot(self):
        # Wednesday's 16:47 Taipei slot starts at 03:07 Thursday Taipei time.
        self.reset_history(tw="2026-12-15", us="2026-12-14", completed="2026-12-15T09:30:00+00:00")
        slot = "2026-12-16T08:47:00+00:00"
        late = datetime.fromisoformat("2026-12-16T19:07:00+00:00")
        self.write_dates("2026-12-16", "2026-12-15")
        line.stage_daily("2026-12-16", ["Wednesday, delivered late"], env=self.env)
        result, intent = self.prepare(now=late, ATLAS_LINE_SLOT=slot)
        self.assertEqual(result, "ready")
        self.assertEqual(receipts.unseal(intent, self.key())[3], "2026-12-16")
        self.add_history(90, intent, completed=late.isoformat())
        accepted, receipt = self.send(intent, now=late, ATLAS_LINE_SLOT=slot)
        self.assertEqual(accepted, "accepted")
        self.add_history(90, receipt, completed=late.isoformat())
        # The punctual external fallback for the same data does not send again.
        punctual = datetime.fromisoformat("2026-12-16T19:30:00+00:00")
        self.assertEqual(self.prepare(now=punctual, ATLAS_LINE_SLOT=slot, GITHUB_RUN_ID="92"), ("skipped", ""))
        self.session.post.assert_called_once()

    def test_explicit_resend_after_refused_window_sends_once_with_its_own_retry_key(self):
        line.stage_daily(DAY, ["Wednesday sessions"], env=self.env)
        # The native run arrived after the next slot: no intent, an explicit warning instead.
        with self.assertRaisesRegex(receipts.ReceiptError, "window"):
            self.prepare(ATLAS_LINE_SLOT="2026-12-16T08:47:00+00:00")
        result, intent = self.prepare(**self.explicit)
        self.assertEqual(result, "ready")
        self.add_history(91, intent, completed=NOW.isoformat(), event="workflow_dispatch")
        accepted, receipt = self.send(intent, **self.explicit)
        self.assertEqual(accepted, "accepted")
        self.add_history(91, receipt, completed=NOW.isoformat(), event="workflow_dispatch")
        self.assertEqual(self.prepare(**(self.explicit | {"GITHUB_RUN_ID": "92"})), ("already-accepted", ""))
        self.assertEqual(self.prepare(GITHUB_RUN_ID="93"), ("skipped", ""))
        self.write_dates("2026-12-16", "2026-12-16")
        with self.assertRaisesRegex(receipts.ReceiptError, "regress"):
            self.prepare(**(self.explicit | {"GITHUB_RUN_ID": "94"}))
        self.session.post.assert_called_once()
        self.assertEqual(self.keys(), [line.retry_key("daily", f"{DAY}:91:1", 0)])
        # A different intent on the same Taipei day can never be deduplicated into this one.
        self.assertNotEqual(self.keys()[0], line.retry_key("daily", f"{DAY}:90:1", 0))
        self.assertEqual(self.session.post.call_args.kwargs["json"]["to"], "test-recipient")
        self.resolve.assert_called_with("private-mock-owner")

    def test_unresolved_attempt_holds_only_its_own_sessions_and_expires(self):
        line.stage_daily(DAY, ["Thursday"], env=self.env)
        _, intent = self.prepare()
        self.add_history(90, intent, completed=NOW.isoformat())
        self.session.post.return_value = REJECTED
        with self.assertRaisesRegex(receipts.ReceiptError, "503"):
            self.send(intent)
        later = datetime.fromisoformat("2026-12-17T10:30:00+00:00")
        with self.assertRaisesRegex(receipts.ReceiptError, "unresolved"):
            self.prepare(now=later, GITHUB_RUN_ID="92")
        # The next slot is outside LINE's 24h retry-key guarantee. The same sessions
        # may already have arrived, so neither the schedule nor the owner resends them.
        self.session.post.return_value = OK
        friday = datetime.fromisoformat("2026-12-18T09:30:00+00:00")
        slot = {"ATLAS_LINE_SLOT": "2026-12-18T08:47:00+00:00"}
        line.stage_daily("2026-12-18", ["Friday render, same sessions"], env=self.env)
        self.assertEqual(self.prepare(now=friday, GITHUB_RUN_ID="93", **slot), ("skipped", ""))
        with self.assertRaisesRegex(receipts.ReceiptError, "safe retry-key window"):
            self.prepare(now=friday, **(self.explicit | {"GITHUB_RUN_ID": "94"}))
        # New sessions are not blocked for the 14-day history window.
        self.write_dates("2026-12-18", DAY)
        result, fresh = self.prepare(now=friday, GITHUB_RUN_ID="95", **slot)
        self.assertEqual(result, "ready")
        self.add_history(95, fresh, completed=friday.isoformat())
        accepted, receipt = self.send(fresh, now=friday, GITHUB_RUN_ID="95", **slot)
        self.assertEqual(accepted, "accepted")
        self.add_history(95, receipt, completed=friday.isoformat())
        self.assertEqual(self.prepare(now=friday, GITHUB_RUN_ID="96", **slot), ("skipped", ""))
        self.assertEqual(self.prepare(now=friday, **(self.explicit | {"GITHUB_RUN_ID": "97"})),
                         ("already-accepted", ""))
        self.assertEqual(len(self.keys()), 2)
        self.assertEqual(len(set(self.keys())), 2)

    def test_no_send_for_same_session_or_regressing_any_market(self):
        line.stage_daily(DAY, ["same sessions, newer render"], env=self.env)
        self.write_dates("2026-12-16", "2026-12-15")
        self.assertEqual(self.prepare(), ("skipped", ""))
        self.write_dates("2026-12-15", DAY)
        with self.assertRaisesRegex(receipts.ReceiptError, "regress"):
            self.prepare()
        self.write_dates("2026-12-16", DAY)
        self.assertEqual(self.prepare()[0], "ready")
        self.session.post.assert_not_called()

    def test_one_bundle_retry_reuses_uuid5_and_frozen_body_with_changed_news(self):
        batch = [{"type": "text", "text": f"secret part {i}"} for i in range(7)]
        self.env["ATLAS_LINE_USE_ENVELOPE"] = "true"
        line.stage("daily", DAY, batch, env=self.env)
        line.stage_news(DAY, "verified news", ["https://example.org/mock.jpg"], env=self.env)
        _, intent = self.prepare()
        self.add_history(90, intent, completed=NOW.isoformat())
        self.session.post.side_effect = [REJECTED, DUPLICATE]
        with self.assertRaisesRegex(receipts.ReceiptError, "503"):
            self.send(intent)
        line.stage_daily(DAY, ["different next-day text"], env=self.env)
        line.stage_news(DAY, "changed news", ["https://example.org/replaced.jpg"], env=self.env)
        with patch.object(line, "latest_has_new_session", side_effect=AssertionError("retry must skip new-session check")):
            result, replay = self.prepare(**self.explicit)
        self.assertEqual((result, replay), ("retry", intent))
        accepted, receipt = self.send(replay, **self.explicit)
        self.assertEqual(accepted, "accepted")
        self.add_history(91, receipt, completed=NOW.isoformat(), event="workflow_dispatch")
        self.assertEqual(self.prepare(**(self.explicit | {"GITHUB_RUN_ID": "92"})), ("already-accepted", ""))
        calls = [item.kwargs for item in self.session.post.call_args_list]
        keys = [item["headers"]["X-Line-Retry-Key"] for item in calls]
        self.assertEqual([UUID(k).version for k in keys], [5, 5])
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(calls[0]["json"], calls[1]["json"])
        payload = calls[0]["json"]["messages"]
        self.assertLessEqual(len(payload), 5)
        self.assertEqual([m["type"] for m in payload], ["text", "text", "flex"])
        self.assertTrue(all(row["text"] in payload[0]["text"] for row in batch))
        self.assertEqual(payload[1]["text"], "verified news")
        self.assertNotIn("changed news", str(payload))
        self.assertTrue(all(c["json"]["to"] == "test-recipient" and not c["allow_redirects"] for c in calls))
        serialized = receipts.unseal(receipt, self.key())
        for forbidden in ("private-mock-owner", "private-mock-token", "test-recipient", "secret part"):
            self.assertNotIn(forbidden, str(serialized))
        self.assertEqual(Path(line.outbox("daily", self.env)).stat().st_mode & 0o777, 0o600)

    def test_ambiguous_replay_holds_changed_scope_order_content_or_expired_key(self):
        now = datetime.fromisoformat("2026-12-18T06:30:00+00:00")  # Taipei next calendar day, still within 24h.
        line.stage_daily(DAY, ["original"], env=self.env)
        _, intent = self.prepare()
        self.add_history(90, intent, completed=NOW.isoformat())
        self.assertEqual(self.prepare(now=now, **self.explicit), ("retry", intent))
        with self.assertRaisesRegex(receipts.ReceiptError, "recipient"):
            self.prepare(**(self.explicit | {"LINE_USER_ID": "other-owner"}))
        with self.assertRaisesRegex(receipts.ReceiptError, "publication"):
            self.prepare(**(self.explicit | {"GITHUB_ACTOR": "not-owner"}))
        with self.assertRaisesRegex(receipts.ReceiptError, "safe retry-key window"):
            self.prepare(now=datetime.fromisoformat("2026-12-18T09:30:00+00:00"), **self.explicit)
        line.stage_daily(DAY, ["new-render"], env=self.env)
        with self.assertRaisesRegex(receipts.ReceiptError, "ordered LINE payload"):
            self.prepare(**self.explicit)
        with self.assertRaisesRegex(receipts.ReceiptError, "publication"):
            self.prepare(**(self.explicit | {"GITHUB_TRIGGERING_ACTOR": "not-owner"}))
        self.session.post.assert_not_called()

    def test_no_success_without_verified_provider_409_acceptance(self):
        self.session.post.return_value = SimpleNamespace(status_code=409, headers={})
        line.stage_daily(DAY, ["ordinary"], env=self.env)
        _, intent = self.prepare()
        with self.assertRaisesRegex(receipts.ReceiptError, "409"):
            self.send(intent)

    def test_one_time_owner_migration_never_treats_legacy_latest_or_publication_as_ack(self):
        self.rows.clear()
        self.run_jobs.clear()
        self.add_history(70, "Record daily LINE delivery receipt")  # pre-v2 marker lacks dates / recipient
        line.stage_daily(DAY, ["new"], env=self.env)
        with self.assertRaisesRegex(receipts.ReceiptError, "owner-confirmed migration"):
            self.prepare()
        migrate = {"ATLAS_LINE_SLOT": "", "GITHUB_EVENT_NAME": "workflow_dispatch", "ATLAS_LINE_PUBLISHED": "false",
                   "GITHUB_RUN_ID": "50", "ATLAS_LINE_RECEIPT_SEED": "TW=2026-12-16,US=2026-12-15"}
        result, seed = self.prepare(**migrate)
        self.assertEqual(result, "seed")
        self.add_history(50, seed, completed=NOW.isoformat())
        self.assertEqual(self.prepare()[0], "ready")
        self.session.post.assert_not_called()
        with self.assertRaisesRegex(receipts.ReceiptError, "cannot replace"):
            self.prepare(**(migrate | {"GITHUB_RUN_ID": "92"}))

    def test_reject_wrong_workflow_faulty_reads_or_unsigned_success(self):
        self.rows[0]["path"] = ".github/workflows/schedule-us-saturday.yml"
        with self.assertRaisesRegex(receipts.ReceiptError, "expected main workflow"):
            self.prepare()
        self.rows[0]["path"] = receipts.WORKFLOW_PATH
        self.run_jobs[50][0]["name"] += "00"
        with self.assertRaisesRegex(receipts.ReceiptError, "invalid or could not be bound"):
            self.prepare()
        self.session.post.assert_not_called()

    def rotate(self, dates="TW=2026-12-17,US=2026-12-16", completed="2026-12-17T10:00:00+00:00", run=92):
        """The owner's seed dispatch after a token change, recorded as its own run."""
        result, marker = self.prepare(
            now=datetime.fromisoformat(completed), ATLAS_LINE_SLOT="", GITHUB_EVENT_NAME="workflow_dispatch",
            ATLAS_LINE_PUBLISHED="false", GITHUB_RUN_ID=str(run), ATLAS_LINE_RECEIPT_SEED=dates)
        self.assertEqual(result, "seed")
        self.add_history(run, marker, completed=completed, event="workflow_dispatch", published=False)

    def deliver(self, run, day=DAY, completed="2026-12-17T09:30:00+00:00", **env):
        now = datetime.fromisoformat(completed)
        line.stage_daily(day, [f"report {day}"], env=self.env)
        result, intent = self.prepare(now=now, GITHUB_RUN_ID=str(run), **env)
        self.assertEqual(result, "ready")
        self.add_history(run, intent, completed=completed)
        _, receipt = self.send(intent, now=now, GITHUB_RUN_ID=str(run), **env)
        self.add_history(run, receipt, completed=completed)

    FRIDAY = {"now": datetime.fromisoformat("2026-12-18T09:30:00+00:00"), "GITHUB_RUN_ID": "95",
              "ATLAS_LINE_SLOT": "2026-12-18T08:47:00+00:00"}

    def test_token_change_fails_closed_until_the_owner_seeds_then_resumes_once(self):
        self.deliver(90)
        self.env["LINE_ACCESS_TOKEN"] = "rotated-mock-token"
        self.write_dates("2026-12-18", DAY)
        line.stage_daily("2026-12-18", ["Friday"], env=self.env)
        for env in (self.FRIDAY, {**self.explicit, "now": self.FRIDAY["now"]}):
            with self.assertRaisesRegex(receipts.ReceiptError, "LINE_ACCESS_TOKEN.*line_receipt_seed") as caught:
                self.prepare(**env)
            self.assertNotIn("mock", str(caught.exception))
        with self.assertRaisesRegex(receipts.ReceiptError, "repository owner"):
            self.prepare(ATLAS_LINE_SLOT="", GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_ACTOR="not-owner",
                         ATLAS_LINE_RECEIPT_SEED="TW=2026-12-17,US=2026-12-16")
        self.rotate()
        with self.assertRaisesRegex(receipts.ReceiptError, "cannot replace"):
            self.rotate(run=93, completed="2026-12-17T11:00:00+00:00")
        friday = self.FRIDAY["now"].isoformat()
        self.deliver(95, "2026-12-18", friday, ATLAS_LINE_SLOT=self.FRIDAY["ATLAS_LINE_SLOT"])
        self.assertEqual(self.prepare(**{**self.FRIDAY, "GITHUB_RUN_ID": "96"}), ("skipped", ""))
        self.assertEqual(self.session.post.call_count, 2)
        # A second change within the lookback recovers the same way.
        self.env["LINE_ACCESS_TOKEN"] = "rotated-again-mock-token"
        self.rotate("TW=2026-12-18,US=2026-12-17", "2026-12-18T10:00:00+00:00", run=97)
        self.assertEqual(self.prepare(**{**self.FRIDAY, "GITHUB_RUN_ID": "98",
                                         "now": datetime.fromisoformat("2026-12-18T10:30:00+00:00")}), ("skipped", ""))

    def test_seed_after_token_change_never_repeats_a_delivered_report(self):
        self.deliver(90)
        self.env["LINE_ACCESS_TOKEN"] = "rotated-mock-token"
        with self.assertRaisesRegex(receipts.ReceiptError, "older than a LINE report already accepted"):
            self.rotate("TW=2026-12-16,US=2026-12-16")
        self.rotate()
        later = datetime.fromisoformat("2026-12-17T10:30:00+00:00")
        self.assertEqual(self.prepare(now=later, GITHUB_RUN_ID="93"), ("skipped", ""))
        # Even newer sessions wait for the next delivery day.
        self.write_dates(DAY, DAY)
        line.stage_daily(DAY, ["again today"], env=self.env)
        self.assertEqual(self.prepare(now=later, GITHUB_RUN_ID="93"), ("skipped", ""))
        self.assertEqual(self.prepare(now=later, **self.explicit), ("already-accepted", ""))
        self.session.post.assert_called_once()

    def test_returning_to_the_first_token_still_remembers_its_delivered_report(self):
        self.deliver(90)
        first = self.env["LINE_ACCESS_TOKEN"]
        self.env["LINE_ACCESS_TOKEN"] = "rotated-mock-token"
        self.rotate()
        self.env["LINE_ACCESS_TOKEN"] = first
        with self.assertRaisesRegex(receipts.ReceiptError, "older than a LINE report already accepted"):
            self.rotate("TW=2026-12-16,US=2026-12-16", "2026-12-17T11:00:00+00:00", run=93)
        self.rotate(completed="2026-12-17T11:00:00+00:00", run=93)
        later = datetime.fromisoformat("2026-12-17T11:30:00+00:00")
        self.assertEqual(self.prepare(now=later, GITHUB_RUN_ID="94"), ("skipped", ""))
        self.session.post.assert_called_once()

    def test_unverifiable_receipt_not_older_than_the_seed_still_fails_closed(self):
        old_key = self.key()
        self.env["LINE_ACCESS_TOKEN"] = "rotated-mock-token"
        self.rotate("TW=2026-12-16,US=2026-12-15")
        self.write_dates("2026-12-18", DAY)
        line.stage_daily("2026-12-18", ["Friday"], env=self.env)
        stale = receipts.seal(["a", 90, 1, DAY, {"TW": DAY, "US": "2026-12-16"}, int(NOW.timestamp()), "0" * 32], old_key)
        for completed in ("2026-12-17T10:00:00+00:00", "2026-12-17T10:00:05+00:00"):
            with self.subTest(completed=completed):
                self.rows[:] = [row for row in self.rows if row["id"] != 90]
                self.run_jobs.pop(90, None)
                self.add_history(90, stale, completed=completed)
                with self.assertRaisesRegex(receipts.ReceiptError, "line_receipt_seed"):
                    self.prepare(**self.FRIDAY)
        # An old-token run that finished after the seed is recovered by seeding once more.
        self.rotate("TW=2026-12-17,US=2026-12-16", "2026-12-17T11:00:00+00:00", run=94)
        self.assertEqual(self.prepare(**self.FRIDAY)[0], "ready")
        self.session.post.assert_not_called()

    def test_operational_refusal_warns_and_fails_soft_step(self):
        stdout = StringIO()
        output = Path(self.env["ATLAS_LINE_OUTBOX"]) / "workflow-output"
        with patch.dict(line.os.environ, {**self.env, "GITHUB_OUTPUT": str(output)}, clear=True), \
                patch.object(line, "prepare", side_effect=receipts.ReceiptError("scheduled LINE window expired")), \
                patch("sys.argv", ["report_line_delivery", "prepare"]), redirect_stdout(stdout):
            self.assertEqual(line.main(), 1)
        self.assertIn("::warning::Atlas LINE prepare: scheduled LINE window expired", stdout.getvalue())
        self.assertEqual(output.read_text(), "result=failed\nreason=scheduled LINE window expired\n")
        self.session.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
