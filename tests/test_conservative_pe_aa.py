"""Artificial Analysis ranking: matching, fetch, upgrade planning and routing (offline)."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import requests

from scripts import conservative_pe_aa as aa
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, m, response

KEY = "not-a-real-credential"


def item(slug, name, score):
    return {"id": slug, "slug": slug, "name": name,
            "evaluations": {"artificial_analysis_intelligence_index": score}}


ITEMS = [
    item("qwen3-8-27b", "Qwen3.8 27B", 30),
    item("gemini-3-8-flash", "Gemini 3.8 Flash", 40),
    item("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)", 44),
    item("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)", 50),
    item("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)", 51),
    item("muse-ember-1-1", "Muse Ember 1.1", 52),
    item("other-model", "Other Model", 70),
    {"slug": "broken", "name": "Broken", "evaluations": {"artificial_analysis_intelligence_index": None}},
]


def ranking(overrides=None):
    return aa.Ranking("4", aa.parse_entries(ITEMS), overrides or {}, "ok")


ORCA_ITEMS = [item("glm-5-3-flash", "GLM-5.3 Flash", 46), item("deepseek-v4-1-flash", "DeepSeek V4.1 Flash", 58)]


REVISIONS = [item("deepseek-v4-1-flash", "DeepSeek V4.1 Flash 1214 (Max)", 40),
             item("deepseek-v4-1-flash-1214-high", "DeepSeek V4.1 Flash 1214 (High)", 37)]


def orca_ranking():
    return aa.Ranking("4", aa.parse_entries(ITEMS + ORCA_ITEMS), {}, "ok")


def orca_completion(model="z-ai/glm-5.3-flash", **extra):
    return dict(model=model, choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}], **extra)


class MatchTests(unittest.TestCase):
    def test_normalize_provider_and_report_ids(self):
        self.assertEqual(aa.normalize("qwen/qwen3.8-27b"), "qwen3-8-27b")
        self.assertEqual(aa.normalize("@cf/qwen/qwen3.8-27b"), "qwen3-8-27b")
        self.assertEqual(aa.normalize("meta/muse-ember-1.1-20261208:free"), "muse-ember-1-1")
        self.assertEqual(aa.split_name("Gemini 4 Hydrogen (Medium)"), ("gemini-4-hydrogen", "medium"))

    def test_effort_must_match_and_unqualified_models_still_match(self):
        r = ranking()
        self.assertEqual(r.score("gemini-4-hydrogen", "medium"), 50)
        self.assertIsNone(r.score("gemini-4-hydrogen", "minimal"))
        self.assertIsNone(r.score("gemini-4-hydrogen"))
        self.assertEqual(r.score("qwen/qwen3.8-27b", "low"), 30)
        self.assertIsNone(r.score("unknown/model"))
        self.assertEqual(len(r.entries), 7)

    def test_1214_requires_both_release_and_exact_request_effort(self):
        aliases = (m.ZRO_MODEL, "deepseek/deepseek-v4.1-flash-free", m.SANDBASE_MODELS[1])
        for delta in (0, 3):  # Re-fetching AA changes the selected and recorded scores, not constants in code.
            ranked = aa.Ranking(entries=aa.parse_entries([
                item(entry["slug"], entry["name"], entry["evaluations"]["artificial_analysis_intelligence_index"] + delta)
                for entry in REVISIONS]))
            for model in (m.ORCA_1214_FREE_MODEL, m.SANDBASE_1214_MODEL):
                self.assertEqual(ranked.score(model, "max"), 40 + delta)
                self.assertEqual(ranked.score(model, "high"), 37 + delta)
                self.assertIsNone(ranked.score(model))
            for alias in aliases:
                for effort in ("max", "high", None):
                    self.assertIsNone(ranked.lookup(alias, effort), (alias, effort))
            for provider, verified in ((m.ORCA_ROUTE, aa.ORCA_1214_ECHO), (m.SANDBASE_ROUTE, m.SANDBASE_1214_MODEL)):
                report = dict(provider=provider, model=verified, modelRevision="1214")
                self.assertIsNone(aa.report_score(ranked, report, {}))
                for effort, value in (("max", 40), ("high", 37)):
                    self.assertEqual(aa.report_score(ranked, dict(report, modelEffort=effort), {}), value + delta)
        max_only = aa.Ranking(entries=aa.parse_entries(REVISIONS[:1]))
        self.assertIsNone(max_only.score(m.ORCA_1214_FREE_MODEL, "high"))
        self.assertIsNone(max_only.score(m.ORCA_1214_FREE_MODEL))
        max_only.overrides = {m.ZRO_MODEL: REVISIONS[0]["slug"]}
        self.assertEqual(max_only.score(m.ZRO_MODEL, "max"), 40)  # An explicit pin wins over automatic name matching.

    def test_only_previously_verified_1214_date_spellings_are_equivalent(self):
        prior = dict(provider=m.ORCA_ROUTE, model=aa.ORCA_1214_ECHO, modelEffort="max", modelRevision="1214")
        for revision in ("261214", "20261214", "2026-12-14"):
            named = "DeepSeek V4.1 Flash " + revision + " (Max)"
            slug = "deepseek-v4-1-flash-" + revision + "-max"
            for args in ((slug, REVISIONS[0]["name"]), ("deepseek-v4-1-flash", named)):
                ranked = aa.Ranking(entries=aa.parse_entries([item(*args, 40)]))
                self.assertEqual(ranked.score(m.ORCA_1214_FREE_MODEL, "max"), 40)
                self.assertEqual(aa.report_score(ranked, prior, {}), 40)
                self.assertIsNone(ranked.score(m.ZRO_MODEL, "max"))
        for revision in ("0910", "20251214"):
            mismatched = aa.Ranking(entries=aa.parse_entries([item("deepseek-v4-1-flash-" + revision + "-max",
                                                                  REVISIONS[0]["name"], 99)]))
            self.assertIsNone(mismatched.score(m.ORCA_1214_FREE_MODEL, "max"))
            self.assertIsNone(aa.report_score(mismatched, prior, {}))

    def test_openrouter_and_provider_rank_match_when_efforts_change(self):
        rows = [
            dict(id="test/example:free", max_completion_tokens=65536, pricing={"prompt": "0", "completion": "0"}, reasoning={"supported_efforts": ["low", "high"]}),
            dict(id="test/second:free", max_completion_tokens=65536, pricing={"prompt": "0", "completion": "0"}, reasoning={"supported_efforts": None}),
        ]
        rank = aa.Ranking(entries=aa.parse_entries([
            item("example-max", "Example (Max)", 88), item("example-high", "Example (High)", 35),
            item("second-max", "Second (Max)", 42)]))
        self.assertEqual(aa.free_openrouter_models(rank, rows), [(42, "test/second:free"), (35, "test/example:free")])
        for score, row in zip((35, 42), rows, strict=True):
            candidate = m.aa_openrouter_provider(row["id"], 20, row)
            self.assertEqual(aa.provider_scores(rank, {"rt": candidate}), {"rt": score})
        self.assertEqual(aa.free_openrouter_models(rank, [rows[0], rows[0] | {"pricing": {"prompt": "1"}}]), [])

    def test_override_pins_an_exact_slug(self):
        r = ranking({"vendor/odd-name": "other-model"})
        self.assertEqual(r.score("vendor/odd-name"), 70)
        self.assertIsNone(ranking({"vendor/odd-name": "missing"}).score("vendor/odd-name"))

    def test_provider_and_report_scores(self):
        rows = {row["id"]: row for row in m.load_providers()}
        scores = aa.provider_scores(ranking(), rows)
        self.assertEqual(scores, {"groq-qwen": 30, "gemini-hydrogen": 51, "cloudflare-qwen": 30, "gemini-flash": 40})
        self.assertEqual(aa.report_score(ranking(), {"provider": "openrouter-free",
                                                     "model": "meta/muse-ember-1.1-20261208:free", "modelEffort": "max"}, rows), 52)
        self.assertEqual(aa.report_score(ranking(), {"provider": "groq-qwen", "model": None, "modelEffort": "low"}, rows), 30)
        self.assertIsNone(aa.report_score(ranking(), {"provider": "gemini-flash", "model": "gemini-3.8-flash"}, rows))
        self.assertIsNone(aa.report_score(ranking(), {"provider": "x", "model": "y"}, rows))

    def test_verified_1214_report_uses_highest_exact_score_without_borrowing_effort_or_revision(self):
        report = {"provider": "orcarouter-aa", "model": aa.ORCA_1214_ECHO,
                  "modelRevision": "261214", "modelEffort": "high"}
        matching = [item("deepseek-v4-1-flash-1214-high", "DeepSeek V4.1 Flash (High)", 35),
                    item("deepseek-v4-1-flash-261214-high", "DeepSeek V4.1 Flash (High)", 41)]
        unrelated = [item("deepseek-v4-1-flash-1214-max", "DeepSeek V4.1 Flash (Max)", 80),
                     item("deepseek-v4-1-flash-0910-high", "DeepSeek V4.1 Flash (High)", 90)]
        for entries in (matching + unrelated, list(reversed(matching + unrelated))):
            r = aa.Ranking("4", aa.parse_entries(entries), {}, "ok")
            self.assertEqual(aa.report_score(r, report, {}), 41)
            self.assertIsNone(aa.report_score(r, report | {"modelRevision": "0910"}, {}))
            self.assertIsNone(aa.report_score(r, report | {"modelEffort": "low"}, {}))

    def test_free_openrouter_models_require_zero_prices(self):
        rows = [
            {"id": "meta/muse-ember-1.1:free", "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
            {"id": "qwen/qwen3.8-27b:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "vendor/other-model:free", "pricing": {"prompt": "0", "completion": "0.000001"}},
            {"id": "vendor/other-model", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "x/unrated:free", "pricing": {"prompt": "0", "completion": "0"}},
        ]
        rows = [r | {"top_provider": {"max_completion_tokens": 12000}} for r in rows]
        self.assertEqual(aa.free_openrouter_models(ranking(), rows),
                         [(52, "meta/muse-ember-1.1:free"), (30, "qwen/qwen3.8-27b:free")])

    def test_a_model_we_tested_is_picked_and_ordered_without_an_aa_score(self):
        tested = "particle-ai/particle-1:free"
        free = {"prompt": "0", "completion": "0"}
        rows = [{"id": "qwen/qwen3.8-27b:free", "pricing": free}, {"id": tested, "pricing": free, "reasoning": {"supported_efforts": ["max"]}}]
        self.assertEqual(aa.free_openrouter_models(ranking(), rows), [])  # No published output limit.
        rows = [r | {"max_completion_tokens": 64000} for r in rows]
        self.assertEqual(aa.free_openrouter_models(ranking(), rows)[0], (aa.TESTED_FREE[tested], tested))
        self.assertEqual(aa.free_openrouter_models(ranking(), [rows[-1] | {"pricing": free | {"completion": "0.1"}}]), [])
        row = m.aa_openrouter_provider(tested, 50, rows[-1])
        self.assertEqual(aa.model_score(ranking(), tested, "high"), (None, None))
        self.assertEqual(aa.model_score(ranking(), tested, None), (None, None))
        m.check_openrouter(row)
        self.assertEqual(aa.provider_scores(ranking(), {m.AA_ROUTE: row}), {m.AA_ROUTE: aa.TESTED_FREE[tested]})

    def test_free_orcarouter_models_require_free_ids_and_zero_prices(self):
        self.assertEqual(aa.normalize("z-ai/glm-5.3-flash-free"), "glm-5-3-flash")
        rows = [
            {"id": "z-ai/glm-5.3-flash-free", "pricing": {"request": "0.000000"}},
            {"id": "deepseek/deepseek-v4.1-flash-free", "pricing": {"request": "0"}},
            {"id": "deepseek/deepseek-v4.1-flash", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "vendor/other-model-free", "pricing": {"request": "0.000100"}},
            {"id": "vendor/other-model-free", "pricing": {}},
            {"id": "tencent/hy3-free", "pricing": {"request": "0.000000"}},
            "broken",
        ]
        self.assertEqual(aa.free_orcarouter_models(orca_ranking(), rows),
                         [(58, "deepseek/deepseek-v4.1-flash-free"), (46, "z-ai/glm-5.3-flash-free")])

    def test_orcarouter_catalog_is_public_and_fails_soft(self):
        session = Mock()
        session.get.return_value = response(payload={"data": [{"id": "a/b-free"}]})
        self.assertEqual(aa.orcarouter_catalog(session), [{"id": "a/b-free"}])
        self.assertNotIn("headers", session.get.call_args.kwargs)
        session.get.return_value = response(500)
        self.assertEqual(aa.orcarouter_catalog(session), [])
        session.get.side_effect = requests.ConnectionError()
        self.assertEqual(aa.orcarouter_catalog(session), [])


class FetchTests(unittest.TestCase):
    def test_no_key_makes_no_request(self):
        session = Mock()
        result = aa.fetch(session, "  ")
        self.assertFalse(result)
        self.assertEqual(result.status, "no-key")
        session.get.assert_not_called()

    def test_pages_until_has_more_is_false(self):
        session = Mock()
        session.get.side_effect = [
            response(payload={"intelligence_index_version": "4", "data": ITEMS[:3], "pagination": {"has_more": True}}),
            response(payload={"data": ITEMS[3:], "pagination": {"has_more": False}}),
        ]
        result = aa.fetch(session, KEY, overrides={})
        self.assertEqual((result.status, result.version, len(result.entries)), ("ok", "4", 7))
        self.assertEqual(session.get.call_count, 2)
        call = session.get.call_args_list[0]
        self.assertEqual(call.args[0], aa.AA_URL)
        self.assertEqual(call.kwargs["headers"]["x-api-key"], KEY)
        self.assertFalse(call.kwargs["allow_redirects"])

    def test_errors_return_an_empty_ranking_without_raising(self):
        for side_effect, status in ((response(429), "rate-limited"), (response(403), "http-403"),
                                    (requests.ConnectionError(), "unavailable"),
                                    (response(payload={"data": "x"}), "invalid-format")):
            with self.subTest(status=status):
                session = Mock()
                session.get.side_effect = [side_effect]
                result = aa.fetch(session, KEY, overrides={})
                self.assertFalse(result)
                self.assertEqual(result.status, status)
        session = Mock()
        session.get.return_value = response(payload={"data": ITEMS[:2], "pagination": {"has_more": True}})
        aa.fetch(session, KEY, overrides={})
        self.assertEqual(session.get.call_count, aa.MAX_PAGES)


def write(output, symbol, provider, model, age_days):
    effort = {"groq-qwen": "low", "gemini-flash": "low", "gemini-hydrogen": "high", "openrouter-free": "max"}.get(provider)
    answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider=provider, model=model, modelEffort=effort)
    m.write_report(output / (symbol + ".json"), dict(PUBLIC, symbol=symbol), answer, NOW - dt.timedelta(days=age_days), window=m.FIRST_LOOKBACK_DAYS)


class PlanTests(unittest.TestCase):
    def test_upgrades_only_when_a_provider_scores_clearly_higher_and_after_other_work(self):
        rows = {row["id"]: row for row in m.load_providers()}
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write(output, "QWEN", "groq-qwen", "qwen/qwen3.8-27b", 2)
            write(output, "FLASH", "gemini-flash", "gemini-3.8-flash", 3)
            write(output, "HYDRO", "gemini-hydrogen", "gemini-4-hydrogen", 3)
            write(output, "EMBER", "openrouter-free", "meta/muse-ember-1.1-20261208:free", 1)
            write(output, "ODD", "unknown", "vendor/unknown", 1)
            write(output, "STALE", "gemini-hydrogen", "gemini-4-hydrogen", 31)
            selected = {s: dict(PUBLIC, symbol=s) for s in ("QWEN", "FLASH", "HYDRO", "EMBER", "ODD", "STALE", "NEW")}
            upgrader = aa.Upgrades(ranking(), rows, aa.provider_scores(ranking(), rows))
            plan = m.plan_reports(selected, m.empty_budget(NOW), 30, output, NOW, upgrade=upgrader)
            self.assertEqual([p["symbol"] for p in plan], ["NEW", "STALE", "QWEN", "FLASH"])
            self.assertEqual(upgrader.thresholds, {"QWEN": 33, "FLASH": 43})
            self.assertEqual(upgrader.unrated, {"vendor/unknown": 1})
            # Without a ranking: only missing and 30-day-old reports.
            plan = m.plan_reports(selected, m.empty_budget(NOW), 30, output, NOW)
            self.assertEqual([p["symbol"] for p in plan], ["NEW", "STALE"])
            # Limited slots never cut missing work for an upgrade.
            plan = m.plan_reports(selected, m.empty_budget(NOW), 3, output, NOW, upgrade=upgrader)
            self.assertEqual([p["symbol"] for p in plan], ["NEW", "STALE", "QWEN"])
            self.assertEqual(upgrader.thresholds, {"QWEN": 33})


class RoutingTests(unittest.TestCase):
    def providers(self, session=None, env=None):
        return m.Providers(session or Mock(), env or {"GEMINI_API_KEY": "fake", "GROQ_API_KEY": "fake"},
                           sleep=Mock(), clock=lambda: 0, current=lambda: NOW)

    def test_candidates_follow_aa_order_and_upgrade_floor(self):
        providers = self.providers()
        self.assertEqual(providers.candidates(), ["groq-qwen", "gemini-hydrogen", "gemini-flash"])
        providers.aa_scores = {"groq-qwen": 30, "gemini-hydrogen": 50, "gemini-flash": 40}
        self.assertEqual(providers.candidates(), ["gemini-hydrogen", "gemini-flash", "groq-qwen"])
        providers.min_aa = 43
        self.assertEqual(providers.candidates(), ["gemini-hydrogen"])
        providers.min_aa = 60
        self.assertEqual(providers.candidates(), [])

    def test_particle_orca_sandbase_zro_order_and_unscored_route_can_only_fill_or_refresh(self):
        rank = aa.Ranking(entries=aa.parse_entries(REVISIONS))
        particle = "particle-ai/particle-1:free"
        routes = [m.aa_zro_provider(), m.aa_orcarouter_provider(m.ORCA_1214_FREE_MODEL),
                  m.aa_sandbase_provider(m.SANDBASE_1214_MODEL),
                  m.aa_openrouter_provider(particle, 50, {"id": particle, "max_completion_tokens": 65536, "reasoning": {"supported_efforts": ["max"]}})]
        env = {r["secret"]: KEY for r in routes}
        p = m.Providers(Mock(), env, config=routes, clock=lambda: 0, current=lambda: NOW)
        p.aa_scores = aa.provider_scores(rank, p.rows)
        self.assertEqual(p.aa_scores, {m.AA_ROUTE: 42, m.ORCA_ROUTE: 40, m.SANDBASE_ROUTE: 40})
        self.assertEqual(p.candidates(), [m.AA_ROUTE, m.ORCA_ROUTE, m.SANDBASE_ROUTE, m.ZRO_ROUTE])
        current = dict(provider=m.ORCA_ROUTE, model=aa.ORCA_1214_ECHO, modelEffort="max", modelRevision="1214")
        self.assertIsNone(aa.Upgrades(rank, p.rows, p.aa_scores, snapshot={})(current))  # 42 - 40 < MIN_GAIN
        p.disabled.update((m.ORCA_ROUTE, m.SANDBASE_ROUTE, m.AA_ROUTE))
        self.assertEqual(p.candidates(), [m.ZRO_ROUTE])
        p.min_aa = 1
        self.assertEqual(p.candidates(), [])
        later = aa.Ranking(entries=aa.parse_entries(REVISIONS + [item("particle-1-max", "Particle 1 (Max)", 39)]))
        self.assertEqual(aa.model_score(later, particle, "max"), (39, "AA"))
        self.assertEqual(aa.report_score(rank, dict(provider=m.AA_ROUTE, model=particle.removesuffix(":free"),
                                                    modelEffort="max"), {}), 42)
        self.assertIsNone(aa.report_score(rank, dict(provider=m.AA_ROUTE, model=particle), {}))

    def test_aa_free_route_is_validated_and_needs_the_key(self):
        row = m.aa_openrouter_provider("meta/muse-ember-1.1:free", 50)
        m.check_openrouter(row)
        for bad in (dict(row, model="meta/paid-model"), dict(row, daily_limit=51), dict(row, free_fallbacks=False),
                    dict(row, base_url="https://example.com/api/v1"), dict(row, extra=1)):
            with self.subTest(bad=bad), self.assertRaises(m.Invalid):
                m.check_openrouter(bad)
        with self.assertRaises(m.Invalid):
            self.providers().add_route(row)
        providers = self.providers(env={"GEMINI_API_KEY": "fake", "OPENROUTER_API_KEY": KEY})
        providers.add_route(row)
        self.assertIn(m.AA_ROUTE, providers.rows)

    def test_aa_free_route_sends_zero_price_and_rejects_a_cost(self):
        session = Mock()
        payload = dict(model="meta/muse-ember-1.1-20261208:free", usage={"cost": 0},
                       choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
        session.post.return_value = response(payload=payload)
        providers = self.providers(session, {"OPENROUTER_API_KEY": KEY, "GEMINI_API_KEY": "fake"})
        providers.add_route(m.aa_openrouter_provider("meta/muse-ember-1.1:free", 50))
        providers.aa_scores = {m.AA_ROUTE: 52, "gemini-hydrogen": 50}
        answer = providers.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(answer["provider"], m.AA_ROUTE)
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertTrue(body["provider"]["allow_fallbacks"])
        session.post.return_value = response(payload=dict(payload, usage={"cost": 0.01}))
        with self.assertRaises(m.Invalid):
            providers.call(m.AA_ROUTE, "prompt", "TEST")
        self.assertIn(m.AA_ROUTE, providers.disabled)

    def test_orcarouter_route_is_validated_and_needs_the_key(self):
        row = m.aa_orcarouter_provider("z-ai/glm-5.3-flash-free")
        m.check_openrouter(row)
        for bad in (dict(row, model="z-ai/glm-5.3-flash"), dict(row, daily_limit=51), dict(row, min_interval_seconds=6),
                    dict(row, base_url="https://example.com/v1"), dict(row, extra=1), dict(row, id="other"),
                    dict(m.openrouter_provider(), secret=m.ORCA_SECRET)):
            with self.subTest(bad=bad), self.assertRaises(m.Invalid):
                m.check_openrouter(bad)
        with self.assertRaises(m.Invalid):
            self.providers().add_route(row)
        providers = self.providers(env={"GEMINI_API_KEY": "fake", m.ORCA_SECRET: KEY})
        providers.add_route(row)
        self.assertIn(m.ORCA_ROUTE, providers.rows)

    def test_orcarouter_route_answers_and_rejects_another_model_or_a_charge(self):
        session = Mock()
        session.post.return_value = response(payload=orca_completion(usage={"prompt_tokens": 10}))
        providers = self.providers(session, {"GEMINI_API_KEY": "fake", m.ORCA_SECRET: KEY})
        providers.add_route(m.aa_orcarouter_provider("z-ai/glm-5.3-flash-free"))
        providers.aa_scores = {m.ORCA_ROUTE: 46, "gemini-hydrogen": 44}
        answer = providers.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(answer["provider"], m.ORCA_ROUTE)
        self.assertEqual(session.post.call_args.args[0], "https://api.orcarouter.ai/v1/chat/completions")
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "z-ai/glm-5.3-flash-free")
        self.assertEqual(body["max_tokens"], 32768)
        self.assertNotIn("provider", body)
        self.assertEqual(session.post.call_args.kwargs["headers"], {"Authorization": "Bearer " + KEY})
        for payload in (orca_completion("other/model"), orca_completion(usage={"cost": 0.02})):
            with self.subTest(payload=payload):
                providers = self.providers(session, {"GEMINI_API_KEY": "fake", m.ORCA_SECRET: KEY})
                providers.add_route(m.aa_orcarouter_provider("z-ai/glm-5.3-flash-free"))
                session.post.return_value = response(payload=payload)
                with self.assertRaises(m.Invalid):
                    providers.call(m.ORCA_ROUTE, "prompt", "TEST")
                self.assertIn(m.ORCA_ROUTE, providers.disabled)

    def test_orcarouter_model_names_that_count_as_the_free_model(self):
        for actual in ("z-ai/glm-5.3-flash-free", "z-ai/glm-5.3-flash", "z-ai/glm-5.3-flash-20261201"):
            self.assertTrue(m.orcarouter_model_matches(actual, "z-ai/glm-5.3-flash-free"), actual)
        for actual in ("z-ai/glm-5.3-flash-pro", "z-ai/glm-5.4-flash", None):
            self.assertFalse(m.orcarouter_model_matches(actual, "z-ai/glm-5.3-flash-free"), actual)

    def test_zro_route_is_pinned_to_its_free_model_and_needs_the_key(self):
        row = m.aa_zro_provider()
        m.check_openrouter(row)
        for bad in (dict(row, model="auto"), dict(row, model="glm-5.3"), dict(row, daily_limit=51),
                    dict(row, min_interval_seconds=6), dict(row, base_url="https://example.com/v1"),
                    dict(row, extra=1), dict(m.aa_orcarouter_provider("z-ai/glm-5.3-flash-free"), secret=m.ZRO_SECRET)):
            with self.subTest(bad=bad), self.assertRaises(m.Invalid):
                m.check_openrouter(bad)
        with self.assertRaises(m.Invalid):
            self.providers().add_route(row)
        providers = self.providers(env={"GEMINI_API_KEY": "fake", m.ZRO_SECRET: KEY})
        providers.add_route(row)
        self.assertIn(m.ZRO_ROUTE, providers.rows)

    def test_zro_route_answers_and_rejects_another_model_or_a_charge(self):
        session = Mock()
        session.post.return_value = response(payload=orca_completion("zro/deepseek-v4.1-flash-1214"))
        providers = self.providers(session, {"GEMINI_API_KEY": "fake", m.ZRO_SECRET: KEY})
        providers.add_route(m.aa_zro_provider())
        # Exhaust the configured Gemini rows: the unscored Zro route can still fill a missing report.
        providers.disabled.update({"gemini-hydrogen", "gemini-flash"})
        answer = providers.analyze(PUBLIC, NEWS, SEGMENTS)
        self.assertEqual(answer["provider"], m.ZRO_ROUTE)
        self.assertEqual(session.post.call_args.args[0], "https://zro.moonmath.ai/v1/chat/completions")
        body = session.post.call_args.kwargs["json"]
        self.assertEqual((body["model"], body["max_tokens"]), ("deepseek-v4.1-flash", 32768))
        for payload in (orca_completion("glm-5.3"), orca_completion("deepseek-v4.1-flash", usage={"cost": "0.0004"})):
            with self.subTest(payload=payload):
                providers = self.providers(session, {"GEMINI_API_KEY": "fake", m.ZRO_SECRET: KEY})
                providers.add_route(m.aa_zro_provider())
                session.post.return_value = response(payload=payload)
                with self.assertRaises(m.Invalid):
                    providers.call(m.ZRO_ROUTE, "prompt", "TEST")
                self.assertIn(m.ZRO_ROUTE, providers.disabled)

    def test_upgrade_without_a_better_provider_spends_nothing(self):
        sec, providers, publish = Mock(), Mock(), Mock()
        providers.available.return_value = []
        state = m.empty_budget(NOW)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write(output, "QWEN", "groq-qwen", "qwen/qwen3.8-27b", 2)
            before = (output / "QWEN.json").read_text()
            counts = m.refresh_reports([dict(PUBLIC, symbol="QWEN")], output, state, Mock(), sec, providers, publish,
                                       current=lambda: NOW, aa_thresholds={"QWEN": 33})
            self.assertEqual((counts["attempted"], state["used"]), (0, 0))
            self.assertEqual((output / "QWEN.json").read_text(), before)
            publish.assert_not_called()

    def test_upgrade_by_a_lower_scored_answer_keeps_the_report(self):
        sec, providers, publish = Mock(), Mock(), Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        sec.segments.return_value = SEGMENTS
        providers.available.return_value = ["gemini-flash"]
        providers.aa_scores = {"gemini-flash": 40, "gemini-hydrogen": 50}
        good = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="gemini-flash", model="gemini-3.8-flash")
        providers.analyze.return_value = good
        state = m.empty_budget(NOW)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write(output, "QWEN", "groq-qwen", "qwen/qwen3.8-27b", 2)
            from unittest.mock import patch
            with patch.object(m, "news_items", return_value=NEWS):
                counts = m.refresh_reports([dict(PUBLIC, symbol="QWEN")], output, state, Mock(), sec, providers,
                                           publish, current=lambda: NOW, aa_thresholds={"QWEN": 45})
                self.assertEqual(counts["skipped"], 1)
                self.assertEqual(json.loads((output / "QWEN.json").read_text())["provider"], "groq-qwen")
                counts = m.refresh_reports([dict(PUBLIC, symbol="QWEN")], output, m.empty_budget(NOW), Mock(), sec,
                                           providers, publish, current=lambda: NOW, aa_thresholds={"QWEN": 33})
                self.assertEqual(counts["aa_upgraded"], 1)
                self.assertEqual(json.loads((output / "QWEN.json").read_text())["provider"], "gemini-flash")
        self.assertIsNone(providers.min_aa)


class MainTests(unittest.TestCase):
    def test_daily_main_ranks_adds_free_route_and_upgrades(self):
        import os
        import sys
        from unittest.mock import patch
        session = Mock()
        session.get.side_effect = [
            response(payload={"intelligence_index_version": "4", "data": ITEMS, "pagination": {"has_more": False}}),
            response(payload={"data": {"free_model_daily_requests": {"limit": 50, "used": 4, "remaining": 46}}}),
        ]
        completion = dict(model="meta/muse-ember-1.1-20261208:free", usage={"cost": 0},
                          choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
        session.post.return_value = response(payload=completion)
        stamp = m.now()
        state = m.empty_budget(stamp)
        provider = m.Providers(session, {"GEMINI_API_KEY": "fake", "OPENROUTER_API_KEY": KEY}, state=state,
                               sleep=Mock(), clock=lambda: 0, current=lambda: stamp)
        selected = [dict(PUBLIC, symbol=s) for s in ("AAA", "BBB")]
        catalog_rows = [{"id": "meta/muse-ember-1.1:free", "max_completion_tokens": 65536, "pricing": {"prompt": "0", "completion": "0"}}]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            output.mkdir()
            answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low")
            m.write_report(output / "BBB.json", dict(PUBLIC, symbol="BBB"), answer, stamp - dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
            path = Path(directory) / "summary"
            env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                   "GITHUB_STEP_SUMMARY": str(path), "ARTIFICIAL_ANALYSIS_API_KEY": "aa-test",
                   "CONSERVATIVE_PE_AA_OPENROUTER_KEY": KEY, "OPENROUTER_API_KEY": ""}  # the workflow sets it empty
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m, "public_symbols", return_value=["AAA", "BBB"]),
                  patch.object(m.subprocess, "run", return_value=Mock(stdout=json.dumps(selected))),
                  patch.object(m, "budget_state", return_value=state),
                  patch.object(m.requests, "Session", return_value=session),
                  patch.object(m, "Providers", return_value=provider),
                  patch("scripts.conservative_pe_catalog.read_catalog", return_value=(0, catalog_rows)),
                  patch.object(m, "publish_budget"), patch.object(m, "OUTPUT", output),
                  patch.object(m, "STRESS_OUTPUT", Path(directory) / "stress.json"),
                  patch.object(m.SecSegments, "segments", return_value=SEGMENTS | {"metric": "operating-income"}),
                  patch.object(m, "evidence_for", side_effect=lambda c, *a, **k: (c, NEWS, SEGMENTS))):
                m.main()
            content = path.read_text(encoding="utf-8")
            self.assertEqual(json.loads((output / "BBB.json").read_text())["provider"], m.AA_ROUTE)
            self.assertEqual(json.loads((output / "AAA.json").read_text())["provider"], m.AA_ROUTE)
        self.assertEqual(provider.rows[m.AA_ROUTE]["daily_limit"], 46)
        self.assertEqual(session.post.call_args.kwargs["json"]["model"], "meta/muse-ember-1.1:free")
        self.assertIn("AA upgrades: planned 1 | replaced 1", content)
        self.assertIn("| openrouter-aa | meta/muse-ember-1.1:free | 52 |", content)
        self.assertIn("| gemini-hydrogen | gemini-4-hydrogen | 51 |", content)
        self.assertIn("artificialanalysis.ai", content)
        self.assertNotIn(KEY, content)
        self.assertNotIn("aa-test", content)

    def test_daily_main_with_only_unscored_zro_fills_missing_and_stale_not_a_recent_report(self):
        import os
        import sys
        from unittest.mock import patch
        session = Mock()
        session.get.return_value = response(payload={"data": REVISIONS})
        session.post.return_value = response(payload=orca_completion(m.ZRO_MODEL))
        selected = [dict(PUBLIC, symbol=s) for s in ("NEW", "STALE", "RECENT")]
        env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
               "ARTIFICIAL_ANALYSIS_API_KEY": "aa-fixture", m.ZRO_SECRET: KEY}
        real = m.Providers
        ticks = [0.]
        def runner(*args, **kwargs):
            return real(*args, **kwargs, sleep=lambda seconds: ticks.__setitem__(0, ticks[0] + seconds),
                        clock=lambda: ticks[0])
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            output.mkdir()
            for s, days in (("RECENT", 1), ("STALE", 31)):
                prior = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="groq-qwen",
                             model="qwen/qwen3.8-27b", modelEffort="low")
                m.write_report(output / (s + ".json"), dict(PUBLIC, symbol=s), prior,
                               m.now() - dt.timedelta(days=days), window=m.FIRST_LOOKBACK_DAYS)
            original = (output / "RECENT.json").read_bytes()
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m, "select_public", return_value={c["symbol"]: c for c in selected}),
                  patch.object(m, "budget_state", return_value=m.empty_budget(m.now())),
                  patch.object(m.requests, "Session", return_value=session),
                  patch.object(m, "Providers", side_effect=runner), patch.object(m, "draft_faults", return_value=[]),
                  patch.object(m, "publish_budget"), patch.object(m, "OUTPUT", output),
                  patch.object(m, "STRESS_OUTPUT", Path(directory) / "stress.json"),
                  patch.object(m.SecSegments, "segments", return_value=SEGMENTS | {"metric": "operating-income"}),
                  patch.object(m, "evidence_for", side_effect=lambda c, *a, **k: (c, NEWS, SEGMENTS))):
                m.main()
            self.assertEqual((output / "RECENT.json").read_bytes(), original)
            for s in ("NEW", "STALE"):
                result = json.loads((output / (s + ".json")).read_text())
                self.assertEqual((result["provider"], result["modelEffort"]), (m.ZRO_ROUTE, "max"))
            self.assertEqual(session.post.call_count, 2)

    def test_daily_main_adds_the_best_orcarouter_free_model(self):
        import os
        import sys
        from unittest.mock import patch
        session = Mock()
        orca_catalog = {"data": [{"id": "z-ai/glm-5.3-flash-free", "pricing": {"request": "0.000000"}},
                                 {"id": m.ORCA_1214_FREE_MODEL, "pricing": {"request": "0.000000"}}]}
        session.get.side_effect = [
            response(payload={"intelligence_index_version": "4", "data": ITEMS + [ORCA_ITEMS[0], *REVISIONS],
                              "pagination": {"has_more": False}}),
            response(payload=orca_catalog),
        ]
        session.post.return_value = response(payload=orca_completion("z-ai/glm-5.3-flash"))
        stamp = m.now()
        state = m.empty_budget(stamp)
        env = {"GROQ_API_KEY": "fake", m.ORCA_SECRET: KEY, m.ZRO_SECRET: KEY}
        provider = m.Providers(session, env, state=state, sleep=Mock(), clock=lambda: 0, current=lambda: stamp)
        selected = [dict(PUBLIC, symbol="AAA")]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            output.mkdir()
            path = Path(directory) / "summary"
            run_env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                       "GITHUB_STEP_SUMMARY": str(path), "ARTIFICIAL_ANALYSIS_API_KEY": "aa-test", m.ORCA_SECRET: KEY,
                       m.ZRO_SECRET: KEY}
            with (patch.dict(os.environ, run_env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m, "public_symbols", return_value=["AAA"]),
                  patch.object(m.subprocess, "run", return_value=Mock(stdout=json.dumps(selected))),
                  patch.object(m, "budget_state", return_value=state),
                  patch.object(m.requests, "Session", return_value=session),
                  patch.object(m, "Providers", return_value=provider),
                  patch.object(m, "publish_budget"), patch.object(m, "OUTPUT", output),
                  patch.object(m, "STRESS_OUTPUT", Path(directory) / "stress.json"),
                  patch.object(m.SecSegments, "segments", return_value=SEGMENTS | {"metric": "operating-income"}),
                  patch.object(m, "evidence_for", side_effect=lambda c, *a, **k: (c, NEWS, SEGMENTS))):
                m.main()
            content = path.read_text(encoding="utf-8")
            self.assertEqual(json.loads((output / "AAA.json").read_text())["provider"], m.ORCA_ROUTE)
        self.assertEqual(provider.rows[m.ORCA_ROUTE]["model"], "z-ai/glm-5.3-flash-free")
        self.assertEqual(session.get.call_args_list[1].args[0], aa.ORCA_MODELS_URL)
        self.assertIn("| orcarouter-aa | z-ai/glm-5.3-flash-free | 46 |", content)
        self.assertIn("| orcarouter free | z-ai/glm-5.3-flash-free | 46 |", content)
        self.assertIn("| zro-aa | deepseek-v4.1-flash | 未評分（沒有標明版本） |", content)
        self.assertEqual(provider.rows[m.ZRO_ROUTE]["model"], "deepseek-v4.1-flash")
        self.assertNotIn(m.ZRO_ROUTE, provider.aa_scores)
        self.assertEqual(provider.candidates()[-1], m.ZRO_ROUTE)
        self.assertNotIn(KEY, content)


GEMINI_ITEMS = [item("gemini-helium-high", "Gemini Helium (High)", 55),
                item("gemini-helium-xhigh", "Gemini Helium (xhigh)", 57),
                item("gemini-4-neon-high", "Gemini 4 Neon (High)", 60)]


def gemini_listing(*names, token=None):
    rows = [{"name": "models/" + name, "supportedGenerationMethods": ["generateContent", "countTokens"]}
            for name in names]
    return response(payload={"models": rows, **({"nextPageToken": token} if token else {})})


class GeminiDiscoveryTests(unittest.TestCase):
    def test_catalog_pages_filters_and_sends_the_key_in_a_header_only(self):
        session = Mock()
        embed = {"name": "models/gemini-embedding-2", "supportedGenerationMethods": ["embedContent"]}
        session.get.side_effect = [
            gemini_listing("gemini-helium", "gemini-4-hydrogen", "gemini-3.8-flash-tts", token="next"),
            response(payload={"models": [embed, {"name": "models/gemini-4-hydrogen-image",
                                                  "supportedGenerationMethods": ["generateContent"]},
                                          {"name": "models/gemma-5-27b", "supportedGenerationMethods": ["generateContent"]},
                                          {"name": "models/gemini-helium"}, "broken"]}),
        ]
        self.assertEqual(aa.gemini_catalog(session, KEY), ["gemini-helium", "gemini-4-hydrogen"])
        first, second = session.get.call_args_list
        self.assertEqual(first.args[0], aa.GEMINI_BASE + "/models")
        self.assertEqual(first.kwargs["headers"]["x-goog-api-key"], KEY)
        self.assertNotIn(KEY, json.dumps(first.kwargs["params"]))
        self.assertEqual(second.kwargs["params"]["pageToken"], "next")

    def test_catalog_fails_soft_and_needs_a_key(self):
        session = Mock()
        self.assertEqual(aa.gemini_catalog(session, " "), [])
        session.get.assert_not_called()
        session.get.return_value = response(403)
        self.assertEqual(aa.gemini_catalog(session, KEY), [])
        session.get.side_effect = requests.ConnectionError()
        self.assertEqual(aa.gemini_catalog(session, KEY), [])

    def test_best_gemini_models_use_the_requested_effort(self):
        rank = aa.Ranking("5.1", aa.parse_entries(ITEMS + GEMINI_ITEMS), {}, "ok")
        self.assertEqual(aa.best_gemini_models(rank, ["gemini-4-hydrogen", "gemini-helium", "gemini-unknown"]),
                         [(55, "gemini-helium"), (51, "gemini-4-hydrogen")])

    def test_gemini_route_is_validated_and_needs_the_key(self):
        row = m.aa_gemini_provider("gemini-helium")
        self.assertEqual((row["thinking_level"], row["daily_limit"], row["secret"], row["max_output_tokens"]),
                         ("HIGH", 18, "GEMINI_API_KEY", 32768))
        m.check_openrouter(row)
        for bad in (dict(row, model="vendor/gemini-helium"), dict(row, model="gemini-../x"), dict(row, daily_limit=19),
                    dict(row, max_output_tokens=65536), dict(row, max_output_tokens=1400),
                    dict(row, thinking_level="LOW"), dict(row, base_url="https://example.com/v1"),
                    dict(row, secret="OPENROUTER_API_KEY"), dict(row, counts_failed_requests=False)):
            with self.subTest(bad=bad), self.assertRaises(m.Invalid):
                m.check_openrouter(bad)
        providers = m.Providers(Mock(), {"GEMINI_API_KEY": "fake"}, sleep=Mock(), clock=lambda: 0)
        providers.add_route(row)
        self.assertEqual(providers.rows[m.GEMINI_AA_ROUTE]["model"], "gemini-helium")
        with self.assertRaises(m.Invalid):
            m.Providers(Mock(), {"GROQ_API_KEY": "fake"}, sleep=Mock(), clock=lambda: 0).add_route(row)

    def test_snapshot_scores_reports_the_live_index_no_longer_names(self):
        rows = {row["id"]: row for row in m.load_providers()}
        rank = aa.Ranking("5.1", aa.parse_entries([item("gemini-helium-high", "Gemini Helium (High)", 55)]), {}, "ok")
        upgrader = aa.Upgrades(rank, rows, {"gemini-aa": 55},
                               snapshot={"gemini-3.8-flash": 22, "deepseek-v4-1-flash-261214": 40})
        # Snapshot 22, minus the 5-point old-score penalty, plus MIN_GAIN 3.
        self.assertEqual(upgrader({"provider": "gemini-flash", "model": "gemini-3.8-flash", "modelEffort": "low"}), 20)
        for old in ({}, {"modelEffort": "high"}):
            self.assertIsNone(upgrader({"provider": "gemini-flash", "model": "gemini-3.8-flash"} | old))
        self.assertIsNone(upgrader({"provider": "gemini-flash", "model": "gemini-3.8-flash",
                                    "modelEffort": aa.UNVERIFIED_EFFORT}))
        self.assertIsNone(upgrader({"provider": "orcarouter-aa", "model": "deepseek-v4-1-flash-261214"}))
        self.assertIsNone(upgrader({"provider": "x", "model": "vendor/unknown"}))
        self.assertEqual(upgrader.from_snapshot, {"gemini-3.8-flash": 1})
        self.assertEqual(upgrader.unrated, {"gemini-3.8-flash": 3, "deepseek-v4-1-flash-261214": 1, "vendor/unknown": 1})
        self.assertTrue(aa.snapshot_scores())  # the committed snapshot parses

    def test_gemini_free_tells_paid_only_models_apart(self):
        session = Mock()
        session.post.return_value = response(429)
        self.assertFalse(aa.gemini_free(session, KEY, "gemini-4-neon"))
        call = session.post.call_args
        self.assertEqual(call.args[0], aa.GEMINI_BASE + "/models/gemini-4-neon:generateContent")
        self.assertEqual(call.kwargs["headers"]["x-goog-api-key"], KEY)
        self.assertNotIn(KEY, call.args[0])
        self.assertEqual(call.kwargs["json"]["generationConfig"]["maxOutputTokens"], 8)
        for status, usable in ((200, True), (503, True), (403, False), (404, False)):
            session.post.return_value = response(status)
            with self.subTest(status=status):
                self.assertIs(aa.gemini_free(session, KEY, "gemini-helium"), usable)
        session.post.side_effect = requests.ConnectionError()
        self.assertTrue(aa.gemini_free(session, KEY, "gemini-helium"))

    def run_main(self, listing, *, existing=None, paid=()):
        import os
        import sys
        from unittest.mock import patch
        session = Mock()
        session.get.side_effect = [
            response(payload={"intelligence_index_version": "5.1", "data": ITEMS + GEMINI_ITEMS,
                              "pagination": {"has_more": False}}),
            listing,
        ]
        reply = response(payload={"modelVersion": "gemini-helium", "candidates": [
            {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(ANSWER)}]}}]})
        session.post.side_effect = lambda url, **kwargs: (
            response(429) if any(f"/models/{model}:" in url for model in paid) else reply)
        stamp = m.now()
        state = m.empty_budget(stamp)
        provider = m.Providers(session, {"GEMINI_API_KEY": KEY}, state=state, sleep=Mock(), clock=lambda: 0,
                               current=lambda: stamp)
        selected = [dict(PUBLIC, symbol="AAA")]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            output.mkdir()
            if existing:
                answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider=existing[0], model=existing[1], modelEffort="high")
                m.write_report(output / "AAA.json", dict(PUBLIC, symbol="AAA"), answer, stamp - dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
            path = Path(directory) / "summary"
            run_env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                       "GITHUB_STEP_SUMMARY": str(path), "ARTIFICIAL_ANALYSIS_API_KEY": "aa-test", "GEMINI_API_KEY": KEY}
            with (patch.dict(os.environ, run_env, clear=True),
                  patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "unused"]),
                  patch.object(m, "public_symbols", return_value=["AAA"]),
                  patch.object(m.subprocess, "run", return_value=Mock(stdout=json.dumps(selected))),
                  patch.object(m, "budget_state", return_value=state),
                  patch.object(m.requests, "Session", return_value=session),
                  patch.object(m, "Providers", return_value=provider),
                  patch.object(m, "publish_budget"), patch.object(m, "OUTPUT", output),
                  patch.object(m, "STRESS_OUTPUT", Path(directory) / "stress.json"),
                  patch.object(m.SecSegments, "segments", return_value=SEGMENTS | {"metric": "operating-income"}),
                  patch.object(m, "evidence_for", side_effect=lambda c, *a, **k: (c, NEWS, SEGMENTS))):
                m.main()
            report = json.loads((output / "AAA.json").read_text())
            return provider, session, path.read_text(encoding="utf-8"), report

    def test_daily_main_adds_a_new_higher_scored_gemini_model(self):
        provider, session, content, report = self.run_main(
            gemini_listing("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-helium"),
            existing=("gemini-hydrogen", "gemini-4-hydrogen"))
        self.assertEqual(provider.rows[m.GEMINI_AA_ROUTE]["model"], "gemini-helium")
        self.assertEqual((report["provider"], report["model"]), (m.GEMINI_AA_ROUTE, "gemini-helium"))
        self.assertIn("/models/gemini-helium:generateContent", session.post.call_args.args[0])
        self.assertIn("AA upgrades: planned 1 | replaced 1", content)
        self.assertIn("| gemini-aa | gemini-helium | 55 |", content)
        self.assertIn("| gemini api | gemini-helium | 55 |", content)
        self.assertNotIn(KEY, content)

    def test_daily_main_skips_a_listed_paid_only_gemini_model(self):
        provider, session, content, report = self.run_main(
            gemini_listing("gemini-4-hydrogen", "gemini-4-neon", "gemini-helium"),
            existing=("gemini-hydrogen", "gemini-4-hydrogen"), paid=("gemini-4-neon",))
        self.assertEqual(provider.rows[m.GEMINI_AA_ROUTE]["model"], "gemini-helium")
        self.assertEqual((report["provider"], report["model"]), (m.GEMINI_AA_ROUTE, "gemini-helium"))
        urls = [call.args[0] for call in session.post.call_args_list]
        self.assertEqual(sum("/models/gemini-4-neon:" in url for url in urls), 1)
        self.assertIn("| gemini api (no free quota) | gemini-4-neon | 60 |", content)
        self.assertIn("| gemini-aa | gemini-helium | 55 |", content)

    def test_daily_main_adds_no_gemini_route_when_every_new_model_is_paid_only(self):
        provider, _, content, report = self.run_main(
            gemini_listing("gemini-4-hydrogen", "gemini-4-neon", "gemini-helium"),
            existing=("gemini-hydrogen", "gemini-4-hydrogen"), paid=("gemini-4-neon", "gemini-helium"))
        self.assertNotIn(m.GEMINI_AA_ROUTE, provider.rows)
        self.assertIn("| gemini api (no free quota) | gemini-helium | 55 |", content)

    def test_daily_main_adds_no_gemini_route_without_a_better_new_model(self):
        provider, _, content, _ = self.run_main(gemini_listing("gemini-4-hydrogen", "gemini-3.8-flash"))
        self.assertNotIn(m.GEMINI_AA_ROUTE, provider.rows)
        self.assertNotIn("| gemini-aa |", content)


class PreviewTests(unittest.TestCase):
    def test_preview_names_each_routes_model_without_model_requests(self):
        from scripts import conservative_pe_aa_preview as preview
        session = Mock()
        entries = ITEMS + [item("deepseek-v4-1-flash", "DeepSeek V4.1 Flash 1214 (Max)", 40),
                           item("deepseek-v4-1-flash-1214-high", "DeepSeek V4.1 Flash 1214 (High)", 37)]
        session.get.return_value = response(payload={"intelligence_index_version": "4", "data": entries,
                                                      "pagination": {"has_more": False}})
        orca_rows = [{"id": m.ORCA_1214_FREE_MODEL, "pricing": {"prompt": "0.0", "completion": "0.0"}},
                     {"id": "deepseek/deepseek-v4.1-flash-free", "pricing": {"request": "0.000000"}},
                     {"id": "x/paid-free", "pricing": {"request": "0.1"}}]
        openrouter_rows = [{"id": "particle-ai/particle-1:free", "max_completion_tokens": 65536, "pricing": {"prompt": "0", "completion": "0"},
                            "reasoning": {"supported_efforts": ["max", "high"]}}]
        env = {"ARTIFICIAL_ANALYSIS_API_KEY": "aa-test", "OPENROUTER_PRESENT": "1", "ORCAROUTER_PRESENT": "1",
               "ZRO_PRESENT": "1", "SANDBASE_PRESENT": "1"}
        text = preview.preview(session, env, openrouter_rows, orca_rows)
        session.post.assert_not_called()
        session.get.assert_called_once()
        self.assertIn(f"| orcarouter-aa candidate | {m.ORCA_1214_FREE_MODEL} | 40 | set | max |", text)
        self.assertIn("| orcarouter-aa candidate | deepseek/deepseek-v4.1-flash-free | 未評分 | set | max |", text)
        self.assertNotIn("x/paid-free", text)
        self.assertIn(f"- orcarouter-aa: {m.ORCA_1214_FREE_MODEL}", text)
        self.assertIn("- openrouter-aa: particle-ai/particle-1:free", text)
        self.assertIn("| openrouter-aa candidate | particle-ai/particle-1:free | 42（自測） | set | max |", text)
        self.assertIn("| zro-aa | deepseek-v4.1-flash | 未評分（沒有標明版本） | set | max |", text)
        self.assertIn("- zro-aa: deepseek-v4.1-flash", text)
        self.assertIn(f"| sandbase-aa candidate | {m.SANDBASE_1214_MODEL} | 40 | set | max |", text)
        self.assertIn("| sandbase-aa candidate | deepseek/deepseek-v4.1-flash:free | 未評分 | set | max |", text)
        self.assertIn("- sandbase-aa:", text)
        self.assertNotIn("aa-test", text)
        self.assertIn("none (no AA-rated free model)", preview.preview(Mock(**{"get.return_value": response(
            payload={"data": ITEMS, "pagination": {"has_more": False}})}), env, [], []))
        self.assertIn("AA ranking: no-key", preview.preview(Mock(), {}, [], []))

    def test_summary_marks_scores_and_request_efforts(self):
        rank = aa.Ranking("4", aa.parse_entries([
            item("deepseek-v4-1-flash", "DeepSeek V4.1 Flash 1214 (Max)", 40)]), {}, "ok")
        particle = "particle-ai/particle-1:free"
        rows = {m.AA_ROUTE: dict(m.aa_openrouter_provider(particle, 1), reasoning_effort="max"),
                m.ORCA_ROUTE: m.aa_orcarouter_provider(m.ORCA_1214_FREE_MODEL),
                m.ZRO_ROUTE: m.aa_zro_provider()}
        text = aa.summary_table(rank, aa.provider_scores(rank, rows), rows)
        self.assertIn("| openrouter-aa | particle-ai/particle-1:free | 42（自測） | max |", text)
        self.assertIn(f"| orcarouter-aa | {m.ORCA_1214_FREE_MODEL} | 40 | max |", text)
        self.assertIn("| zro-aa | deepseek-v4.1-flash | 未評分（沒有標明版本） | max |", text)


if __name__ == "__main__":
    unittest.main()
