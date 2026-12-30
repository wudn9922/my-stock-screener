"""Offline replay of the 12/04 CCBG run and budget/policy boundaries."""
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


class CapacityTests(unittest.TestCase):
    def provider(self, session, *, deadline=2000):
        key = "gemini-flash"
        clock = [0.]
        publish = Mock()
        provider = m.Providers(session, {"GEMINI_API_KEY": "mock"}, config=configured(key), current=lambda: NOW,
                               clock=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0] + delay),
                               deadline=deadline, publish=publish)
        return provider, key, publish, clock

    def test_wtfc_capacity_with_unsent_route_and_hard_errors(self):
        for first, unsent, capacity in ((429, m.Exhausted, True), (429, m.Skipped, True),
                                         (401, m.Exhausted, False), (403, m.Skipped, False)):
            with self.subTest(first=first, unsent=unsent):
                self.check_wtfc_replay(first, unsent, capacity)

    def check_wtfc_replay(self, first, unsent, capacity):
        with redirect_stdout(StringIO()) as log:
            session, clock = Mock(), [0.]
            session.post.side_effect = [response(first), requests.Timeout("private"), response(503), response(503)]
            rows = [m.aa_orcarouter_provider(m.ORCA_1214_FREE_MODEL), *configured("groq-qwen", "gemini-flash")]
            providers = m.Providers(session, {row["secret"]: "private" for row in rows}, config=rows,
                                    current=lambda: NOW, clock=lambda: clock[0],
                                    sleep=lambda delay: clock.__setitem__(0, clock[0] + delay))
            original = providers.call

            def call(key, *args, **kwargs):
                if key == "groq-qwen":
                    raise unsent("private")
                return original(key, *args, **kwargs)

            with patch.object(providers, "call", side_effect=call), self.assertRaises(m.Transient) as caught:
                providers.analyze(dict(PUBLIC, symbol="WTFC"), NEWS, SEGMENTS)
            self.assertEqual(session.post.call_count, 4)
            capacity_only = isinstance(caught.exception, m.UpstreamFailure) and caught.exception.capacity_only
            if capacity:
                self.assertFalse(caught.exception.exhausted)
            outcome = m.analysis_outcome(dict(attempted=1, failed=1, capacity_failed=int(capacity_only)))
            self.assertEqual(outcome, "capacity-only" if capacity else "failed")
            line, = [s for s in log.getvalue().splitlines() if s.startswith("stock_provider_errors symbol=WTFC ")]
            self.assertIn(f"orcarouter-aa=http-{first}", line)
            self.assertIn(f"groq-qwen={unsent.__name__.lower()}", line)
            self.assertIn("gemini-flash=timeout,http-503,http-503", line)
            self.assertNotIn("private", log.getvalue())

    def test_real_main_replays_ccbg_three_written_and_no_hard_errors(self):
        ok = model_answer("gemini", json.dumps(ANSWER))
        for outcomes, expected in (
            ([ok, ok, ok, response(503), requests.Timeout("private"), response(503)], "capacity-only"),
            ([ok, ok, ok, response(503), requests.ConnectionError("private"), response(503)], "failed"),
            ([ok, ok, response(503), response(503), response(503),
              model_answer("gemini", json.dumps(dict(ANSWER, evidence=None)))], "failed"),
        ):
            with self.subTest(expected=expected), TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
                tmp = Path(directory)
                session = Mock()
                session.post.side_effect = outcomes
                provider, key, _, _ = self.provider(session)
                symbols = ("AAA", "ABB", "ACC", "CCBG")
                selected = {symbol: dict(PUBLIC, symbol=symbol) for symbol in symbols}
                env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                       "GITHUB_OUTPUT": str(tmp / "outputs"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
                sec = Mock()
                sec.segments.return_value = SEGMENTS | {"metric": "operating-income"}
                with (patch.dict(os.environ, env, clear=True),
                      patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "mock"]),
                      patch.object(m, "now", return_value=NOW),
                      patch.object(m, "select_public", return_value=selected),
                      patch.object(m, "SecSegments", return_value=sec),
                      patch.object(m, "budget_state", return_value=provider.state),
                      patch.object(m.requests, "Session", return_value=session),
                      patch.object(m, "Providers", return_value=provider),
                      patch.object(m, "refresh_side_by_side", partial(m.refresh_side_by_side, current=lambda: NOW)),
                      patch("scripts.conservative_pe_aa.below_floor", return_value=set()),  # The fixture route stands for any rated one.
                      patch.object(m, "OUTPUT", tmp / "reports"),
                      patch.object(m, "STRESS_OUTPUT", tmp / "stress.json"),
                      patch.object(m, "publish_budget"),
                      patch.object(m, "evidence_for", side_effect=lambda company, *_, **__: (company, NEWS, SEGMENTS))):
                    m.main()
                fields = dict(line.split("=", 1) for line in (tmp / "outputs").read_text().splitlines())
                self.assertEqual(fields["analysis_outcome"], expected)
                self.assertEqual(fields["publish_reports"], "true")
                self.assertEqual(fields["publish_stress"], "true")
                self.assertTrue((tmp / "stress.json").exists())
                if expected == "capacity-only":
                    self.assertEqual(sorted(p.stem for p in (tmp / "reports").iterdir()), ["AAA", "ABB", "ACC"])
                    summary = (tmp / "summary").read_text()
                    self.assertIn("| gemini-flash | http-503 | 2 |", summary)
                    self.assertIn("| gemini-flash | timeout | 1 |", summary)
                    self.assertEqual(fields["failed"], "1")
                self.assertNotIn("private", log.getvalue())
                self.assertEqual(provider.used[key], len(outcomes))

    def test_each_post_uses_fresh_remaining_budget_after_ledger_persist_and_retry_wait(self):
        session = Mock()
        provider, key, publish, clock = self.provider(session, deadline=320)
        timeouts = []
        publish.side_effect = lambda _: clock.__setitem__(0, clock[0] + 5)

        def post(*args, timeout, **kwargs):
            timeouts.append(timeout)
            if len(timeouts) == 1:
                clock[0] += 110  # a slow 503 followed by at least the retry backoff
                return response(503)
            self.assertAlmostEqual(clock[0] + timeout + m.REQUEST_CLEANUP_SECONDS, provider.deadline)
            return model_answer("gemini", json.dumps(ANSWER))

        session.post.side_effect = post
        provider.call(key, "test")
        self.assertEqual(timeouts[0], configured(key)[0]["timeout_seconds"])
        self.assertGreaterEqual(timeouts[1], m.MIN_REQUEST_SECONDS)
        self.assertLess(timeouts[1], timeouts[0])
        self.assertEqual(publish.call_count, 2)

    def test_budget_spent_persisting_ledger_never_sends_or_double_books_post(self):
        session = Mock()
        provider, key, publish, clock = self.provider(session, deadline=200)
        publish.side_effect = lambda _: clock.__setitem__(0, 200)
        with self.assertRaises(m.StopRun):
            provider.call(key, "test")
        session.post.assert_not_called()
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(provider.used, {})

    def test_elapsed_deadline_does_not_hide_preexisting_provider_failure(self):
        for status, expected in ((503, "capacity-only"), (401, "failed")):
            with TemporaryDirectory() as directory, self.subTest(status=status):
                session = Mock()
                provider, _, publish, clock = self.provider(session, deadline=200)
                def expire(*args, clock=clock, provider=provider, status=status, **kwargs):
                    clock[0] = provider.deadline
                    return response(status)
                session.post.side_effect = expire
                with patch.object(m, "evidence_for", side_effect=lambda company, *_, **__: (company, NEWS, SEGMENTS)):
                    counts = m.refresh_reports([PUBLIC], Path(directory), provider.state, session, Mock(),
                                               provider, publish, current=lambda: NOW)
                self.assertEqual(counts["failed"], 1)
                self.assertEqual(counts["skipped"], 0)
                self.assertEqual(m.analysis_outcome(counts), expected)
