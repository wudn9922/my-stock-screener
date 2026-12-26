"""No network: exercise the daily ledger, UTF-8 request pacing and per-stock results."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


class ThroughputTests(unittest.TestCase):
    def test_normal_skips_without_a_written_report_do_not_fail_the_sweep(self):
        counts = dict(attempted=1, skipped=1, written=0, failed=0)
        self.assertEqual(m.analysis_outcome(counts), "ok")
        self.assertEqual(m.analysis_outcome(dict(counts, attempted=3, skipped=3)), "ok")
        self.assertEqual(m.analysis_outcome(dict(counts, validation_skips={"A": "invalid"})), "failed")
        self.assertEqual(m.analysis_outcome(dict(counts, skipped=0, failed=1, bounded_followup={"A": "cut"})), "failed")
        self.assertEqual(m.analysis_outcome(dict(counts, skipped=0, failed=1)), "failed")

    def test_zero_free_quota_is_a_normal_stop(self):
        self.assertEqual(m.analysis_outcome(dict(attempted=0, written=0, failed=0, quota_exhausted=True)),
                         "quota-exhausted")

    def test_second_sweep_uses_reloaded_budget_then_stops(self):
        selected = {s: PUBLIC | {"symbol": s} for s in ("AAA", "BBB", "CCC")}
        self.assertEqual(m.DAILY_LIMIT, 300)
        self.assertEqual(m.analysis_limit({"CONSERVATIVE_PE_AI_LIMIT": "301"}), 300)
        env = {"CONSERVATIVE_PE_AI_LIMIT": "2"}
        with TemporaryDirectory() as directory:
            out = Path(directory)
            path = out / "budget.json"
            state = m.empty_budget(NOW)
            state.update(used=1, attempted={"AAA": state["day"]})
            m.write_json(path, state)  # First invocation already consumed a slot.
            self.assertTrue(m.followup_has_budget(path, NOW, env))
            state = m.budget_state(path, NOW)
            chosen = m.plan_reports(selected, state, m.analysis_limit(env), out, NOW)
            self.assertEqual([r["symbol"] for r in chosen], ["BBB"])
            session = Mock()
            session.post.return_value = model_answer("groq", json.dumps(ANSWER))
            publish = lambda ledger: m.write_json(path, ledger)
            providers = m.Providers(session, {"GROQ_API_KEY": "fake"}, state=state, publish=publish,
                                    current=lambda: NOW, sleep=Mock(), clock=lambda: 0)
            with patch.object(m, "evidence_for", side_effect=lambda row, *a, **k: (row, NEWS, SEGMENTS)):
                counts = m.refresh_reports(chosen, out, state, Mock(), Mock(), providers, publish, current=lambda: NOW)
            self.assertEqual(counts, dict(attempted=1, written=1, skipped=0, failed=0, upstream_failed=0, capacity_failed=0))
            self.assertEqual(m.budget_state(path, NOW)["providers"], {"groq-qwen": 1})
            self.assertFalse(m.followup_has_budget(path, NOW, env))
            self.assertEqual(m.analysis_outcome(dict(attempted=0, failed=0)), "ok")
            state["used"] = 0
            state["providers"] = {row["id"]: row["daily_limit"] for row in m.load_providers()}
            state["windows"] = {m.quota_key(row): dict(day=m.quota_day(row, NOW), used=row["daily_limit"], tokens=1)
                                for row in m.load_providers()}
            m.write_json(path, state)
            self.assertFalse(m.followup_has_budget(path, NOW, env))
            providers = m.Providers(session, {"GROQ_API_KEY": "fake"}, state=state, current=lambda: NOW)
            counts = m.refresh_reports([selected["CCC"]], out, state, Mock(), Mock(), providers, publish, current=lambda: NOW)
            self.assertEqual(m.analysis_outcome(counts), "quota-exhausted")
            self.assertEqual(counts["attempted"], 0)
            self.assertEqual(session.post.call_count, 1)

    def test_named_stock_reads_half_a_year_again_and_others_keep_thirty_days(self):
        selected = [PUBLIC | {"symbol": s} for s in ("AAA", "BBB")]
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for row in selected:  # Both already had their half-year analysis.
                m.write_report(out / (row["symbol"] + ".json"), row, ANSWER, NOW, window=m.FIRST_LOOKBACK_DAYS)
            state = m.empty_budget(NOW)
            session = Mock()
            session.post.return_value = model_answer("groq", json.dumps(ANSWER))
            providers = m.Providers(session, {"GROQ_API_KEY": "fake"}, state=state, publish=Mock(),
                                    current=lambda: NOW, sleep=Mock(), clock=lambda: 0)
            windows = {}

            def evidence(company, *args, window, **kwargs):
                windows[company["symbol"]] = window
                return company, NEWS, SEGMENTS

            with patch.object(m, "public_evidence_with_hold", side_effect=evidence):
                m.refresh_reports(selected, out, state, Mock(), Mock(), providers, Mock(), current=lambda: NOW,
                                  focus=frozenset({"AAA"}))
            self.assertEqual(windows, {"AAA": m.FIRST_LOOKBACK_DAYS, "BBB": m.REFRESH_DAYS})
            self.assertEqual(json.loads((out / "AAA.json").read_text())["evidenceWindowDays"], m.FIRST_LOOKBACK_DAYS)

    def test_cloudflare_408_refund_and_fallback_on_same_stock(self):
        cf, flash = configured("cloudflare-qwen", "gemini-flash")
        session = Mock()
        session.post.side_effect = [response(408), model_answer("gemini", json.dumps(ANSWER))]
        publish = Mock()
        p = m.Providers(session, {"GEMINI_API_KEY": "fake", "CLOUDFLARE_API_TOKEN": "fake",
                                  "CLOUDFLARE_ACCOUNT_ID": "a" * 32}, config=[cf, flash],
                        publish=publish, current=lambda: NOW, sleep=Mock(), clock=lambda: 0)
        self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], flash["id"])
        self.assertEqual(p.used, {cf["id"]: 1, flash["id"]: 1})
        self.assertEqual(p.retries, {})
        self.assertEqual(p.state["providers"][cf["id"]], 0)
        self.assertEqual(m.provider_usage(p.state, cf, NOW)["attempts"], 1)
        self.assertEqual(publish.call_count, 3)  # reserve, refund, fallback reservation

    def test_slow_flash_last_only_after_threshold_and_can_still_rescue(self):
        clock = [0.]
        flash, hydrogen = configured("gemini-flash", "gemini-hydrogen")
        session = Mock()
        times = iter((100, 100.01, 1, 1))
        def post(*args, **kwargs):
            clock[0] += next(times)
            return model_answer("gemini", json.dumps(ANSWER))
        session.post.side_effect = post
        p = m.Providers(session, {"GEMINI_API_KEY": "fake"}, config=[flash, hydrogen], current=lambda: NOW,
                        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds), clock=lambda: clock[0])
        for expected in (flash, flash, hydrogen):
            self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], expected["id"])
        p.cooling[hydrogen["id"]] = clock[0] + 300
        self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], flash["id"])

    def test_groq_actual_post_start_spacing_on_retry_and_next_stock(self):
        row = configured("groq-qwen")[0]
        self.assertEqual(row["min_interval_seconds"], 60)
        clock, starts = [0.], []
        replies = iter((response(503, headers={"Retry-After": "1"}), model_answer("groq", json.dumps(ANSWER)),
                        model_answer("groq", json.dumps(ANSWER))))
        session = Mock()
        def post(*args, **kwargs):
            starts.append(clock[0])
            clock[0] += 4
            return next(replies)
        session.post.side_effect = post
        p = m.Providers(session, {"GROQ_API_KEY": "fake"}, config=[row], current=lambda: NOW, clock=lambda: clock[0],
                        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        for symbol in ("ABC", "XYZ"):
            p.analyze(PUBLIC | {"symbol": symbol}, NEWS, SEGMENTS)
        self.assertEqual(starts, [0, 60, 120])

    def test_log_has_one_safe_terminal_result_for_every_reserved_stock(self):
        codes = ("GOOD", "NONE", "RSS", "INVALID", "RAW", "LAST")
        selected = [PUBLIC | {"symbol": s} for s in codes]
        def evidence(row, *args, **kwargs):
            if row["symbol"] == "NONE":
                raise m.Skipped("No recent public evidence")
            if row["symbol"] == "RSS":
                raise m.Invalid("RSS unavailable")
            if row["symbol"] == "RAW":
                raise ValueError("private-response-or-key")
            return row, NEWS, SEGMENTS
        answer = m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS) | {"provider": "mock", "model": "mock"}
        p = Mock()
        p.analyze.side_effect = [answer, m.ProviderInvalid("validation:citation-not-in-input"), m.Exhausted()]
        out = StringIO()
        with TemporaryDirectory() as directory, patch.object(m, "evidence_for", side_effect=evidence), redirect_stdout(out):
            counts = m.refresh_reports(selected, Path(directory), m.empty_budget(NOW), Mock(), Mock(), p, Mock(), lambda: NOW)
        self.assertEqual(counts, dict(attempted=6, written=1, skipped=1, failed=4, upstream_failed=0, capacity_failed=0))
        self.assertEqual(out.getvalue().splitlines(), [
            "stock_result symbol=GOOD status=written reason=Report written",
            "stock_result symbol=NONE status=skipped reason=No recent public evidence",
            "stock_result symbol=RSS status=failed reason=RSS unavailable",
            "stock_result symbol=INVALID status=failed reason=validation:citation-not-in-input",
            "stock_result symbol=RAW status=failed reason=Invalid public data",
            "stock_result symbol=LAST status=failed reason=All providers unavailable",
        ])
        feed = Mock()
        feed.get.side_effect = requests.ConnectionError("secret-from-exception")
        sec = Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        with self.assertRaisesRegex(m.Invalid, "^RSS unavailable$"):
            m.evidence_for(PUBLIC, feed, sec, NOW)
