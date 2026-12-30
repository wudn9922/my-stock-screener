"""Daily Gemini request policy; no network, credentials, or report writes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import requests

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


def daily_gemini_rows():
    return [m.aa_gemini_provider("gemini-4-helium"), *configured("gemini-hydrogen", "gemini-flash")]


def runner(rows, outcomes, *, deadline=None):
    tick = [0.]
    session = Mock()
    session.post.side_effect = outcomes
    providers = m.Providers(session, {
        "GEMINI_API_KEY": "not-a-key", "GROQ_API_KEY": "not-a-key",
        "CLOUDFLARE_API_TOKEN": "not-a-key", "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
    }, config=rows, clock=lambda: tick[0], sleep=lambda wait: tick.__setitem__(0, tick[0] + wait),
        current=lambda: NOW, deadline=deadline)
    return providers, session


class DailyGeminiTimeoutTests(unittest.TestCase):
    def test_budget_clamps_actual_timeout_and_all_three_send_the_new_limits(self):
        rows = daily_gemini_rows() + configured("groq-qwen", "cloudflare-qwen")
        for row in rows:
            for budget in (None, m.MIN_REMAINING + 10):
                with self.subTest(route=row["id"], budget=budget):
                    answer = model_answer(row["type"], json.dumps(ANSWER))
                    p, http = runner([row], [answer], deadline=budget)
                    p.call(row["id"], "public")
                    sent = http.post.call_args.kwargs
                    expected = 300 if row["type"] == "gemini" else 180
                    if budget is not None:
                        expected = min(expected, budget - m.REQUEST_CLEANUP_SECONDS)
                    self.assertEqual(sent["timeout"], expected)
                    if row["type"] == "gemini":
                        self.assertEqual(sent["json"]["generationConfig"]["maxOutputTokens"], 32768)

    def test_second_read_timeout_falls_through_and_keeps_original_cooldown(self):
        fallback = configured("groq-qwen")[0]
        for row in daily_gemini_rows():
            for status in ([], [response(503)]):
                with self.subTest(route=row["id"], mixed=bool(status)):
                    first = [requests.ReadTimeout(), *status, requests.ReadTimeout()]
                    p, http = runner([row, fallback], [*first, model_answer("groq", json.dumps(ANSWER))])
                    key = row["id"]
                    self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], fallback["id"])
                    calls = http.post.call_args_list
                    self.assertEqual(len(calls), len(first) + 1)
                    self.assertEqual([c.kwargs["timeout"] for c in calls], [300] * len(first) + [180])
                    self.assertTrue(all(c.args[0].endswith(":generateContent") for c in calls[:-1]))
                    self.assertEqual(p.cooling[key], p.clock() + m.PROVIDER_COOLDOWN)
                    self.assertNotIn(key, p.disabled)
                    self.assertEqual(p.transient_streak[key], 1)
                    self.assertEqual(p.failures[key]["timeout"], 2)
                    self.assertEqual(p.retries[key], len(first) - 1)
                    usage = m.provider_usage(p.state, row, NOW)
                    self.assertEqual((usage["used"], usage["attempts"]), (len(first), len(first)))

    def test_success_is_kept_with_one_timeout_or_two_other_transient_errors(self):
        for row in daily_gemini_rows():
            for first in ([requests.ReadTimeout()], [response(503), response(503)],
                          [requests.ReadTimeout(), requests.ConnectTimeout()],
                          [requests.ConnectionError(), response(502)]):
                with self.subTest(route=row["id"], first=first):
                    raw = json.dumps(ANSWER)
                    p, http = runner([row], [*first, model_answer("gemini", raw)])
                    self.assertEqual(p.call(row["id"], "public")[0], raw)
                    self.assertEqual(http.post.call_count, len(first) + 1)
                    self.assertNotIn(row["id"], p.cooling)

    def test_single_attempt_or_daily_quota_still_blocks_another_post(self):
        for row in daily_gemini_rows():
            for single in (True, False):
                with self.subTest(route=row["id"], single=single):
                    p, http = runner([row], [requests.ReadTimeout(), requests.ReadTimeout()])
                    key = row["id"]
                    if not single:
                        for _ in range(17):
                            m.reserve_provider(p.state, row, NOW, "public", p.publish)
                    with self.assertRaisesRegex(m.ProviderTransient, "timeout"):
                        p.call(key, "public", single_attempt=single)
                    self.assertEqual(http.post.call_count, 1)
                    self.assertEqual(row["daily_limit"], 18)
                    expected = 1 if single else 18
                    usage = m.provider_usage(p.state, row, NOW)
                    self.assertEqual((usage["used"], usage["attempts"]), (expected, expected))
                    if not single:
                        self.assertFalse(m.provider_available(p.state, row, NOW))

    def test_other_routes_still_get_their_third_attempt_after_two_timeouts(self):
        # Include a non-daily Gemini route, not just the other two vendors.
        rows = configured("groq-qwen", "cloudflare-qwen")
        rows.append(dict(configured("gemini-flash")[0], id="other-gemini"))
        for row in rows:
            with self.subTest(route=row["id"]):
                raw = json.dumps(ANSWER)
                p, http = runner([row], [requests.ReadTimeout(), requests.ReadTimeout(),
                                         model_answer(row["type"], raw)])
                self.assertEqual(p.call(row["id"], "public")[0], raw)
                self.assertEqual(http.post.call_count, 3)

    def test_loader_raises_only_the_gemini_output_ceiling(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            for name, cap in (("gemini-hydrogen", 32768), ("gemini-flash", 32768), ("groq-qwen", 16384)):
                with self.subTest(route=name):
                    row = configured(name)[0]
                    path.write_text(json.dumps([dict(row, max_output_tokens=cap)]))
                    self.assertEqual(m.load_providers(path)[0]["max_output_tokens"], cap)
                    path.write_text(json.dumps([dict(row, max_output_tokens=cap + 1)]))
                    with self.assertRaises(m.Invalid):
                        m.load_providers(path)
