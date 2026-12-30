"""Manual OpenRouter ember fill: planning, stop rules and offline HTTP only."""
from contextlib import redirect_stdout
import datetime as dt
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import unittest
from unittest.mock import Mock, patch

import requests

from scripts import conservative_pe_ember_fill as fill
from scripts import conservative_pe_replacement as policy
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, response

pe = fill.pe
MODEL = "meta/muse-ember-1.1:free"
KEY = "not-a-real-credential"


def company(symbol, market="US"):
    return dict(PUBLIC, symbol=symbol, market=market)


def completion(**changes):
    payload = dict(model=MODEL, usage={"cost": 0},
                   choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
    return response(payload={**payload, **changes})


BOOK = policy.load()


def at(days_ago):
    return (NOW - dt.timedelta(days=days_ago)).isoformat()


def write_reports(output, reports):
    for symbol, report in reports.items():
        text = report if isinstance(report, str) else json.dumps(report)
        (output / (symbol + ".json")).write_text(text)


class PlanTests(unittest.TestCase):
    def test_ember_uses_the_shared_policy_at_max_and_keeps_its_own_newer_reports(self):
        route, lower = fill.registry_route(BOOK, "ember", MODEL, "max", NOW)
        self.assertEqual((route.effort, route.score), ("max", 41))
        self.assertEqual(lower[0], "high")
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, {
                "Q": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=at(1)),
                "HY4": dict(provider="orcarouter-aa", model="tencent/hy4-preview-free", modelEffort="max", generatedAt=at(1)),
                "HYD": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at(26)),
                "HYDNEW": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at(3)),
                "EMB": dict(provider="openrouter-free", model=MODEL, modelEffort="max", generatedAt=at(24)),
            })
            selected = {s: company(s) for s in ("Q", "HY4", "HYD", "HYDNEW", "EMB", "M")}
            chosen = policy.plan(selected, output, route, BOOK, NOW)
        self.assertEqual([(k, c["symbol"]) for k, c in chosen],
                         # Q 25 + 0.4, HYD 0.4 x 26 = 10.4, HY4 6 + 0.4; EMB (24 days) and HYDNEW are kept.
                         [("missing", "M"), ("lower-score", "Q"), ("stale", "HYD"), ("lower-score", "HY4")])

    def test_registry_mismatch_or_ended_free_period_stops_before_requests(self):
        with self.assertRaisesRegex(pe.Invalid, "does not match"):
            fill.registry_route(BOOK, "ember", MODEL, "high", NOW)
        with self.assertRaisesRegex(pe.Invalid, "does not match"):
            fill.registry_route(BOOK, "ember", "meta/other:free", "max", NOW)
        ended = dict(BOOK.routes, ember=policy.Entry(**{**BOOK.routes["ember"].__dict__, "free_until": "2026-11-26"}))
        with self.assertRaisesRegex(pe.Invalid, "Free period"):
            fill.registry_route(policy.Book("x", ended, BOOK.snapshot), "ember", MODEL, "max", NOW)

    def test_owner_estimated_free_end_keeps_the_last_two_dispatched_runs(self):
        repo = policy.load()
        utc = dt.timezone.utc
        # Taipei 08:10 on 12/17 and 12/18 is 00:10 UTC the same day: both still run.
        for day in (17, 18):
            route, _ = fill.registry_route(repo, "ember", MODEL, "max", dt.datetime(2026, 12, day, 0, 10, tzinfo=utc))
            self.assertEqual((route.score, route.effort), (41, "max"))
        with self.assertRaisesRegex(pe.Invalid, "Free period"):
            fill.registry_route(repo, "ember", MODEL, "max", dt.datetime(2026, 12, 19, 0, 10, tzinfo=utc))

    def test_dated_free_snapshot_is_accepted_but_paid_names_are_not(self):
        self.assertTrue(pe.openrouter_model_matches(MODEL, MODEL))
        self.assertTrue(pe.openrouter_model_matches("meta/muse-ember-1.1-20261208:free", MODEL))
        for actual in ("meta/muse-ember-1.1", "meta/muse-ember-1.1-20261208", "meta/muse-ember-1.1-x:free",
                       "meta/muse-ember-1.2:free", None):
            self.assertFalse(pe.openrouter_model_matches(actual, MODEL))
        self.assertFalse(pe.openrouter_model_matches("x-20260101", "x"))


class RunTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.post.return_value = completion()
        self.directory = TemporaryDirectory()
        self.output = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def providers(self, limit=50):
        row = fill.fill_row(limit)
        return pe.Providers(self.session, {"OPENROUTER_API_KEY": KEY}, config=[row],
                            current=lambda: NOW, clock=lambda: 0, sleep=Mock())

    def go(self, chosen, providers, **options):
        with patch.object(pe, "evidence_for", side_effect=lambda c, *a, **k: (dict(c, companyName="Test Inc."), NEWS, SEGMENTS)), \
                redirect_stdout(StringIO()) as log:
            result = fill.run(chosen, self.output, Mock(), Mock(), providers, current=lambda: NOW, **options)
        self.assertNotIn(KEY, log.getvalue())
        return result

    def test_writes_missing_and_replaces_a_lower_score_report_recording_the_effort(self):
        old = self.output / "QW.json"
        old.write_text(json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b")))
        counts, rows, reason = self.go([("missing", company("NEW")), ("lower-score", company("QW"))], self.providers(),
                                       effort="max")
        self.assertEqual((counts["missing"]["written"], counts["lower-score"]["written"], reason), (1, 1, "list finished"))
        for symbol in ("NEW", "QW"):
            report = json.loads((self.output / (symbol + ".json")).read_text())
            self.assertEqual((report["provider"], report["model"], report["modelEffort"]), ("openrouter-free", MODEL, "max"))
        body = self.session.post.call_args.kwargs["json"]
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertTrue(body["provider"]["allow_fallbacks"])
        self.assertTrue(body["provider"]["require_parameters"])
        self.assertEqual(body["max_tokens"], 16384)
        self.assertEqual(body["reasoning"], {"effort": "max", "exclude": True})

    def test_fill_route_uses_the_highest_accepted_output_cap(self):
        row = fill.fill_row(50)
        pe.check_openrouter(row)
        self.assertEqual((row["max_output_tokens"], row["reasoning_effort"]), (16384, "max"))
        self.assertNotIn("reasoning_effort", pe.openrouter_provider())
        self.assertEqual(pe.openrouter_provider()["max_output_tokens"], 8192)
        with self.assertRaises(pe.Invalid):
            pe.check_openrouter(dict(row, max_output_tokens=16385))

    def test_fallback_flag_is_opt_in_and_strictly_boolean(self):
        self.assertNotIn("free_fallbacks", pe.openrouter_provider())
        for bad in (False, 1, "true"):
            with self.assertRaises(pe.Invalid):
                pe.check_openrouter(dict(pe.openrouter_provider(), free_fallbacks=bad))
        pe.check_openrouter(dict(pe.openrouter_provider(), free_fallbacks=True))

    def test_quota_refusal_stops_and_keeps_the_qwen_report(self):
        old = self.output / "QW.json"
        original = json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b"))
        old.write_text(original)
        self.session.post.return_value = response(429)
        counts, rows, reason = self.go([("lower-score", company("QW")), ("lower-score", company("Q2"))], self.providers(),
                                       lower=("high", None))
        self.assertEqual(self.session.post.call_count, 1)  # A refusal never steps down a level.
        self.assertEqual(old.read_text(), original)
        self.assertEqual(counts["lower-score"]["written"], 0)
        self.assertEqual(len(rows), 1)
        self.assertIn("HTTP 429", reason)

    def test_busy_upstream_with_free_requests_left_waits_and_retries_same_stock(self):
        self.session.post.side_effect = [response(429), response(429), completion()]
        sleep = Mock()
        counts, rows, reason = self.go([("missing", company("A"))], self.providers(),
                                       quota_left=lambda: (40, 50), sleep=sleep)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [60, 120])
        self.assertEqual((counts["missing"]["written"], rows), (1, [("missing", "A", "written", "Report written")]))
        self.assertEqual(reason, "list finished")

    def test_persistent_rate_limit_or_empty_quota_stops_without_more_requests(self):
        self.session.post.return_value = response(429)
        sleep = Mock()
        counts, rows, reason = self.go([("missing", company("A")), ("missing", company("B"))], self.providers(),
                                       quota_left=lambda: (40, 50), sleep=sleep)
        self.assertEqual(sleep.call_count, len(fill.RATE_LIMIT_WAITS))
        self.assertEqual(self.session.post.call_count, len(fill.RATE_LIMIT_WAITS) + 1)
        self.assertEqual([r[1] for r in rows], ["A"])
        self.assertIn("upstream still busy", reason)
        self.session.post.reset_mock()
        sleep.reset_mock()
        counts, rows, reason = self.go([("missing", company("C"))], self.providers(), quota_left=lambda: (0, 50), sleep=sleep)
        self.assertEqual((self.session.post.call_count, sleep.call_count), (1, 0))
        self.assertIn("no free requests left", reason)

    def test_unverified_cost_stops_after_one_request(self):
        self.session.post.return_value = completion(usage={"cost": 0.001})
        counts, rows, reason = self.go([("missing", company("A")), ("missing", company("B"))], self.providers())
        self.assertEqual(self.session.post.call_count, 1)
        self.assertFalse((self.output / "A.json").exists())
        self.assertEqual(rows[0][2:], ("failed", "unverified-free-response"))

    def test_call_cap_is_respected(self):
        counts, rows, reason = self.go([("missing", company(s)) for s in ("A", "B", "C")], self.providers(limit=2))
        self.assertEqual(self.session.post.call_count, 2)
        self.assertEqual(counts["missing"]["written"], 2)

    def test_recheck_keeps_a_report_another_route_refreshed_before_or_during_the_request(self):
        path = self.output / "QW.json"
        path.write_text(json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=at(1))))
        route = policy.route(BOOK, "ember")
        still = fill.checker(route, BOOK)

        def answer(*args, **kwargs):
            path.write_text(json.dumps(dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at(0))))
            return completion()
        self.session.post.side_effect = answer
        counts, rows, _ = self.go([("lower-score", company("QW"))], self.providers(), still=still)
        self.assertEqual(json.loads(path.read_text())["model"], "gemini-4-hydrogen")
        self.assertEqual(rows, [("lower-score", "QW", "skipped", "Prior analysis retained")])
        self.session.post.reset_mock()
        counts, rows, _ = self.go([("lower-score", company("QW"))], self.providers(), still=still)
        self.session.post.assert_not_called()  # Not a candidate any more: no request at all.

    def test_timeout_retries_once_at_the_lower_level_within_the_cap(self):
        self.session.post.side_effect = [requests.Timeout("slow"), completion(), completion()]
        providers = self.providers(limit=3)
        counts, rows, reason = self.go([("missing", company("A")), ("missing", company("B"))], providers,
                                       effort="max", lower=("high", lambda kind, path: True))
        efforts = [c.kwargs["json"]["reasoning"]["effort"] for c in self.session.post.call_args_list]
        self.assertEqual(efforts, ["max", "high", "max"])  # Back to the top level for the next stock.
        self.assertEqual(json.loads((self.output / "A.json").read_text())["modelEffort"], "high")
        self.assertEqual(json.loads((self.output / "B.json").read_text())["modelEffort"], "max")
        self.assertEqual(counts["missing"]["written"], 2)
        self.assertEqual(providers.used["openrouter-free"], 3)

    def test_timeout_step_down_needs_a_justified_lower_level_and_room_under_the_cap(self):
        # A lower-score replacement is not justified at an unscored lower level: no retry.
        self.session.post.side_effect = [requests.Timeout("slow"), completion()]
        lower = policy.step_down(BOOK, "ember")
        self.output.joinpath("QW.json").write_text(json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low",
                                                                   generatedAt=at(1))))
        counts, rows, _ = self.go([("lower-score", company("QW"))], self.providers(), effort="max",
                                  lower=(lower.effort, fill.checker(lower, BOOK)))
        self.assertEqual(self.session.post.call_count, 1)
        self.assertEqual(rows[0][2], "failed")
        # The retry is a request: with a cap of one, the timed-out request used it.
        self.session.post.reset_mock()
        self.session.post.side_effect = [requests.Timeout("slow"), completion()]
        counts, rows, _ = self.go([("missing", company("A"))], self.providers(limit=1), effort="max",
                                  lower=("high", lambda kind, path: True))
        self.assertEqual(self.session.post.call_count, 1)
        self.assertFalse((self.output / "A.json").exists())

    def test_counts_cover_every_kind(self):
        counts, rows, reason = self.go([], self.providers())
        self.assertEqual(set(counts), set(fill.KINDS))

