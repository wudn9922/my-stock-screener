"""A stock's first analysis reads about half a year of evidence; later refreshes read 30 days. No network."""
import datetime as dt
import email.utils
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.sax.saxutils import escape

from scripts import build_conservative_pe as m
from scripts import conservative_pe_sec_releases as releases
from tests.test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS
from tests.test_conservative_pe_sec_releases import ACC, CIK, FOLDER, INDEX, RELEASE

TODAY = NOW.date()


def rss(rows, first=0):
    body = "<rss><channel>"
    for i, (title, day) in enumerate(rows, first):
        stamp = email.utils.format_datetime(dt.datetime.combine(day, dt.time(12), dt.timezone.utc))
        body += (f"<item><title>{escape(title)}</title><link>https://news.google.com/rss/articles/{i}</link>"
                 f"<pubDate>{stamp}</pubDate><source>Publisher</source></item>")
    session = Mock()
    session.get.return_value = Mock(status_code=200, content=(body + "</channel></rss>").encode())
    return session


class NewsWindowTests(unittest.TestCase):
    TOPICS = ("opens a factory in Ohio", "hires a new finance chief", "raises its sales guidance", "doubles its dividend",
              "agrees to a merger", "expands in India", "announces layoffs", "wins a patent case",
              "opens a research lab", "starts a stock buyback", "reports a cloud outage", "signs a defense contract",
              "workers go on strike", "names a new chairman", "moves its listing", "plans a spinoff",
              "buys a chip designer", "adds a board member", "launches a new app", "wins a big airline order")
    ROWS = [(f"Test Inc. {topic} as shares react", TODAY - dt.timedelta(days=days))
            for topic, days in zip(TOPICS, (1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 45, 75, 100, 130, 170, 200, 2, 4, 6, 8),
                                   strict=True)]

    def test_refresh_reads_thirty_days(self):
        session = rss(self.ROWS)
        result = m.news_items(session, "TS", "US", "Test Inc.", TODAY)
        self.assertTrue(all("when:30d" in call.kwargs["params"]["q"] for call in session.get.call_args_list
                            if "google" in call.args[0]))
        self.assertEqual(len(result), 8)
        self.assertTrue(all((TODAY - dt.date.fromisoformat(r["date"])).days <= 30 for r in result))

    def test_first_analysis_reads_half_a_year_with_every_month_before_the_second_item_of_any(self):
        session = rss(self.ROWS)
        result = m.news_items(session, "TS", "US", "Test Inc.", TODAY, days=m.FIRST_LOOKBACK_DAYS)
        queries = [call.kwargs["params"]["q"] for call in session.get.call_args_list if "google" in call.args[0]]
        self.assertEqual(len(queries), 3)  # the general search, the legal search and the rival search
        self.assertTrue(all("when:183d" in q for q in queries), queries)
        self.assertEqual(len(result), m.FIRST_NEWS_LIMIT)
        ages = [(TODAY - dt.date.fromisoformat(r["date"])).days for r in result]
        self.assertEqual(ages[:6], [1, 45, 75, 100, 130, 170])  # newest of each 30-day slice first
        self.assertNotIn(200, ages)


def feeds(general, risk):
    """A session that answers the stock/earnings search and the risk-topic search with different headlines."""
    def answer(url, params, **kwargs):
        if "lawsuit" in params["q"] or "訴訟" in params["q"]:
            return rss(risk, first=100).get.return_value  # the two feeds never share an article link
        return rss(general).get.return_value
    session = Mock()
    session.get.side_effect = answer
    return session


