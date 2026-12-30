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


def ago(days):
    return (NOW - dt.timedelta(days=days)).isoformat()


def company(symbol):
    return {"symbol": symbol, "market": "US"}


def write(folder, reports):
    for symbol, report in reports.items():
        (folder / (symbol + ".json")).write_text(report if isinstance(report, str) else json.dumps(report))


REPORTS = {
    "QWEN": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=ago(5)),        # gap 25 -> 27
    "GLM": dict(provider="openrouter-aa", model="z-ai/glm-5.3-flash:free", modelEffort="high", generatedAt=ago(30)),  # 13 + 12 = 25
    "HY4": dict(provider="orcarouter-aa", model="tencent/hy4-preview-free", modelEffort="max",
                generatedAt=ago(2)),                                                         # 6 + 0.8
    "HYDOLD": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=ago(30)),  # stale: 12
    "HYDNEW": dict(provider="gemini-hydrogen", model="gemini-4-hydrogen", generatedAt=ago(10)),
    "UNKOLD": dict(provider="zro-aa", model="unknown/model", generatedAt=ago(26)),            # stale: 10.4
    "UNKNEW": dict(provider="zro-aa", model="unknown/model", generatedAt=ago(5)),
    "V41MAX": dict(provider="orcarouter-aa", model="deepseek/deepseek-v4.1-flash-free", modelEffort="max",
                   generatedAt=ago(1)),
    "V41BARE": dict(provider="zro-aa", model="deepseek-v4.1-flash", generatedAt=ago(1)),     # effort unknown
    "QNOEFFORT": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", generatedAt=ago(5)),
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
        lower = policy.step_down(BOOK, "ember")
        self.assertEqual((lower.effort, lower.score), ("high", None))
        for fixed in ("gemini-hydrogen", "gemini-flash", "groq-qwen", "cloudflare-qwen"):
            self.assertIsNone(policy.step_down(BOOK, fixed), fixed)
        self.assertIsNone(policy.step_down(BOOK, "ember", 1))

    def test_report_scores_by_model_and_effort_and_aliases_never_overstate_the_gap(self):
        def report(**fields):
            return policy.report_score(BOOK, fields)
        # OrcaRouter / Zro (version 0910) reports are unknown, whatever effort or date suffix.
        for model in ("deepseek/deepseek-v4.1-flash-free", "deepseek-v4.1-flash", "deepseek-v4.1-flash-20261214"):
            for effort in ("max", "high", None):
                self.assertIsNone(report(model=model, modelEffort=effort), (model, effort))
        # An unverified provider default never borrows a plain AA score.
        self.assertIsNone(report(model="gemini-4-hydrogen", modelEffort=policy.UNVERIFIED_EFFORT))
        # The current high level cannot borrow Gemini Flash's old low-level snapshot score.
        self.assertIsNone(report(model="gemini-3.8-flash-20261201", modelEffort="high"))
        self.assertEqual(report(model="gemini-3.8-flash-20261201", modelEffort="low"), 22)
        self.assertIsNone(report(model="qwen/qwen3.8-27b"))
        self.assertIsNone(report(model="other/qwen3.8-27b"))
        self.assertEqual(report(model="qwen/qwen3.8-27b", modelEffort="low"), 16)
        self.assertEqual(report(model="other/qwen3.8-27b", modelEffort="medium"), 18)
        self.assertEqual(report(model="z-ai/glm-5.3-flash:free", modelEffort="high"), 28)  # unlisted model
        self.assertIsNone(report(model="z-ai/glm-5.3-flash:free"))  # old effort unknown
        self.assertIsNone(report(model="meta/muse-ember-1.1:free", modelEffort="high"))  # explicit null
        self.assertIsNone(report(model=None))


    def test_pinned_1214_score_and_exact_three_point_gap(self):
        route = policy.route(BOOK, "orca-v41-1214")
        lower = policy.step_down(BOOK, "orca-v41-1214")
        self.assertEqual((route.effort, route.score, lower.effort, lower.score), ("max", 41, "high", None))
        for model in ("deepseek/deepseek-v4.1-flash-1214-free", "deepseek-v4-1-flash-261214"):
            fields = dict(model=model, modelRevision="1214", provider="orcarouter-aa", modelEffort="max")
            self.assertEqual(policy.report_score(BOOK, fields), 41)
            self.assertIsNone(policy.report_score(BOOK, dict(fields, modelEffort="high")))
            self.assertIsNone(policy.report_score(BOOK, dict(fields, modelRevision=None)))
            self.assertIsNone(policy.report_score(BOOK, dict(fields, provider="zro-aa")))
        book = policy.Book(BOOK.as_of, BOOK.routes, policy.Snapshot(BOOK.snapshot.as_of, {"RATE38": 38, "RATE39": 39}))
        with TemporaryDirectory() as directory:
            output = Path(directory)
            for name in ("RATE38", "RATE39"):
                (output / (name + ".json")).write_text(json.dumps(dict(model=name, modelEffort="max", generatedAt=ago(1))))
            selected = {name: company(name) for name in ("RATE38", "RATE39")}
            chosen = policy.plan(selected, output, route, book, NOW, stale=False)
            self.assertEqual([(kind, row["symbol"]) for kind, row in chosen], [("lower-score", "RATE38")])
            self.assertFalse(policy.still("lower-score", output / "RATE38.json", lower, book, NOW))


    def test_1214_registry_score_keeps_receipt_aliases_but_never_borrows_from_a_different_route(self):
        from dataclasses import replace

        route = REPO.routes["orca-v41-1214"]
        report = {"provider": pe.ORCA_ROUTE, "model": pe.ORCA_1214_UPSTREAM_MODEL,
                  "modelRevision": "261214", "modelEffort": "max"}
        self.assertEqual(policy.report_score(REPO, report), 41)
        self.assertIsNone(policy.report_score(REPO, report | {"modelEffort": "high"}))
        self.assertIsNone(policy.report_score(REPO, report | {"modelRevision": "0910"}))
        self.assertIsNone(policy.report_score(REPO, report | {"modelRevision": []}))
        self.assertIsNone(policy.report_score(REPO, report | {"model": "deepseek-v4.1-flash"}))
        misleading = replace(route, id="different-route", levels=(policy.Level("max", 99),))
        book = replace(REPO, routes=REPO.routes | {misleading.id: misleading})
        self.assertEqual(policy.report_score(book, report), 41)
        unconfigured = replace(book, routes={k: v for k, v in book.routes.items() if k != route.id})
        self.assertIsNone(policy.report_score(unconfigured, report))