class ReasonTests(unittest.TestCase):
    def test_reason_is_short_and_never_contains_the_key(self):
        session = Mock()
        session.post.return_value = response(429, payload={"error": {"code": 429, "message": "Rate limited upstream " + KEY,
                                                                      "metadata": {"provider_name": "Meta", "raw": "x" * 500}}})
        reason = fill.limit_reason(session, KEY)
        self.assertTrue(reason.startswith("http-429 provider=Meta message=Rate limited upstream [key]"))
        self.assertNotIn(KEY, reason)
        self.assertLessEqual(len(reason), 320)
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertEqual(body["max_tokens"], 16)

    def test_reason_is_logged_once_per_run(self):
        explain = Mock(return_value="http-429 provider=Meta message=busy")
        session = Mock()
        session.post.return_value = response(429)
        row = dict(pe.openrouter_provider())
        providers = pe.Providers(session, {"OPENROUTER_API_KEY": KEY}, config=[row],
                                 current=lambda: NOW, clock=lambda: 0, sleep=Mock())
        with TemporaryDirectory() as directory, \
                patch.object(pe, "evidence_for", side_effect=lambda c, *a, **k: (dict(c, companyName="T"), NEWS, SEGMENTS)), \
                redirect_stdout(StringIO()) as log:
            fill.run([("missing", company("A"))], Path(directory), Mock(), Mock(), providers, current=lambda: NOW,
                     quota_left=lambda: (40, 50), sleep=Mock(), explain=explain)
        explain.assert_called_once()
        self.assertIn("rate_limit_reason http-429 provider=Meta message=busy", log.getvalue())


