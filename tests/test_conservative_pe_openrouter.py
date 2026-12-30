"""Opt-in fallback and benchmark adapter; all HTTP responses are offline."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, m, response


MODEL = "meta/muse-ember-1.1:free"
KEY = "not-a-real-credential"
ENV = {"OPENROUTER_API_KEY": KEY}
FLAG = "CONSERVATIVE_PE_OPENROUTER_ENABLED"
ENABLED = {**ENV, FLAG: "1"}


def completion(**changes):
    message = {"content": json.dumps(ANSWER), "reasoning": "private thought"}
    payload = dict(model=MODEL, usage={"cost": 0}, choices=[{"finish_reason": "stop", "message": message}])
    return response(payload={**payload, **changes})


class FreeProviderTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.post.return_value = completion()
        self.publish = Mock()
        self.row = m.openrouter_provider()

    def provider(self, **changes):
        return m.Providers(self.session, ENV, config=[dict(self.row, **changes)], publish=self.publish,
                           current=lambda: NOW, clock=lambda: 0, sleep=Mock())

    def test_neither_secret_alone_nor_config_alone_enables_calls(self):
        with self.assertRaises(m.Invalid):
            m.Providers(self.session, ENV)
        for key in (None, "", "   "):
            with self.subTest(key=key), self.assertRaises(m.Invalid):
                m.Providers(self.session, {"OPENROUTER_API_KEY": key}, config=[self.row])
        self.session.post.assert_not_called()

    def test_production_switch_and_key_never_register_static_profile_even_after_slow_flash(self):
        standard = m.load_providers()
        for env in (ENV, {FLAG: "1"}, {FLAG: "1", "OPENROUTER_API_KEY": " "},
                    {**ENV, FLAG: "0"}, {**ENV, FLAG: "true"}):
            with self.subTest(switch=env.get(FLAG)):
                self.assertEqual(m.load_providers(env=env), standard)
                with self.assertRaises(m.Invalid):
                    m.Providers(self.session, env)
        self.assertEqual(m.load_providers(env=ENABLED), standard)
        env = {**ENABLED, "GEMINI_API_KEY": "fake", "GROQ_API_KEY": "fake",
               "CLOUDFLARE_API_TOKEN": "fake", "CLOUDFLARE_ACCOUNT_ID": "a" * 32}
        provider = m.Providers(self.session, env)
        self.assertEqual(provider.available(), [row["id"] for row in standard])
        provider.slow_flash = True
        self.assertEqual(provider.available(), [row["id"] for row in standard])
        self.session.post.assert_not_called()

    def test_explicit_benchmark_only_after_earlier_route_fails_no_new_transient_retry(self):
        self.session.post.side_effect = [response(401), completion(), response(503)]
        provider = m.Providers(self.session, dict(ENABLED, GROQ_API_KEY="fake"), sleep=Mock(),
                               config=[*m.load_providers(), self.row])
        report = provider.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(report["provider"], "openrouter-free")
        self.assertEqual(provider.used, {"groq-qwen": 1, "openrouter-free": 1})
        self.assertNotIn("reasoning", self.session.post.call_args.kwargs["json"])
        with self.assertRaisesRegex(m.ProviderTransient, "http-503"):
            provider.call("openrouter-free", "test")
        self.assertEqual(self.session.post.call_count, 3)

    def test_daily_probe_cannot_enable_static_profile_and_does_not_write(self):
        for env in (ENV, {FLAG: "1"}, ENABLED):
            with self.subTest(flag=env.get(FLAG)), patch.object(m, "write_json") as write, patch.object(
                    m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                self.session.post.reset_mock()
                provider = m.Providers(self.session, dict(env, GROQ_API_KEY="fake"), current=lambda: NOW)
                summary = m.probe({"TEST": PUBLIC}, Mock(), Mock(), provider, current=lambda: NOW)
                self.assertNotIn("openrouter-free", summary)
                self.assertEqual(self.session.post.call_count, 1)
                self.assertNotIn("openrouter.ai", self.session.post.call_args.args[0])
                write.assert_not_called()

    def test_budget_preflight_can_use_presence_only_but_cannot_send_requests(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "budget.json"
            state = m.empty_budget(NOW)
            state["providers"] = {row["id"]: row["daily_limit"] for row in m.load_providers()}
            state["windows"] = {m.quota_key(row): dict(day=m.quota_day(row, NOW), used=row["daily_limit"], tokens=1)
                                for row in m.load_providers()}
            m.write_json(path, state)
            hint = {FLAG: "1", "OPENROUTER_KEY_PRESENT": "1"}
            self.assertFalse(m.followup_has_budget(path, NOW, {FLAG: "1"}))
            self.assertFalse(m.followup_has_budget(path, NOW, hint))
            hint["FREE_REVIEW_PRESENT"] = "1"
            self.assertTrue(m.followup_has_budget(path, NOW, hint))
            with self.assertRaises(m.Invalid):
                m.Providers(self.session, hint)
            state["providers"]["openrouter-free"] = 50
            m.write_json(path, state)
            self.assertFalse(m.followup_has_budget(path, NOW, hint))
        self.session.post.assert_not_called()

    def test_only_exact_free_route_and_limits_accepted(self):
        for change in (dict(base_url="https://example.com"), dict(model=MODEL.removesuffix(":free")),
                       dict(model=MODEL + ":online"), dict(secret="GROQ_API_KEY"), dict(type="gemini"),
                       dict(id="alias"), dict(daily_limit=51), dict(min_interval_seconds=3),
                       dict(counts_failed_requests=False), dict(reasoning_effort="auto"),
                       dict(max_output_tokens=16385), dict(plugins=[{"id": "web"}])):
            with self.subTest(change=change), self.assertRaises(m.Invalid):
                self.provider(**change)
        provider = self.provider()
        provider.rows["openrouter-free"]["base_url"] = "https://another.example"
        with self.assertRaises(m.Invalid):
            provider.call("openrouter-free", "test")
        self.session.post.assert_not_called()

    def test_analysis_uses_same_prompt_and_evidence_validation_without_publishing_thoughts(self):
        provider = self.provider(reasoning_effort="high", max_output_tokens=4096)
        with redirect_stdout(StringIO()) as log:
            report = provider.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual((report["model"], report["confidence"]), (MODEL, "low"))
        self.assertNotIn("private thought", json.dumps(report) + log.getvalue())
        self.assertNotIn(KEY, log.getvalue())
        self.session.post.assert_called_once_with(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": "Bearer " + KEY}, timeout=180, allow_redirects=False,
            json={"model": MODEL, "messages": [{"role": "user", "content": m.build_prompt(PUBLIC, NEWS, SEGMENTS)[0]}],
                  "response_format": {"type": "json_object"}, "max_tokens": 4096,
                  "provider": {"allow_fallbacks": False, "require_parameters": True,
                               "max_price": {"prompt": 0, "completion": 0, "request": 0}},
                  "reasoning": {"effort": "high", "exclude": True}})

    def test_default_has_no_effort_and_length_is_not_a_pass(self):
        self.session.post.return_value = completion(choices=[{"finish_reason": "length"}])
        with self.assertRaisesRegex(m.ProviderInvalid, "incomplete:length"):
            self.provider().call("openrouter-free", "test", single_attempt=True)
        body = self.session.post.call_args.kwargs["json"]
        self.assertNotIn("reasoning", body)
        self.assertNotIn("reasoning_effort", body)
        self.assertEqual(body["max_tokens"], 8192)

    def test_failed_attempts_still_spend_quota_without_retry_or_logging_payload(self):
        self.session.post.return_value = response(429, payload={"error": KEY})
        provider = self.provider(daily_limit=1)
        with redirect_stdout(StringIO()) as log, self.assertRaisesRegex(m.ProviderTransient, "http-429"):
            provider.call("openrouter-free", "test", single_attempt=True)
        self.assertNotIn(KEY, log.getvalue())
        self.assertFalse(provider.available())
        self.publish.assert_called_once()
        self.session.post.assert_called_once()
        self.assertEqual(m.provider_usage(provider.state, self.row, NOW)["attempts"], 1)

    def test_busy_free_model_is_tried_again_and_only_a_spent_allowance_ends_the_route(self):
        route = m.aa_openrouter_provider(MODEL, 50)
        busy = response(429, payload={"error": {"code": 429, "message": "temporarily rate-limited upstream " + KEY}})
        self.session.post.side_effect = [busy, busy, completion()]
        provider = self.provider(**dict(route, daily_limit=5))
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(provider.call(m.AA_ROUTE, "test")[1], MODEL)
        self.assertNotIn(KEY, log.getvalue())
        self.assertGreaterEqual(sum(call.args[0] for call in provider.sleep.call_args_list), 75)
        self.assertEqual(m.provider_usage(provider.state, route, NOW)["attempts"], 3)

        self.session.post.side_effect = [busy] * 3
        provider = self.provider(**dict(route, daily_limit=9))
        with redirect_stdout(StringIO()), self.assertRaisesRegex(m.ProviderTransient, "http-429"):
            provider.call(m.AA_ROUTE, "test", "V")
        self.assertNotIn(m.AA_ROUTE, provider.disabled)
        self.assertIn(m.AA_ROUTE, provider.cooling)

        spent = {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-day",
                           "metadata": {"headers": {"X-RateLimit-Remaining": "0"}}}}
        self.session.post.side_effect = [response(429, payload=spent)]
        provider = self.provider(**dict(route, daily_limit=9))
        with redirect_stdout(StringIO()), self.assertRaisesRegex(m.ProviderTransient, "http-429"):
            provider.call(m.AA_ROUTE, "test")
        self.assertIn(m.AA_ROUTE, provider.disabled)

    def test_unverified_route_or_cost_stops_further_requests(self):
        for change in (dict(model=MODEL.removesuffix(":free")), dict(usage={}), dict(usage=None),
                       dict(usage={"cost": False}), dict(usage={"cost": 0.0001})):
            with self.subTest(change=change):
                self.session.post.return_value = completion(**change)
                provider = self.provider()
                with self.assertRaisesRegex(m.ProviderInvalid, "unverified-free-response"):
                    provider.call("openrouter-free", "test", single_attempt=True)
                self.assertFalse(provider.available())
