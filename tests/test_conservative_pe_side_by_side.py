"""The daily run: only models at least as good as DeepSeek 1214, all of them writing at the same time."""
from contextlib import redirect_stdout
import datetime as dt
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as m
from scripts import conservative_pe_aa as aa
from tests.test_conservative_pe_ai import ANSWER, NEWS, PUBLIC, SEGMENTS

NOW = dt.datetime(2026, 12, 30, 9, tzinfo=dt.timezone.utc)
RESULT = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), modelEffort="high")


def route(key, daily=50):
    return dict(id=key, type="openai-compatible", base_url="https://example.invalid", model=key, secret="GROQ_API_KEY",
                daily_limit=daily, min_interval_seconds=1, counts_failed_requests=True)


class SideBySide(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.output = Path(self.folder.name)
        self.state = m.empty_budget(NOW)
        self.published = []
        self.calls = []

    def run_routes(self, scores, symbols, write, *, evidence=None, publish=None, **options):
        providers = m.Providers(Mock(), {"GROQ_API_KEY": "fake"}, state=self.state, config=[route(k) for k in scores],
                                current=lambda: NOW)
        providers.aa_scores = dict(scores)

        def analyze(lane, public, news, segments):
            key, = lane.rows
            if not lane.available():
                raise m.Exhausted()
            with lane.ledger:
                self.state["providers"][key] = self.state["providers"].get(key, 0) + 1
                self.calls.append((key, public["symbol"]))
            write(key, public["symbol"], lane)
            return dict(RESULT, provider=key, model=key)

        self.log = StringIO()
        with (patch.object(m.Providers, "analyze", analyze), redirect_stdout(self.log),
              patch.object(m, "evidence_for", side_effect=evidence or (lambda c, *a, **k: (c, NEWS, SEGMENTS)))):
            return m.refresh_side_by_side([dict(PUBLIC, symbol=s) for s in symbols], self.output, self.state, Mock(), Mock(),
                                          providers, publish or (lambda state: self.published.append(json.dumps(state))),
                                          current=lambda: NOW, **options)

    def writers(self):
        return {p.stem: json.loads(p.read_text())["provider"] for p in self.output.glob("*.json")}

    def test_routes_write_different_stocks_at_the_same_time(self):
        together = threading.Barrier(3, timeout=20)
        counts = self.run_routes({"best": 50., "second": 47., "third": 40.}, ["AAA", "BBB", "CCC"],
                                 lambda *_: together.wait())
        self.assertEqual(sorted(self.writers().values()), ["best", "second", "third"])
        self.assertEqual((counts["attempted"], counts["written"], self.state["used"]), (3, 3, 3))
        self.assertEqual(set(self.state["attempted"]), {"AAA", "BBB", "CCC"})
        self.assertEqual(m.analysis_outcome(counts), "ok")

    def test_every_free_quota_is_used_before_the_run_ends(self):
        limits = {"best": 2, "second": 1, "third": 3}
        symbols = [f"S{chr(65 + i)}" for i in range(10)]
        config = [route(key, limit) for key, limit in limits.items()]
        with patch(f"{__name__}.route", side_effect=lambda key: next(row for row in config if row["id"] == key)):
            counts = self.run_routes({"best": 50., "second": 47., "third": 40.}, symbols, lambda *_: None)
        self.assertEqual(self.state["providers"], limits)
        self.assertEqual({k: v["written"] for k, v in counts["routes"].items()}, limits)
        # Stocks that no route took stay unattempted, for the next run.
        self.assertEqual(set(self.state["attempted"]), set(symbols[:6]))

    def test_a_stock_one_route_cannot_write_goes_first_to_another_route(self):
        failed = threading.Event()

        def write(key, symbol, lane):
            if key == "best" and symbol == "AAA":
                failed.set()
                lane.disabled.add(key)
                raise m.UpstreamFailure(exhausted=True, capacity_only=True)
            if key == "second":
                failed.wait(20)
        counts = self.run_routes({"best": 50., "second": 47.}, ["AAA", "BBB", "CCC"], write)
        self.assertEqual(self.calls.count(("best", "AAA")) + self.calls.count(("second", "AAA")), len(
            [c for c in self.calls if c[1] == "AAA"]))
        self.assertEqual(self.writers(), dict.fromkeys(("AAA", "BBB", "CCC"), "second"))
        self.assertEqual((counts["attempted"], counts["written"], counts["failed"], self.state["used"]), (3, 3, 0, 3))

    def test_a_stock_no_route_can_write_is_counted_once_with_its_real_cause(self):
        for errors, outcome in (
                ({"best": m.UpstreamFailure(capacity_only=True), "second": m.UpstreamFailure(True, capacity_only=True)}, "capacity-only"),
                ({"best": m.UpstreamFailure(capacity_only=True), "second": m.UpstreamFailure(True)}, "failed"),
                ({"best": m.BoundedEvidenceFailure("incomplete:length"), "second": m.Transient("private")}, "failed")):
            with self.subTest(outcome=outcome):
                self.setUp()

                def write(key, symbol, lane, errors=errors):
                    raise errors[key]
                counts = self.run_routes({"best": 50., "second": 47.}, ["AAA"], write)
                self.assertEqual(sorted(self.calls), [("best", "AAA"), ("second", "AAA")])
                self.assertEqual((counts["attempted"], counts["failed"]), (1, 1))
                self.assertEqual(m.analysis_outcome(counts), outcome)
                self.assertNotIn("private", self.log.getvalue())

    def test_a_stock_only_a_busy_route_tried_keeps_its_place_for_the_next_run(self):
        def busy(key, symbol, lane):
            raise m.UpstreamFailure(capacity_only=True)

        def cut(key, symbol, lane):
            raise m.UpstreamFailure()
        for spent, write, kept in ((["best"], busy, True), ([], busy, False), (["best"], cut, False)):
            with self.subTest(spent=spent, kept=kept):
                self.setUp()
                self.state["attempted"]["AAA"] = "2026-12-04"
                self.state["providers"] = dict.fromkeys(spent, 50)
                counts = self.run_routes({"best": 50., "busy": 40.}, ["AAA", "BBB"], write)
                self.assertEqual((counts["attempted"], counts["failed"]), (2, 2))
                day = self.state["day"]
                self.assertEqual(self.state["attempted"], {"AAA": "2026-12-04"} if kept else {"AAA": day, "BBB": day})
                self.assertEqual(json.loads(self.published[-1])["attempted"], self.state["attempted"])

    def test_a_rejected_answer_is_final_and_stops_nothing_else(self):
        def write(key, symbol, lane):
            if symbol == "AAA":
                raise m.ProviderInvalid("invalid-json")
        counts = self.run_routes({"best": 50., "second": 47.}, ["AAA", "BBB", "CCC"], write)
        self.assertEqual(len([c for c in self.calls if c[1] == "AAA"]), 1)
        self.assertEqual((counts["failed"], counts["written"]), (1, 2))

    def test_failures_are_counted_per_route_and_merged_for_the_summary(self):
        providers = m.Providers(Mock(), {"GROQ_API_KEY": "fake"}, config=[route("one"), route("two")])
        one, two = providers.lane("one"), providers.lane("two")
        one.failure("one", "http-500", m.ProviderTransient)
        one.repair_posts += 1
        self.assertEqual((two.failures, providers.failures), ({}, {}))
        two.failure("two", "http-429", m.ProviderTransient)
        providers.merge(one)
        providers.merge(two)
        self.assertEqual(providers.failures, {"one": {"http-500": 1}, "two": {"http-429": 1}})
        self.assertEqual(providers.repair_posts, 1)
        self.assertIs(one.state, providers.state)
        self.assertIs(one.ledger, providers.ledger)

    def test_a_busy_route_rests_and_is_tried_again_in_the_same_run(self):
        clock = [0.]
        providers = m.Providers(Mock(), {"GROQ_API_KEY": "fake"}, config=[route("busy")], clock=lambda: clock[0],
                                deadline=m.DAILY_RUN_SECONDS, sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                                current=lambda: NOW, state=m.empty_budget(NOW))
        lane = providers.lane("busy")
        with redirect_stdout(StringIO()) as log:
            for symbol in ("AAA", "BBB", "CCC"):
                lane.cool_down("busy", symbol)
            self.assertEqual(providers.disabled, set())
            self.assertEqual(lane.available(), [])
            self.assertEqual(lane.available(wait=True), ["busy"])
            self.assertEqual(clock[0], m.BUSY_REST)
            # Still no answer: rest again, and end only after the last rest.
            for index in range(m.BUSY_REST_LIMIT - 1):
                lane.cool_down("busy", f"D{index}")
                self.assertEqual(lane.available(wait=True), ["busy"])
            lane.cool_down("busy", "EEE")
        self.assertEqual(providers.disabled, {"busy"})
        self.assertEqual(log.getvalue().count("provider_rest"), m.BUSY_REST_LIMIT)
        # The wait never crosses the end of the run.
        self.assertLess(clock[0], m.DAILY_RUN_SECONDS)

    def test_a_route_without_a_thread_of_its_own_still_ends_after_three_busy_stocks(self):
        providers = m.Providers(Mock(), {"GROQ_API_KEY": "fake"}, config=[route("busy")])
        for symbol in ("AAA", "BBB", "CCC"):
            providers.cool_down("busy", symbol)
        self.assertEqual(providers.disabled, {"busy"})

    def test_the_daily_run_leaves_the_job_time_to_publish(self):
        workflow = (Path(m.__file__).resolve().parents[1] / ".github/workflows/conservative-pe-ai.yml").read_text()
        refresh = workflow.split("\n  refresh:\n", 1)[1]
        limit = int(refresh.split("timeout-minutes: ", 1)[1].split("\n", 1)[0])
        self.assertLessEqual(m.DAILY_JOB_SECONDS + 15 * 60, limit * 60)
        self.assertLess(m.DAILY_RUN_SECONDS, m.DAILY_JOB_SECONDS)

    def test_evidence_is_read_one_stock_at_a_time(self):
        reading, most = [], []

        def evidence(company, *_, **__):
            reading.append(company["symbol"])
            most.append(len(reading))
            time.sleep(.01)
            reading.pop()
            return company, NEWS, SEGMENTS
        self.run_routes({"a": 50., "b": 47., "c": 40.}, [f"S{chr(65 + i)}" for i in range(6)], lambda *_: None, evidence=evidence)
        self.assertEqual(max(most), 1)

    def test_a_ledger_that_cannot_be_published_ends_the_run(self):
        with self.assertRaises(OSError):
            self.run_routes({"a": 50., "b": 47.}, ["AAA", "BBB", "CCC"], lambda *_: None,
                            publish=Mock(side_effect=OSError("offline")))
        self.assertEqual((self.calls, self.writers()), ([], {}))

    def test_a_news_outage_stops_after_three_stocks_and_leaves_them_for_a_later_run(self):
        counts = self.run_routes({"a": 50., "b": 47.}, [f"S{chr(65 + i)}" for i in range(9)], lambda *_: None,
                                 evidence=Mock(side_effect=m.RssUnavailable("rss-http-503")))
        self.assertLessEqual(counts["attempted"], m.NEWS_OUTAGE_STOP + 1)
        self.assertEqual((self.calls, self.state["attempted"]), ([], {}))
        self.assertEqual(m.analysis_outcome(counts), "news-outage")

    def test_an_upgrade_only_goes_to_a_route_that_reaches_its_score(self):
        counts = self.run_routes({"best": 50., "second": 40.}, ["AAA", "BBB"], lambda *_: None,
                                 aa_thresholds={"AAA": 45., "BBB": 45.})
        self.assertEqual(self.writers(), {"AAA": "best", "BBB": "best"})
        self.assertEqual(counts["aa_upgraded"], 2)

    def test_the_daily_stock_limit_holds_across_routes(self):
        self.state["used"] = m.DAILY_LIMIT - 1
        counts = self.run_routes({"a": 50., "b": 47.}, ["AAA", "BBB", "CCC"], lambda *_: None)
        self.assertEqual((counts["attempted"], self.state["used"]), (1, m.DAILY_LIMIT))

    def test_without_a_route_nothing_is_attempted(self):
        counts = self.run_routes({"a": 50.}, [], lambda *_: None)
        self.assertEqual(counts["attempted"], 0)
        providers = Mock(rows={}, aa_scores={}, ledger=threading.RLock())
        with redirect_stdout(StringIO()):
            counts = m.refresh_side_by_side([PUBLIC], self.output, self.state, Mock(), Mock(), providers, Mock())
        self.assertEqual(m.analysis_outcome(counts), "quota-exhausted")

    def test_log_lines_of_two_threads_stay_whole(self):
        stream = StringIO()
        lines = m.WholeLines(stream)
        ready = threading.Barrier(2, timeout=20)

        def talk(word):
            ready.wait()
            for _ in range(200):
                print(word, word, file=lines, flush=True)
        threads = [threading.Thread(target=talk, args=(word,)) for word in ("aaaa", "bbbb")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(set(stream.getvalue().splitlines()), {"aaaa aaaa", "bbbb bbbb"})


class Floor(unittest.TestCase):
    def rows(self):
        rows = {row["id"]: row for row in m.load_providers()}
        rows[m.ZRO_ROUTE] = m.aa_zro_provider()
        rows[m.ORCA_ROUTE] = m.aa_orcarouter_provider(m.ORCA_1214_FREE_MODEL)
        rows[m.SANDBASE_ROUTE] = m.aa_sandbase_provider(m.SANDBASE_1214_MODEL)
        rows["particle"] = dict(id="particle", type="openai-compatible", model="particle-ai/particle-1:free", reasoning_effort="max")
        return rows

    def ranking(self, deepseek):
        rated = {"gemini-4-hydrogen": 47., "gemini-3.8-flash": 22., aa.ORCA_1214_ID: deepseek}
        ranking = Mock(__bool__=lambda _: True)
        ranking.score.side_effect = lambda model, effort: (
            deepseek if "1214" in model else rated.get(model))
        return ranking

    def test_only_models_at_least_as_good_as_deepseek_1214_stay(self):
        weak = {"groq-qwen", "cloudflare-qwen", "gemini-flash", m.ZRO_ROUTE}
        self.assertEqual(aa.below_floor(self.ranking(40.), self.rows()), weak)
        # The floor follows the index; the owner's place for the self-tested model does not move.
        self.assertEqual(aa.below_floor(self.ranking(48.), self.rows()), weak | {"gemini-hydrogen"})

    def test_without_the_live_index_the_dated_snapshot_decides(self):
        weak = aa.below_floor(aa.Ranking(status="unavailable"), {r["id"]: r for r in m.load_providers()})
        self.assertEqual(weak, {"groq-qwen", "cloudflare-qwen", "gemini-flash"})


if __name__ == "__main__":
    unittest.main(argv=sys.argv)
