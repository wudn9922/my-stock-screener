"""A public news search that gives no answer: nothing is stamped as read, published reports stay, no alert is raised."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts import build_conservative_pe as m
from scripts.conservative_pe_quantitative import EvidenceNews
from tests.test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS

DOWN = "rss-http-503"


class NewsOutageTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(TemporaryDirectory()))
        self.answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="gemini",
                           model="gemini-3.8-flash")

    def sweep(self, symbols, evidence):
        state = m.empty_budget(NOW)
        providers = MagicMock(aa_scores={}, extra_only=False)
        providers.analyze.return_value = self.answer
        with patch.object(m, "evidence_for", side_effect=lambda company, *a, **k: evidence(company)):
            counts = m.refresh_reports([dict(PUBLIC, symbol=s) for s in symbols], self.output, state, Mock(), Mock(),
                                       providers, Mock(), current=lambda: NOW)
        return counts, state, providers

    def test_a_report_written_without_news_is_read_over_half_a_year_again(self):
        path = self.output / "TEST.json"
        m.write_report(path, PUBLIC, self.answer, NOW - dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
        for window in (m.FIRST_LOOKBACK_DAYS, m.REFRESH_DAYS):
            m.write_report(path, PUBLIC, self.answer, NOW, window=window, news_read=False)
            self.assertNotIn("halfYearReviewedOn", json.loads(path.read_text()))
            self.assertEqual(m.evidence_window(path), m.FIRST_LOOKBACK_DAYS)
            self.assertFalse(m.recent(path, NOW, PUBLIC["baseline"]))

    def test_stamps_of_the_december_22_outage_do_not_count(self):
        stamp = {"halfYearReviewedOn": "2026-12-22"}
        self.assertIsNone(m.half_year_reviewed(stamp | {"generatedAt": "2026-12-22T04:02:16.461695+00:00"}))
        self.assertEqual(m.half_year_reviewed(stamp | {"generatedAt": "2026-12-22T15:50:00+00:00"}), dt.date(2026, 12, 22))
        self.assertEqual(m.half_year_reviewed({"halfYearReviewedOn": "2026-12-21"}), dt.date(2026, 12, 21))

    def test_reports_left_blank_before_company_figures_are_redone_once_and_first(self):
        old, new = "2026-12-21T04:00:00+00:00", "2026-12-22T15:50:00+00:00"
        stamp = {"halfYearReviewedOn": "2026-12-21", "affectedEarningsRatio": None}
        self.assertIsNone(m.half_year_reviewed(stamp | {"generatedAt": old}))
        self.assertIsNotNone(m.half_year_reviewed(stamp | {"generatedAt": new}))
        self.assertIsNotNone(m.half_year_reviewed(stamp | {"generatedAt": old, "affectedEarningsRatio": .1}))
        selected = {}
        for symbol, ratio in (("A", .1), ("B", None), ("C", .2), ("D", None)):
            company = selected[symbol] = dict(PUBLIC, symbol=symbol, market="TW")
            m.write_report(self.output / f"{symbol}.json", company, self.answer | {"affectedEarningsRatio": ratio},
                           NOW - dt.timedelta(days=1))
        state = {"used": 0, "attempted": {}, "day": "2026-12-23"}
        self.assertEqual([c["symbol"] for c in m.plan_reports(selected, state, 45, self.output, NOW)], list("BDAC"))

    def test_an_outage_keeps_published_reports_asks_no_model_and_stops_early(self):
        for symbol in "ABCDE":
            m.write_report(self.output / f"{symbol}.json", dict(PUBLIC, symbol=symbol), self.answer,
                           NOW - dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
        before = {path.name: path.read_text() for path in self.output.iterdir()}
        counts, state, providers = self.sweep(
            "ABCDE", lambda company: (company, EvidenceNews([], unavailable=DOWN), SEGMENTS))
        providers.analyze.assert_not_called()
        self.assertEqual({path.name: path.read_text() for path in self.output.iterdir()}, before)
        self.assertEqual((counts["attempted"], counts["news_unavailable"]), (3, dict.fromkeys("ABC", DOWN)))
        self.assertEqual(state["attempted"], {})  # a later sweep of the day may read them
        self.assertEqual(m.analysis_outcome(counts), "news-outage")
        self.assertIn("A: rss-http-503", m.validation_skip_summary(counts))

    def test_a_missing_report_is_written_unstamped_and_one_answer_resets_the_streak(self):
        def evidence(company):
            if company["symbol"] == "C":
                return company, EvidenceNews(NEWS), SEGMENTS
            if company["symbol"] in "AB":
                return company, EvidenceNews([], unavailable=DOWN), SEGMENTS
            raise m.RssUnavailable(DOWN)
        counts, state, _ = self.sweep("ABCDEFG", evidence)
        self.assertEqual((counts["attempted"], counts["written"]), (6, 3))
        stamped = {p.stem for p in self.output.iterdir() if "halfYearReviewedOn" in json.loads(p.read_text())}
        self.assertEqual(stamped, {"C"})
        self.assertEqual(sorted(state["attempted"]), ["A", "B", "C"])

    def test_an_outage_hides_no_other_failure_and_does_not_stay_silent_for_days(self):
        counts = {"attempted": 5, "written": 1, "failed": 3, "capacity_failed": 0, "news_unavailable": dict.fromkeys("ABC", DOWN)}
        self.assertEqual(m.analysis_outcome(counts), "news-outage")
        self.assertEqual(m.analysis_outcome(counts, news_recent=False), "failed")
        self.assertEqual(m.analysis_outcome(counts | {"failed": 4}), "failed")
        self.assertEqual(m.analysis_outcome(counts | {"failed": 4, "capacity_failed": 1}), "news-outage")
        path = self.output / "TEST.json"
        m.write_report(path, PUBLIC, self.answer, NOW - dt.timedelta(days=2))
        self.assertTrue(m.news_read_recently(self.output, NOW))
        self.assertFalse(m.news_read_recently(self.output, NOW + dt.timedelta(days=2)))
        path.write_text(json.dumps(json.loads(path.read_text()) | {"news": []}))
        self.assertFalse(m.news_read_recently(self.output, NOW))


if __name__ == "__main__":
    unittest.main()
