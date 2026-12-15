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
    item("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)", 55),
    item("muse-ember-1-1", "Muse Ember 1.1", 52),
    item("other-model", "Other Model", 70),
    {"slug": "broken", "name": "Broken", "evaluations": {"artificial_analysis_intelligence_index": None}},
]


def ranking(overrides=None):
    return aa.Ranking("4", aa.parse_entries(ITEMS), overrides or {}, "ok")


class MatchTests(unittest.TestCase):
    def test_normalize_provider_and_report_ids(self):
        self.assertEqual(aa.normalize("qwen/qwen3.8-27b"), "qwen3-8-27b")
        self.assertEqual(aa.normalize("@cf/qwen/qwen3.8-27b"), "qwen3-8-27b")
        self.assertEqual(aa.normalize("meta/muse-ember-1.1-20261208:free"), "muse-ember-1-1")
        self.assertEqual(aa.split_name("Gemini 4 Hydrogen (Medium)"), ("gemini-4-hydrogen", "medium"))

    def test_effort_match_else_lowest_variant_never_a_higher_guess(self):
        r = ranking()
        self.assertEqual(r.score("gemini-4-hydrogen", "medium"), 50)
        self.assertEqual(r.score("gemini-4-hydrogen", "minimal"), 44)
        self.assertEqual(r.score("gemini-4-hydrogen"), 44)
        self.assertEqual(r.score("qwen/qwen3.8-27b", "low"), 30)
        self.assertIsNone(r.score("unknown/model"))
        self.assertEqual(len(r.entries), 7)

    def test_override_pins_an_exact_slug(self):
        r = ranking({"vendor/odd-name": "other-model"})
        self.assertEqual(r.score("vendor/odd-name"), 70)
        self.assertIsNone(ranking({"vendor/odd-name": "missing"}).score("vendor/odd-name"))

    def test_provider_and_report_scores(self):
        rows = {row["id"]: row for row in m.load_providers()}
        scores = aa.provider_scores(ranking(), rows)
        self.assertEqual(scores, {"groq-qwen": 30, "gemini-hydrogen": 50, "cloudflare-qwen": 30, "gemini-flash": 40})
        self.assertEqual(aa.report_score(ranking(), {"provider": "openrouter-free",
                                                     "model": "meta/muse-ember-1.1-20261208:free"}, rows), 52)
        self.assertEqual(aa.report_score(ranking(), {"provider": "groq-qwen", "model": None}, rows), 30)
        self.assertIsNone(aa.report_score(ranking(), {"provider": "x", "model": "y"}, rows))

    def test_free_openrouter_models_require_zero_prices(self):
        rows = [
            {"id": "meta/muse-ember-1.1:free", "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
            {"id": "qwen/qwen3.8-27b:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "vendor/other-model:free", "pricing": {"prompt": "0", "completion": "0.000001"}},
            {"id": "vendor/other-model", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "x/unrated:free", "pricing": {"prompt": "0", "completion": "0"}},
        ]
        self.assertEqual(aa.free_openrouter_models(ranking(), rows),
                         [(52, "meta/muse-ember-1.1:free"), (30, "qwen/qwen3.8-27b:free")])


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
    answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider=provider, model=model)
    m.write_report(output / (symbol + ".json"), dict(PUBLIC, symbol=symbol), answer, NOW - dt.timedelta(days=age_days))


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
        catalog_rows = [{"id": "meta/muse-ember-1.1:free", "pricing": {"prompt": "0", "completion": "0"}}]
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            output.mkdir()
            answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="groq-qwen", model="qwen/qwen3.8-27b")
            m.write_report(output / "BBB.json", dict(PUBLIC, symbol="BBB"), answer, stamp - dt.timedelta(days=2))
            path = Path(directory) / "summary"
            env = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
                   "GITHUB_STEP_SUMMARY": str(path), "ARTIFICIAL_ANALYSIS_API_KEY": "aa-test",
                   "CONSERVATIVE_PE_AA_OPENROUTER_KEY": KEY}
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
                  patch.object(m, "evidence_for", side_effect=lambda c, *a: (c, NEWS, SEGMENTS))):
                m.main()
            content = path.read_text(encoding="utf-8")
            self.assertEqual(json.loads((output / "BBB.json").read_text())["provider"], m.AA_ROUTE)
            self.assertEqual(json.loads((output / "AAA.json").read_text())["provider"], m.AA_ROUTE)
        self.assertEqual(provider.rows[m.AA_ROUTE]["daily_limit"], 46)
        self.assertEqual(session.post.call_args.kwargs["json"]["model"], "meta/muse-ember-1.1:free")
        self.assertIn("AA upgrades: planned 1 | replaced 1", content)
        self.assertIn("| openrouter-aa | meta/muse-ember-1.1:free | 52 |", content)
        self.assertIn("| gemini-hydrogen | gemini-4-hydrogen | 50 |", content)
        self.assertIn("artificialanalysis.ai", content)
        self.assertNotIn(KEY, content)
        self.assertNotIn("aa-test", content)


if __name__ == "__main__":
    unittest.main()
