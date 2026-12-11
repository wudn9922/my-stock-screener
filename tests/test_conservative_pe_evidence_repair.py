"""Offline replays of the error codes in the 12/11 regular sweep; no live provider traffic."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, m, model_answer, response


RISK = "Actual filing risk sentence."
FILING = dict(SEGMENTS, riskFactors=[RISK])
PRIVATE = "REJECTED_TEXT_MUST_NOT_REACH_RETRY"
MISMATCHES = (
    ("UMBF", "validation:risk-not-in-input", dict(ANSWER, riskEvidence=PRIVATE)),
    ("PLUS", "validation:citation-not-in-input",
     dict(ANSWER, news=[{"date": NEWS[0]["date"], "url": "https://example.com/" + PRIVATE}])),
)


class EvidenceRepairTests(unittest.TestCase):
    def setup_case(self, outcomes, *, limit=25, deadline=2000):
        self.clock = [0.]
        self.publish = Mock()
        self.session = Mock()
        self.session.post.side_effect = outcomes
        rows = configured("groq-qwen", "gemini-flash")
        rows[0] = {**rows[0], "daily_limit": limit}
        return m.Providers(self.session, {"GROQ_API_KEY": "secret", "GEMINI_API_KEY": "fallback"},
                           config=rows, current=lambda: NOW, clock=lambda: self.clock[0],
                           sleep=lambda delay: self.clock.__setitem__(0, self.clock[0] + delay),
                           deadline=deadline, publish=self.publish)

    def exercise(self, symbol, provider, path):
        company = dict(PUBLIC, symbol=symbol)
        with patch.object(m, "evidence_for", return_value=(company, NEWS, FILING)):
            return m.refresh_reports([company], path, provider.state, self.session, Mock(),
                                     provider, self.publish, current=lambda: NOW)

    def test_two_observed_errors_reuse_exact_trimmed_evidence_only_and_restore_valid_output(self):
        # Enlarge the list so the original free-tier prompt actually drops inputs.
        many_news = NEWS + [dict(NEWS[0], title="市場" * 180) for _ in range(50)]
        for symbol, why, invalid in MISMATCHES:
            with self.subTest(symbol=symbol), redirect_stdout(StringIO()) as log:
                valid = dict(ANSWER, riskEvidence=RISK)
                provider = self.setup_case([model_answer("groq", json.dumps(invalid)), model_answer("groq", json.dumps(valid))])
                company = dict(PUBLIC, symbol=symbol)
                result = provider.analyze(company, many_news, FILING)
                self.assertEqual(result["provider"], "groq-qwen")
                self.assertEqual(result["affectedEarningsRatio"], .3)
                self.assertEqual(self.session.post.call_count, 2)
                first, second = self.session.post.call_args_list
                self.assertEqual(first.args[0], second.args[0])
                original, retry = [c.kwargs["json"]["messages"][0]["content"] for c in (first, second)]
                self.assertIn("Retry:", retry)
                raw_data = original.split("Input:\n", 1)[1]
                self.assertEqual(retry.split("Input:\n", 1)[1], raw_data)
                self.assertLess(len(json.loads(raw_data)["news"]), len(many_news))
                self.assertNotIn(PRIVATE, retry)
                self.assertLessEqual(len(retry.encode()), len(original.encode()))
                self.assertLessEqual(m.request_tokens(provider.rows["groq-qwen"], retry), m.GROQ_MINUTE_TOKENS)
                self.assertEqual(provider.state["windows"][m.quota_key(provider.rows["groq-qwen"])]["attempts"], 2)
                self.assertEqual(self.publish.call_count, 2)
                self.assertIn(why, log.getvalue())
                self.assertNotIn(PRIVATE, log.getvalue())
                self.assertIn("eligible=1, posted=1, validated=1, unresolved=0", m.provider_failure_summary(provider))

    def test_invalid_twice_provider_error_and_quota_preserve_prior_report_and_actionable_original_reason(self):
        for symbol, why, invalid in MISMATCHES:
            # A second 503/429 must not schedule another POST or replace evidence failure with capacity-only.
            for label, second, limit in (
                ("invalid-again", model_answer("groq", json.dumps(invalid)), 25),
                ("different-invalid", model_answer("groq", json.dumps(dict(ANSWER, segmentEvidence="invented"))), 25),
                ("overloaded", response(503), 25), ("rate-limited", response(429, headers={"Retry-After": "1"}), 25),
                ("auth", response(401), 25), ("no-quota", None, 1),
            ):
                with self.subTest(symbol=symbol, label=label), TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as log:
                    path = Path(tmp)
                    old = path / (symbol + ".json")
                    old.write_bytes(b"prior report")
                    provider = self.setup_case([model_answer("groq", json.dumps(invalid))] + ([second] if second else []), limit=limit)
                    counts = self.exercise(symbol, provider, path)
                    self.assertEqual(m.analysis_outcome(counts), "failed")
                    self.assertEqual((counts["written"], counts["capacity_failed"]), (0, 0))
                    self.assertEqual(old.read_bytes(), b"prior report")
                    self.assertIn(f"stock_result symbol={symbol} status=failed reason={why}", log.getvalue())
                    expected = int(second is not None)
                    self.assertEqual(self.session.post.call_count, 1 + expected)
                    self.assertEqual(provider.used, {"groq-qwen": 1 + expected})
                    self.assertIn(f"eligible=1, posted={expected}, validated=0, unresolved=1", m.provider_failure_summary(provider))

    def test_late_invalid_response_remains_hard_failure_not_skipped(self):
        symbol, why, invalid = MISMATCHES[1]
        provider = self.setup_case([], deadline=200)

        def delayed_response(*_args, **_kwargs):
            self.clock[0] = 190
            return model_answer("groq", json.dumps(invalid))
        self.session.post.side_effect = delayed_response
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as log:
            counts = self.exercise(symbol, provider, Path(tmp))
            self.assertEqual(m.analysis_outcome(counts), "failed")
            self.assertEqual(counts["skipped"], 0)
            self.assertIn(why, log.getvalue())
            self.session.post.assert_called_once()
            self.assertEqual(provider.repair_posts, 0)
