"""Offline coverage of SandBase's free catalog, response checks and shared account limits."""
from contextlib import redirect_stdout
import datetime as dt
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from scripts import build_conservative_pe as m
from scripts import conservative_pe_aa as aa
from scripts import conservative_pe_aa_preview as preview
from scripts import conservative_pe_free_fill as fill
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, configured, model_answer, response

MODEL, ALIAS = m.SANDBASE_MODELS
KEY = "fixture-sandbase-key"
ROUTE = m.SANDBASE_ROUTE


def catalog(*ids):
    return response(payload={"data": [{"id": model} for model in ids]})


def reply(actual=MODEL, **extra):
    result = model_answer("compatible", json.dumps(ANSWER))
    result.json.return_value.update(model=actual, **extra)
    return result


def providers(session, *, model=MODEL, alternate=False, effort=None, stamp=NOW):
    row = m.aa_sandbase_provider(model)
    if effort:
        row["reasoning_effort"] = effort
    rows = [row]
    if alternate:
        rows += configured("gemini-flash")
    clock = [0.]
    return m.Providers(session, {m.SANDBASE_SECRET: KEY, "GEMINI_API_KEY": "fixture"},
                       config=rows, current=lambda: stamp, clock=lambda: clock[0],
                       sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))


class SandBaseTests(unittest.TestCase):
    def test_only_known_free_models_and_pinned_settings_are_allowed(self):
        row = m.aa_sandbase_provider(MODEL)
        for changes in ({"model": MODEL.removesuffix(":free")}, {"model": "other:free"},
                        {"base_url": "https://example.com/v1"}, {"daily_limit": 181},
                        {"min_interval_seconds": 6}, {"counts_failed_requests": False},
                        {"id": "alias"}, {"secret": "OTHER_KEY"}):
            with self.subTest(changes=changes), self.assertRaises(m.Invalid):
                m.check_openrouter(row | changes)
        m.check_openrouter(m.aa_sandbase_provider(ALIAS))
        self.assertTrue(m.long_context(row))

    def test_catalog_only_admits_listed_free_models(self):
        cases = ((catalog(ALIAS, MODEL), MODEL), (catalog(ALIAS), ALIAS),
                 (catalog(MODEL.removesuffix(":free")), None), (response(302), None),
                 (response(payload={"data": [{"id": MODEL}, {}]}), None), (requests.Timeout(), None))
        for result, chosen in cases:
            with self.subTest(chosen=chosen):
                session = Mock()
                session.get.side_effect = [result]
                self.assertEqual(m.sandbase_free_model(session, KEY), chosen)
                session.get.assert_called_once_with(m.SANDBASE_BASE + "/models", params={"type": "llm"},
                                                    headers={"Authorization": "Bearer " + KEY},
                                                    timeout=15, allow_redirects=False)
                session.post.assert_not_called()

    def test_free_receipt_and_request_shape(self):
        for actual, extra in ((MODEL, {}), (MODEL.removesuffix(":free"), {"usage": {"cost": 0}}),
                              ("deepseek-v4-1-flash-1214", {}), ("deepseek-v4.1-flash-261214", {}),
                              ("deepseek/deepseek-v4.1-flash-20261214:free", {"usage": {"cost": "0.00"}})):
            with self.subTest(actual=actual):
                session = Mock()
                session.post.return_value = reply(actual, **extra)
                runner = providers(session)
                answer = runner.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertEqual((answer["model"], answer["modelRevision"], answer["modelEffort"]), (actual, "1214", "max"))
                self.assertTrue(aa.proven_1214_report(answer))
                self.assertFalse(aa.proven_1214_report(answer | {"modelEffort": aa.UNVERIFIED_EFFORT}))
                self.assertTrue(aa.proven_1214_report(answer | {"modelEffort": "high"}))
                call = session.post.call_args
                self.assertEqual(call.args[0], m.SANDBASE_BASE + "/chat/completions")
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertEqual(call.kwargs["timeout"], 300)
                body = call.kwargs["json"]
                self.assertEqual((body["model"], body["max_tokens"]), (MODEL, m.FREE_ROUTE_OUTPUT))
                self.assertEqual(body["response_format"], {"type": "json_object"})
                self.assertEqual(body["reasoning_effort"], "max")
                self.assertNotIn("max_completion_tokens", body)

    def test_wrong_echo_or_reported_charge_discards_answer(self):
        for actual, usage in ((MODEL, {"cost": 0.01}), (MODEL, {"cost": None}),
                              ("deepseek-v4.1-flash-0910", {}), ("other-model", {}), (ALIAS, {})):
            with self.subTest(actual=actual, usage=usage):
                session = Mock()
                session.post.return_value = reply(actual, usage=usage)
                runner = providers(session)
                with self.assertRaisesRegex(m.ProviderInvalid, "unverified-free-response"):
                    runner.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertIn(ROUTE, runner.disabled)
                session.post.assert_called_once()
                self.assertFalse(m.provider_available(runner.state, runner.rows[ROUTE] | {"daily_limit": 1}, NOW))

    def test_subnormal_cost_and_duplicate_cost_are_rejected(self):
        for raw in ('{"cost": 1e-400}', '{"cost": 1, "cost": 0}'):
            session = Mock()
            result = requests.Response()
            result.status_code = 200
            result._content = ('{"model": "' + MODEL + '", "usage": ' + raw + '}').encode()
            session.post.return_value = result
            runner = providers(session)
            with self.assertRaisesRegex(m.ProviderInvalid, "unverified-free-response"):
                runner.call(ROUTE, "fixture")
            self.assertIn(ROUTE, runner.disabled)

    def test_generic_model_does_not_claim_1214(self):
        session = Mock()
        session.post.return_value = reply("deepseek-v4.1-flash")
        answer = providers(session, model=ALIAS).analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertNotIn("modelRevision", answer)
        self.assertFalse(aa.proven_1214_report(answer | {"modelRevision": "1214", "modelEffort": "high"}))

    def test_account_holds_survive_reload_and_release_at_utc_midnight(self):
        for code, cause in ((402, "http-402"), (429, m.SANDBASE_DAILY_HOLD)):
            with self.subTest(code=code), TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
                session = Mock()
                session.post.return_value = response(code, {"error": {
                    "code": KEY, "message": "Free model daily limit reached. " + KEY}})
                runner = providers(session)
                with self.assertRaises(m.UpstreamFailure) as caught:
                    runner.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertTrue(caught.exception.capacity_only)
                self.assertTrue(caught.exception.exhausted)
                self.assertNotIn(KEY, log.getvalue())
                session.post.assert_called_once()
                next_day = NOW + dt.timedelta(days=1)
                self.assertEqual(runner.state["providerHolds"], {
                    m.SANDBASE_SECRET: {"until": next_day.isoformat(), "cause": cause}})
                path = Path(directory) / "budget.json"
                m.write_json(path, runner.state)
                fallback = m.aa_sandbase_provider(ALIAS)
                self.assertFalse(m.provider_available(m.budget_state(path, NOW), fallback, NOW))
                self.assertTrue(m.provider_available(m.budget_state(path, next_day), fallback, next_day))

    def test_minute_throttle_retries_twice_then_cools_and_falls_back(self):
        session = Mock()
        session.post.side_effect = [response(429)] * 3 + [model_answer("gemini", json.dumps(ANSWER))]
        runner = providers(session, alternate=True)
        self.assertEqual(runner.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-flash")
        self.assertEqual(runner.used[ROUTE], 3)
        self.assertGreater(runner.cooling[ROUTE], runner.clock())
        self.assertNotIn("providerHolds", runner.state)

    def test_transport_and_auth_errors_yield_to_the_other_provider(self):
        for outcome, disable in ((response(401), True), (response(403), True), (response(503), False),
                                 (response(500), False), (requests.Timeout(), False),
                                 (requests.ConnectionError(), False)):
            with self.subTest(outcome=outcome):
                session = Mock()
                session.post.side_effect = [outcome, model_answer("gemini", json.dumps(ANSWER))]
                runner = providers(session, alternate=True)
                self.assertEqual(runner.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "gemini-flash")
                self.assertEqual(runner.used[ROUTE], 1)
                self.assertEqual(ROUTE in runner.disabled, disable)
                self.assertEqual(ROUTE in runner.cooling, not disable)
                self.assertNotIn("providerHolds", runner.state)
                session.post.side_effect = [outcome]
                runner = providers(session)
                with self.assertRaises(m.UpstreamFailure) as caught:
                    runner.analyze(PUBLIC, NEWS, SEGMENTS)
                self.assertTrue(caught.exception.capacity_only)
                self.assertEqual(m.analysis_outcome({"failed": 1, "capacity_failed": 1}), "capacity-only")

    def test_daily_admission_and_old_budget(self):
        ranking = aa.Ranking(entries=(aa.Entry("deepseek-v4-1-flash-1214", "Flash", aa.normalize(MODEL), None, 36),))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "budget.json"
            state = m.empty_budget(NOW)
            for row in m.load_providers():
                state["providers"][row["id"]] = row["daily_limit"]
                state["windows"][m.quota_key(row)] = dict(day=m.quota_day(row, NOW), used=row["daily_limit"], tokens=0)
            m.write_json(path, state)
            self.assertEqual(m.budget_state(path, NOW), state)
            self.assertFalse(m.followup_has_budget(path, NOW, {}))
            self.assertTrue(m.followup_has_budget(path, NOW, {"SANDBASE_PRESENT": "1"}))
        session = Mock()
        session.get.return_value = catalog(MODEL)
        base = configured("gemini-flash") + [m.aa_orcarouter_provider(m.ORCA_1214_FREE_MODEL)]
        runner = m.Providers(session, {"GEMINI_API_KEY": "fixture", m.ORCA_SECRET: "fixture", m.SANDBASE_SECRET: KEY},
                             config=base, current=lambda: NOW)
        runner.state["providers"][ROUTE] = m.SANDBASE_DAILY
        m.add_ranked_sandbase(runner, ranking)
        session.get.assert_not_called()
        runner.state["providers"].pop(ROUTE)
        session.get.side_effect = [catalog(ALIAS), catalog(MODEL)]
        m.add_ranked_sandbase(runner, ranking)
        self.assertEqual((runner.rows[ROUTE]["model"], runner.rows[ROUTE]["reasoning_effort"]), (ALIAS, "max"))
        self.assertNotIn(ROUTE, aa.provider_scores(ranking, runner.rows))
        # Next run: the authenticated free list includes the versioned model.
        del runner.rows[ROUTE]
        m.add_ranked_sandbase(runner, ranking)
        runner.aa_scores = aa.provider_scores(ranking, runner.rows)
        self.assertEqual(runner.candidates()[:2], [m.ORCA_ROUTE, ROUTE])
        self.assertEqual(session.get.call_count, 2)

    def test_blank_key_leaves_requests_identical(self):
        calls = []
        for env in ({}, {m.SANDBASE_SECRET: ""}):
            session = Mock()
            session.post.return_value = model_answer("gemini", json.dumps(ANSWER))
            runner = m.Providers(session, env | {"GEMINI_API_KEY": "fixture"}, config=configured("gemini-flash"),
                                 current=lambda: NOW, clock=lambda: 0, sleep=Mock())
            m.add_ranked_sandbase(runner, Mock())
            runner.analyze(PUBLIC, NEWS, SEGMENTS)
            session.get.assert_not_called()
            calls.extend(session.post.call_args_list)
        self.assertEqual(calls[0], calls[1])

    def test_compare_only_and_partitions_catalogs(self):
        name = fill.SANDBASE_COMPARE
        http = Mock()
        reader = Mock()
        self.assertEqual(fill.openrouter_free([name], reader), {})
        reader.assert_not_called()
        with patch.dict(fill.os.environ, {m.SANDBASE_SECRET: KEY, "FREE_FILL_CONFIRMED": "1"}, clear=True):
            args = ["--selector", "unused", "--routes", name, "--count", "2"]
            with patch.object(fill.requests, "Session", return_value=http) as make_session:
                with self.assertRaises(m.Invalid):
                    fill.main([*args, "--mode", "fill"])
                make_session.assert_not_called()
                http.get.return_value = catalog(ALIAS)
                with (TemporaryDirectory() as directory, patch.object(m, "OUTPUT", Path(directory)),
                      patch.object(m, "select_public", return_value={}), patch.object(m, "SecSegments"),
                      patch.object(fill, "compare", return_value=[]) as compare):
                    fill.main([*args, "--mode", "compare"])
                    row = compare.call_args.args[5][name].rows[ROUTE]
                    self.assertEqual(row["model"], ALIAS)
                    self.assertNotIn("json_mode", row)
                    self.assertNotIn("reasoning_effort", row)
                http.get.assert_called_once()
                http.post.assert_not_called()

    def test_preview_uses_only_presence(self):
        with patch.object(aa, "fetch", return_value=aa.Ranking()):
            text = preview.preview(Mock(), {"SANDBASE_PRESENT": "1", m.SANDBASE_SECRET: KEY}, [], [])
        self.assertIn("| sandbase-aa | free catalog checked at runtime | - | set |", text)
        self.assertNotIn(KEY, text)
