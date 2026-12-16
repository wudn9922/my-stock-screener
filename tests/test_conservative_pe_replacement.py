"""Shared replacement policy for every conservative-PE fill route: offline only."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import conservative_pe_replacement as policy

pe = policy.pe
NOW = dt.datetime(2026, 12, 16, tzinfo=dt.timezone.utc)
REPO = policy.load()
BOOK = policy.Book("2026-12-16", REPO.routes, policy.Snapshot("2026-12-16", {
    "meta/muse-ember-1.1:free": 41, "gemini-4-hydrogen": 41, "tencent/hy4-preview-free": 35, "hy4": 35,
    "z-ai/glm-5.3-flash-free": 28, "gemini-3.8-flash": 22, "qwen/qwen3.8-27b": 16, "@cf/qwen/qwen3.8-27b": 18,
}))
EMBER = policy.route(BOOK, "ember")
MODELSCOPE = policy.route(BOOK, "modelscope")


def ago(days):
    return (NOW - dt.timedelta(days=days)).isoformat()


def company(symbol):
    return {"symbol": symbol, "market": "US"}


def write(folder, reports):
    for symbol, report in reports.items():
        (folder / (symbol + ".json")).write_text(report if isinstance(report, str) else json.dumps(report))


REPORTS = {
    "QWEN": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt=ago(5)),        # gap 25 -> 27
    "GLM": dict(provider="openrouter-aa", model="z-ai/glm-5.3-flash:free", generatedAt=ago(30)),  # 13 + 12 = 25
    "HY4": dict(provider="orcarouter-aa", model="tencent/hy4-preview-free", modelEffort="max",
                generatedAt=ago(2)),                                                         # 6 + 0.8
    "HYDOLD": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=ago(30)),  # stale: 12
    "HYDNEW": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=ago(10)),
    "UNKOLD": dict(provider="zro-aa", model="unknown/model", generatedAt=ago(26)),            # stale: 10.4
    "UNKNEW": dict(provider="zro-aa", model="unknown/model", generatedAt=ago(5)),
    "V41MAX": dict(provider="orcarouter-aa", model="deepseek/deepseek-v4.1-flash-free", modelEffort="max",
                   generatedAt=ago(1)),
    "V41BARE": dict(provider="zro-aa", model="deepseek-v4.1-flash", generatedAt=ago(1)),     # effort unknown
    "OWNNEW": dict(provider="openrouter-free", model="meta/muse-ember-1.1-20261208:free", generatedAt=ago(10)),
    "OWNOLD": dict(provider="openrouter-free", model="meta/muse-ember-1.1:free", generatedAt=ago(30)),  # stale: 12
    "FUTURE": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=(NOW + dt.timedelta(days=3)).isoformat()),
    "BROKEN": "{not json",
}


def entry(route_id, **changes):
    row = REPO.routes[route_id]
    return policy.Entry(**{**row.__dict__, **changes})


class ScoreTests(unittest.TestCase):
    def test_route_scores_use_the_level_actually_sent(self):
        self.assertEqual((EMBER.effort, EMBER.score, EMBER.provider), ("max", 41, "openrouter-free"))
        self.assertEqual(policy.route(BOOK, "orca-hy4").score, 35)
        # OrcaRouter and Zro serve version 0910: the 1214 max score (41) never applies to them.
        for v41 in ("orca-v41", "zro-v41"):
            self.assertIsNone(policy.route(BOOK, v41).score, v41)
            self.assertEqual(BOOK.routes[v41].version, "0910", v41)
            self.assertEqual([level.score for level in BOOK.routes[v41].levels], [None, None], v41)
        self.assertIsNone(policy.route(BOOK, "orca-hy4").provider)  # orcarouter-aa is shared by two routes.
        # ModelScope sends no reasoning level: the owner's assumed 40, never the DeepSeek 1214 max score.
        self.assertEqual((MODELSCOPE.effort, MODELSCOPE.score, MODELSCOPE.provider),
                         (policy.UNVERIFIED_EFFORT, 40, "modelscope-native"))
        lower = policy.step_down(BOOK, "ember")
        self.assertEqual((lower.effort, lower.score), ("high", None))
        for fixed in ("gemini-hydrogen", "gemini-flash", "groq-qwen", "cloudflare-qwen", "modelscope"):
            self.assertIsNone(policy.step_down(BOOK, fixed), fixed)
        self.assertIsNone(policy.step_down(BOOK, "ember", 1))

    def test_report_scores_by_model_and_effort_and_aliases_never_overstate_the_gap(self):
        def report(**fields):
            return policy.report_score(BOOK, fields)
        # OrcaRouter / Zro (version 0910) reports are unknown, whatever effort or date suffix.
        for model in ("deepseek/deepseek-v4.1-flash-free", "deepseek-v4.1-flash", "deepseek-v4.1-flash-20261214"):
            for effort in ("max", "high", None):
                self.assertIsNone(report(model=model, modelEffort=effort), (model, effort))
        # ModelScope's own reports resolve to the registry's assumed 40, only with its recorded effort.
        self.assertEqual(report(model="deepseek-ai/DeepSeek-V4.1-Flash-1214", modelEffort=policy.UNVERIFIED_EFFORT), 40)
        self.assertIsNone(report(model="deepseek-ai/DeepSeek-V4.1-Flash-1214", modelEffort="max"))
        self.assertIsNone(report(model="deepseek-ai/DeepSeek-V4.1-Flash-1214"))
        # An unverified provider default never borrows a plain AA score.
        self.assertIsNone(report(model="gemini-4-hydrogen", modelEffort=policy.UNVERIFIED_EFFORT))
        self.assertEqual(report(model="gemini-3.8-flash-20261201", modelEffort="high"), 22)  # snapshot fallback
        self.assertEqual(report(model="qwen/qwen3.8-27b"), 16)  # exact id wins
        self.assertEqual(report(model="other/qwen3.8-27b"), 18)  # alias: the higher score
        self.assertIsNone(report(model=None))


class RankTests(unittest.TestCase):
    def test_rank_by_top_level_score_then_soonest_free_end_then_id(self):
        today = NOW.date()
        names = [e.id for e in policy.rank(BOOK, today)]
        # Ember (free until 2026-12-18) before the open-ended Hydrogen at 41.
        self.assertEqual(names[:4], ["ember", "gemini-hydrogen", "modelscope", "orca-hy4"])
        self.assertEqual(names[-3:], ["orca-v41", "orca-v41-1214", "zro-v41"])  # unknown scores last
        top = (policy.Level("max", 41), policy.Level("high", None))
        routes = dict(REPO.routes, ember=entry("ember", free_until="2026-12-31"),
                      **{"orca-hy4": entry("orca-hy4", levels=top, free_until="2026-12-20")})
        book = policy.Book("x", routes, BOOK.snapshot)
        self.assertEqual([e.id for e in policy.rank(book, today)][:4], ["orca-hy4", "ember", "gemini-hydrogen", "modelscope"])
        # Dropped automatically after its free period.
        self.assertNotIn("orca-hy4", [e.id for e in policy.rank(book, dt.date(2026, 12, 21))])
        self.assertIn("orca-hy4", [e.id for e in policy.rank(book, dt.date(2026, 12, 20))])

    def test_ember_free_until_is_the_last_usable_utc_date(self):
        ember = REPO.routes["ember"]
        self.assertEqual(ember.free_until, "2026-12-18")
        # The 08:10 Taipei (00:10 UTC) runs on 12/17 and 12/18 still run; 12/19 UTC does not.
        for day, usable in ((dt.date(2026, 12, 17), True), (dt.date(2026, 12, 18), True), (dt.date(2026, 12, 19), False)):
            self.assertEqual(policy.available(ember, day), usable, day)
            self.assertEqual("ember" in [e.id for e in policy.rank(REPO, day)], usable, day)


class PlanTests(unittest.TestCase):
    def plan(self, current_route=EMBER, **flags):
        with TemporaryDirectory() as folder:
            output = Path(folder)
            write(output, REPORTS)
            (output / "LINK.json").symlink_to(output / "GLM.json")
            (output / "DANGLING.json").symlink_to(output / "nowhere.json")
            (output / "DIR.json").mkdir()
            selected = {s: company(s) for s in [*REPORTS, "LINK", "DANGLING", "DIR", "MISSB", "MISSA"]}
            chosen = policy.plan(selected, output, current_route, BOOK, NOW,
                                 has_segments=lambda c: c["symbol"] == "MISSB", **flags)
            left = policy.remaining(selected, output, current_route, BOOK, NOW)
        return [(kind, c["symbol"]) for kind, c in chosen], left

    def test_missing_first_then_mixed_score_gap_and_age(self):
        chosen, left = self.plan()
        self.assertEqual(chosen, [
            ("missing", "MISSB"), ("missing", "MISSA"),
            ("lower-score", "QWEN"),    # 25 + 0.4 * 5 = 27
            ("lower-score", "GLM"),     # 13 + 0.4 * 30 = 25
            ("stale", "HYDOLD"),        # 0.4 * 30 = 12, tie with OWNOLD: same age, then symbol
            ("stale", "OWNOLD"),
            ("stale", "UNKOLD"),        # 0.4 * 26 = 10.4
            ("lower-score", "HY4"),     # 6 + 0.4 * 2 = 6.8
        ])
        # Never: equal or higher scores under 25 days, unknown scores under 25 days, ember's own newer
        # report, a future timestamp, unreadable files, symlinks (even dangling) and directories.
        flat = {symbol for _, symbol in chosen}
        for symbol in ("HYDNEW", "UNKNEW", "V41MAX", "V41BARE", "OWNNEW", "FUTURE", "BROKEN", "LINK", "DANGLING", "DIR"):
            self.assertNotIn(symbol, flat)
        self.assertEqual(left, {"missing": 2, "lower-score": 3, "stale": 3})

    def test_each_kind_can_be_turned_off(self):
        lower, _ = self.plan(stale=False)
        self.assertEqual(lower[2:], [("lower-score", "QWEN"), ("lower-score", "GLM"), ("lower-score", "HY4")])
        stale, _ = self.plan(lower=False)
        # GLM is 30 days old, so without the score rule it is still stale.
        self.assertEqual(stale[2:], [("stale", "GLM"), ("stale", "HYDOLD"), ("stale", "OWNOLD"), ("stale", "UNKOLD")])
        none, _ = self.plan(lower=False, stale=False)
        self.assertEqual(none, [("missing", "MISSB"), ("missing", "MISSA")])

    def test_unknown_route_score_only_takes_missing_and_stale(self):
        chosen, _ = self.plan(policy.route(BOOK, "orca-v41"))
        self.assertEqual(chosen[2:], [("stale", "GLM"), ("stale", "HYDOLD"), ("stale", "OWNOLD"), ("stale", "UNKOLD")])

    def test_modelscope_assumed_40_replaces_lower_scores_and_stale_reports(self):
        chosen, _ = self.plan(MODELSCOPE)
        self.assertEqual(chosen[2:], [
            ("lower-score", "QWEN"),    # 24 + 0.4 * 5 = 26
            ("lower-score", "GLM"),     # 12 + 0.4 * 30 = 24
            ("stale", "HYDOLD"), ("stale", "OWNOLD"),  # 41 > 40, but 30 days old: 12
            ("stale", "UNKOLD"),        # 10.4
            ("lower-score", "HY4"),     # 5 + 0.4 * 2 = 5.8
        ])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "MS.json"
            path.write_text(json.dumps(dict(provider="modelscope-native", model="deepseek-ai/DeepSeek-V4.1-Flash-1214",
                                            modelEffort=policy.UNVERIFIED_EFFORT, generatedAt=ago(3))))
            # Ember (41) replaces a newer ModelScope report (40); HY4 (35) does not.
            self.assertEqual(policy.classify(path, EMBER, BOOK, NOW)[0], "lower-score")
            self.assertIsNone(policy.classify(path, policy.route(BOOK, "orca-hy4"), BOOK, NOW))

    def test_a_lower_route_replaces_lower_reports_and_stale_ones_even_if_better(self):
        hy4 = policy.route(BOOK, "orca-hy4")
        chosen, _ = self.plan(hy4)
        self.assertEqual(chosen[2:], [("lower-score", "QWEN"), ("lower-score", "GLM"), ("stale", "HYDOLD"),
                                      ("stale", "OWNOLD"), ("stale", "UNKOLD")])

    def test_own_reports_are_kept_until_stale(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "OWN.json"
            path.write_text(json.dumps(dict(provider="modelscope-native", model="deepseek-ai/DeepSeek-V4.1-Flash-1214",
                                            modelEffort=policy.UNVERIFIED_EFFORT, generatedAt=ago(24))))
            self.assertIsNone(policy.classify(path, MODELSCOPE, BOOK, NOW))
            self.assertEqual(policy.classify(path, MODELSCOPE, BOOK, NOW + dt.timedelta(days=1))[0], "stale")
            # The same model with a lower recorded effort is still the route's own report.
            path.write_text(json.dumps(dict(provider="openrouter-aa", model="meta/muse-ember-1.1:free", modelEffort="low",
                                            generatedAt=ago(3))))
            self.assertIsNone(policy.classify(path, EMBER, BOOK, NOW))

    def test_recheck_requires_the_same_kind(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "A.json"
            self.assertTrue(policy.still("missing", path, EMBER, BOOK, NOW))
            path.write_text(json.dumps(REPORTS["QWEN"]))
            self.assertFalse(policy.still("missing", path, EMBER, BOOK, NOW))
            self.assertTrue(policy.still("lower-score", path, EMBER, BOOK, NOW))
            self.assertFalse(policy.still("stale", path, EMBER, BOOK, NOW))
            # Both lower and stale: still a candidate of whichever kind it was planned as.
            path.write_text(json.dumps(REPORTS["GLM"]))
            self.assertTrue(policy.still("stale", path, EMBER, BOOK, NOW))
            self.assertTrue(policy.still("lower-score", path, EMBER, BOOK, NOW))
            # After a step down to an unscored level a lower-score replacement is no longer justified.
            self.assertFalse(policy.still("lower-score", path, policy.step_down(BOOK, "ember"), BOOK, NOW))
            self.assertTrue(policy.still("stale", path, policy.step_down(BOOK, "ember"), BOOK, NOW))
            path.write_text(json.dumps(REPORTS["HYDNEW"]))  # Another route refreshed it meanwhile.
            self.assertFalse(policy.still("lower-score", path, EMBER, BOOK, NOW))
            path.unlink()
            path.symlink_to(Path(folder) / "elsewhere.json")
            self.assertFalse(policy.still("missing", path, EMBER, BOOK, NOW))

    def test_category_summary_and_policy_line(self):
        chosen = [("missing", company("A")), ("lower-score", company("B")), ("lower-score", company("C"))]
        counts = {kind: dict(written=0, skipped=0, failed=0) for kind in policy.KINDS}
        counts["lower-score"].update(written=1, failed=1)
        text = policy.category_summary(chosen, counts, {"missing": 4, "lower-score": 5, "stale": 6})
        self.assertIn("Missing: planned 1 | filled 0 | skipped 0 | failed 0 | still missing 4", text)
        self.assertIn("Lower score: planned 2 | replaced 1 | skipped 0 | failed 1 | still lower score 5", text)
        self.assertIn("Stale (>= 25 days): planned 0 | replaced 0 | skipped 0 | failed 0 | still stale 6", text)
        line = policy.policy_line(MODELSCOPE, BOOK, lower=True, stale=False)
        self.assertIn("Route score: 40 (deepseek-ai/DeepSeek-V4.1-Flash-1214, effort provider-default-unverified)", line)
        self.assertIn("Route score: unknown", policy.policy_line(policy.route(BOOK, "orca-v41"), BOOK, lower=True, stale=True))
        self.assertIn("stale >= 25 days (off)", line)
        self.assertIn("priority = max(0, route - report score) + 0.4 x age days", line)


class SnapshotTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((policy.STALE_DAYS, policy.AGE_WEIGHT), (25, 0.4))
        self.assertAlmostEqual(policy.STALE_DAYS * policy.AGE_WEIGHT, 10)

    def test_repository_registry_sources_and_routes(self):
        raw = json.loads(policy.REGISTRY.read_text())
        self.assertTrue(pe.date(REPO.as_of))
        self.assertIn("owner", raw["sources"]["deepseek-v4.1-flash-max"])
        self.assertIn("unrated", raw["sources"]["deepseek-v4.1-flash-max"])
        self.assertIn("0910", raw["sources"]["deepseek-v4.1-flash-0910"])
        self.assertIn("owner 2026-12-16", raw["sources"]["deepseek-v4.1-flash-0910"])
        self.assertIn("owner assumption", raw["sources"]["modelscope"])
        self.assertIn("pending programmatic verification", raw["sources"]["modelscope"])
        self.assertIn("owner estimate 2026-12-16", raw["sources"]["ember-free-until"])
        self.assertEqual([(level.effort, level.score) for level in REPO.routes["modelscope"].levels],
                         [(policy.UNVERIFIED_EFFORT, 40)])
        self.assertIsNone(REPO.routes["modelscope"].reasoning_param)
        self.assertEqual(set(REPO.routes), {"gemini-hydrogen", "gemini-flash", "groq-qwen", "cloudflare-qwen", "ember",
                                            "orca-hy4", "orca-v41-1214", "orca-v41", "zro-v41", "modelscope"})
        self.assertTrue(REPO.routes["ember"].time_limited_free)
        # The daily routes are fixed at the effort their provider config sends.
        daily = {row["id"]: row for row in json.loads((pe.ROOT / "config/conservative-pe-providers.json").read_text())}
        for key, row in daily.items():
            route_entry = REPO.routes[key]
            self.assertTrue(route_entry.fixed_level, key)
            self.assertEqual(route_entry.model, row["model"], key)
            self.assertEqual(route_entry.levels[0].effort, (row.get("reasoning_effort") or row["thinking_level"]).lower(), key)
            self.assertEqual((route_entry.daily_cap, route_entry.ledger), (row["daily_limit"], "conservativePeAiBudget"), key)
        self.assertIn("Artificial Analysis", json.loads(policy.SNAPSHOT.read_text())["source"])

    def test_malformed_registry_is_rejected(self):
        raw = json.loads(policy.REGISTRY.read_text())
        good = raw["routes"][4]
        bad_rows = (dict(good, levels=[]), dict(good, levels=[{"effort": "Max", "score": 41}]),
                    dict(good, levels=[{"effort": "max", "score": 141}]), dict(good, fixedLevel=True),
                    dict(good, reasoningParam=None), dict(good, freeUntil="soon"), dict(good, dailyCap=0),
                    dict(good, extra=1), dict(good, version=""), dict(good, version=910), dict(good, levels=[{"effort": "max", "score": 41}, {"effort": "max", "score": None}]))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "routes.json"
            for row in bad_rows:
                path.write_text(json.dumps(dict(raw, routes=[row])))
                with self.assertRaises(pe.Invalid, msg=row):
                    policy.load(path)
            path.write_text(json.dumps(dict(raw, routes=[good, good])))
            with self.assertRaises(pe.Invalid):
                policy.load(path)
            path.write_text(json.dumps(dict(raw, sources={})))
            with self.assertRaises(pe.Invalid):
                policy.load(path)
            path.write_text(json.dumps(dict(raw, routes=[good])))
            self.assertEqual(list(policy.load(path).routes), ["ember"])

    def test_malformed_snapshot_is_rejected(self):
        good = {"asOf": "2026-12-16", "source": "x", "scores": {"a": 1}}
        bad = ({}, dict(good, scores={}), dict(good, asOf="someday"), dict(good, source=""),
               dict(good, scores={"a": "41"}), dict(good, scores={"a": 101}))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "aa.json"
            path.write_text(json.dumps(good))
            self.assertEqual(policy.load_snapshot(path).scores, {"a": 1})
            for value in bad:
                path.write_text(json.dumps(value))
                with self.assertRaises(pe.Invalid, msg=value):
                    policy.load_snapshot(path)
            path.write_text("{")
            with self.assertRaises(pe.Invalid):
                policy.load_snapshot(path)
            with self.assertRaises(pe.Invalid):
                policy.load_snapshot(Path(directory) / "missing.json")

if __name__ == "__main__":
    unittest.main()
