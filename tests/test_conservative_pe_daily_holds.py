from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import requests

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


class DailyHolds(unittest.TestCase):
    def test_402_and_long_retry_after_hold_across_aliases_runs_and_utc_midnight(self):
        for code, retry_after in ((402, None), (429, "68699"), (503, "86400")):
            with self.subTest(code=code, retry_after=retry_after), TemporaryDirectory() as folder:
                session, publish = Mock(), Mock()
                row = configured("gemini-flash")[0]
                session.post.return_value = response(code)
                if retry_after:
                    session.post.return_value.headers = {"Retry-After": retry_after}
                stamp = NOW + timedelta(hours=23)
                provider = m.Providers(session, {"GEMINI_API_KEY": "fixture"}, config=[row], current=lambda stamp=stamp: stamp,
                                       clock=lambda: 0.0, sleep=Mock(), publish=publish)
                with self.assertRaises(m.UpstreamFailure) as caught:
                    provider.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertTrue(caught.exception.capacity_only)
                self.assertTrue(caught.exception.exhausted)
                session.post.assert_called_once()
                path = Path(folder) / "budget.json"
                path.write_text(json.dumps(publish.call_args.args[0]))
                tomorrow = stamp + timedelta(hours=2)  # UTC day changed; Pacific provider has not reset.
                state = m.budget_state(path, tomorrow)
                alias = row | {"id": "alias"}
                self.assertFalse(m.provider_available(state, alias, tomorrow))
                other_gemini = configured("gemini-hydrogen")[0]
                self.assertTrue(m.provider_available(state, other_gemini, tomorrow))
                after = stamp + timedelta(days=2)
                self.assertTrue(m.provider_available(m.budget_state(path, after), alias, after))
                self.assertFalse(m.provider_available(provider.state, row, stamp))

    def test_groq_long_hold_is_shared_by_alternate_routes_on_one_credential(self):
        row = configured("groq-qwen")[0]
        session = Mock()
        session.post.return_value = response(429, headers={"Retry-After": "68699"})
        provider = m.Providers(session, {"GROQ_API_KEY": "fixture"}, config=[row], current=lambda: NOW,
                               clock=lambda: 0.0, sleep=Mock())
        with self.assertRaises(m.UpstreamFailure):
            provider.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertFalse(m.provider_available(provider.state, row | {"model": "alternate-id"}, NOW))
        self.assertEqual(provider.state["providerHolds"]["GROQ_API_KEY"]["cause"], "long-retry-after")

    def test_connection_and_payment_do_not_collapse_into_known_capacities(self):
        self.assertIn("http-402", m.CAPACITY_ERRORS)
        self.assertFalse(m.upstream_request_error(ValueError("http-402")))
        self.assertNotIn("connection", m.CAPACITY_ERRORS)
        self.assertNotIn("http-401", m.CAPACITY_ERRORS)

    def test_only_named_small_defects_with_actual_success_are_warnable(self):
        counts = {"attempted": 20, "written": 17, "failed": 3, "capacity_failed": 1,
                  "bounded_followup": {"A": "rss-http-503", "B": "validation:citation-not-in-input"}}
        self.assertEqual(m.analysis_outcome(counts), "bounded-followup")
        self.assertIn("A: rss-http-503", m.validation_skip_summary(counts))
        for extra in ({"attempted": 19}, {"written": 0}, {"failed": 4},
                      {"bounded_followup": {"A": "a", "B": "b", "C": "c"}, "failed": 4},
                      {"validation_skips": dict.fromkeys("CDE")}):
            self.assertEqual(m.analysis_outcome(counts | extra), "failed")

    def test_known_evidence_error_cannot_hide_an_earlier_hard_request_failure(self):
        rejected = ANSWER | {"news": [{"date": NEWS[0]["date"], "url": "https://example.test/absent"}]}
        for hard_first in (False, True):
            with self.subTest(hard_first=hard_first):
                session = Mock()
                target = "groq" if hard_first else "gemini"
                outcome = [model_answer(target, json.dumps(rejected)), response(402)]
                if hard_first:
                    outcome.insert(0, response(401))
                session.post.side_effect = outcome
                ids = ("gemini-flash", "groq-qwen") if hard_first else ("gemini-flash",)
                provider = m.Providers(session, {"GEMINI_API_KEY": "fixture", "GROQ_API_KEY": "fixture"},
                                       config=configured(*ids), current=lambda: NOW, clock=lambda: 0.0, sleep=Mock())
                with self.assertRaises(m.ProviderInvalid) as caught:
                    provider.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual(str(caught.exception), "validation:citation-not-in-input")
                self.assertEqual(isinstance(caught.exception, m.BoundedEvidenceFailure), not hard_first)

    def test_only_explicit_rss_service_denial_or_timeout_is_transient(self):
        source = Mock()
        for code, exception in ((503, m.RssUnavailable), (429, m.RssUnavailable), (401, m.Invalid)):
            source.get.return_value = response(code)
            with self.assertRaises(exception):
                m.news_items(source, "A", "US", "Test Company", NOW.date())
        source.get.side_effect = requests.Timeout("must not expose raw detail")
        sec = Mock()
        sec.company_name.return_value = "Test Company"
        with self.assertRaisesRegex(m.RssUnavailable, "^rss-timeout$"):
            m.evidence_for(PUBLIC, source, sec, NOW)
        self.assertEqual(m.stock_failure_reason(m.RssUnavailable("rss-http-503")), "RSS unavailable")


if __name__ == "__main__":
    unittest.main()
