import datetime as dt
import email.utils
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.sax.saxutils import escape

import requests

spec = importlib.util.spec_from_file_location("conservative_pe", Path(__file__).resolve().parents[1] / "scripts/build_conservative_pe.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

NOW = dt.datetime(2026, 11, 27, tzinfo=dt.timezone.utc)
BASELINE = dict(eps=10, basis="annual", end="2025-12-31", annualEnd="2025-12-31",
                currency="USD", shareBasis="us-reported", adrRatio=None)
NEWS = [{"url": "https://news.google.com/rss/articles/a", "date": "2026-11-25", "title": "Test stock news"}]
SEGMENT_EXCERPT = "Segment operating income: 40 USD; consolidated 100 USD"
SEGMENTS = dict(url="https://www.sec.gov/Archives/edgar/test.htm", date="2026-02-05",
                periodEnd="2025-12-31", facts={SEGMENT_EXCERPT: 0.4})
ANSWER = dict(concern="風險", evidence="假設該部門的營業利益下滑；財報分部原數 40 USD [Q1]。",
              affectedEarningsRatio=0.2, confidence="high",
              news=[{key: NEWS[0][key] for key in ("url", "date")}], segmentEvidence=SEGMENT_EXCERPT,
              riskEvidence=None, quantitativeEvidence=[{"id": "Q1", "number": "40"}])
PUBLIC = dict(symbol="TEST", market="US", companyName="Test Inc.", baseline=BASELINE)


def response(code=200, payload=None, headers=None):
    return Mock(status_code=code, headers=headers or {}, **{"json.return_value": payload})


def model_answer(provider, raw):
    if provider == "gemini":
        return response(payload={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": raw}]}}]})
    return response(payload={"choices": [{"finish_reason": "stop", "message": {"content": raw}}]})


def configured(*ids):
    rows = {row["id"]: row for row in m.load_providers()}
    return [rows[key] for key in ids]


class ScenarioTests(unittest.TestCase):
    def test_refresh_is_off_without_both_workflow_opt_ins(self):
        for flags in ({}, {"CONSERVATIVE_PE_AI_ENABLED": "1"}, {"CONSERVATIVE_PE_AI_FREE_TIER": "1"}):
            with (self.subTest(flags=flags), patch.dict(os.environ, flags, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m.requests, "Session") as session, self.assertRaises(m.Invalid)):
                m.main()
            session.assert_not_called()

    def test_verified_citations_and_confidence(self):
        result = m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS)
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["segment"]["maxRatio"], 0.4)
        self.assertEqual(result["affectedEarningsRatio"], 0.2)

    def test_missing_segment_suppresses_numeric_valuation(self):
        answer = dict(ANSWER, segmentEvidence=None)
        result = m.validate_answer(json.dumps(answer), NEWS, None)
        self.assertEqual(result["confidence"], "low")
        self.assertIsNone(result["affectedEarningsRatio"])
        self.assertIsNone(result["segment"])

    def test_hallucinated_unbounded_or_unverified_evidence_is_rejected(self):
        for changes in ({"news": [{"url": "https://invented.example/", "date": "2026-11-25"}]},
                        {"segmentEvidence": "invented"}, {"evidence": "https://invented.example/"}):
            with self.subTest(changes=changes), self.assertRaises(m.Invalid):
                m.validate_answer(json.dumps(dict(ANSWER, **changes)), NEWS, SEGMENTS)
        for ratio in (True, 0.41, float("nan")):
            with self.subTest(ratio=ratio):
                result = m.validate_answer(json.dumps(dict(ANSWER, affectedEarningsRatio=ratio)), NEWS, SEGMENTS)
                self.assertIsNone(result["affectedEarningsRatio"])
                self.assertEqual(result["concern"], ANSWER["concern"])

    def provider(self, session, env=None, state=None, publish=None, config=None):
        return m.Providers(session, env if env is not None else {
            "GEMINI_API_KEY": "fake", "GROQ_API_KEY": "fake",
            "CLOUDFLARE_API_TOKEN": "fake", "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
        }, state=state, publish=publish, config=config, sleep=Mock(),
            clock=lambda: 0, current=lambda: NOW)

    def test_order_long_retry_after_and_separate_gemini_quotas(self):
        session = Mock()
        session.post.side_effect = [
            response(429, headers={"Retry-After": "3600"}),
            model_answer("gemini", json.dumps(ANSWER)),
            response(429), model_answer("groq", json.dumps(ANSWER)),
            model_answer("groq", json.dumps(ANSWER)),
        ]
        # Explicit order: this test covers fallback and separate Gemini quotas, not production order.
        provider = self.provider(session, config=configured("gemini-hydrogen", "gemini-flash", "groq-qwen"))
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-flash")
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "groq-qwen")
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "groq-qwen")
        self.assertEqual(provider.used, {"gemini-hydrogen": 1, "gemini-flash": 2, "groq-qwen": 2})
        self.assertEqual(provider.disabled, {"gemini-hydrogen", "gemini-flash"})
        self.assertIn("/gemini-4-hydrogen:", session.post.call_args_list[0].args[0])
        self.assertIn("/gemini-3.8-flash:", session.post.call_args_list[1].args[0])
        self.assertEqual(session.post.call_args_list[3].kwargs["json"]["model"], "qwen/qwen3.8-27b")

    def test_missing_secrets_quota_and_unknown_model(self):
        session = Mock()
        with self.assertRaises(m.Invalid):
            self.provider(session, {})
        with self.assertRaises(m.Invalid):
            self.provider(session, {"CLOUDFLARE_API_TOKEN": "fake"})
        provider = self.provider(session, {"GROQ_API_KEY": "fake", "GROQ_MODEL": "unreviewed"})
        self.assertEqual(list(provider.rows), ["groq-qwen"])
        with self.assertRaises(m.Invalid):
            provider.call("unreviewed", "public")
        session.post.assert_not_called()
        row = provider.rows["groq-qwen"]
        provider.state["providers"]["groq-qwen"] = row["daily_limit"]
        with self.assertRaises(m.Exhausted):
            provider.analyze(PUBLIC, NEWS, SEGMENTS)
        session.post.assert_not_called()

    def test_quota_switch_and_persist_before_post_including_failures(self):
        session, publish = Mock(), Mock()
        state = m.empty_budget(NOW)
        provider = self.provider(session, state=state, publish=publish)
        for row in (provider.rows["gemini-hydrogen"], provider.rows["gemini-flash"]):
            state["windows"][m.quota_key(row)] = dict(day=m.quota_day(row, NOW), used=row["daily_limit"], tokens=1)

        def post(*args, **kwargs):
            self.assertGreater(state["providers"]["groq-qwen"], 0)
            publish.assert_called_once_with(state)
            return response(429, headers={"Retry-After": "3600"})
        session.post.side_effect = [response(429), model_answer("groq", json.dumps(ANSWER))]
        def dispatch(*args, **kwargs):
            if "groq.com" in args[0]:
                return post(*args, **kwargs)
            self.assertEqual(state["providers"]["cloudflare-qwen"], 1)
            # The Groq hold is persisted before fallback reserves Cloudflare.
            self.assertEqual(publish.call_count, 3)
            self.assertEqual(state["providerHolds"]["GROQ_API_KEY"]["cause"], "long-retry-after")
            self.assertIn("/accounts/" + "a" * 32 + "/ai/v1/chat/completions", args[0])
            return model_answer("groq", json.dumps(ANSWER))
        session.post.side_effect = dispatch
        self.assertEqual(provider.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "cloudflare-qwen")
        self.assertEqual(state["providers"]["groq-qwen"], 1)

    def test_gemini_quota_reopens_at_pacific_midnight_not_the_next_utc_day(self):
        row, groq = configured("gemini-hydrogen")[0], configured("groq-qwen")[0]
        before = dt.datetime(2026, 12, 23, 7, 59, tzinfo=dt.UTC)  # 23:59 the day before in California
        after = before + dt.timedelta(minutes=1)
        state = m.empty_budget(before)
        for each in (row, groq):
            state["providers"][each["id"]] = each["daily_limit"]
            state["windows"][m.quota_key(each)] = dict(day=m.quota_day(each, before), used=each["daily_limit"], tokens=1)
        self.assertFalse(m.provider_available(state, row, before))
        self.assertTrue(m.provider_available(state, row, after))
        self.assertFalse(m.provider_available(state, groq, after))
        for _ in range(row["daily_limit"]):
            m.reserve_provider(state, row, after, "public", Mock())
        self.assertFalse(m.provider_available(state, row, after))

    def test_every_gemini_and_openrouter_route_reads_the_long_input(self):
        for row in (*configured("gemini-hydrogen", "gemini-flash"), m.aa_openrouter_provider("vendor/model:free", 5)):
            self.assertTrue(m.long_context(row), row["id"])
        for row in configured("groq-qwen", "cloudflare-qwen"):
            self.assertFalse(m.long_context(row), row["id"])

    def test_market_narrative_translates_internal_tokens_without_rewriting_citations(self):
        raw = ANSWER | {"evidence": "（segments 為 null）參考 riskFactors，故將 affectedEarningsRatio 設為 null。"}
        validated = m.validate_answer(json.dumps(raw), NEWS, SEGMENTS)
        self.assertEqual(validated["evidence"], "（沒有可核對的分部資料）參考 財報揭露的風險因素，故無法估計盈餘減損比例。")
        self.assertEqual(validated["segment"]["excerpt"], ANSWER["segmentEvidence"])
        self.assertEqual(validated["news"], NEWS)
        # No [Qn] citation and no hypothetical wording: the ratio is dropped (#887).
        self.assertIsNone(validated["affectedEarningsRatio"])

    def test_invalid_answer_never_reasks_and_thought_is_excluded(self):
        for raw in ("not JSON", json.dumps(dict(ANSWER, segmentEvidence="fabricated"))):
            session = Mock()
            session.post.return_value = model_answer("gemini", raw)
            with self.assertRaises(m.Invalid):
                self.provider(session, {"GEMINI_API_KEY": "fake"}).analyze(PUBLIC, NEWS, SEGMENTS)
            session.post.assert_called_once()
        session = Mock()
        session.post.return_value = response(payload={"candidates": [{"finishReason": "STOP",
            "content": {"parts": [{"text": "private reasoning", "thought": True}, {"text": json.dumps(ANSWER)}]}}]})
        result = self.provider(session, {"GEMINI_API_KEY": "fake"}).analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(result["affectedEarningsRatio"], 0.2)
        self.assertNotIn("private reasoning", json.dumps(result))
        self.assertEqual(session.post.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"]["includeThoughts"], False)

    def test_only_public_fields_enter_the_prompt(self):
        session = Mock()
        session.post.return_value = model_answer("gemini", json.dumps(ANSWER))
        provider = self.provider(session, {"GEMINI_API_KEY": "test-secret"})
        public = dict(PUBLIC, account="PRIVATE", quantity="PRIVATE", list="PRIVATE", baseline=dict(BASELINE, averageCost="PRIVATE"))
        provider.analyze(public, NEWS, SEGMENTS)
        message = session.post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertNotIn("PRIVATE", message)
        self.assertNotIn("test-secret", message)
        self.assertEqual(json.loads(message.split("Input:\n", 1)[1])["company"]["baseline"]["eps"], 10)
        self.assertLessEqual(len(message.encode()), m.LONG_PROMPT_BYTES)

    def test_thirty_day_cache_and_calculated_eps(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "TEST.json"
            answer = m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS)
            m.write_report(path, PUBLIC, dict(answer, provider="gemini-hydrogen", model="gemini-4-hydrogen"), NOW, window=m.FIRST_LOOKBACK_DAYS)
            self.assertEqual(json.loads(path.read_text())["scenarioEps"], 8)
            self.assertTrue(m.recent(path, NOW + dt.timedelta(days=29), BASELINE))
            self.assertFalse(m.recent(path, NOW + dt.timedelta(days=29), dict(BASELINE, eps=11)))
            self.assertFalse(m.recent(path, NOW + dt.timedelta(days=30), BASELINE))
            self.assertFalse(m.recent(path, NOW - dt.timedelta(days=1), BASELINE))

    def test_budget_reset_migration_and_pacific_window(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "budget.json"
            m.write_json(path, {"week": NOW.strftime("%G-W%V"), "used": 12, "cursor": 42})
            state = m.budget_state(path, NOW)
            self.assertEqual(state["used"], 12)
            self.assertEqual(state["providers"]["gemini-flash"], 12)
            m.write_json(path, state)
            self.assertEqual(m.budget_state(path, NOW), state)
            next_day = NOW + dt.timedelta(days=1)
            self.assertEqual(m.budget_state(path, next_day)["used"], 0)
            state = m.empty_budget(NOW + dt.timedelta(hours=23))
            row = configured("gemini-hydrogen")[0]  # Pacific quota window
            m.reserve_provider(state, row, NOW + dt.timedelta(hours=23), "public", Mock())
            m.write_json(path, state)
            next_state = m.budget_state(path, next_day)
            self.assertEqual(next_state["providers"], {})
            self.assertEqual(m.provider_usage(next_state, row, next_day)["used"], 1)
            m.write_json(path, dict(next_state, used=-1))
            with self.assertRaises(m.Invalid):
                m.budget_state(path, next_day)
        self.assertEqual(m.analysis_limit({"CONSERVATIVE_PE_AI_LIMIT": "999"}), m.DAILY_LIMIT)
        self.assertEqual(m.analysis_limit({"CONSERVATIVE_PE_AI_LIMIT": "12"}), 12)

    def test_priorities_and_no_report_rotation(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            selected = {symbol: dict(PUBLIC, symbol=symbol) for symbol in ("NEW", "CHANGE", "OLD", "LESSOLD", "FRESH")}
            answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="gemini", model="gemini-3.8-flash")
            for symbol, age in (("CHANGE", 1), ("OLD", 45), ("LESSOLD", 33), ("FRESH", 25)):
                public = selected[symbol]
                if symbol == "CHANGE":
                    public = dict(public, baseline=dict(BASELINE, eps=12))
                m.write_report(output / (symbol + ".json"), public, answer, NOW - dt.timedelta(days=age), window=m.FIRST_LOOKBACK_DAYS)
            state = m.empty_budget(NOW)
            self.assertEqual([p["symbol"] for p in m.plan_reports(selected, state, 30, output, NOW)],
                             ["NEW", "CHANGE", "OLD", "LESSOLD"])
            state["attempted"]["NEW"] = state["day"]
            state["used"] = 29
            self.assertEqual([p["symbol"] for p in m.plan_reports(selected, state, 30, output, NOW)], ["CHANGE"])
            state["used"] = m.DAILY_LIMIT
            self.assertEqual(m.plan_reports(selected, state, 100, output, NOW), [])

    def test_us_first_within_same_priority(self):
        with TemporaryDirectory() as directory:
            selected = {"1101.TW": dict(PUBLIC, symbol="1101.TW", market="TW"),
                        "ZZZ": dict(PUBLIC, symbol="ZZZ"), "AAA": dict(PUBLIC, symbol="AAA")}
            plan = m.plan_reports(selected, m.empty_budget(NOW), 30, Path(directory), NOW)
            self.assertEqual([p["symbol"] for p in plan], ["AAA", "ZZZ", "1101.TW"])

    def test_partial_failure_no_news_and_exhaustion(self):
        sec, providers, publish = Mock(), Mock(), Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        sec.segments.return_value = SEGMENTS
        providers.available.return_value = ["gemini-hydrogen"]
        good = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="gemini-hydrogen", model="gemini-4-hydrogen")
        providers.analyze.side_effect = [m.Invalid(), good, m.Exhausted()]
        chosen = [dict(PUBLIC, symbol=s) for s in ("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH")]
        state = m.empty_budget(NOW)
        with TemporaryDirectory() as directory, patch.object(m, "news_items", side_effect=[[], NEWS, NEWS, NEWS, NEWS]):
            output = Path(directory)
            counts = m.refresh_reports(chosen, output, state, Mock(), sec, providers, publish, current=lambda: NOW)
            self.assertEqual(counts, dict(attempted=4, written=1, skipped=1, failed=2, upstream_failed=0, capacity_failed=0))
            self.assertEqual([p.name for p in output.iterdir()], ["THIRD.json"])
            self.assertEqual(publish.call_count, 4)
            self.assertEqual(state["used"], 4)
        self.assertEqual(m.analysis_outcome(counts), "failed")
        self.assertEqual(m.analysis_outcome({"failed": 2, "capacity_failed": 2}), "capacity-only")
        self.assertEqual(m.analysis_outcome({"failed": 3, "capacity_failed": 2}), "failed")
        self.assertEqual(m.analysis_outcome({"failed": 1, "capacity_failed": 0}), "failed")

    def test_probe_uses_identical_prompt_and_no_publisher(self):
        session = Mock()
        session.post.side_effect = [model_answer(row["type"], json.dumps(ANSWER)) for row in m.load_providers()]
        provider = self.provider(session)
        sec = Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        sec.segments.return_value = SEGMENTS
        with patch.object(m, "news_items", return_value=NEWS), patch.object(m, "write_json") as write, patch.object(m, "publish_budget") as publish:
            result = m.probe({"TEST": PUBLIC}, Mock(), sec, provider, current=lambda: NOW)
        write.assert_not_called()
        publish.assert_not_called()
        self.assertIn("0.2 / low", result)
        self.assertEqual(session.post.call_count, 4)
        bodies = [c.kwargs["json"] for c in session.post.call_args_list]
        prompts = [b["contents"][0]["parts"][0]["text"] if "contents" in b else b["messages"][0]["content"] for b in bodies]
        long = {p for b, p in zip(bodies, prompts, strict=True) if "contents" in b}  # Gemini reads the long input.
        self.assertEqual((len(long), len(set(prompts) - long)), (1, 1))
        self.assertEqual(sum(provider.used.values()), 4)

    def test_probe_symbols_are_balanced_sorted_and_backfilled(self):
        def selected(us, tw):
            return {s: dict(PUBLIC, symbol=s, market=market)
                    for market, symbols in (("US", us), ("TW", tw)) for s in symbols}

        us = ["E", "C", "A", "F", "B", "D"]
        tw = ["6666.TWO", "2222.TW", "4444.TW", "1111.TW", "3333.TW", "5555.TW"]
        for a, b, expected in (
            (us, tw, ["A", "B", "C", "1111.TW", "2222.TW"]),
            (us, [], ["A", "B", "C", "D", "E"]),
            ([], tw, ["1111.TW", "2222.TW", "3333.TW", "4444.TW", "5555.TW"]),
            (["E"], tw, ["E", "1111.TW", "2222.TW", "3333.TW", "4444.TW"]),
            (us, ["6666.TWO"], ["A", "B", "C", "D", "6666.TWO"]),
            (["A"], ["1111.TW"], ["A", "1111.TW"]),
            ([], [], []),
        ):
            with self.subTest(us=a, tw=b):
                self.assertEqual(m.probe_symbols(selected(a, b)), expected)

    def test_all_provider_failure_codes_in_both_modes_and_safe_summary(self):
        secret = "FAKE-SECRET-DO-NOT-LOG"
        private = "PRIVATE-RESPONSE-DO-NOT-LOG"
        prompt_marker = "PRIVATE-PROMPT-DO-NOT-LOG"
        header_marker = "PRIVATE-HEADER-DO-NOT-LOG"
        public = dict(PUBLIC, companyName=prompt_marker)
        cases = [
            ("gemini", response(429, payload={"error": private}, headers={"X-Test": header_marker}), "http-429"),
            ("gemini", response(503, payload={"error": private}), "http-503"),
            ("gemini", requests.Timeout(secret), "timeout"),
            ("gemini", requests.ConnectionError(secret), "connection"),
            ("gemini", response(payload={"candidates": [{"finishReason": "MAX_TOKENS"}]}), "incomplete:MAX_TOKENS"),
            ("groq", response(payload={"choices": [{"finish_reason": "length"}]}), "incomplete:length"),
            ("groq", response(payload={"choices": [{"finish_reason": private}]}), "incomplete:unknown"),
            ("groq", response(payload={"choices": [{}]}), "incomplete:missing"),
            ("gemini", response(payload={"error": private}), "invalid-json"),
            ("gemini", Mock(status_code=200, **{"json.side_effect": ValueError(private)}), "invalid-json"),
            ("gemini", model_answer("gemini", private), "invalid-json"),
            ("gemini", model_answer("gemini", "[]"), "validation:schema"),
        ]
        for change, reason in (
            ({"concern": private + " https://example.com"}, "concern-text"),
            ({"evidence": None}, "evidence-text"),
            ({"confidence": private}, "confidence"),
            ({"news": [], "segmentEvidence": None, "quantitativeEvidence": []}, "missing-clickable-source"),
            ({"news": [{"url": private}]}, "citation-schema"),
            ({"news": [{"url": "https://example.com", "date": NEWS[0]["date"]}]}, "citation-not-in-input"),
            ({"segmentEvidence": private}, "segment-not-in-input"),
        ):
            cases.append(("groq", model_answer("groq", json.dumps(dict(ANSWER, **change))), "validation:" + reason))
        kept = {key: value for key, value in ANSWER.items() if key != "concern"}
        cases.append(("groq", model_answer("groq", json.dumps(kept)), "validation:missing-field"))
        for family, outcome, reason in cases:
            for mode in ("probe", "normal"):
                with self.subTest(family=family, reason=reason, mode=mode):
                    session = Mock()
                    attempts = 3 if reason in ("http-503", "timeout", "connection") else 1
                    if family == "gemini" and reason == "timeout":
                        attempts = 2
                    if mode == "normal" and reason in ("validation:citation-not-in-input", "validation:risk-not-in-input", "validation:missing-clickable-source",
                                                        "validation:missing-field"):
                        attempts = 2  # One corrective request; a twice-invalid answer stays a hard failure.
                    session.post.side_effect = [outcome] * attempts
                    config = [row for row in m.load_providers() if row["id"] ==
                              ("gemini-hydrogen" if family == "gemini" else "groq-qwen")]
                    provider = self.provider(session, {config[0]["secret"]: secret}, config=config)
                    key = config[0]["id"]
                    verified = None if reason == "validation:missing-clickable-source" else SEGMENTS
                    with patch.object(m, "evidence_for", return_value=(public, NEWS, verified)):
                        if mode == "probe":
                            content = m.probe({"TEST": public}, Mock(), Mock(), provider, current=lambda: NOW)
                            self.assertIn(f"| TEST | {reason} |", content)
                        else:
                            with self.assertRaises((m.Invalid, m.Transient)):
                                provider.analyze(public, NEWS, verified)
                            content = m.provider_failure_summary(provider)
                            self.assertIn(f"| {key} | {reason} | {attempts} |", content)
                    self.assertEqual(provider.failures, {key: {reason: attempts}})
                    self.assertEqual(session.post.call_count, attempts)
                    self.assertEqual(provider.retries.get(key, 0), attempts - 1)
                    self.assertEqual(bool(provider.disabled), reason == "http-429")
                    if reason in ("http-503", "timeout", "connection"):
                        self.assertEqual(provider.transient_streak[key], 1)
                        self.assertEqual(provider.state["providers"][key], attempts)
                        self.assertEqual(provider.cooling[key], provider.clock() + m.PROVIDER_COOLDOWN)
                    with TemporaryDirectory() as directory:
                        path = Path(directory) / "summary"
                        m.summary({"GITHUB_STEP_SUMMARY": str(path)}, content)
                        saved = path.read_text(encoding="utf-8")
                    for forbidden in (secret, private, prompt_marker, header_marker, "Authorization", "x-goog-api-key"):
                        self.assertNotIn(forbidden, saved)

    def test_probe_cooling_cells_do_not_count_additional_requests(self):
        session = Mock()
        session.post.return_value = response(429)
        provider = self.provider(session, {"GROQ_API_KEY": "fake"})
        with patch.object(m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
            content = m.probe({s: dict(PUBLIC, symbol=s) for s in ("AAA", "BBB")}, Mock(), Mock(), provider,
                              current=lambda: NOW)
        self.assertIn("| AAA | http-429 |", content)
        self.assertIn("| BBB | cooling-down |", content)
        self.assertEqual(provider.failures, {"groq-qwen": {"http-429": 1}})
        session.post.assert_called_once()

    def test_normal_main_summary_counts_repeated_invalid_answers_and_never_asks_a_weaker_model(self):
        session = Mock()
        session.post.side_effect = [
            response(503), model_answer("gemini", "not JSON"), model_answer("gemini", "not JSON"),
        ]
        stamp = m.now()
        state = m.empty_budget(stamp)
        provider = m.Providers(session, {"GEMINI_API_KEY": "fake"}, state=state,
                               sleep=Mock(), clock=lambda: 0, current=lambda: stamp)
        selected = [dict(PUBLIC, symbol=s) for s in ("AAA", "BBB")]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            path = Path(directory) / "summary"
            env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                   "GITHUB_STEP_SUMMARY": str(path)}
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m, "public_symbols", return_value=["AAA", "BBB"]),
                  patch.object(m.subprocess, "run", return_value=Mock(stdout=json.dumps(selected))),
                  patch.object(m, "budget_state", return_value=state),
                  patch.object(m.requests, "Session", return_value=session),
                  patch.object(m, "Providers", return_value=provider),
                  patch.object(m, "publish_budget"), patch.object(m, "OUTPUT", output),
                  patch.object(m, "STRESS_OUTPUT", Path(directory) / "stress.json"),
                  patch.object(m.SecSegments, "segments", return_value=SEGMENTS | {"metric": "operating-income"}),
                  patch.object(m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS))):
                m.main()
            content = path.read_text(encoding="utf-8")
        self.assertIn("| gemini-hydrogen | http-503 | 1 |", content)
        self.assertIn("| gemini-hydrogen | invalid-json | 2 |", content)
        self.assertIn("| gemini-hydrogen | 3 | 1 | 3 |", content)
        self.assertIn("Not used, below DeepSeek 1214 or unrated: gemini-flash", content)
        self.assertNotIn("| gemini-flash |", content)
        self.assertNotIn("not JSON", content)
        self.assertEqual(session.post.call_count, 3)

    def test_retry_waits_reserve_before_each_post_and_probe_success(self):
        session, publish = Mock(), Mock()
        provider = self.provider(session, {"GEMINI_API_KEY": "fake"}, publish=publish)
        key = "gemini-hydrogen"
        outcomes = iter([response(503, headers={"Retry-After": "10"}),
                         response(502, headers={"Retry-After": "61"}),
                         model_answer("gemini", json.dumps(ANSWER))])

        def post(*args, **kwargs):
            self.assertEqual(publish.call_count, session.post.call_count)
            self.assertEqual(provider.state["providers"][key], session.post.call_count)
            self.assertEqual(kwargs["timeout"], 300)
            return next(outcomes)

        session.post.side_effect = post
        provider.rows = {key: provider.rows[key]}
        with patch.object(m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
            content = m.probe({"TEST": PUBLIC}, Mock(), Mock(), provider, current=lambda: NOW)
        self.assertIn("重試 2 次後成功", content)
        self.assertIn(f"| {key} | 3 | 2 | 1 | 1 |", content)
        self.assertEqual(provider.failures, {key: {"http-503": 1, "http-502": 1}})
        # Retry-After 10 is subject to the provider's 15-second pacing; >60 uses backoff.
        self.assertEqual([c.args[0] for c in provider.sleep.call_args_list], [0, 15, 40])
        self.assertNotIn(key, provider.disabled)

    def test_retry_defaults_exhaustion_and_last_reason(self):
        for first in (response(500), response(503, headers={"Retry-After": "invalid"}),
                      requests.Timeout("secret"), requests.ConnectionError("secret")):
            session = Mock()
            session.post.side_effect = [first, response(504), response(503)]
            provider = self.provider(session, {"GEMINI_API_KEY": "fake"})
            key = "gemini-hydrogen"
            provider.rows = {key: provider.rows[key]}
            with patch.object(m, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                content = m.probe({"TEST": PUBLIC}, Mock(), Mock(), provider, current=lambda: NOW)
            self.assertIn("| TEST | http-503 |", content)
            self.assertEqual([c.args[0] for c in provider.sleep.call_args_list], [0, 20, 40])
            self.assertNotIn(key, provider.disabled)
            self.assertEqual(provider.transient_streak[key], 1)
            self.assertEqual(provider.state["providers"][key], 3)
            self.assertEqual(provider.retries, {key: 2})
            self.assertEqual(session.post.call_count, 3)

    def test_retry_after_valid_date_and_immediate_4xx(self):
        session = Mock()
        header = email.utils.format_datetime(NOW + dt.timedelta(seconds=35))
        session.post.side_effect = [response(503, headers={"Retry-After": header}),
                                    response(401)]
        provider = self.provider(session)
        with self.assertRaisesRegex(m.ProviderTransient, "http-401"):
            provider.call("gemini-hydrogen", "public")
        self.assertEqual([c.args[0] for c in provider.sleep.call_args_list], [0, 35])
        self.assertEqual(provider.disabled, {"gemini-hydrogen"})
        self.assertEqual(session.post.call_count, 2)

    def test_retry_does_not_reserve_when_deadline_or_quota_insufficient(self):
        for limited in ("deadline", "quota"):
            session, publish = Mock(), Mock()
            provider = self.provider(session, {"GEMINI_API_KEY": "fake"}, publish=publish)
            key = "gemini-hydrogen"
            if limited == "deadline":
                provider.deadline = m.MIN_REMAINING + 10
            else:
                provider.rows[key] = dict(provider.rows[key], daily_limit=1)
                session.post.side_effect = [response(503), response(503), response(503)]
            if limited == "deadline":
                # Spend nearly the whole window on the first request and the
                # remaining time cannot fit a second request plus the buffer.
                tick = [0.]
                provider.clock = lambda tick=tick: tick[0]
                def slow(*args, provider=provider, tick=tick, **kwargs):
                    tick[0] = provider.deadline - m.REQUEST_CLEANUP_SECONDS
                    return response(503)
                session.post.side_effect = slow
            with self.assertRaisesRegex(m.ProviderTransient, "http-503"):
                provider.call(key, "public")
            attempts = 1
            self.assertEqual(session.post.call_count, attempts)
            self.assertEqual(publish.call_count, attempts)
            self.assertEqual(provider.used, {key: attempts})
            self.assertEqual(provider.retries.get(key, 0), attempts - 1)
            self.assertEqual(provider.state["providers"][key], attempts)
            self.assertNotIn(key, provider.disabled)

    def test_timeout_config_and_reasoning_output(self):
        config = m.load_providers()
        for row, timeout in zip(config, (180, 300, 180, 300), strict=True):
            session = Mock()
            raw = json.dumps(ANSWER)
            if row["type"] == "gemini":
                session.post.return_value = model_answer("gemini", raw)
            else:
                session.post.return_value = response(payload={"choices": [{"finish_reason": "stop",
                    "message": {"reasoning": "secret reasoning", "content": "<think>{bad}</think>" + raw}}]})
            provider = self.provider(session, config=[row])
            result = provider.analyze(PUBLIC, NEWS, SEGMENTS)
            self.assertEqual(result["affectedEarningsRatio"], 0.2)
            self.assertNotIn("secret reasoning", json.dumps(result))
            kwargs = session.post.call_args.kwargs
            self.assertEqual(kwargs["timeout"], timeout)
            if row["id"] == "groq-qwen":
                self.assertEqual(kwargs["json"]["reasoning_format"], "hidden")
                self.assertEqual(kwargs["json"]["reasoning_effort"], "low")
                self.assertEqual(kwargs["json"]["max_completion_tokens"], 4500)
            if row["id"] == "cloudflare-qwen":
                self.assertEqual(kwargs["json"]["reasoning_effort"], "medium")
                self.assertEqual(kwargs["json"]["max_tokens"], 4000)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "providers.json"
            for timeout in (9, 301, True, 10.5, "180"):
                m.write_json(path, [dict(config[0], timeout_seconds=timeout)])
                with self.assertRaises(m.Invalid):
                    m.load_providers(path)
            for timeout in (10, 300):
                m.write_json(path, [dict(config[0], timeout_seconds=timeout)])
                self.assertEqual(m.load_providers(path)[0]["timeout_seconds"], timeout)
            m.write_json(path, [dict(configured("cloudflare-qwen")[0], daily_limit=8)])
            with self.assertRaises(m.Invalid):
                m.load_providers(path)

    def test_groq_estimate_prompt_trimming_and_daily_budget(self):
        row = configured("groq-qwen")[0]
        self.assertEqual(m.request_tokens(row, "中"), 2 + 128 + 4500)
        self.assertEqual(m.request_tokens(row, "abc"), 2 + 128 + 4500)
        self.assertEqual(m.request_tokens(row, "a" * m.MAX_PROMPT_BYTES), 7728)
        self.assertEqual(row["daily_limit"], 25)
        # Force the TPM constraint to bind before the shared byte limit.
        tight = dict(row, max_output_tokens=6100)
        news = NEWS + [dict(NEWS[0], title="中" * 700, url="https://example.com/extra")]
        shared, _, _ = m.build_prompt(PUBLIC, news, SEGMENTS)
        self.assertGreater(m.request_tokens(tight, shared), m.GROQ_MINUTE_TOKENS)
        prompt, sources, _ = m.build_prompt(PUBLIC, news, SEGMENTS, tight)
        self.assertEqual(sources, NEWS)
        self.assertLessEqual(m.request_tokens(tight, prompt), m.GROQ_MINUTE_TOKENS)
        session = Mock()
        session.post.return_value = model_answer("groq", json.dumps(ANSWER))
        provider = self.provider(session, config=[tight])
        provider.analyze(PUBLIC, news, SEGMENTS)
        self.assertEqual(session.post.call_args.kwargs["json"]["messages"][0]["content"], prompt)
        usage = m.provider_usage(provider.state, tight, NOW)
        self.assertEqual(usage["tokens"], m.request_tokens(tight, prompt))
        provider.state["windows"][m.quota_key(tight)]["tokens"] = m.GROQ_DAILY_TOKENS - 1
        self.assertFalse(m.provider_available(provider.state, tight, NOW, prompt))
        with self.assertRaises(m.Exhausted):
            provider.call(tight["id"], prompt)
        session.post.assert_called_once()

    def test_config_validation_and_news_pacing(self):
        config = m.load_providers()
        self.assertEqual([r["id"] for r in config], ["groq-qwen", "gemini-hydrogen", "cloudflare-qwen", "gemini-flash"])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "providers.json"
            m.write_json(path, [dict(config[0], base_url="https://unreviewed.example")])
            with self.assertRaises(m.Invalid):
                m.load_providers(path)
        session, sleep = Mock(), Mock()
        pacer = m.NewsPacer(session, sleep=sleep, clock=lambda: 0)
        pacer.get("a")
        pacer.get("b")
        self.assertEqual(sleep.call_args_list[-1].args, (2,))

    def test_selector_cap_fails_before_any_write_or_http(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for symbol in ("TEST", "AAPL", "2330.TW"):
                (root / (symbol + ".json")).write_text("{}")
            (root / "not-json.csv").write_text("")
            with patch.object(m, "FINANCIALS", root), patch.object(m.subprocess, "run") as run, \
                    patch.object(m, "write_json") as write, patch.object(m.requests, "Session") as session, \
                    patch.dict(os.environ, {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1"}, clear=True), \
                    patch.object(sys, "argv", ["builder", "--selector", "unused"]):
                run.return_value.stdout = json.dumps([PUBLIC] * 601)
                with self.assertRaises(m.Invalid):
                    m.main()
                self.assertEqual(json.loads(run.call_args.kwargs["input"]), ["2330.TW", "AAPL", "TEST"])
                write.assert_not_called()
                session.assert_not_called()


class InputTests(unittest.TestCase):
    def test_us_names_fall_back_to_universe_only_for_unambiguous_missing_tickers(self):
        selected = {s: dict(PUBLIC, symbol=s, companyName=None) for s in ("A", "BRK-B", "DUP", "GONE", "KEEP")}
        selected["KEEP"]["companyName"] = "Directory"
        selected["2330.TW"] = dict(PUBLIC, symbol="2330.TW", companyName=None, market="TW")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "universe.json"
            m.fill_us_names(selected, path)
            path.write_text(json.dumps({"version": 1, "fields": ["name", "symbol"], "markets": {
                "US": {"rows": [[None], ["A", "A"], ["Issuer Inc.", "BRK.B"], ["One", "DUP"], ["Two", "DUP"],
                                ["Override", "KEEP"], ["Taiwan", "2330.TW"]]}
            }}))
            m.fill_us_names(selected, path)
        self.assertEqual(selected["BRK-B"]["companyName"], "Issuer Inc.")
        self.assertEqual(selected["KEEP"]["companyName"], "Directory")
        for symbol in ("A", "DUP", "GONE", "2330.TW"):
            self.assertIsNone(selected[symbol]["companyName"])


    def test_public_selection_and_w6_baseline_contract(self):
        self.assertEqual(m.validate_selection([PUBLIC], ["TEST"], NOW), {"TEST": PUBLIC})
        for row in (dict(PUBLIC, symbol="PRIVATE"), dict(PUBLIC, baseline=dict(BASELINE, shareBasis="adr")),
                    dict(PUBLIC, baseline=dict(BASELINE, currency="TWD")),
                    dict(PUBLIC, baseline=dict(BASELINE, annualEnd="2020-12-31"))):
            with self.subTest(row=row), self.assertRaises(m.Invalid):
                m.validate_selection([row], ["TEST"], NOW)

    def test_relevant_company_finance_news_and_dates(self):
        rss = "<rss><channel>"
        for i, (title, published) in enumerate([
            ("Test stock earnings - Publisher", "Wed, 25 Nov 2026 12:00:00 GMT"),
            ("Testimony stock earnings", "Wed, 25 Nov 2026 12:00:00 GMT"),
            ("Test football match", "Wed, 25 Nov 2026 12:00:00 GMT"),
            ("Another stock - Test", "Wed, 25 Nov 2026 12:00:00 GMT"),
            ("Test stock earnings", "Wed, 25 Nov 2025 12:00:00 GMT"),
            ("Test earnings", "bad date"),
            ("Five stocks to watch: Other, Test, and more", "Wed, 25 Nov 2026 12:00:00 GMT"),
        ]):
            rss += f"<item><title>{escape(title)}</title><link>https://news.google.com/rss/articles/{i}</link><pubDate>{published}</pubDate><source>{'Test' if i == 3 else 'Publisher'}</source></item>"
        session = Mock()
        session.get.return_value = Mock(status_code=200, content=(rss + "</channel></rss>").encode())
        result = m.news_items(session, "TS", "US", "Test Inc.", NOW.date())
        self.assertEqual([item["title"] for item in result], ["Test stock earnings"])
        queries = [call.kwargs["params"]["q"] for call in session.get.call_args_list]
        self.assertTrue(any('"Test" (stock OR earnings OR TS)' in q for q in queries), queries)

    def rss_news(self, rows, symbol="TS", market="US", name="Test Inc."):
        rss = "<rss><channel>"
        for i, (title, published, source) in enumerate(rows):
            rss += (f"<item><title>{escape(title)}</title><link>https://news.google.com/rss/articles/{i}</link>"
                    f"<pubDate>{published}</pubDate><source>{escape(source)}</source></item>")
        session = Mock()
        session.get.return_value = Mock(status_code=200, content=(rss + "</channel></rss>").encode())
        return m.news_items(session, symbol, market, name, NOW.date())

    def test_news_drops_quote_pages_and_keeps_the_publisher(self):
        day = "Wed, 25 Nov 2026 12:00:00 GMT"
        result = self.rss_news([
            ("Test Inc. (TS) stock price, news, quote and history", day, "Stock Site"),
            ("Test Inc. (TS) Stock Price and Data", day, "Exchange"),
            ("Test Inc. Live Share Prices and Trades. TS.US Live Streaming Share Prices.", day, "Quotes"),
            ("Test Inc. (TS) Stock Chart", day, "Charts"),
            ("Test Inc. Stock Price Today | TS Live Chart & News", day, "Quotes"),
            ("Test Inc. cuts revenue guidance after weak quarter", day, "Reuters"),
        ])
        self.assertEqual([(item["title"], item["publisher"]) for item in result],
                         [("Test Inc. cuts revenue guidance after weak quarter", "Reuters")])
        tw = self.rss_news([
            ("【12:38 即時新聞】測試(2480)股價走強，AI動能續受關注", day, "股市爆料"),
            ("【11/24日股價跌幅】測試(-9.94%)、其他(-5.93%)", day, "股市爆料"),
            ("測試11月營收年減20%", day, "經濟日報"),
        ], symbol="2480.TW", market="TW", name="測試股份有限公司")
        self.assertEqual([item["title"] for item in tw], ["測試11月營收年減20%"])

    def test_news_keeps_one_headline_per_story(self):
        result = self.rss_news([
            ("玉山金11月營收49.03億元年減39.43% 1—11月達927.76億元", "Wed, 25 Nov 2026 12:00:00 GMT", "鉅亨"),
            ("玉山金 115年11月營收49.03億、年減39.43%", "Tue, 24 Nov 2026 12:00:00 GMT", "工商時報"),
            ("玉山金法說會：明年獲利成長", "Mon, 23 Nov 2026 12:00:00 GMT", "經濟日報"),
            ("玉山金法說會: 明年獲利成長!", "Mon, 23 Nov 2026 08:00:00 GMT", "中央社"),
            ("玉山金11月營收年減39.43%", "Sun, 22 Nov 2026 12:00:00 GMT", "聯合報"),
        ], symbol="2884.TW", market="TW", name="玉山金")
        self.assertEqual([(item["date"], item["publisher"]) for item in result],
                         [("2026-11-25", "鉅亨"), ("2026-11-23", "經濟日報"), ("2026-11-22", "聯合報")])
        self.assertFalse(m.same_story("Test raises 2027 outlook", "Test cuts 2027 outlook to $1.2 billion"))

    def test_sec_segment_parser_uses_operating_income_for_exact_period_currency(self):
        def context(id, member="", end="2025-12-31"):
            tag = f'<xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">{member}</xbrldi:explicitMember>' if member else ""
            return f'<xbrli:context id="{id}"><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>{tag}</xbrli:context>'

        def fact(id, value, name="OperatingIncomeLoss", unit="u"):
            return f'<ix:nonFraction name="us-gaap:{name}" contextRef="{id}" unitRef="{unit}" scale="6">{value}</ix:nonFraction>'

        source = ('<html><xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
                  + context("total") + context("s1", "test:CloudMember") + context("s2", "test:SalesMember")
                  + context("s3", "test:LegacyMember", end="2025-09-30") + context("s4", "test:ForeignMember")
                  + fact("total", 100) + fact("s1", 40) + fact("s2", 80, "Revenues") + fact("s3", 22) + fact("s4", 10, unit="wrong") + '</html>')
        facts = m.operating_segments(source.encode(), "2025-12-31", "USD").facts
        self.assertEqual(facts, {"Cloud: 40,000,000 USD operating income; consolidated operating income 100,000,000 USD": 0.4})
        self.assertEqual(m.operating_segments(source.encode(), "2025-12-31", "TWD").reason, "unit-or-period-mismatch")

    def test_sec_uses_the_actual_report_date_of_a_month_end_normalized_fiscal_year(self):
        baseline = dict(BASELINE, end="2025-09-30", annualEnd="2025-09-30")
        company = dict(PUBLIC, symbol="AAPL", baseline=baseline)
        row = cached_row(periodEnd="2025-09-27", filed="2025-10-05")
        with TemporaryDirectory() as directory, patch.object(requests.Session, "get", side_effect=AssertionError("network")) as get:
            path = Path(directory) / "segments.json"
            write_cache(path, {"AAPL": row})
            sec = m.SecSegments(path)
            result = sec.segments(company, NOW.date())
            self.assertEqual(result["periodEnd"], "2025-09-27")
            self.assertEqual(result["facts"], SEGMENTS["facts"])
            prompt, _, _ = m.build_prompt(company, NEWS, result)
            self.assertIn("Segment operating income", prompt)
            self.assertIn(row["url"], prompt)
            self.assertEqual(sec.company_name(dict(company, companyName=None)), "Apple Inc.")
            self.assertEqual(sec.company_name(company), PUBLIC["companyName"])
            self.assertIsNone(sec.segments(dict(company, market="TW"), NOW.date()))
            get.assert_not_called()

    def test_cache_ignores_bad_rows_and_stale_or_mismatched_periods(self):
        bad_rows = [
            cached_row(facts={"bad": 0}), cached_row(facts={"bad": 1.01}),
            cached_row(facts={"bad": True}), cached_row(facts={"bad": float("nan")}),
            cached_row(facts={"bad": "0.5"}), cached_row(facts=[]),
            cached_row(url="https://www.sec.gov/Archives/edgar/data/999/2025.htm"),
            cached_row(url="https://www.sec.gov.evil.test/Archives/edgar/data/320193/2025.htm"),
            cached_row(filed="2026-12-01"), cached_row(periodEnd="2025-12-20"),
            cached_row(facts={}), cached_row(periodEnd="2024-12-31", filed="2025-02-05"),
        ]
        with TemporaryDirectory() as directory, patch.object(requests.Session, "get", side_effect=AssertionError("network")):
            path = Path(directory) / "segments.json"
            for bad in bad_rows:
                with self.subTest(row=bad):
                    write_cache(path, {"TEST": bad, "GOOD": cached_row()})
                    sec = m.SecSegments(path)
                    self.assertIsNone(sec.segments(PUBLIC, NOW.date()))
                    self.assertIsNotNone(sec.segments(dict(PUBLIC, symbol="GOOD"), NOW.date()))
            old = cached_row(periodEnd="2024-12-31", filed="2025-02-05")
            write_cache(path, {"TEST": old})
            company = dict(PUBLIC, baseline=dict(BASELINE, annualEnd="2024-12-31", end="2024-12-31"))
            self.assertIsNone(m.SecSegments(path).segments(company, NOW.date()))
            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(m.SecSegments(path).segments(PUBLIC, NOW.date()))
            path.unlink()
            self.assertIsNone(m.SecSegments(path).segments(PUBLIC, NOW.date()))

    def test_parser_only_consolidated_is_not_segment_evidence(self):
        self.assertEqual(m.operating_segments(IXBRL_TOTAL, "2025-12-31", "USD").reason, "no-segment-facts")

    def test_cache_reads_both_formats_and_keeps_alternative_metrics_separate(self):
        pre_tax = "Cloud: 40 USD pre-tax income; consolidated pre-tax income 100 USD"
        current = cached_row(parser=2, facts={}, metric="pre-tax-income", alternativeFacts={pre_tax: 0.4})
        with TemporaryDirectory() as directory, patch.object(requests.Session, "get", side_effect=AssertionError("network")):
            path = Path(directory) / "segments.json"
            write_cache(path, {"TEST": current, "OLD": cached_row(parser=1),
                               "BAD": dict(current, facts={"incompatible": 0.4})})
            sec = m.SecSegments(path)
            evidence = sec.segments(PUBLIC, NOW.date())
            self.assertEqual(evidence["facts"], {pre_tax: 0.4})
            self.assertEqual(m.validate_answer(json.dumps(dict(ANSWER, segmentEvidence=pre_tax)), NEWS, evidence)
                             ["segment"]["metric"], "pre-tax-income")
            self.assertEqual(sec.segments(dict(PUBLIC, symbol="OLD"), NOW.date())["metric"], "operating-income")
            self.assertIsNone(sec.segments(dict(PUBLIC, symbol="BAD"), NOW.date()))

    def test_a_filing_without_segment_facts_still_supplies_its_risk_factors(self):
        risk = "We depend on a few large customers and losing one would reduce our sales."
        row = cached_row(parser=3, facts={}, reason="no-segment-facts", riskFactors=[risk])
        with TemporaryDirectory() as directory, patch.object(requests.Session, "get", side_effect=AssertionError("network")):
            path = Path(directory) / "segments.json"
            write_cache(path, {"TEST": row})
            sec = m.SecSegments(path)
            self.assertIsNone(sec.segments(PUBLIC, NOW.date()))
            evidence = sec.segments(PUBLIC, NOW.date(), risks=True)
        self.assertEqual((evidence["facts"], evidence["riskFactors"]), ({}, [risk]))
        self.assertIn(risk, m.build_prompt(PUBLIC, NEWS, evidence)[0])
        answer = m.validate_answer(json.dumps(dict(ANSWER, segmentEvidence=None, riskEvidence=risk)), NEWS, evidence)
        self.assertEqual((answer["segment"], answer["riskEvidence"]), (None, risk))
        self.assertEqual(answer["riskSource"]["url"], row["url"])

    def test_general_risk_headings_give_way_before_the_last_news_items(self):
        risks = [f"Risk heading number {i} " + "x" * 180 for i in range(15)]
        news = [dict(NEWS[0], url=f"https://example.com/{i}", title=f"Headline {i} " + "y" * 60) for i in range(8)]
        evidence = dict(SEGMENTS, facts={}, riskFactors=risks)
        _, shown, segments = m.build_prompt(PUBLIC, news, evidence)
        self.assertEqual(len(shown), 8)
        self.assertIn(len(segments["riskFactors"]), range(6, 15))

    def test_offline_coverage_counts_only_us_attempts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "segments.json"
            write_cache(path, {"TEST": cached_row()})
            companies = [PUBLIC, dict(PUBLIC, symbol="OTHER"), dict(PUBLIC, market="TW")]
            self.assertEqual(m.segment_coverage(companies, m.SecSegments(path), NOW.date()),
                             "US stocks attempted with usable segment data: 1/2")

    def test_cached_rollup_cannot_be_cited_or_selected_for_stress(self):
        generic_rollup = "Reportable Segments Total: 120 USD operating income; consolidated operating income 100 USD"
        child = "Service Center: 80 USD operating income; consolidated operating income 100 USD"
        named_parent = "Total Optum: 50 USD operating income; consolidated operating income 100 USD"
        composite = "Retail And Foodservice Combined: 110 USD pre-tax income; consolidated pre-tax income 100 USD"
        other_child = "Retail Segment: 78 USD pre-tax income; consolidated pre-tax income 100 USD"
        base = cached_row(facts={generic_rollup: 1, child: .8, named_parent: .5})
        alt = cached_row(cik=57515, parser=2, metric="pre-tax-income", facts={},
                         alternativeFacts={composite: 1, other_child: .78},
                         accession="0000057515-25-000026",
                         url="https://www.sec.gov/Archives/edgar/data/57515/000005751525000026/test.htm")
        with TemporaryDirectory() as directory, patch.object(requests.Session, "get", side_effect=AssertionError("network")):
            path = Path(directory) / "segments.json"
            write_cache(path, {"TEST": base, "ALT": alt, "ONLY": cached_row(facts={generic_rollup: 1})})
            sec = m.SecSegments(path)
            evidence = sec.segments(PUBLIC, NOW.date())
            self.assertEqual(evidence["facts"], {child: .8, named_parent: .5})
            self.assertEqual(sec.row(PUBLIC)["facts"], base["facts"])
            self.assertEqual(sec.segments(dict(PUBLIC, symbol="ALT"), NOW.date())["facts"], {other_child: .78})
            self.assertIsNone(sec.segments(dict(PUBLIC, symbol="ONLY"), NOW.date()))
            with self.assertRaisesRegex(m.ProviderInvalid, "segment"):
                m.validate_answer(json.dumps(dict(ANSWER, segmentEvidence=generic_rollup)), NEWS, evidence)
            stress = m.stress_report({"TEST": PUBLIC}, sec, NOW)["rows"]["TEST"]
            self.assertEqual(stress["segment"]["excerpt"], child)
            self.assertAlmostEqual(stress["stressRatio"], .24)


def cached_row(**changes):
    row = dict(cik=320193, name="Apple Inc.", accession="0000320193-25-000026",
               url="https://www.sec.gov/Archives/edgar/data/320193/000032019325000026/aapl.htm",
               filed="2026-02-05", periodEnd="2025-12-31", facts=SEGMENTS["facts"])
    return dict(row, **changes)


def write_cache(path, rows):
    path.write_text(json.dumps(dict(version=1, rows=rows)), encoding="utf-8")


IXBRL_TOTAL = b'''<html><xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:context id="t"><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:context>
<ix:nonFraction name="us-gaap:OperatingIncomeLoss" contextRef="t" unitRef="u" scale="6">100</ix:nonFraction></html>'''


class SegmentParserTests(unittest.TestCase):
    operating = "us-gaap:OperatingIncomeLoss"
    pretax = "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"

    @staticmethod
    def dimension(axis, member):
        return f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>'

    @classmethod
    def context(cls, id, member=None, extra="", end="2025-12-31"):
        segment = cls.dimension(m.SEGMENT_AXIS, f"test:{member}Member") if member else ""
        return (f'<xbrli:context id="{id}"><xbrli:startDate>2025-01-01</xbrli:startDate>'
                f'<xbrli:endDate>{end}</xbrli:endDate>{segment}{extra}</xbrli:context>')

    @staticmethod
    def fact(context, value, concept="us-gaap:OperatingIncomeLoss", unit="u", **attrs):
        attributes = "".join(f' {name}="{v}"' for name, v in attrs.items())
        return (f'<ix:nonFraction name="{concept}" contextRef="{context}" unitRef="{unit}"{attributes}>'
                f'{value}</ix:nonFraction>')

    @staticmethod
    def parse(*parts, cik=None):
        document = ('<html xmlns:test="https://example.com/xbrl">'
                    '<xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
                    '<xbrli:unit id="c"><xbrli:measure>test:segment</xbrli:measure></xbrli:unit>'
                    + "".join(parts) + "</html>")
        return m.operating_segments(document.encode(), "2025-12-31", "USD", cik=cik)

    def test_excludes_explicit_rollups_without_using_a_generic_total_or_ratio_heuristic(self):
        c, f = self.context, self.fact
        parts = [c("t"), c("a", "ReportableSegmentsTotal"), c("b", "TotalOptum"),
                 c("c", "RetailAndFoodserviceCombined"), c("d", "RealDivision"),
                 f("t", "100"), f("a", "170"), f("b", "50"), f("c", "75"), f("d", "120")]
        def names(result):
            return {text.split(":")[0]: ratio for text, ratio in result.facts.items()}
        self.assertEqual(names(self.parse(*parts, cik=57515)), {"Total Optum": .5, "Real Division": 1.0})
        self.assertEqual(names(self.parse(*parts, cik=123)),
                         {"Total Optum": .5, "Retail And Foodservice Combined": .75, "Real Division": 1.0})
        self.assertFalse(self.parse(c("t"), c("a", "ReportableSegments"), f("t", "100"), f("a", "100")).facts)

    def test_reason_codes(self):
        c, f = self.context, self.fact
        total, segment = f("t", "100"), f("s", "30")
        for reason, contents in {
            "no-consolidated-total": [segment],
            "conflicting-totals": [f("t", "100", decimals="0"), f("t", "105", decimals="0"), segment],
            "no-segment-facts": [total],
            "other-concept": [total, f("s", "30", "us-gaap:GrossProfit"), f("s", "90", "us-gaap:Revenues")],
            "unit-or-period-mismatch": [total, f("s", "30", unit="c")],
            "all-segments-non-positive": [total, f("s", "30", sign="-")],
            "conflicting-segment-facts": [total, segment, f("s", "40")],
        }.items():
            with self.subTest(reason=reason):
                result = self.parse(c("t"), c("s", "Cloud"), *contents)
                self.assertEqual(result.facts, {})
                self.assertEqual(result.reason, reason)
        self.assertEqual(self.parse(c("t"), c("s", "Cloud", end="2025-09-30"), total, segment).reason,
                         "unit-or-period-mismatch")

    def test_rounded_duplicates_choose_highest_precision_across_equivalent_context_ids(self):
        c, f = self.context, self.fact
        facts = self.parse(c("t1"), c("t2"), c("s", "Cloud"), f("t1", "158.1", decimals="-8", scale="9"),
                           f("t2", "158,063", decimals="-6", scale="6"), f("s", "50", scale="9")).facts
        self.assertEqual(facts, {"Cloud: 50,000,000,000 USD operating income; consolidated operating income 158,063,000,000 USD":
                                 50_000 / 158_063})
        invalid = self.parse(c("t1"), c("t2"), c("s", "Cloud"), f("t1", "158.3", decimals="-8", scale="9"),
                             f("t2", "158,063", decimals="-6", scale="6"), f("s", "50", scale="9"))
        self.assertEqual(invalid.reason, "conflicting-totals")

    def test_pretax_and_extension_require_same_concept_and_accepted_dimensions(self):
        c, f = self.context, self.fact
        permitted = self.dimension("srt:ConsolidationItemsAxis", "us-gaap:OperatingSegmentsMember")
        excluded = permitted + self.dimension("srt:ProductOrServiceAxis", "test:SubscriptionMember")
        contexts = [c("t"), c("s", "Cloud", permitted), c("excluded", "Other", excluded)]
        segment = f("s", "40", self.pretax)
        result = self.parse(*contexts, f("t", "100", self.pretax), segment, f("excluded", "50", self.pretax))
        self.assertEqual(result.metric, "pre-tax-income")
        self.assertEqual(result.facts, {"Cloud: 40 USD pre-tax income; consolidated pre-tax income 100 USD": 0.4})
        self.assertEqual(self.parse(*contexts, f("t", "100"), segment).reason, "no-consolidated-total")
        concept = "test:SegmentProfitAndLoss"
        ext = f("s", "40", concept)
        self.assertEqual(self.parse(*contexts, f("t", "100"), ext).reason, "other-concept")
        matched = self.parse(*contexts, f("t", "100", concept), ext)
        self.assertEqual(matched.metric, "issuer-reported-profit")
        self.assertIn(concept, next(iter(matched.facts)))
        for forbidden in ("us-gaap:GrossProfit", "test:GrossProfit", "test:SegmentRevenue"):
            with self.subTest(concept=forbidden):
                self.assertFalse(self.parse(*contexts, f("t", "100", forbidden), f("s", "40", forbidden)).facts)

    def test_single_segment_note_requires_exact_issuer_or_company_wide_statement(self):
        c, f = self.context, self.fact
        issuer = '<ix:nonNumeric name="dei:EntityRegistrantName" contextRef="t">Example, Inc.</ix:nonNumeric>'

        def parse(note, *other):
            return self.parse(c("t"), f("t", "100"), issuer,
                              '<ix:nonNumeric name="us-gaap:SegmentReportingDisclosureTextBlock" contextRef="t">'
                              + note + '</ix:nonNumeric>', *other)

        for text in ["Segment Reporting: Example is comprised of a single reportable segment.",
                     "<b>Segment reporting</b><p>The company's business is conducted through one reportable business segment.</p>",
                     "The Company had one operating segment and reportable segment as of December 31, 2025.",
                     "The presentation of financial results as one reportable segment is consistent with the way we operate our business."]:
            with self.subTest(note=text):
                self.assertEqual(parse(text).reason, "single-segment")
                self.assertFalse(parse(text, f("t", "2", "us-gaap:NumberOfReportableSegments", unit="c")).facts)
        for text in ("The Company had one operating segment and reportable segment as of December 31, 2024.",
                     "Subsidiary is comprised of a single reportable segment.",
                     "Example is comprised of a single reportable segment for its US division."):
            self.assertFalse(parse(text).facts)

    def test_single_reportable_segment_requires_positive_total_and_affirmative_filing_evidence(self):
        c, f = self.context, self.fact
        count = f("t", "one", "us-gaap:NumberOfReportableSegments", unit="c", format="ixt-sec:numwordsen")
        result = self.parse(c("t"), f("t", "100"), count)
        self.assertEqual(result.reason, "single-segment")
        self.assertEqual(result.facts, {"single reportable segment; consolidated operating income 100 USD": 1.0})
        self.assertEqual(self.parse(c("t"), f("t", "100", sign="-"), count).reason, "no-consolidated-total")
        disclosure = ('<ix:nonNumeric name="us-gaap:SegmentReportingDisclosureTextBlock" contextRef="t">'
                      'The Company operates as a single reportable segment.</ix:nonNumeric>')
        self.assertEqual(self.parse(c("t"), f("t", "100"), disclosure).reason, "single-segment")
        two = f("t", "2", "us-gaap:NumberOfReportableSegments", unit="c")
        self.assertEqual(self.parse(c("t"), f("t", "100"), disclosure, two).reason, "no-segment-facts")


class SegmentBuilderTests(unittest.TestCase):
    @staticmethod
    def builder():
        from scripts import build_us_segments
        return build_us_segments

    @staticmethod
    def submissions(accession="0000320193-25-000026"):
        return json.dumps({"name": "Apple Inc.", "filings": {"recent": {
            "form": ["10-Q", "10-K", "10-K"], "reportDate": ["2026-03-31", "2024-12-31", "2025-12-31"],
            "filingDate": ["2026-05-01", "2025-02-05", "2026-02-05"],
            "accessionNumber": ["0000320193-26-000001", "0000320193-24-000001", accession],
            "primaryDocument": ["q.htm", "old.htm", "aapl.htm"]}}}).encode()

    def test_ciks_use_field_positions_and_normalized_symbols(self):
        builder = self.builder()
        self.assertEqual(builder.cik_map({"fields": ["cik", "symbol"], "rows": [
            [320193, "AAPL"], ["0000001234", "BRK.B"], [None, "BAD"], ["x", "OTHER"]]}),
            {"AAPL": 320193, "BRK-B": 1234})

    def test_segment_refresh_only_supplements_missing_ciks_and_stops_on_throttle(self):
        builder = self.builder()
        seed = Mock(refusal_reason=Mock(return_value=None))
        sec = Mock(TICKERS_URL="directory", parse_ticker_map=Mock(return_value={"A": "0000000002", "B": "0000000003"}))
        selected = {symbol: dict(PUBLIC, symbol=symbol) for symbol in ("A", "B", "C")}
        path = Mock()
        path.read_text.return_value = json.dumps({"fields": ["symbol", "cik"], "rows": [["A", 1]]})
        with (patch.dict(os.environ, {"SEC_USER_AGENT": "Atlas fixture contact@example.invalid"}),
              patch.dict(sys.modules, {"seed_financials_sec": seed, "sec_client": sec}),
              patch.object(sys, "path", sys.path.copy()), patch.object(builder.pe, "select_public", return_value=selected),
              patch.object(builder, "US_SEC", path), patch.object(builder, "Client") as client,
              patch.object(builder, "refresh", return_value=0) as refresh):
            client.return_value.get.return_value = b'{}'
            self.assertEqual(builder.main(["--selector", "offline"]), 0)
            self.assertEqual(client.call_args.args[1], "Atlas fixture contact@example.invalid")
            client.return_value.get.assert_called_once_with("directory")
            self.assertEqual(refresh.call_args.args[1], {"A": 1, "B": 3})
            client.return_value.get.side_effect = builder.StopFetch("SEC HTTP 429")
            self.assertEqual(builder.main(["--selector", "offline"]), 2)
            self.assertEqual(refresh.call_count, 1)

    def test_reparse_empty_v3_evidence_without_redownloading_verified_v3_facts(self):
        builder = self.builder()
        selected = {symbol: dict(PUBLIC, symbol=symbol) for symbol in ("A", "B")}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "segments.json"
            old = cached_row(parser=3, metric="operating-income", riskFactors=[], riskReason="risk-section-not-found")
            write_cache(path, {"A": old, "B": dict(old, facts={}, metric=None, reason="no-segment-facts")})
            client = Mock()
            client.get.side_effect = [self.submissions(), self.submissions(), IXBRL_TOTAL]
            self.assertEqual(builder.refresh(selected, {"A": 320193, "B": 320193}, path, client, NOW), 0)
            rows = json.loads(path.read_text())["rows"]
            self.assertEqual(rows["A"], old)
            self.assertEqual(rows["B"]["parser"], 4)
            self.assertEqual(client.get.call_count, 3)

    def test_same_accession_skips_document_even_with_no_facts(self):
        builder = self.builder()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "segments.json"
            client = Mock()
            client.get.side_effect = [self.submissions(), IXBRL_TOTAL, self.submissions()]
            selected = {"AAPL": dict(PUBLIC, symbol="AAPL")}
            self.assertEqual(builder.refresh(selected, {"AAPL": 320193}, path, client, NOW), 0)
            data = json.loads(path.read_text())
            self.assertEqual(data["rows"]["AAPL"]["facts"], {})
            self.assertTrue(data["rows"]["AAPL"]["reason"])
            self.assertEqual(data["rows"]["AAPL"]["periodEnd"], "2025-12-31")
            self.assertEqual(data["rows"]["AAPL"]["name"], "Apple Inc.")
            self.assertEqual(builder.refresh(selected, {"AAPL": 320193}, path, client, NOW), 0)
            self.assertEqual(client.get.call_count, 3)
            self.assertEqual(client.get.call_args_list[0].args[0],
                             "https://data.sec.gov/submissions/CIK0000320193.json")
            self.assertEqual(client.get.call_args_list[1].args[0], cached_row()["url"])
            self.assertEqual(client.get.call_args_list[2].args[0], client.get.call_args_list[0].args[0])

    def test_old_parser_redownloads_the_same_accession(self):
        builder = self.builder()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "segments.json"
            write_cache(path, {"AAPL": cached_row(parser=1)})
            client = Mock()
            client.get.side_effect = [self.submissions(), IXBRL_TOTAL]
            self.assertEqual(builder.refresh({"AAPL": dict(PUBLIC, symbol="AAPL")}, {"AAPL": 320193}, path, client, NOW), 0)
            self.assertEqual(client.get.call_count, 2)
            row = json.loads(path.read_text())["rows"]["AAPL"]
            self.assertEqual((row["parser"], row["reason"]), (m.SEGMENT_PARSER_VERSION, "no-segment-facts"))

    def test_new_accession_refreshes_and_block_keeps_old_and_completed_rows(self):
        builder = self.builder()
        for status in (403, 429):
            with self.subTest(status=status), TemporaryDirectory() as directory:
                path = Path(directory) / "segments.json"
                old = cached_row()
                write_cache(path, {"BBB": old, "CCC": old})
                session = Mock()
                replies = []
                for code, body in [(200, self.submissions("0000320193-26-000026")), (200, IXBRL_TOTAL),
                                   (200, self.submissions("0000320193-26-000027")), (status, b"")]:
                    response = Mock(status_code=code)
                    response.iter_content.return_value = [body]
                    manager = Mock()
                    manager.__enter__ = Mock(return_value=response)
                    manager.__exit__ = Mock(return_value=False)
                    replies.append(manager)
                session.get.side_effect = replies
                client = builder.Client(session, "fixture agent", 90, clock=lambda: 1, sleep=Mock())
                selected = {symbol: dict(PUBLIC, symbol=symbol) for symbol in ("AAA", "BBB", "CCC")}
                with patch("builtins.print") as log:
                    self.assertEqual(builder.refresh(selected, dict.fromkeys(selected, 320193), path, client, NOW), 2)
                rows = json.loads(path.read_text())["rows"]
                self.assertEqual(rows["AAA"]["accession"], "0000320193-26-000026")
                self.assertEqual(rows["BBB"], old)
                self.assertEqual(rows["CCC"], old)  # Unvisited rows stay untouched after the stop.
                self.assertEqual(session.get.call_count, 4)
                self.assertTrue(any(f"SEC HTTP {status}" in str(call) for call in log.call_args_list))

    def test_scheduled_refresh_reads_only_missing_or_other_year_filings(self):
        builder = self.builder()
        from build_sec_radar import Cooldown, SourceError
        company = lambda end: dict(PUBLIC, baseline=dict(PUBLIC["baseline"], annualEnd=end))  # noqa: E731
        same_year = cached_row(parser=m.SEGMENT_PARSER_VERSION, metric="operating-income", riskFactors=[], productSales={},
                               riskReason="risk-section-not-found")
        selected = {"SAME": company("2025-12-31"), "NEWYEAR": company("2026-12-31"), "NONE": company("2025-12-31"),
                    "2330.TW": dict(company("2026-12-31"), market="TW")}
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"CI": "true"}):
            path, output, ciks = (Path(directory) / name for name in ("segments.json", "output", "ciks.json"))
            write_cache(path, {"SAME": same_year, "NEWYEAR": same_year})
            ciks.write_text(json.dumps({"fields": ["symbol", "cik"],
                                        "rows": [[symbol, 320193] for symbol in ("SAME", "NEWYEAR", "NONE")]}))
            http = Mock()

            def run(*replies):
                http.get.reset_mock()
                http.get.side_effect = replies
                output.write_text("")
                with (patch.object(builder.pe, "select_public", return_value=selected), patch.object(builder, "US_SEC", ciks),
                      patch("build_sec_radar.SecHttp", return_value=http),
                      patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)})):
                    code = builder.main(["--due", "--selector", "offline", "--out", str(path)])
                return code, output.read_text(), json.loads(path.read_text())["rows"]

            # A failed request skips one stock; a cooldown stops the run. Nothing changed, nothing to publish.
            code, changed, rows = run(SourceError("SEC HTTP 500"), Cooldown("SEC HTTP 429"))
            self.assertEqual((code, changed, rows), (2, "", {"SAME": same_year, "NEWYEAR": same_year}))
            # The stock whose filing arrived before the cooldown is kept and published.
            code, changed, rows = run(self.submissions(), IXBRL_TOTAL, Cooldown("SEC HTTP 403"))
            self.assertEqual((code, changed), (2, "changed=true\n"))
            self.assertEqual(rows["NONE"]["periodEnd"], "2025-12-31")
            self.assertEqual((rows["SAME"], rows["NEWYEAR"]), (same_year, same_year))
            # Only the stock on a newer fiscal year is still due; its new 10-K is not filed yet.
            code, changed, rows = run(self.submissions(same_year["accession"]))
            self.assertEqual((code, changed, rows["NEWYEAR"]), (0, "", same_year))
            self.assertEqual(http.get.call_count, 1)

    def test_budget_stops_before_request(self):
        builder = self.builder()
        session = Mock()
        client = builder.Client(session, "fixture agent", 1, clock=Mock(side_effect=[0, 2, 2]))
        with self.assertRaises(builder.StopFetch):
            client.get("https://data.sec.gov/submissions/CIK0000320193.json")
        session.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