class RankTests(unittest.TestCase):
    def test_rank_by_top_level_score_then_soonest_free_end_then_id(self):
        today = NOW.date()
        names = [e.id for e in policy.rank(BOOK, today)]
        # Ember (free until 2026-12-18) before the open-ended Hydrogen at 41.
        self.assertEqual(names[:4], ["ember", "gemini-hydrogen", "orca-v41-1214", "orca-hy4"])
        self.assertEqual(names[-3:], ["gemini-flash", "orca-v41", "zro-v41"])  # unknown scores last
        top = (policy.Level("max", 41), policy.Level("high", None))
        routes = dict(REPO.routes, ember=entry("ember", free_until="2026-12-31"),
                      **{"orca-hy4": entry("orca-hy4", levels=top, free_until="2026-12-20")})
        book = policy.Book("x", routes, BOOK.snapshot)
        self.assertEqual([e.id for e in policy.rank(book, today)][:3], ["orca-hy4", "ember", "gemini-hydrogen"])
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
        for symbol in ("HYDNEW", "UNKNEW", "V41MAX", "V41BARE", "QNOEFFORT", "OWNNEW", "FUTURE", "BROKEN", "LINK", "DANGLING", "DIR"):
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

    def test_a_lower_route_replaces_lower_reports_and_stale_ones_even_if_better(self):
        hy4 = policy.route(BOOK, "orca-hy4")
        chosen, _ = self.plan(hy4)
        self.assertEqual(chosen[2:], [("lower-score", "QWEN"), ("lower-score", "GLM"), ("stale", "HYDOLD"),
                                      ("stale", "OWNOLD"), ("stale", "UNKOLD")])

    def test_own_reports_are_kept_until_stale(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "OWN.json"
            path.write_text(json.dumps(dict(provider="openrouter-free", model="meta/muse-ember-1.1:free", modelEffort="max",
                                            generatedAt=ago(24))))
            self.assertIsNone(policy.classify(path, EMBER, BOOK, NOW))
            self.assertEqual(policy.classify(path, EMBER, BOOK, NOW + dt.timedelta(days=1))[0], "stale")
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
        line = policy.policy_line(EMBER, BOOK, lower=True, stale=False)
        self.assertIn("Route score: 41 (meta/muse-ember-1.1:free, effort max)", line)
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
        self.assertIn("owner estimate 2026-12-16", raw["sources"]["ember-free-until"])
        self.assertEqual(set(REPO.routes), {"gemini-hydrogen", "gemini-flash", "groq-qwen", "cloudflare-qwen", "ember",
                                            "orca-hy4", "orca-v41-1214", "orca-v41", "zro-v41"})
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


class ReportChangeTests(unittest.TestCase):
    """Before/after comparison output for every replaced report."""
    PUBLIC = {"symbol": "TEST", "baseline": {"eps": 10.0}}
    OLD = dict(concern="c", evidence="e", affectedEarningsRatio=.2, confidence="medium", provider="groq-qwen",
               model="qwen/qwen3.8-27b", segment={"url": "https://www.sec.gov/Archives/edgar/a.htm"},
               news=[{"url": "https://news.example.com/a", "date": "2026-12-01", "title": "t"},
                     {"url": "https://news.example.com/b", "date": "2026-12-02", "title": "t"}])
    NEW = dict(concern="c", evidence="e", affectedEarningsRatio=None, confidence="low", provider="orcarouter-aa",
               model="deepseek/deepseek-v4.1-flash-1214-free", modelEffort="max", segment=None,
               news=[{"url": "https://news.example.com/b", "date": "2026-12-02", "title": "t"}],
               quantitativeCitations=[{"id": "Q1", "url": "https://mops.twse.com.tw/mops/web/t163sb04"}],
               riskSource={"url": "https://www.sec.gov/Archives/edgar/b.htm"})

    def test_first_write_has_no_change_and_replacement_reports_ratio_confidence_and_sources(self):
        start = len(pe.REPORT_CHANGES)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "TEST.json"
            self.assertIsNone(pe.write_report(path, self.PUBLIC, self.OLD, NOW - dt.timedelta(days=30)))
            self.assertEqual(len(pe.REPORT_CHANGES), start)
            change = pe.write_report(path, self.PUBLIC, self.NEW, NOW)
            self.assertEqual(json.loads(path.read_text())["model"], self.NEW["model"])
        self.assertEqual(pe.REPORT_CHANGES[start:], [change])
        self.assertEqual(change["before"], dict(ratio=.2, confidence="medium", model="qwen/qwen3.8-27b", effort=None,
                                                generatedAt=(NOW - dt.timedelta(days=30)).isoformat(), sources=3))
        self.assertEqual(change["after"], dict(ratio=None, confidence="low", model=self.NEW["model"], effort="max",
                                               generatedAt=NOW.isoformat(), sources=3))
        self.assertEqual(change["added"], ["https://mops.twse.com.tw/mops/web/t163sb04",
                                           "https://www.sec.gov/Archives/edgar/b.htm"])
        self.assertEqual(change["removed"], ["https://news.example.com/a", "https://www.sec.gov/Archives/edgar/a.htm"])
        self.assertEqual(pe.report_change_line(change),
                         "report_change symbol=TEST ratio=0.2000->null confidence=medium->low sources=3->3 added=2 removed=2")
        table = pe.report_change_summary([change])
        self.assertIn("## Replaced reports: before → after (1)", table)
        self.assertIn("| TEST | 0.2000 → null | medium → low | 3 → 3 | 2 | 2 | qwen/qwen3.8-27b → "
                      "deepseek/deepseek-v4.1-flash-1214-free (max) |", table)
        self.assertEqual(pe.report_change_summary([]), "")

    def test_unreadable_prior_file_is_not_reported_as_a_replacement(self):
        start = len(pe.REPORT_CHANGES)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "TEST.json"
            path.write_text("{not json")
            self.assertIsNone(pe.write_report(path, self.PUBLIC, self.NEW, NOW))
            self.assertEqual(json.loads(path.read_text())["confidence"], "low")
        self.assertEqual(len(pe.REPORT_CHANGES), start)


if __name__ == "__main__":
    unittest.main()
