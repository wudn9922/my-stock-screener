import datetime as dt
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


class ProviderAccountingTests(unittest.TestCase):
    def providers(self, session, ids, *, limit=None, secret=None, post_time=None):
        env = {"GEMINI_API_KEY": "mock-gemini", "GROQ_API_KEY": secret or "mock-groq",
               "CLOUDFLARE_API_TOKEN": "mock-cf", "CLOUDFLARE_ACCOUNT_ID": "a" * 32}
        clock = [0.] if post_time is None else post_time
        rows = configured(*ids)
        if limit is not None:
            rows[0] = dict(rows[0], daily_limit=limit)
        publish = Mock()
        provider = m.Providers(session, env, config=rows, publish=publish, current=lambda: NOW,
                               clock=lambda: clock[0], sleep=lambda n: clock.__setitem__(0, clock[0] + n))
        return provider, rows[0], publish

    def test_config_has_explicit_boolean_refund_policy_and_unchanged_limits(self):
        rows = m.load_providers()
        self.assertEqual([(r["daily_limit"], r["counts_failed_requests"]) for r in rows],
                         [(25, False), (18, True), (7, False), (18, True)])
        with TemporaryDirectory() as directory:
            config = Path(directory) / "providers.json"
            for bad in (0, "false", None):
                config.write_text(json.dumps([dict(rows[0], counts_failed_requests=bad)]))
                with self.assertRaises(m.Invalid):
                    m.load_providers(config)

    def test_both_policies_share_a_durable_attempt_limit(self):
        for key, expected in (("gemini-hydrogen", 2), ("groq-qwen", 0)):
            with self.subTest(provider=key), TemporaryDirectory() as directory:
                session = Mock()
                session.post.side_effect = [response(503), requests.Timeout("never-logged")]
                provider, row, publish = self.providers(session, [key], limit=2)
                with self.assertRaisesRegex(m.ProviderTransient, "timeout"):
                    provider.call(key, "mock")
                self.assertEqual(session.post.call_count, 2)
                usage = m.provider_usage(provider.state, row, NOW)
                self.assertEqual((usage["used"], usage["attempts"]), (expected, 2))
                self.assertEqual(usage["tokens"], 2 * m.request_tokens(row, "mock"))
                self.assertEqual(publish.call_count, 2 if expected else 4)
                path = Path(directory) / "budget.json"
                m.write_json(path, provider.state)
                restored = m.budget_state(path, NOW)
                self.assertFalse(m.provider_available(restored, row, NOW))
                next_day = NOW + dt.timedelta(days=1)
                self.assertTrue(m.provider_available(m.budget_state(path, next_day), row, next_day))

    def test_old_gemini_window_with_refunds_blocks_by_gross_attempts(self):
        row = configured("gemini-hydrogen")[0]
        state = m.empty_budget(NOW)
        window = dict(day=m.quota_day(row, NOW), used=3, tokens=0, attempts=23)
        state["windows"][m.quota_key(row)] = window
        self.assertFalse(m.provider_available(state, row, NOW))
        window.pop("attempts")
        self.assertTrue(m.provider_available(state, row, NOW))

    def test_groq_short_retry_respects_token_reset_and_logs_public_headers_only(self):
        clock, starts = [0.], []
        secret = "fake-secret-never-log"
        headers = {"Retry-After": "10", "X-RateLimit-Remaining-Tokens": "1200",
                   "x-ratelimit-reset-tokens": "59s", "x-ratelimit-limit-tokens": "8000",
                   "x-ratelimit-limit-requests": secret, "x-ratelimit-reset-requests": "bad\ncommand",
                   "X-Unrelated": "private-header", "Authorization": "Bearer " + secret}
        outcomes = iter([response(429, {"message": "private-payload"}, headers),
                         model_answer("groq", json.dumps(ANSWER))])
        session = Mock()

        def post(*args, **kwargs):
            starts.append(clock[0])
            clock[0] += 3.
            return next(outcomes)

        session.post.side_effect = post
        provider, row, _ = self.providers(session, ["groq-qwen"], secret=secret, post_time=clock)
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], row["id"])
        self.assertEqual(starts, [0., 62.])  # reset 59s after response, later than the 60s start-to-start floor
        self.assertEqual(provider.retries, {row["id"]: 1})
        self.assertEqual(m.provider_usage(provider.state, row, NOW)["used"], 2)
        log = out.getvalue()
        for expected in ('"retry-after": "10"', '"x-ratelimit-remaining-tokens": "1200"',
                         '"x-ratelimit-reset-tokens": "59s"', '"x-ratelimit-limit-tokens": "8000"'):
            self.assertIn(expected, log)
        for private in (secret, "private-header", "private-payload", "Authorization", "bad"):
            self.assertNotIn(private, log)

    def test_groq_consecutive_throttles_increase_backoff_and_success_resets_it(self):
        session = Mock()
        session.post.side_effect = [response(429)] * 4 + [model_answer("groq", json.dumps(ANSWER)), response(429)]
        provider, row, _ = self.providers(session, ["groq-qwen"])
        key = row["id"]
        for symbol, delay in (("A", 60), ("B", 120), ("C", 240), ("D", 300)):
            with self.assertRaises(m.ProviderTransient):
                provider.call(key, "test", symbol)
            self.assertEqual(provider.cooling[key] - provider.clock(), delay)
            provider.sleep(delay)
        provider.call(key, "test", "E")
        with self.assertRaises(m.ProviderTransient):
            provider.call(key, "test", "F")
        self.assertEqual(provider.cooling[key] - provider.clock(), 60)
        self.assertEqual(session.post.call_count, 6)

    def test_groq_falls_back_after_long_wait_or_second_short_429_without_disabling(self):
        for wait, calls in (("60", 2), ("61", 1)):
            with self.subTest(retry_after=wait):
                session = Mock()
                session.post.side_effect = ([response(429, headers={"Retry-After": wait})] * calls
                                            + [model_answer("gemini", json.dumps(ANSWER))])
                provider, row, _ = self.providers(session, ["groq-qwen", "gemini-hydrogen"])
                self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-hydrogen")
                self.assertEqual(provider.used[row["id"]], calls)
                self.assertEqual(session.post.call_count, calls + 1)
                self.assertNotIn(row["id"], provider.disabled)
                self.assertNotIn(row["id"], provider.available())
                provider.sleep(int(wait))
                self.assertIn(row["id"], provider.available())

    def test_real_shape_missing_retry_after_uses_reported_reset_and_same_request(self):
        clock, starts = [0.], []
        headers = {"x-ratelimit-remaining-requests": "999", "x-ratelimit-limit-tokens": "8000",
                   "x-ratelimit-remaining-tokens": "7855", "x-ratelimit-reset-tokens": "8.7s"}
        outcomes = iter([response(429, headers=headers), model_answer("groq", json.dumps(ANSWER))])
        def post(*args, **kwargs):
            starts.append(clock[0])
            clock[0] += .125
            return next(outcomes)
        session = Mock()
        session.post.side_effect = post
        provider, row, publish = self.providers(session, ["groq-qwen"], post_time=clock)
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], row["id"])
        self.assertEqual(starts, [0., 8.825])
        self.assertEqual(session.post.call_args_list[0].kwargs["json"], session.post.call_args_list[1].kwargs["json"])
        self.assertEqual(publish.call_count, 2)
        self.assertEqual(provider.tpm_wait_count, 1)
        self.assertAlmostEqual(provider.tpm_wait_seconds, 8.7)

    def test_refresh_reports_waits_in_chunks_when_earliest_is_groq_after_300s(self):
        session = Mock()
        session.post.return_value = model_answer("groq", json.dumps(ANSWER))
        provider, _, _ = self.providers(session, ["groq-qwen", "gemini-hydrogen", "gemini-flash", "cloudflare-qwen"])
        for key in ("gemini-hydrogen", "gemini-flash"):
            row = provider.rows[key]
            provider.state["windows"][m.quota_key(row)] = dict(
                day=m.quota_day(row, NOW), used=row["daily_limit"], attempts=row["daily_limit"], tokens=0)
        provider.cooling.update({"groq-qwen": 300, "cloudflare-qwen": 320})
        with (TemporaryDirectory() as directory,
              patch.object(provider, "sleep", wraps=provider.sleep) as sleep,
              patch.object(m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS))):
            counts = m.refresh_reports([PUBLIC], Path(directory), provider.state, Mock(), Mock(),
                                       provider, Mock(), current=lambda: NOW)
            self.assertEqual((counts["attempted"], counts["written"]), (1, 1))
            self.assertEqual([call.args[0] for call in sleep.call_args_list if call.args[0]], [60] * 5)
            self.assertEqual(provider.used, {"groq-qwen": 1})
            self.assertEqual(provider.tpm_wait_seconds, 0)

    def test_wait_for_cooling_groq_preserves_budget_and_stops_at_utc_rollover(self):
        for reason in ("budget", "rollover"):
            with self.subTest(reason=reason):
                provider, row, _ = self.providers(Mock(), ["groq-qwen"])
                provider.cooling[row["id"]] = 300
                if reason == "budget":
                    provider.deadline = 300 + m.MIN_REMAINING - 1
                else:
                    provider.current = lambda provider=provider: NOW if provider.clock() < 60 else NOW + dt.timedelta(days=1)
                self.assertEqual(provider.available(wait=True), [])
                self.assertEqual(provider.clock(), 0 if reason == "budget" else 60)
                provider.session.post.assert_not_called()

    def test_groq_missing_retry_after_preserves_long_token_reset_for_next_stock(self):
        session = Mock()
        session.post.return_value = response(429, headers={"x-ratelimit-reset-tokens": "2m"})
        provider, row, _ = self.providers(session, ["groq-qwen"])
        with self.assertRaisesRegex(m.ProviderTransient, "http-429"):
            provider.call(row["id"], "test")
        self.assertEqual(session.post.call_count, 1)
        provider.sleep(119)
        self.assertNotIn(row["id"], provider.available())
        provider.sleep(1)
        self.assertIn(row["id"], provider.available())

    def test_tpm_wait_summary_excludes_longer_retry_after_or_minimum_interval(self):
        for headers in (
            {"Retry-After": "40", "x-ratelimit-limit-tokens": "8000",
             "x-ratelimit-remaining-tokens": "7855", "x-ratelimit-reset-tokens": "7s"},
            {"Retry-After": "10", "x-ratelimit-reset-tokens": "7s"},
        ):
            with self.subTest(headers=headers):
                session = Mock()
                session.post.side_effect = [response(429, headers=headers), model_answer("groq", json.dumps(ANSWER))]
                provider, row, _ = self.providers(session, ["groq-qwen"])
                provider.call(row["id"], "test")
                self.assertEqual(provider.clock(), 40 if "x-ratelimit-limit-tokens" in headers else 60)
                self.assertEqual((provider.tpm_wait_count, provider.tpm_wait_seconds), (1, 7))

    def test_success_receipt_preflight_wait_only_when_minute_tokens_are_insufficient(self):
        for balance, waits in (("4000", 1), ("7855", 0)):
            with self.subTest(balance=balance):
                clock, starts = [0.], []
                ok = model_answer("groq", json.dumps(ANSWER))
                ok.headers = {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": balance,
                              "x-ratelimit-reset-tokens": "5.5s"}
                def post(*args, starts=starts, clock=clock, ok=ok, **kwargs):
                    starts.append(clock[0])
                    clock[0] += .125
                    return ok
                session = Mock(side_effect=None)
                session.post.side_effect = post
                provider, _, _ = self.providers(session, ["groq-qwen"], post_time=clock)
                for _ in range(2):
                    provider.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual(starts, [0., 5.625 if waits else 2.])
                self.assertEqual(provider.tpm_wait_count, waits)
                self.assertEqual(provider.tpm_wait_seconds, 5.5 if waits else 0.)

    def test_daily_request_exhaustion_and_impossible_tpm_route_without_wait(self):
        for headers in (
            {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "5h",
             "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "7855", "x-ratelimit-reset-tokens": "8.7s"},
            {"x-ratelimit-remaining-requests": "999", "x-ratelimit-limit-tokens": "4000",
             "x-ratelimit-remaining-tokens": "3700", "x-ratelimit-reset-tokens": "10s", "Retry-After": "10"},
        ):
            with self.subTest(headers=headers):
                session = Mock()
                session.post.side_effect = [response(429, headers=headers), model_answer("gemini", json.dumps(ANSWER))]
                provider, row, _ = self.providers(session, ["groq-qwen", "gemini-hydrogen"])
                self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-hydrogen")
                self.assertEqual(provider.used[row["id"]], 1)
                self.assertNotIn(row["id"], provider.candidates())  # Neither future dispatch nor speculative wait.
                self.assertEqual(provider.tpm_wait_seconds, 0)

    def test_inadequate_daily_token_balance_skips_groq_before_any_request_or_wait(self):
        session = Mock()
        session.post.return_value = model_answer("gemini", json.dumps(ANSWER))
        provider, row, publish = self.providers(session, ["groq-qwen", "gemini-hydrogen"])
        provider.state["windows"][m.quota_key(row)] = {
            "day": m.quota_day(row, NOW), "used": 10, "tokens": m.GROQ_DAILY_TOKENS - 1000,
        }
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-hydrogen")
        self.assertNotIn(row["id"], provider.used)
        self.assertEqual(session.post.call_count, 1)
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(provider.tpm_wait_count, 0)

    def test_wait_must_leave_job_budget_and_keep_daily_ledger_cap(self):
        for limited in ("deadline", "daily"):
            with self.subTest(limited=limited):
                clock = [0.]
                session = Mock()
                header = {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "7900",
                          "x-ratelimit-reset-tokens": "60s"}
                provider, row, publish = self.providers(session, ["groq-qwen"], post_time=clock,
                                                        limit=1 if limited == "daily" else None)
                if limited == "deadline":
                    provider.deadline = m.MIN_REMAINING + 1
                def fail(*args, limited=limited, clock=clock, provider=provider, header=header, **kwargs):
                    if limited == "deadline":
                        clock[0] = provider.deadline - m.REQUEST_CLEANUP_SECONDS
                    return response(429, headers=header)
                session.post.side_effect = fail
                with self.assertRaisesRegex(m.ProviderTransient, "http-429"):
                    provider.call(row["id"], "public evidence")
                self.assertEqual(session.post.call_count, 1)
                self.assertEqual(publish.call_count, 1)
                self.assertEqual(provider.tpm_wait_count, 0)

    def test_compaction_changes_spacing_without_dropping_or_mutating_evidence(self):
        prompt, news, segment = m.build_prompt(PUBLIC, NEWS, SEGMENTS, configured("groq-qwen")[0])
        raw = prompt.split("Input:\n", 1)[1]
        evidence = json.loads(raw)
        self.assertEqual(evidence["news"], [{"id": "N1"} | {k: v for k, v in NEWS[0].items() if k != "url"}])
        self.assertEqual(news, NEWS)
        self.assertEqual(evidence["segments"], segment)
        self.assertEqual(segment["facts"], SEGMENTS["facts"])
        self.assertLess(len(raw), len(json.dumps(evidence, ensure_ascii=False)))
        self.assertEqual(m.validate_answer(json.dumps(ANSWER), news, segment)["news"], NEWS)

    def test_migration_priority_prefers_usable_us_segments_even_with_older_tw_attempt(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            selected = {symbol: dict(PUBLIC, symbol=symbol, market=market) for symbol, market in (
                        ("1737.TW", "TW"), ("AAA", "US"), ("ZZZ", "US"), ("NEW", "US"))}
            answer = m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS) | {"provider": "mock", "model": "mock"}
            for symbol in ("1737.TW", "AAA", "ZZZ"):
                path = output / (symbol + ".json")
                m.write_report(path, selected[symbol], answer, NOW - dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
                m.write_json(path, dict(json.loads(path.read_text()), promptVersion=m.PROMPT_VERSION - 1))
            state = m.empty_budget(NOW)
            state["attempted"] = {"1737.TW": "2026-11-23", "AAA": "2026-11-24", "ZZZ": "2026-11-26"}
            sec = Mock()
            sec.segments.side_effect = lambda row, date: SEGMENTS if row["symbol"] == "ZZZ" else None
            plan = m.plan_reports(selected, state, 10, output, NOW, sec=sec)
            self.assertEqual([p["symbol"] for p in plan], ["ZZZ", "AAA", "1737.TW", "NEW"])
            self.assertNotIn("1737.TW", [c.args[0]["symbol"] for c in sec.segments.call_args_list])

    def test_news_is_cited_by_its_place_in_the_input(self):
        rows = NEWS + [dict(NEWS[0], url="https://news.google.com/rss/articles/b", title="Second headline")]
        prompt, news, segment = m.build_prompt(PUBLIC, rows, SEGMENTS)
        self.assertNotIn("news.google.com", prompt)
        for refs in (["N2"], ["[N2]"], [{"id": "N2"}], [{"newsId": "N2"}], ["N2", {"id": "N2", "date": "2020-01-01"}]):
            saved = m.validate_answer(json.dumps(dict(ANSWER, news=refs)), news, segment)["news"]
            self.assertEqual({row["url"] for row in saved}, {rows[1]["url"]}, refs)
            self.assertNotIn("id", saved[0])
        for refs in (["N3"], ["N0"], [{"id": "N1", "other": "N2"}]):
            with self.assertRaisesRegex(m.ProviderInvalid, "citation-not-in-input"):
                m.validate_answer(json.dumps(dict(ANSWER, news=refs)), news, segment)
        text = m.validate_answer(json.dumps(dict(ANSWER, concern=ANSWER["concern"] + "（N1、N2）[N1]")), news, segment)
        self.assertNotRegex(text["concern"], r"N\d")
        lines = m.validate_answer(json.dumps(dict(ANSWER, evidence=["甲。", ANSWER["evidence"] + "；。"])), news, segment)
        self.assertTrue(lines["evidence"].startswith("甲。"))
        self.assertNotIn("；。", lines["evidence"])

    def test_no_filing_prompt_requires_real_citation_even_for_a_null_report(self):
        public = dict(PUBLIC, symbol="1737.TW", market="TW")
        prompt, refs, segments = m.build_prompt(public, NEWS, None)
        self.assertIn("Use at least one clickable supplied news id", prompt)
        self.assertIn("Use headlines for context only", prompt)
        self.assertIn("ratio to null", prompt)
        answer = dict(ANSWER, segmentEvidence=None, affectedEarningsRatio=None)
        self.assertIsNone(m.validate_answer(json.dumps(answer), refs, segments)["affectedEarningsRatio"])
        with self.assertRaisesRegex(m.ProviderInvalid, "validation:missing-clickable-source"):
            m.validate_answer(json.dumps(dict(answer, news=[])), refs, segments)

    def test_refresh_classifies_real_fallback_errors_and_keeps_validation_actionable(self):
        chosen = [dict(PUBLIC, symbol=s) for s in ("AAA", "BBB", "CCC", "DDD", "EEE")]
        for actionable in (0, 2, 3):
            with self.subTest(actionable=actionable), TemporaryDirectory() as directory:
                bad_answer = model_answer("groq", json.dumps(dict(ANSWER, evidence=None)))
                session = Mock()
                session.post.side_effect = [bad_answer] * actionable + [response(429)] * (5 - actionable)
                provider, _, _ = self.providers(session, ["groq-qwen"])
                with patch.object(m, "evidence_for", side_effect=lambda row, *_, **__: (row, NEWS, SEGMENTS)):
                    counts = m.refresh_reports(chosen, Path(directory), provider.state, Mock(), Mock(),
                                               provider, Mock(), current=lambda: NOW)
                self.assertEqual(counts, dict(attempted=5, failed=5, upstream_failed=5-actionable, capacity_failed=5-actionable,
                                              written=0, skipped=0))
                self.assertEqual(m.analysis_outcome(counts), "failed" if actionable else "capacity-only")

    def test_mixed_per_stock_provider_failures_do_not_hide_non_capacity_errors(self):
        for code, upstream in ((503, True), (401, False)):
            with self.subTest(code=code):
                session = Mock()
                session.post.side_effect = [response(429)] + [response(code)] * 3
                provider, _, _ = self.providers(session, ["groq-qwen", "gemini-hydrogen"])
                with self.assertRaises(m.Transient) as caught:
                    provider.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual(isinstance(caught.exception, m.UpstreamFailure), upstream)

    def test_capacity_exception_requires_every_request_for_the_unfinished_stock_to_be_allowlisted(self):
        for codes, expected in (([429], True), ([503, 429], True), ([503, 503, 503], True),
                                ([500, 429], False), ([502, 503, 503], False)):
            with self.subTest(codes=codes):
                session = Mock()
                session.post.side_effect = [response(code) for code in codes]
                provider, _, _ = self.providers(session, ["gemini-hydrogen"])
                with self.assertRaises(m.UpstreamFailure) as caught:
                    provider.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertIs(caught.exception.capacity_only, expected)