class RiskNewsTests(unittest.TestCase):
    GENERAL = [(f"Test Inc. {topic} as shares react", TODAY - dt.timedelta(days=days)) for topic, days in (
        ("raises its sales guidance", 1), ("doubles its dividend", 2), ("starts a stock buyback", 3),
        ("signs a defense contract", 4), ("opens a factory in Ohio", 5), ("expands in India", 6),
        ("reports quarterly revenue", 7), ("names a new chairman", 8), ("plans a spinoff", 9))]

    def test_lawsuits_and_rivals_come_first_and_survive_trimming(self):
        session = feeds(self.GENERAL, [
            ("Test Inc. settles patient lawsuit for $26 million", TODAY - dt.timedelta(days=20)),
            ("Rival closes the gap on Test Inc.", TODAY - dt.timedelta(days=25)),
            ("Test Inc. hosts an investor day", TODAY - dt.timedelta(days=10)),  # no risk word: left to the general search
        ])
        result = m.news_items(session, "TS", "US", "Test Inc.", TODAY)
        titles = [row["title"] for row in result]
        self.assertEqual(titles[:2], ["Test Inc. settles patient lawsuit for $26 million", "Rival closes the gap on Test Inc."])
        self.assertNotIn("Test Inc. hosts an investor day", titles)
        self.assertEqual(len(result), 8)

    def test_many_lawsuit_headlines_leave_room_for_rivals(self):
        legal = [(f"Test Inc. {what} lawsuit", TODAY - dt.timedelta(days=5 + 20 * i)) for i, what in enumerate((
            "loses a patent", "settles a pension", "faces a privacy", "wins dismissal of a fraud",
            "is hit with an antitrust", "appeals a jury verdict in a product", "answers a shareholder", "settles a wage"))]
        rivals = [("Rival wins market share from Test Inc.", TODAY - dt.timedelta(days=12)),
                  ("Competitor undercuts Test Inc. prices", TODAY - dt.timedelta(days=70))]

        def answer(url, params, **kwargs):
            if "lawsuit" in params["q"]:
                return rss(legal, first=100).get.return_value
            if "competitor" in params["q"]:
                return rss(rivals, first=200).get.return_value
            return rss(self.GENERAL).get.return_value
        session = Mock()
        session.get.side_effect = answer
        result = m.news_items(session, "TS", "US", "Test Inc.", TODAY, days=m.FIRST_LOOKBACK_DAYS)
        titles = [row["title"] for row in result][:m.RISK_LIMIT[m.FIRST_LOOKBACK_DAYS]]
        self.assertIn("Rival wins market share from Test Inc.", titles)
        self.assertIn("Competitor undercuts Test Inc. prices", titles)
        self.assertEqual(sum("lawsuit" in title for title in titles), 6)

    def test_chinese_rival_headline_without_a_finance_word_is_kept(self):
        session = feeds([("台積電11月營收創新高", TODAY - dt.timedelta(days=3))],
                        [("三星2奈米追趕台積電", TODAY - dt.timedelta(days=5)),
                         ("英特爾18A挑戰台積電", TODAY - dt.timedelta(days=9))])
        result = m.news_items(session, "2330.TW", "TW", "台積電", TODAY)
        self.assertEqual([row["title"] for row in result], ["三星2奈米追趕台積電", "英特爾18A挑戰台積電", "台積電11月營收創新高"])

    def test_mainland_share_of_the_same_name_is_not_the_company(self):
        session = feeds([("東洋第三季營收年增8%", TODAY - dt.timedelta(days=3)),
                         ("*ST東洋營收大減 股票停牌", TODAY - dt.timedelta(days=4))], [])
        result = m.news_items(session, "4105.TWO", "TW", "東洋", TODAY)
        self.assertEqual([row["title"] for row in result], ["東洋第三季營收年增8%"])

    def test_risk_search_failure_keeps_the_general_news(self):
        def answer(url, params, **kwargs):
            if "lawsuit" in params["q"]:
                return Mock(status_code=503, content=b"")
            return rss(self.GENERAL[:2]).get.return_value
        session = Mock()
        session.get.side_effect = answer
        self.assertEqual(len(m.news_items(session, "TS", "US", "Test Inc.", TODAY)), 2)

    def test_price_move_headlines_are_noise(self):
        for title in ("台積電跌破2000元 外資賣超", "台積電股價重挫5%", "Test Inc. stock tumbles after the bell"):
            self.assertEqual(m.news_noise_reason(title), "price-move", title)


class ReportWindowTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(TemporaryDirectory()))
        self.answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS), provider="gemini",
                           model="gemini-3.8-flash")

    def test_half_year_until_one_has_been_read_then_thirty_days_and_the_day_is_carried(self):
        path = self.output / "TEST.json"
        self.assertEqual(m.evidence_window(path), m.FIRST_LOOKBACK_DAYS)
        m.write_report(path, PUBLIC, self.answer, NOW - dt.timedelta(days=40))
        self.assertEqual(m.evidence_window(path), m.FIRST_LOOKBACK_DAYS)  # an earlier, 30-day analysis
        m.write_report(path, PUBLIC, self.answer, NOW - dt.timedelta(days=35), window=m.FIRST_LOOKBACK_DAYS)
        first = json.loads(path.read_text())
        self.assertEqual((first["evidenceWindowDays"], first["halfYearReviewedOn"]),
                         (183, (NOW - dt.timedelta(days=35)).date().isoformat()))
        self.assertEqual(m.evidence_window(path), m.REFRESH_DAYS)
        m.write_report(path, PUBLIC, self.answer, NOW, window=m.evidence_window(path))
        later = json.loads(path.read_text())
        self.assertEqual((later["evidenceWindowDays"], later["halfYearReviewedOn"]), (30, first["halfYearReviewedOn"]))

    def test_reports_without_half_year_evidence_are_redone_before_age_refreshes(self):
        selected = {s: dict(PUBLIC, symbol=s) for s in ("NEW", "THIN", "AGED", "DONE")}
        m.write_report(self.output / "THIN.json", selected["THIN"], self.answer, NOW - dt.timedelta(days=2))
        m.write_report(self.output / "AGED.json", selected["AGED"], self.answer, NOW - dt.timedelta(days=40),
                       window=m.FIRST_LOOKBACK_DAYS)
        m.write_report(self.output / "DONE.json", selected["DONE"], self.answer, NOW - dt.timedelta(days=2),
                       window=m.FIRST_LOOKBACK_DAYS)
        plan = m.plan_reports(selected, m.empty_budget(NOW), 30, self.output, NOW)
        self.assertEqual([p["symbol"] for p in plan], ["NEW", "THIN", "AGED"])

    def test_rules_refresh_before_upgrade_and_only_once_when_bank_data_arrives(self):
        selected = {s: dict(PUBLIC, symbol=s, market="US") for s in ("NEW", "WEAK", "OWN", "BANK", "UP", "DONE")}
        state = m.empty_budget(NOW)
        def upgrade(old):
            return 20 if old["symbol"] == "UP" else None

        def plan():
            return [c["symbol"] for c in m.plan_reports(selected, state, 30, self.output, NOW, upgrade=upgrade)]

        for symbol in ("WEAK", "OWN", "UP", "BANK", "DONE"):
            path = self.output / (symbol + ".json")
            m.write_report(path, selected[symbol], self.answer, NOW, window=m.FIRST_LOOKBACK_DAYS)
            old = json.loads(path.read_text())
            if symbol in ("WEAK", "OWN"):
                if symbol == "OWN":
                    old["scenarioRules"] = 1
                else:
                    del old["scenarioRules"]
                old.update(affectedEarningsRatio=.1, quantitativeCitations=[dict(kind="margin-now" if symbol == "OWN" else "earnings-history")])
            if symbol == "BANK":
                old["pendingLossFigures"] = True
            path.write_text(json.dumps(old))
        self.assertEqual(plan(), ["NEW", "WEAK", "OWN", "UP"])
        state["attempted"]["WEAK"] = state["day"]
        with patch.object(releases, "current_lender_figures", return_value=True):
            self.assertEqual(plan(), ["NEW", "BANK", "OWN", "UP"])
            m.write_report(self.output / "BANK.json", selected["BANK"], self.answer, NOW)
            self.assertEqual(plan(), ["NEW", "OWN", "UP"])

    def test_named_stocks_are_redone_first_even_when_recent(self):
        selected = {s: dict(PUBLIC, symbol=s) for s in ("NEW", "DONE", "2330.TW")}
        for symbol in ("DONE", "2330.TW"):
            m.write_report(self.output / (symbol + ".json"), selected[symbol], self.answer,
                           NOW - dt.timedelta(days=2), window=m.FIRST_LOOKBACK_DAYS)
        focus, unknown = m.resolve_focus(m.focus_symbols({"CONSERVATIVE_PE_FOCUS": " 2330, done,nope;x nope"}), selected)
        self.assertEqual((focus, unknown), (["2330.TW", "DONE"], ["NOPE"]))
        plan = m.plan_reports(selected, m.empty_budget(NOW), 2, self.output, NOW, focus=focus)
        self.assertEqual([p["symbol"] for p in plan], ["2330.TW", "DONE"])
        self.assertEqual([p["symbol"] for p in m.plan_reports(selected, m.empty_budget(NOW), 30, self.output, NOW, focus=focus)],
                         ["2330.TW", "DONE"])
        tried = m.empty_budget(NOW)
        tried["attempted"].update({"2330.TW": tried["day"], "NEW": tried["day"]})
        self.assertEqual([p["symbol"] for p in m.plan_reports(selected, tried, 30, self.output, NOW, focus=focus)],
                         ["2330.TW", "DONE"])  # a named stock is redone even after an earlier try today; NEW waits
        self.assertEqual([p["symbol"] for p in m.plan_reports(selected, m.empty_budget(NOW), 30, self.output, NOW)],
                         ["NEW"])

    def test_first_analysis_prompt_has_more_room_and_says_so(self):
        from scripts import conservative_pe_quantitative as quantitative

        news = quantitative.EvidenceNews(NEWS, window=m.FIRST_LOOKBACK_DAYS)
        prompt, bounded, _ = m.build_prompt(PUBLIC, news, SEGMENTS)
        self.assertIn("first analysis", prompt)
        self.assertEqual(bounded.window, m.FIRST_LOOKBACK_DAYS)
        refresh, _, _ = m.build_prompt(PUBLIC, NEWS, SEGMENTS)
        self.assertNotIn("first analysis", refresh)


class SecHistoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.cache, self.reports, self.financials = root / "cache", root / "reports", root / "financials"
        self.reports.mkdir()
        self.financials.mkdir()
        for name in ("ABC", "2330.TW", "DONE"):
            (self.financials / f"{name}.json").write_text("{}")
        (self.reports / "DONE.json").write_text(json.dumps({"halfYearReviewedOn": "2026-12-01"}))
        self.radar = root / "radar.json"
        self.radar.write_text(json.dumps({"events": [], "checkedSymbols": {"ABC": {"cik": CIK},
                                                                           "DONE": {"cik": "0000000001"}}}))

    def submissions(self):
        return {"cik": CIK.lstrip("0"), "filings": {"recent": {
            "form": ["8-K", "8-K", "10-Q", "8-K", "8-K"],
            "accessionNumber": [ACC, "0000796343-26-000100", "0000796343-26-000090",
                                "0000796343-26-000050", "0000796343-25-000010"],
            "filingDate": ["2026-12-09", "2026-09-09", "2026-09-01", "2026-08-01", "2026-03-01"],
            "items": ["2.02,9.01", "2.02,9.01", "", "5.02", "2.02,9.01"]}}}

    def test_named_stocks_wait_first_even_after_a_half_year_analysis(self):
        self.assertEqual(releases.waiting_symbols(self.reports, self.financials, ["DONE", "2330.TW", "ZZZ"]),
                         ["DONE", "ABC"])

    def test_releases_are_looked_up_in_the_order_reports_are_redone(self):
        def report(symbol, written, ratio, reviewed=None):
            (self.financials / f"{symbol}.json").write_text("{}")
            (self.reports / f"{symbol}.json").write_text(json.dumps(
                {"generatedAt": written, "affectedEarningsRatio": ratio} | ({"halfYearReviewedOn": reviewed} if reviewed else {})))
        report("RATIO", "2026-12-01T00:00:00+00:00", .1)
        # Reviewed, but without a ratio and before company figures could be cited: redone first.
        report("BLANK", "2026-12-21T00:00:00+00:00", None, "2026-12-21")
        (self.financials / "ZSEG.json").write_text("{}")
        rows = Mock(rows={"ZSEG": {}})
        with patch.object(m, "SecSegments", return_value=rows):
            self.assertEqual(releases.waiting_symbols(self.reports, self.financials),
                             ["BLANK", "RATIO", "ZSEG", "DONE", "ABC"])

    def test_company_outside_the_radar_is_found_in_the_sec_financials_file(self):
        self.radar.write_text(json.dumps({"events": [], "checkedSymbols": {}}))
        us_sec = self.radar.with_name("us-sec.json")
        us_sec.write_text(json.dumps({"fields": ["symbol", "cik"], "rows": [["ABC", int(CIK)]]}))
        http = Mock(get=Mock(return_value=json.dumps({"cik": CIK, "filings": {"recent": {}}}).encode()))
        releases.fetch(self.cache, self.radar, self.reports, http=http, today=dt.date(2026, 12, 20),
                       financials=self.financials, us_sec=us_sec)
        http.get.assert_called_once_with(f"https://data.sec.gov/submissions/CIK{CIK}.json")
        self.assertTrue(releases.history_read("ABC", self.cache))
        self.assertEqual(releases.sec_ciks(us_sec.with_name("none.json")), {})

    def test_history_is_looked_up_again_when_a_newer_quarter_is_due(self):
        release = dict(accession=ACC, date="2026-10-28", url="https://www.sec.gov" + FOLDER + "abc-ex991.htm", body="x")
        read_on = dt.date(2026, 11, 1)
        self.assertTrue(releases.history_due("ABC", read_on, self.cache))
        releases.keep(self.cache, "ABC", release, read_on, history_read_on=read_on.isoformat())
        self.assertFalse(releases.history_due("ABC", dt.date(2026, 12, 20), self.cache))
        self.assertTrue(releases.history_due("ABC", dt.date(2027, 1, 20), self.cache))
        releases.keep(self.cache, "ABC", None, dt.date(2027, 1, 20), history_read_on="2027-01-20")
        self.assertFalse(releases.history_due("ABC", dt.date(2027, 1, 25), self.cache))

    def test_earnings_filings_are_item_2_02_eight_ks_of_the_half_year(self):
        rows = releases.earnings_filings(self.submissions(), CIK, dt.date(2026, 12, 20))
        self.assertEqual([r["date"] for r in rows], ["2026-12-09", "2026-09-09"])

    def test_waiting_stock_history_is_read_once_and_loaded_for_its_first_analysis(self):
        second = "/Archives/edgar/data/796343/000079634326000100/"
        pages = {"https://data.sec.gov/submissions/CIK" + CIK + ".json": json.dumps(self.submissions()).encode(),
                 "https://www.sec.gov" + FOLDER + ACC + "-index.htm": INDEX.encode(),
                 "https://www.sec.gov" + FOLDER + "abc-ex991.htm": RELEASE.encode(),
                 "https://www.sec.gov" + second + "0000796343-26-000100-index.htm":
                     INDEX.replace(FOLDER, second).encode(),
                 "https://www.sec.gov" + second + "abc-ex991.htm": RELEASE.replace("Dec. 9", "Sep. 9").encode()}
        # DONE (already analysed) is only looked up for its contingencies note; it has no 10-Q in the window.
        pages["https://data.sec.gov/submissions/CIK0000000001.json"] = json.dumps({"cik": "1", "filings": {"recent": {
            "form": [], "accessionNumber": [], "filingDate": [], "primaryDocument": []}}}).encode()
        http = Mock(get=Mock(side_effect=lambda url: pages[url]))
        self.assertEqual(releases.waiting_symbols(self.reports, self.financials), ["DONE", "ABC"])
        kept = releases.fetch(self.cache, self.radar, self.reports, http=http, today=dt.date(2026, 12, 20),
                              financials=self.financials)
        self.assertEqual(kept, (2, 0))
        self.assertTrue(releases.history_read("ABC", self.cache))
        calls = http.get.call_count
        releases.fetch(self.cache, self.radar, self.reports, http=http, today=dt.date(2026, 12, 20),
                       financials=self.financials)
        self.assertEqual(http.get.call_count, calls)
        public = {"symbol": "ABC", "market": "US"}
        found = releases.load(public, dt.date(2026, 12, 20), cache=self.cache, days=183, limit=2)
        self.assertEqual([r["date"] for r in found], ["2026-12-09", "2026-09-09"])
        self.assertEqual(len(releases.load(public, dt.date(2026, 12, 20), cache=self.cache)), 1)


if __name__ == "__main__":
    unittest.main()
