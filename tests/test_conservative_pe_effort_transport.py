"""Daily effort routing and actual request metadata, using only mock HTTP."""
import json
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_aa as aa
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, response
from test_conservative_pe_free_fill import orca_1214_response, settled_1214, UPSTREAM_1214

KEY = "not-a-real-credential"
PARTICLE = "particle-ai/particle-1:free"


def compatible(model, **fields):
    payload = dict(model=model, choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
    return response(payload=payload | fields)


def runner(row, session, **kwargs):
    stamp = [0.]
    env = {row["secret"]: KEY, "CLOUDFLARE_ACCOUNT_ID": "a" * 32}
    return pe.Providers(session, env, config=[row], current=lambda: NOW,
                        clock=lambda: stamp[0], sleep=lambda seconds: stamp.__setitem__(0, stamp[0] + seconds), **kwargs)


class EffortTransportTests(unittest.TestCase):
    def test_openrouter_catalog_effort_and_output_cap_are_actually_sent(self):
        for metadata, effort, cap in (
                ({"reasoning": {"supported_efforts": ["high", "max"]}}, "max", 64000),
                ({"reasoning": {"supported_efforts": ["low", "high"]}}, "high", 64000),
                ({"reasoning": {"supported_efforts": None}}, "max", 16000),
                ({}, None, 16000)):
            with self.subTest(metadata=metadata):
                catalog = {"id": PARTICLE, "top_provider": {"max_completion_tokens": cap}, **metadata}
                row = pe.aa_openrouter_provider(PARTICLE, 5, catalog_row=catalog)
                session = Mock()
                session.post.return_value = compatible(PARTICLE, usage={"cost": 0})
                p = runner(row, session)
                result = p.analyze(PUBLIC, NEWS, SEGMENTS)
                body = session.post.call_args.kwargs["json"]
                self.assertEqual(body.get("reasoning"), {"effort": effort, "exclude": True} if effort else None)
                if not effort:
                    self.assertNotIn("reasoning", body)
                self.assertEqual(body["max_tokens"], cap)
                self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
                self.assertEqual(result["modelEffort"], effort or aa.UNVERIFIED_EFFORT)
                session.post.assert_called_once()

    def test_configured_provider_efforts_and_tokens(self):
        wanted = {
            "gemini-hydrogen": ("high", 16000),
            "gemini-flash": ("high", 16000),
            "groq-qwen": ("low", 4500),
            "cloudflare-qwen": ("medium", 4000),
        }
        for row in pe.load_providers():
            with self.subTest(provider=row["id"]):
                expected, cap = wanted[row["id"]]
                session = Mock()
                if row["type"] == "gemini":
                    session.post.return_value = response(payload={
                        "modelVersion": row["model"], "candidates": [
                            {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(ANSWER)}]}}]})
                else:
                    session.post.return_value = compatible(row["model"])
                p = runner(row, session)
                result = p.analyze(PUBLIC, NEWS, SEGMENTS)
                body = session.post.call_args.kwargs["json"]
                if row["type"] == "gemini":
                    generation = body["generationConfig"]
                    self.assertEqual(generation["thinkingConfig"]["thinkingLevel"], expected.upper())
                    self.assertEqual(generation["maxOutputTokens"], cap)
                else:
                    self.assertEqual(body["reasoning_effort"], expected)
                    field = "max_completion_tokens" if row["id"] == "groq-qwen" else "max_tokens"
                    self.assertEqual(body[field], cap)
                self.assertEqual(result["modelEffort"], expected)
                session.post.assert_called_once()
        row = pe.aa_gemini_provider("gemini-helium")
        self.assertEqual(row["thinking_level"], "HIGH")

    def test_deepseek_daily_max_and_exact_1214_settlement_and_metadata(self):
        for row, actual, revision in (
                (pe.aa_orcarouter_provider(pe.ORCA_1214_FREE_MODEL), UPSTREAM_1214, "1214"),
                (pe.aa_orcarouter_provider("deepseek/deepseek-v4.1-flash-free"), "deepseek/deepseek-v4.1-flash", None),
                (pe.aa_sandbase_provider(pe.SANDBASE_1214_MODEL), "deepseek-v4.1-flash-1214", "1214"),
                (pe.aa_sandbase_provider(pe.SANDBASE_MODELS[1]), pe.SANDBASE_MODELS[1], None),
                (pe.aa_zro_provider(), pe.ZRO_MODEL, None)):
            with self.subTest(route=row["id"], model=row["model"]):
                session = Mock()
                if row["model"] == pe.ORCA_1214_FREE_MODEL:
                    session.post.return_value = orca_1214_response(actual, '{"cost_usd":0}')
                    session.get.return_value = settled_1214()
                else:
                    session.post.return_value = compatible(actual, usage={"cost": 0})
                p = runner(row, session)
                result = p.analyze(PUBLIC, NEWS, SEGMENTS)
                body = session.post.call_args.kwargs["json"]
                self.assertEqual((body["reasoning_effort"], body["max_tokens"]), ("max", 32768))
                self.assertEqual(result["modelEffort"], "max")
                self.assertEqual(result.get("modelRevision"), revision)
                if row["model"] == pe.ORCA_1214_FREE_MODEL:
                    session.get.assert_called_once()
                    session.get.return_value = settled_1214(cost=.01)
                    with self.assertRaisesRegex(pe.ProviderInvalid, "unverified-free-response"):
                        p.call(row["id"], "fixture")
                else:
                    session.get.assert_not_called()

    def test_zro_explicit_unsupported_400_retries_once_and_records_default(self):
        for error in ({"code": "unsupported_reasoning_effort"}, {"code": "unsupported_value", "param": "reasoning_effort"},
                      {"message": "The reasoning_effort parameter is not supported"}):
            with self.subTest(error=error):
                session = Mock()
                session.post.side_effect = [response(400, {"error": error}), compatible(pe.ZRO_MODEL),
                                            compatible(pe.ZRO_MODEL)]
                published = []
                p = runner(pe.aa_zro_provider(), session, publish=lambda s, log=published: log.append(s["providers"].copy()))
                p.aa_scores[pe.ZRO_ROUTE] = 99
                result = p.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual(session.post.call_count, 2)
                bodies = [c.kwargs["json"] for c in session.post.call_args_list]
                self.assertEqual(bodies[0]["reasoning_effort"], "max")
                self.assertNotIn("reasoning_effort", bodies[1])
                self.assertEqual({k: v for k, v in bodies[0].items() if k != "reasoning_effort"}, bodies[1])
                self.assertEqual(result["modelEffort"], aa.UNVERIFIED_EFFORT)
                self.assertNotIn(pe.ZRO_ROUTE, p.disabled)
                self.assertNotIn(pe.ZRO_ROUTE, p.aa_scores)
                self.assertEqual(published[-1][pe.ZRO_ROUTE], 2)
                self.assertEqual(p.next[pe.ZRO_ROUTE], 14)
                result = p.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual(result["modelEffort"], aa.UNVERIFIED_EFFORT)
                self.assertNotIn("reasoning_effort", session.post.call_args.kwargs["json"])
                self.assertEqual(session.post.call_count, 3)

    def test_zro_failed_unrated_retry_never_sends_a_third_request(self):
        import requests

        for final, disabled in ((response(503), False), (response(429), True), (requests.Timeout(), False)):
            with self.subTest(final=final):
                session = Mock()
                session.post.side_effect = [response(400, {"error": {"code": "unsupported_reasoning_effort"}}), final]
                p = runner(pe.aa_zro_provider(), session)
                with self.assertRaises(pe.ProviderTransient):
                    p.call(pe.ZRO_ROUTE, "fixture")
                self.assertEqual(session.post.call_count, 2)
                self.assertNotIn("reasoning_effort", session.post.call_args.kwargs["json"])
                # Normal 429 handling, where disabled means this run only. No effort-failure circuit breaker.
                self.assertEqual(pe.ZRO_ROUTE in p.disabled, disabled)

    def test_zro_effort_error_respects_retry_after(self):
        for wait, expected_posts in ((25, 2), (90, 1)):
            session = Mock()
            session.post.side_effect = [
                response(400, {"error": {"message": "reasoning_effort must be one of [high, low]"}},
                         {"Retry-After": str(wait)}),
                compatible(pe.ZRO_MODEL)]
            p = runner(pe.aa_zro_provider(), session)
            if expected_posts == 2:
                self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["modelEffort"], aa.UNVERIFIED_EFFORT)
                self.assertEqual(p.next[pe.ZRO_ROUTE], wait + 7)
            else:
                with self.assertRaisesRegex(pe.ProviderTransient, "http-400"):
                    p.call(pe.ZRO_ROUTE, "fixture")
                self.assertEqual(p.cooling[pe.ZRO_ROUTE], wait)
            self.assertEqual(session.post.call_count, expected_posts)
            self.assertNotIn(pe.ZRO_ROUTE, p.disabled)

    def test_zro_persistent_effort_error_does_not_loop_or_disable(self):
        session = Mock()
        session.post.return_value = response(400, {"error": {"code": "unsupported_reasoning_effort"}})
        p = runner(pe.aa_zro_provider(), session)
        with self.assertRaisesRegex(pe.ProviderTransient, "http-400"):
            p.call(pe.ZRO_ROUTE, "fixture")
        self.assertEqual(session.post.call_count, 2)
        self.assertNotIn("reasoning_effort", session.post.call_args.kwargs["json"])
        self.assertNotIn(pe.ZRO_ROUTE, p.disabled)
        self.assertIn(pe.ZRO_ROUTE, p.cooling)

    def test_zro_other_400_preserves_existing_failure_and_disable(self):
        for error in ({"code": "bad_model"}, {"message": "Max tokens unsupported"},
                      {"message": "Too many tokens in prompt", "param": "reasoning_effort"}):
            session = Mock()
            session.post.return_value = response(400, {"error": error})
            p = runner(pe.aa_zro_provider(), session)
            with self.assertRaisesRegex(pe.ProviderTransient, "http-400"):
                p.call(pe.ZRO_ROUTE, "fixture")
            session.post.assert_called_once()
            self.assertIn(pe.ZRO_ROUTE, p.disabled)

    def test_zro_fallback_does_not_exceed_daily_budget_or_one_post(self):
        for one_post in (False, True):
            session = Mock()
            session.post.return_value = response(400, {"error": {"code": "unsupported_reasoning_effort"}})
            p = runner(pe.aa_zro_provider(2 if one_post else 1), session)
            with self.assertRaises((pe.Exhausted, pe.RouteDeferred)):
                p.call(pe.ZRO_ROUTE, "fixture", single_attempt=one_post)
            session.post.assert_called_once()
            self.assertNotIn(pe.ZRO_ROUTE, p.disabled)

    def test_unused_rewrite_keeps_original_request_effort(self):
        session = Mock()
        session.post.side_effect = [compatible(pe.ZRO_MODEL), response(400, {"error": {"code": "unsupported_reasoning_effort"}})]
        p = runner(pe.aa_zro_provider(), session, polish=True)
        with patch.object(pe, "draft_faults", return_value=["test fault"]):
            result = p.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(session.post.call_count, 2)
        self.assertEqual(result["modelEffort"], "max")
        self.assertNotIn("reasoning_effort", p.rows[pe.ZRO_ROUTE])
        self.assertNotIn(pe.ZRO_ROUTE, p.disabled)


if __name__ == "__main__":
    unittest.main()
