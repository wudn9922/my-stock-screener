"""Manual OpenRouter ember fill: planning, stop rules and offline HTTP only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_ember_fill as fill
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


class PlanTests(unittest.TestCase):
    def test_missing_first_then_only_qwen_reports_oldest_first(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            reports = {
                "OLDQ": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt="2026-11-01T00:00:00+00:00"),
                "NEWQ": dict(provider="cloudflare-qwen", model="@cf/qwen/qwen3.8-27b", generatedAt="2026-12-01T00:00:00+00:00"),
                "GEM": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt="2026-10-01T00:00:00+00:00"),
            }
            for symbol, report in reports.items():
                (output / (symbol + ".json")).write_text(json.dumps(report))
            selected = {s: company(s) for s in ("NEWQ", "OLDQ", "GEM", "ZZZ", "AAA")}
            missing, qwen = fill.plan(selected, output, replace_qwen=True,
                                      has_segments=lambda c: c["symbol"] == "ZZZ")
            self.assertEqual([c["symbol"] for c in missing], ["ZZZ", "AAA"])
            self.assertEqual([c["symbol"] for c in qwen], ["OLDQ", "NEWQ"])
            _, none = fill.plan(selected, output, replace_qwen=False)
            self.assertEqual(none, [])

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
        with patch.object(pe, "evidence_for", side_effect=lambda c, *a: (dict(c, companyName="Test Inc."), NEWS, SEGMENTS)), \
                redirect_stdout(StringIO()) as log:
            result = fill.run(chosen, self.output, Mock(), Mock(), providers, current=lambda: NOW, **options)
        self.assertNotIn(KEY, log.getvalue())
        return result

    def test_writes_missing_and_replaces_qwen_with_ember(self):
        old = self.output / "QW.json"
        old.write_text(json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b")))
        counts, rows, reason = self.go([("missing", company("NEW")), ("qwen", company("QW"))], self.providers())
        self.assertEqual((counts["missing"]["written"], counts["qwen"]["written"], reason), (1, 1, "list finished"))
        for symbol in ("NEW", "QW"):
            report = json.loads((self.output / (symbol + ".json")).read_text())
            self.assertEqual((report["provider"], report["model"]), ("openrouter-free", MODEL))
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
        counts, rows, reason = self.go([("qwen", company("QW")), ("qwen", company("Q2"))], self.providers())
        self.assertEqual(self.session.post.call_count, 1)
        self.assertEqual(old.read_text(), original)
        self.assertEqual(counts["qwen"]["written"], 0)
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
                patch.object(pe, "evidence_for", side_effect=lambda c, *a: (dict(c, companyName="T"), NEWS, SEGMENTS)), \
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


if __name__ == "__main__":
    unittest.main()
