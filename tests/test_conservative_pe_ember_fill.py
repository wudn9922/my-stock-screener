"""Manual OpenRouter ember fill: planning, stop rules and offline HTTP only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import unittest
from unittest.mock import Mock, patch


from scripts import conservative_pe_ember_fill as fill
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, response

pe = fill.pe
MODEL = "meta/muse-ember-1.1:free"
KEY = "not-a-real-credential"


def company(symbol, market="US"):
    return dict(PUBLIC, symbol=symbol, market=market)


def completion(**changes):
    payload = dict(model=MODEL, usage={"cost": 0},
                   choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
    return response(payload={**payload, **changes})


class PlanTests(unittest.TestCase):
    def test_missing_first_then_only_qwen_reports_oldest_first(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            reports = {
                "OLDQ": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt="2026-11-01T00:00:00+00:00"),
                "NEWQ": dict(provider="cloudflare-qwen", model="@cf/qwen/qwen3.8-27b", generatedAt="2026-12-01T00:00:00+00:00"),
                "GEM": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt="2026-10-01T00:00:00+00:00"),
            }
            for symbol, report in reports.items():
                (output / (symbol + ".json")).write_text(json.dumps(report))
            selected = {s: company(s) for s in ("NEWQ", "OLDQ", "GEM", "ZZZ", "AAA")}
            missing, qwen = fill.plan(selected, output, replace_qwen=True,
                                      has_segments=lambda c: c["symbol"] == "ZZZ")
            self.assertEqual([c["symbol"] for c in missing], ["ZZZ", "AAA"])
            self.assertEqual([c["symbol"] for c in qwen], ["OLDQ", "NEWQ"])
            _, none = fill.plan(selected, output, replace_qwen=False)
            self.assertEqual(none, [])

    def test_dated_free_snapshot_is_accepted_but_paid_names_are_not(self):
        self.assertTrue(pe.openrouter_model_matches(MODEL, MODEL))
        self.assertTrue(pe.openrouter_model_matches("meta/muse-ember-1.1-20261208:free", MODEL))
        for actual in ("meta/muse-ember-1.1", "meta/muse-ember-1.1-20261208", "meta/muse-ember-1.1-x:free",
                       "meta/muse-ember-1.2:free", None):
            self.assertFalse(pe.openrouter_model_matches(actual, MODEL))
        self.assertFalse(pe.openrouter_model_matches("x-20260101", "x"))


SCORES = {"meta/muse-ember-1.1:free": 41, "gemini-4-hydrogen": 41, "hy4": 35, "tencent/hy4-preview-free": 35,
          "gemini-3.8-flash": 22, "z-ai/glm-5.3:free": 23, "qwen/qwen3.8-27b": 16, "@cf/qwen/qwen3.8-27b": 18,
          "edge/model-32": 32, "edge/model-33": 33}


def write_reports(output, reports):
    for symbol, report in reports.items():
        text = report if isinstance(report, str) else json.dumps(report)
        (output / (symbol + ".json")).write_text(text)


def at(day):
    return f"2026-{day}T00:00:00+00:00"


class TierTests(unittest.TestCase):
    REPORTS = {
        "QNEW": dict(provider="cloudflare-qwen", model="@cf/qwen/qwen3.8-27b", generatedAt=at("12-01")),
        "QOLD": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt=at("11-01")),
        "FLNEW": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt=at("12-05")),
        "FLOLD": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt=at("10-05")),
        "GLM": dict(provider="openrouter-aa", model="z-ai/glm-5.3:free", generatedAt=at("11-20")),
        "EDGE32": dict(provider="openrouter-aa", model="edge/model-32", generatedAt=at("12-10")),
        "EDGE33": dict(provider="openrouter-aa", model="edge/model-33", generatedAt=at("09-10")),
        "HY4": dict(provider="orcarouter-aa", model="hy4", generatedAt=at("09-01")),
        "HYD": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at("10-01")),
        "UNK": dict(provider="zro-aa", model="deepseek-v4.1-flash-1214", generatedAt=at("11-11")),
        "NOMODEL": dict(provider="gemini-flash", model=None, generatedAt=at("11-12")),
        "EMB": dict(provider="openrouter-free", model="meta/muse-ember-1.1:free", generatedAt=at("01-01")),
        "EMBAA": dict(provider="openrouter-aa", model="meta/muse-ember-1.1-20261208:free", generatedAt=at("01-02")),
        "BROKEN": "{not json",
    }

    def plan(self, output, **flags):
        options = dict(replace_qwen=True, replace_low_aa=True, replace_stale=True, scores=SCORES,
                       has_segments=lambda c: c["symbol"] == "ZZZ")
        options.update(flags)
        selected = {s: company(s) for s in [*self.REPORTS, "ZZZ", "AAA"]}
        tiers = fill.plan_tiers(selected, output, **options)
        return {kind: [c["symbol"] for c in tiers[kind]] for kind in fill.KINDS}

    def test_full_order_tiers_are_exclusive_and_oldest_first(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, self.REPORTS)
            tiers = self.plan(output)
        self.assertEqual(tiers, {
            "missing": ["ZZZ", "AAA"],
            "qwen": ["QOLD", "QNEW"],
            # AA <= 32 only; 33 and HY4 (35) are not low.
            "low-aa": ["FLOLD", "GLM", "FLNEW", "EDGE32"],
            # Unreadable report first (no time), then unknown-AA and high-AA reports, oldest first.
            "stale": ["BROKEN", "HY4", "EDGE33", "HYD", "UNK", "NOMODEL"],
        })
        flat = [symbol for kind in fill.KINDS for symbol in tiers[kind]]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertNotIn("EMB", flat)
        self.assertNotIn("EMBAA", flat)

    def test_disabled_tiers_stay_empty_and_do_not_move_reports_down(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, self.REPORTS)
            only_stale = self.plan(output, replace_qwen=False, replace_low_aa=False)
            only_low = self.plan(output, replace_qwen=False, replace_stale=False)
        self.assertEqual((only_stale["qwen"], only_stale["low-aa"]), ([], []))
        # Qwen and low-AA reports stay in their own tier even when it is off.
        self.assertEqual(only_stale["stale"], ["BROKEN", "HY4", "EDGE33", "HYD", "UNK", "NOMODEL"])
        self.assertEqual((only_low["qwen"], only_low["stale"]), ([], []))
        self.assertEqual(only_low["low-aa"], ["FLOLD", "GLM", "FLNEW", "EDGE32"])

    def test_unknown_aa_is_never_low_and_without_a_snapshot_nothing_is_low(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, self.REPORTS)
            tiers = self.plan(output, scores=None)
        self.assertEqual(tiers["low-aa"], [])
        self.assertIn("FLOLD", tiers["stale"])
        self.assertIsNone(fill.aa_index({"model": "deepseek-v4.1-flash-1214"}, SCORES))
        self.assertIsNone(fill.aa_index({"model": None}, SCORES))
        self.assertEqual(fill.tier({"model": "unknown/model"}, SCORES), "stale")

    def test_aa_index_matching(self):
        self.assertEqual(fill.aa_index({"model": "gemini-3.8-flash"}, SCORES), 22)
        self.assertEqual(fill.aa_index({"model": "gemini-3.8-flash-20261201"}, SCORES), 22)
        self.assertEqual(fill.aa_index({"model": "z-ai/glm-5.3"}, SCORES), 23)
        self.assertEqual(fill.aa_index({"model": "qwen/qwen3.8-27b"}, SCORES), 16)
        # Ambiguous normalized name: the higher score, so an uncertain match is not pulled into low-AA.
        self.assertEqual(fill.aa_index({"model": "other/qwen3.8-27b"}, SCORES), 18)

    def test_ember_reports_are_recognised_by_model_not_provider(self):
        self.assertTrue(fill.is_ember({"provider": "openrouter-aa", "model": "meta/muse-ember-1.1-20261208:free"}))
        self.assertTrue(fill.is_ember({"provider": "openrouter-free", "model": MODEL}))
        self.assertFalse(fill.is_ember({"provider": "openrouter-free", "model": "z-ai/glm-5.3:free"}))
        self.assertIsNone(fill.tier({"provider": "openrouter-free", "model": MODEL}, SCORES))

    def test_plan_keeps_its_missing_and_qwen_contract(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, self.REPORTS)
            selected = {s: company(s) for s in [*self.REPORTS, "ZZZ", "AAA"]}
            missing, qwen = fill.plan(selected, output, replace_qwen=True, has_segments=lambda c: c["symbol"] == "ZZZ")
        self.assertEqual([c["symbol"] for c in missing], ["ZZZ", "AAA"])
        self.assertEqual([c["symbol"] for c in qwen], ["QOLD", "QNEW"])

    def test_remaining_and_category_summary(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, self.REPORTS)
            selected = {s: company(s) for s in [*self.REPORTS, "ZZZ"]}
            left = fill.remaining(selected, output, SCORES)
        self.assertEqual(left, {"missing": 1, "qwen": 2, "low-aa": 4, "stale": 6})
        tiers = {"missing": [company("A")], "qwen": [], "low-aa": [company("B"), company("C")], "stale": [company("D")]}
        counts = {kind: dict(written=0, skipped=0, failed=0) for kind in fill.KINDS}
        counts["low-aa"].update(written=1, failed=1)
        text = fill.category_summary(tiers, counts, left)
        self.assertIn("Missing: planned 1 | filled 0 | skipped 0 | failed 0 | still missing 1", text)
        self.assertIn("Qwen: planned 0 | replaced 0 | skipped 0 | failed 0 | still Qwen 2", text)
        self.assertIn("Low AA: planned 2 | replaced 1 | skipped 0 | failed 1 | still low AA 4", text)
        self.assertIn("Stale: planned 1 | replaced 0 | skipped 0 | failed 0 | still stale 6", text)


class SnapshotTests(unittest.TestCase):
    def test_repository_snapshot_is_dated_and_puts_ember_and_hy4_above_the_cut(self):
        as_of, scores = fill.load_aa_snapshot()
        self.assertTrue(pe.date(as_of))
        self.assertGreater(fill.aa_index({"model": MODEL}, scores), fill.LOW_AA_MAX)
        self.assertEqual(fill.aa_index({"model": "hy4"}, scores), 35)
        self.assertEqual(fill.aa_index({"model": "tencent/hy4-preview-free"}, scores), 35)
        self.assertEqual(fill.tier({"provider": "orcarouter-aa", "model": "hy4"}, scores), "stale")
        self.assertEqual(fill.tier({"provider": "gemini-flash", "model": "gemini-3.8-flash"}, scores), "low-aa")
        self.assertEqual(fill.tier({"provider": "gemini-hydrogen", "model": "gemini-4-hydrogen"}, scores), "stale")
        self.assertIsNone(fill.tier({"provider": "openrouter-free", "model": MODEL}, scores))
        source = json.loads(fill.AA_SNAPSHOT.read_text())["source"]
        self.assertIn("Artificial Analysis", source)

    def test_malformed_snapshot_is_rejected(self):
        bad = ({}, {"asOf": "2026-12-15", "source": "x", "scores": {}},
               {"asOf": "someday", "source": "x", "scores": {"a": 1}},
               {"asOf": "2026-12-15", "source": "", "scores": {"a": 1}},
               {"asOf": "2026-12-15", "source": "x", "scores": {"a": "41"}},
               {"asOf": "2026-12-15", "source": "x", "scores": {"a": 101}})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "aa.json"
            for value in bad:
                path.write_text(json.dumps(value))
                with self.assertRaises(pe.Invalid):
                    fill.load_aa_snapshot(path)
            path.write_text("{")
            with self.assertRaises(pe.Invalid):
                fill.load_aa_snapshot(path)
            with self.assertRaises(pe.Invalid):
                fill.load_aa_snapshot(Path(directory) / "missing.json")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.post.return_value = completion()
        self.directory = TemporaryDirectory()
        self.output = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def providers(self, limit=50):
        row = fill.fill_row(limit)
        return pe.Providers(self.session, {"OPENROUTER_API_KEY": KEY}, config=[row],
                            current=lambda: NOW, clock=lambda: 0, sleep=Mock())

    def go(self, chosen, providers, **options):
        with patch.object(pe, "evidence_for", side_effect=lambda c, *a: (dict(c, companyName="Test Inc."), NEWS, SEGMENTS)), \
                redirect_stdout(StringIO()) as log:
            result = fill.run(chosen, self.output, Mock(), Mock(), providers, current=lambda: NOW, **options)
        self.assertNotIn(KEY, log.getvalue())
        return result

    def test_writes_missing_and_replaces_qwen_with_ember(self):
        old = self.output / "QW.json"
        old.write_text(json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b")))
        counts, rows, reason = self.go([("missing", company("NEW")), ("qwen", company("QW"))], self.providers())
        self.assertEqual((counts["missing"]["written"], counts["qwen"]["written"], reason), (1, 1, "list finished"))
        for symbol in ("NEW", "QW"):
            report = json.loads((self.output / (symbol + ".json")).read_text())
            self.assertEqual((report["provider"], report["model"]), ("openrouter-free", MODEL))
        body = self.session.post.call_args.kwargs["json"]
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertTrue(body["provider"]["allow_fallbacks"])
        self.assertTrue(body["provider"]["require_parameters"])
        self.assertEqual(body["max_tokens"], 16384)
        self.assertEqual(body["reasoning"], {"effort": "max", "exclude": True})

    def test_fill_route_uses_the_highest_accepted_output_cap(self):
        row = fill.fill_row(50)
        pe.check_openrouter(row)
        self.assertEqual((row["max_output_tokens"], row["reasoning_effort"]), (16384, "max"))
        self.assertNotIn("reasoning_effort", pe.openrouter_provider())
        self.assertEqual(pe.openrouter_provider()["max_output_tokens"], 8192)
        with self.assertRaises(pe.Invalid):
            pe.check_openrouter(dict(row, max_output_tokens=16385))

    def test_fallback_flag_is_opt_in_and_strictly_boolean(self):
        self.assertNotIn("free_fallbacks", pe.openrouter_provider())
        for bad in (False, 1, "true"):
            with self.assertRaises(pe.Invalid):
                pe.check_openrouter(dict(pe.openrouter_provider(), free_fallbacks=bad))
        pe.check_openrouter(dict(pe.openrouter_provider(), free_fallbacks=True))

    def test_quota_refusal_stops_and_keeps_the_qwen_report(self):
        old = self.output / "QW.json"
        original = json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b"))
        old.write_text(original)
        self.session.post.return_value = response(429)
        counts, rows, reason = self.go([("qwen", company("QW")), ("qwen", company("Q2"))], self.providers())
        self.assertEqual(self.session.post.call_count, 1)
        self.assertEqual(old.read_text(), original)
        self.assertEqual(counts["qwen"]["written"], 0)
        self.assertEqual(len(rows), 1)
        self.assertIn("HTTP 429", reason)

    def test_busy_upstream_with_free_requests_left_waits_and_retries_same_stock(self):
        self.session.post.side_effect = [response(429), response(429), completion()]
        sleep = Mock()
        counts, rows, reason = self.go([("missing", company("A"))], self.providers(),
                                       quota_left=lambda: (40, 50), sleep=sleep)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [60, 120])
        self.assertEqual((counts["missing"]["written"], rows), (1, [("missing", "A", "written", "Report written")]))
        self.assertEqual(reason, "list finished")

    def test_persistent_rate_limit_or_empty_quota_stops_without_more_requests(self):
        self.session.post.return_value = response(429)
        sleep = Mock()
        counts, rows, reason = self.go([("missing", company("A")), ("missing", company("B"))], self.providers(),
                                       quota_left=lambda: (40, 50), sleep=sleep)
        self.assertEqual(sleep.call_count, len(fill.RATE_LIMIT_WAITS))
        self.assertEqual(self.session.post.call_count, len(fill.RATE_LIMIT_WAITS) + 1)
        self.assertEqual([r[1] for r in rows], ["A"])
        self.assertIn("upstream still busy", reason)
        self.session.post.reset_mock()
        sleep.reset_mock()
        counts, rows, reason = self.go([("missing", company("C"))], self.providers(), quota_left=lambda: (0, 50), sleep=sleep)
        self.assertEqual((self.session.post.call_count, sleep.call_count), (1, 0))
        self.assertIn("no free requests left", reason)

    def test_unverified_cost_stops_after_one_request(self):
        self.session.post.return_value = completion(usage={"cost": 0.001})
        counts, rows, reason = self.go([("missing", company("A")), ("missing", company("B"))], self.providers())
        self.assertEqual(self.session.post.call_count, 1)
        self.assertFalse((self.output / "A.json").exists())
        self.assertEqual(rows[0][2:], ("failed", "unverified-free-response"))

    def test_call_cap_is_respected(self):
        counts, rows, reason = self.go([("missing", company(s)) for s in ("A", "B", "C")], self.providers(limit=2))
        self.assertEqual(self.session.post.call_count, 2)
        self.assertEqual(counts["missing"]["written"], 2)

    def test_without_qwen_reports_low_aa_then_stale_fill_the_call_cap(self):
        reports = {
            "LOW2": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt=at("11-02")),
            "LOW1": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt=at("11-01")),
            "OLD": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at("10-01")),
            "HY4": dict(provider="orcarouter-aa", model="hy4", generatedAt=at("12-01")),
            "EMB": dict(provider="openrouter-free", model=MODEL, generatedAt=at("01-01")),
        }
        write_reports(self.output, reports)
        selected = {s: company(s) for s in reports}
        tiers = fill.plan_tiers(selected, self.output, replace_qwen=True, replace_low_aa=True, replace_stale=True,
                                scores=SCORES)
        self.assertEqual(tiers["qwen"], [])
        chosen = [(kind, c) for kind in fill.KINDS for c in tiers[kind]]
        counts, rows, reason = self.go(chosen, self.providers(limit=3))
        self.assertEqual(self.session.post.call_count, 3)
        self.assertEqual([(r[0], r[1], r[2]) for r in rows],
                         [("low-aa", "LOW1", "written"), ("low-aa", "LOW2", "written"), ("stale", "OLD", "written")])
        self.assertEqual({k: v["written"] for k, v in counts.items()}, {"missing": 0, "qwen": 0, "low-aa": 2, "stale": 1})
        self.assertEqual(json.loads((self.output / "HY4.json").read_text())["model"], "hy4")
        left = fill.remaining(selected, self.output, SCORES)
        self.assertEqual(left, {"missing": 0, "qwen": 0, "low-aa": 0, "stale": 1})

    def test_counts_cover_every_kind(self):
        counts, rows, reason = self.go([], self.providers())
        self.assertEqual(set(counts), set(fill.KINDS))

class ReasonTests(unittest.TestCase):
    def test_reason_is_short_and_never_contains_the_key(self):
        session = Mock()
        session.post.return_value = response(429, payload={"error": {"code": 429, "message": "Rate limited upstream " + KEY,
                                                                      "metadata": {"provider_name": "Meta", "raw": "x" * 500}}})
        reason = fill.limit_reason(session, KEY)
        self.assertTrue(reason.startswith("http-429 provider=Meta message=Rate limited upstream [key]"))
        self.assertNotIn(KEY, reason)
        self.assertLessEqual(len(reason), 320)
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        self.assertEqual(body["max_tokens"], 16)

    def test_reason_is_logged_once_per_run(self):
        explain = Mock(return_value="http-429 provider=Meta message=busy")
        session = Mock()
        session.post.return_value = response(429)
        row = dict(pe.openrouter_provider())
        providers = pe.Providers(session, {"OPENROUTER_API_KEY": KEY}, config=[row],
                                 current=lambda: NOW, clock=lambda: 0, sleep=Mock())
        with TemporaryDirectory() as directory, \
                patch.object(pe, "evidence_for", side_effect=lambda c, *a: (dict(c, companyName="T"), NEWS, SEGMENTS)), \
                redirect_stdout(StringIO()) as log:
            fill.run([("missing", company("A"))], Path(directory), Mock(), Mock(), providers, current=lambda: NOW,
                     quota_left=lambda: (40, 50), sleep=Mock(), explain=explain)
        explain.assert_called_once()
        self.assertIn("rate_limit_reason http-429 provider=Meta message=busy", log.getvalue())


class MainTests(unittest.TestCase):
    def test_requires_owner_confirmation_and_key(self):
        for env in ({}, {"EMBER_FILL_CONFIRMED": "1"}, {"OPENROUTER_API_KEY": KEY}):
            with patch.dict(fill.os.environ, env, clear=True), self.assertRaises(pe.Invalid):
                fill.main(["--selector", "x"])

    def test_rejects_call_cap_above_free_daily_limit(self):
        with patch.dict(fill.os.environ, {"EMBER_FILL_CONFIRMED": "1", "OPENROUTER_API_KEY": KEY}, clear=True), \
                self.assertRaises(pe.Invalid):
            fill.main(["--selector", "x", "--max-calls", "51"])

    def test_scheduled_flags_run_tiers_in_order_and_report_each_category(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports(output, {
                "Q": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt=at("12-01")),
                "L": dict(provider="gemini-flash", model="gemini-3.8-flash", generatedAt=at("12-02")),
                "S": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=at("12-03")),
                "E": dict(provider="openrouter-free", model=MODEL, generatedAt=at("01-01")),
            })
            selected = {s: company(s) for s in ("S", "E", "L", "Q", "M")}
            seen = {}

            def fake_run(chosen, *args, **kwargs):
                seen["order"] = [(kind, c["symbol"]) for kind, c in chosen]
                counts = {kind: dict(written=0, skipped=0, failed=0) for kind in fill.KINDS}
                counts["stale"]["written"] = 1
                return counts, [("stale", "S", "written", "Report written")], "list finished"

            summary = Path(directory) / "summary.md"
            gh_output = Path(directory) / "out.txt"
            env = {"EMBER_FILL_CONFIRMED": "1", "OPENROUTER_API_KEY": KEY,
                   "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(gh_output)}
            sec = Mock()
            sec.return_value.segments.return_value = []
            with patch.dict(fill.os.environ, env, clear=True), patch.object(pe, "OUTPUT", output), \
                    patch.object(pe, "select_public", return_value=selected), patch.object(pe, "SecSegments", sec), \
                    patch.object(fill.requests, "Session"), patch.object(fill, "free_requests_left", return_value=(50, 50)), \
                    patch.object(fill, "run", side_effect=fake_run), redirect_stdout(StringIO()) as log:
                fill.main(["--selector", "x", "--replace-qwen", "--replace-low-aa", "--replace-stale"])
            text = summary.read_text()
            self.assertEqual(seen["order"], [("missing", "M"), ("qwen", "Q"), ("low-aa", "L"), ("stale", "S")])
            self.assertIn("plan missing=1 qwen=1 low-aa=1 stale=1", log.getvalue())
            self.assertIn("category_result kind=stale planned=1 replaced=1 skipped=0 failed=0", log.getvalue())
            for line in ("Missing: planned 1 | filled 0", "Qwen: planned 1 | replaced 0", "Low AA: planned 1 | replaced 0",
                         "Stale: planned 1 | replaced 1", "Order: missing, qwen, low-aa, stale"):
                self.assertIn(line, text)
            self.assertIn("publish_reports=true", gh_output.read_text())
            self.assertNotIn(KEY, text + log.getvalue())

    def test_workflow_enables_every_tier_by_default(self):
        path = pe.ROOT / ".github/workflows/conservative-pe-ember-fill.yml"
        text = path.read_text()
        # The verify job has no PyYAML; read each input block from the workflow text.
        for name in ("replace_qwen", "replace_low_aa", "replace_stale"):
            block = re.search(rf"^      {name}:\n((?:        .*\n)+)", text, re.M)
            self.assertIsNotNone(block, name)
            self.assertIn("type: boolean\n", block.group(1))
            self.assertIn("default: true\n", block.group(1))
        for flag in ("--replace-qwen", "--replace-low-aa", "--replace-stale"):
            self.assertIn(flag, text)


if __name__ == "__main__":
    unittest.main()
