"""Offline replays of the error codes in the 12/11 and 12/12 regular sweeps; no live provider traffic."""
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
                self.assertEqual(result["affectedEarningsRatio"], .2)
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

    def test_no_clickable_citation_gets_at_most_one_same_provider_repair(self):
        empty = ANSWER | {"news": [], "riskEvidence": None, "quantitativeEvidence": []}
        for alternatives, result_type in (((empty, ANSWER), "valid"), ((empty, empty), "invalid")):
            with self.subTest(outcome=result_type), redirect_stdout(StringIO()):
                p = self.setup_case([model_answer("groq", json.dumps(x)) for x in alternatives])
                if result_type == "valid":
                    self.assertEqual(p.analyze(PUBLIC, NEWS, FILING)["affectedEarningsRatio"], .2)
                else:
                    with self.assertRaises(m.UnresolvedEvidence):
                        p.analyze(PUBLIC, NEWS, FILING)
                self.assertEqual(self.session.post.call_count, 2)
                first, second = [call.kwargs["json"]["messages"][0]["content"] for call in self.session.post.call_args_list]
                self.assertEqual(first.split("Input:\n", 1)[1], second.split("Input:\n", 1)[1])
                self.assertIn("Retry: cite a supplied news id", second)
                self.assertLessEqual(len(second.encode()), len(first.encode()))

    def test_invalid_twice_provider_error_and_quota_preserve_prior_report_and_actionable_original_reason(self):
        for symbol, why, invalid in MISMATCHES:
            # A second 503/429 must not schedule another POST or replace evidence failure with capacity-only.
            for label, second, limit in (
                ("invalid-again", model_answer("groq", json.dumps(invalid)), 25),
                ("different-invalid", model_answer("groq", json.dumps(dict(ANSWER, segmentEvidence="invented"))), 25),
                ("schema", model_answer("groq", "[]"), 25),
                ("mixed-schema", model_answer("groq", json.dumps(dict(invalid, riskEvidence={}))), 25),
                ("citation-schema", model_answer("groq", json.dumps(dict(ANSWER, news=[{"url": PRIVATE}]))), 25),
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
                    # One mismatch out of one attempted stock still fails the batch.
                    deferred = label in ("invalid-again", "different-invalid")
                    status = "validation-skip" if deferred else "failed"
                    self.assertEqual((counts["skipped"], counts["failed"]), (int(deferred), int(not deferred)))
                    self.assertEqual(symbol in counts.get("validation_skips", {}), deferred)
                    self.assertIn(f"stock_result symbol={symbol} status={status} reason={why}", log.getvalue())
                    self.assertNotIn(PRIVATE, m.validation_skip_summary(counts))
                    expected = int(second is not None)
                    self.assertEqual(self.session.post.call_count, 1 + expected)
                    self.assertEqual(provider.used, {"groq-qwen": 1 + expected})
                    self.assertIn(f"eligible=1, posted={expected}, validated=0, unresolved=1", m.provider_failure_summary(provider))

    def test_an_answer_cut_at_the_output_limit_is_a_small_defect_unless_a_hard_failure_came_first(self):
        cut = response(payload={"choices": [{"finish_reason": "length"}]})
        full = response(payload={"candidates": [{"finishReason": "MAX_TOKENS"}]})
        for outcomes, expected in (([cut, full], {"CUT": "incomplete:length"}), ([response(401), cut], {})):
            with self.subTest(expected=expected), TemporaryDirectory() as directory, redirect_stdout(StringIO()):
                provider = self.setup_case(outcomes)
                if not expected:  # the hard failure is the other provider's, asked first
                    provider.rows = dict(reversed(provider.rows.items()))
                counts = self.exercise("CUT", provider, Path(directory))
                self.assertEqual(counts["failed"], 1)
                self.assertEqual(counts.get("bounded_followup", {}), expected)
                self.assertFalse(list(Path(directory).glob("*.json")))
                busy = counts | {"attempted": 20, "written": 19}
                self.assertEqual(m.analysis_outcome(busy), "bounded-followup" if expected else "failed")

    def test_a_route_that_keeps_cutting_answers_is_left_out_of_the_rest_of_the_run(self):
        cut = response(payload={"choices": [{"finish_reason": "length"}]})
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
            good = model_answer("gemini", json.dumps(dict(ANSWER, riskEvidence=RISK)))
            provider = self.setup_case([cut, good, cut, good, good])
            counts = [self.exercise(symbol, provider, Path(directory)) for symbol in ("CUTA", "CUTB", "CUTC")]
        # Each stock went on to the next route; the third no longer asks the one without room.
        self.assertEqual([(count["written"], count["failed"]) for count in counts], [(1, 0)] * 3)
        self.assertEqual([("groq" in call.args[0]) for call in self.session.post.call_args_list], [True, False, True, False, False])
        self.assertIn("reason=answers-cut-at-output-limit", log.getvalue())

    def test_a_stock_too_large_for_the_small_free_tiers_still_reaches_a_route_that_reads_long_inputs(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            provider = self.setup_case([model_answer("gemini", json.dumps(dict(ANSWER, riskEvidence=RISK)))])
            with patch.object(m, "MAX_PROMPT_BYTES", 10), patch.object(m, "FIRST_PROMPT_BYTES", 10):
                counts = self.exercise("LONG", provider, Path(directory))
        self.assertEqual((counts["written"], counts["skipped"], self.session.post.call_count), (1, 0, 1))

    def test_groq_json_that_was_not_finished_goes_to_the_next_provider_and_keeps_the_route(self):
        unfinished = response(400, payload={"error": {"code": "json_validate_failed", "type": "invalid_request_error",
                                                      "failed_generation": PRIVATE}})
        good = [model_answer(name, json.dumps(dict(ANSWER, riskEvidence=RISK))) for name in ("gemini", "groq")]
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
            provider = self.setup_case([unfinished, good[0], good[1]])
            counts = [self.exercise(symbol, provider, Path(directory)) for symbol in ("PARTA", "PARTB")]
        self.assertEqual([count["written"] for count in counts], [1, 1])
        self.assertEqual([("groq" in call.args[0]) for call in self.session.post.call_args_list], [True, False, True])
        self.assertIn("code=json_validate_failed", log.getvalue())
        self.assertNotIn(PRIVATE, log.getvalue())
        # Twice in a row leaves the route out; with every other route busy the run is still short of capacity only.
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            provider = self.setup_case([unfinished] + [response(503)] * 3 + [unfinished, good[0]])
            counts = self.exercise("PARTC", provider, Path(directory))
            self.assertEqual((counts["failed"], counts["capacity_failed"]), (1, 1))
            self.assertEqual(m.analysis_outcome(counts), "capacity-only")
            self.assertNotIn("groq-qwen", provider.disabled)
            self.clock[0] += 1000
            provider.deadline = 5000
            self.assertEqual(self.exercise("PARTD", provider, Path(directory))["written"], 1)
            self.assertIn("groq-qwen", provider.disabled)
            # Any other 400 is our own request and stays a hard failure.
            provider = self.setup_case([response(400, payload={"error": {"code": "model_not_found"}}), good[0]])
            self.exercise("PARTE", provider, Path(directory))
            self.assertIn("groq-qwen", provider.disabled)
            self.assertIn("http-400", provider.failures["groq-qwen"])

    def test_analysis_outcome_limits_deferred_stocks_not_requests_and_rejects_other_failures(self):
        counts = dict(attempted=45, written=3, failed=0, capacity_failed=0,
                      validation_skips={"UMBF": (MISMATCHES[1][1], MISMATCHES[0][1])})
        self.assertEqual(m.analysis_outcome(counts), "validation-skip")
        self.assertEqual(m.analysis_outcome(dict(counts, attempted=5)), "validation-skip")
        self.assertEqual(m.analysis_outcome(dict(counts, attempted=4)), "validation-skip")
        small = dict(counts, attempted=8, written=5, validation_skips=dict.fromkeys("AB"))
        self.assertEqual(m.analysis_outcome(small), "validation-skip")
        self.assertEqual(m.analysis_outcome(dict(small, written=0)), "failed")
        self.assertEqual(m.analysis_outcome(dict(small, failed=1, validation_skips={"A": None})), "failed")
        self.assertEqual(m.analysis_outcome(dict(small, attempted=40, validation_skips=dict.fromkeys("ABCDE"))), "validation-skip")
        self.assertEqual(m.analysis_outcome(dict(counts, failed=1, capacity_failed=1)), "validation-skip")
        self.assertEqual(m.analysis_outcome(dict(counts, failed=2, capacity_failed=1)), "failed")

    def test_umbf_replay_keeps_report_and_lists_both_rejections_while_other_stocks_publish(self):
        provider = self.setup_case([model_answer("groq", json.dumps(MISMATCHES[i][2])) for i in (1, 0)]
                                   + [model_answer("groq", json.dumps(ANSWER)) for _ in range(4)])
        selected = {s: dict(PUBLIC, symbol=s) for s in ("UMBF", "VAA", "VAB", "VAC", "VAD")}
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
            tmp = Path(directory)
            reports = tmp / "reports"
            reports.mkdir()
            old = reports / "UMBF.json"
            old.write_bytes(b"prior report")
            env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                   "GITHUB_OUTPUT": str(tmp / "outputs"), "GITHUB_STEP_SUMMARY": str(tmp / "summary")}
            sec = Mock()
            sec.segments.return_value = FILING | {"metric": "operating-income"}
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "mock"]),
                  patch.object(m, "now", return_value=NOW),
                  patch.object(m, "select_public", return_value=selected),
                  patch.object(m, "SecSegments", return_value=sec),
                  patch.object(m, "budget_state", return_value=provider.state),
                  patch.object(m.requests, "Session", return_value=self.session),
                  patch.object(m, "Providers", return_value=provider),
                  patch.object(m, "refresh_side_by_side", partial(m.refresh_side_by_side, current=lambda: NOW)),
                  patch("scripts.conservative_pe_aa.below_floor", return_value={"gemini-flash"}),  # The other fixture route stands for any rated one.
                  patch.object(m, "OUTPUT", reports),
                  patch.object(m, "STRESS_OUTPUT", tmp / "stress.json"),
                  patch.object(m, "publish_budget"),
                  patch.object(m, "evidence_for", side_effect=lambda company, *_, **__: (company, NEWS, FILING))):
                m.main()
            fields = dict(line.split("=", 1) for line in (tmp / "outputs").read_text().splitlines())
            self.assertEqual(fields["analysis_outcome"], "validation-skip")
            self.assertEqual((fields["publish_reports"], fields["publish_stress"]), ("true", "true"))
            summary = (tmp / "summary").read_text()
            self.assertIn("attempted: 5 | analyzed: 4 | skipped: 1 | failed: 0", summary)
            self.assertIn("1/5 attempted", summary)
            self.assertIn("| UMBF | validation:citation-not-in-input | validation:risk-not-in-input |", summary)
            self.assertNotIn(PRIVATE, summary + log.getvalue())
            self.assertEqual(old.read_bytes(), b"prior report")
            self.assertEqual({p.stem for p in reports.iterdir()}, set(selected))
            self.assertEqual(self.session.post.call_count, 6)
            self.assertEqual(provider.state["attempted"]["UMBF"], provider.state["day"])

    def test_deferred_evidence_cannot_mask_an_earlier_noncapacity_error_on_the_same_stock(self):
        symbol, _, invalid = MISMATCHES[0]
        provider = self.setup_case([response(500)] + [model_answer("groq", json.dumps(invalid)) for _ in range(2)])
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            counts = self.exercise(symbol, provider, Path(tmp))
        self.assertEqual(self.session.post.call_count, 3)
        self.assertEqual((counts["failed"], counts["skipped"]), (1, 0))
        self.assertNotIn("validation_skips", counts)
        self.assertEqual(m.analysis_outcome(counts), "failed")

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