class MainTests(unittest.TestCase):
    def test_requires_owner_confirmation_and_key(self):
        for env in ({}, {"EMBER_FILL_CONFIRMED": "1"}, {"OPENROUTER_API_KEY": KEY}):
            with patch.dict(fill.os.environ, env, clear=True), self.assertRaises(pe.Invalid):
                fill.main(["--selector", "x"])

    def test_rejects_call_cap_above_free_daily_limit(self):
        with patch.dict(fill.os.environ, {"EMBER_FILL_CONFIRMED": "1", "OPENROUTER_API_KEY": KEY}, clear=True), \
                self.assertRaises(pe.Invalid):
            fill.main(["--selector", "x", "--max-calls", "51"])

    def test_flags_plan_the_shared_policy_and_report_each_category(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, {
                "Q": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=at(2)),
                "S": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at(30)),
                "E": dict(provider="openrouter-free", model=MODEL, generatedAt=at(3)),
            })
            selected = {s: company(s) for s in ("S", "E", "Q", "M")}
            seen = {}

            def fake_run(chosen, *args, **kwargs):
                seen["order"] = [(kind, c["symbol"]) for kind, c in chosen]
                seen["lower"], seen["effort"] = kwargs["lower"][0], kwargs["effort"]
                counts = {kind: dict(written=0, skipped=0, failed=0) for kind in fill.KINDS}
                counts["stale"]["written"] = 1
                return counts, [("stale", "S", "written", "Report written")], "list finished"

            summary = Path(directory) / "summary.md"
            gh_output = Path(directory) / "out.txt"
            env = {"EMBER_FILL_CONFIRMED": "1", "OPENROUTER_API_KEY": KEY,
                   "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(gh_output)}
            sec = Mock()
            sec.return_value.segments.return_value = []
            with patch.dict(fill.os.environ, env, clear=True), patch.object(pe, "OUTPUT", output), \
                    patch.object(pe, "now", return_value=NOW), \
                    patch.object(pe, "select_public", return_value=selected), patch.object(pe, "SecSegments", sec), \
                    patch.object(fill.requests, "Session"), patch.object(fill, "free_requests_left", return_value=(50, 50)), \
                    patch.object(fill, "run", side_effect=fake_run), redirect_stdout(StringIO()) as log:
                fill.main(["--selector", "x", "--replace-lower-score", "--replace-stale"])
            text = summary.read_text()
            # Q: gap 25 + 0.8 = 25.8; S: stale 0.4 * 30 = 12; E: ember's own 3-day-old report is kept.
            self.assertEqual(seen["order"], [("missing", "M"), ("lower-score", "Q"), ("stale", "S")])
            self.assertEqual((seen["effort"], seen["lower"]), ("max", "high"))
            self.assertIn("plan missing=1 lower-score=1 stale=1", log.getvalue())
            self.assertIn("category_result kind=stale planned=1 replaced=1 skipped=0 failed=0", log.getvalue())
            for line in ("Missing: planned 1 | filled 0", "Lower score: planned 1 | replaced 0",
                         "Stale (>= 25 days): planned 1 | replaced 1", "Route score: 41 (meta/muse-ember-1.1:free, effort max)"):
                self.assertIn(line, text)
            self.assertIn("publish_reports=true", gh_output.read_text())
            self.assertNotIn(KEY, text + log.getvalue())

    def test_workflow_enables_both_replacement_kinds_by_default_and_still_accepts_old_inputs(self):
        path = pe.ROOT / ".github/workflows/conservative-pe-ember-fill.yml"
        text = path.read_text()
        # The verify job has no PyYAML; read each input block from the workflow text.
        for name in ("replace_lower_score", "replace_stale", "replace_qwen", "replace_low_aa"):
            block = re.search(rf"^      {name}:\n((?:        .*\n)+)", text, re.M)
            self.assertIsNotNone(block, name)
            self.assertIn("type: boolean\n", block.group(1))
            self.assertIn("default: true\n", block.group(1))
        for flag in ("--replace-lower-score", "--replace-stale"):
            self.assertIn(flag, text)
        for gone in ("--replace-qwen", "--replace-low-aa", "REPLACE_QWEN", "REPLACE_LOW_AA"):
            self.assertNotIn(gone, text)

if __name__ == "__main__":
    unittest.main()
