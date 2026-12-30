"""Bing's free feed stands in when Google refuses the runner, and adds short extracts. No network."""
import datetime as dt
import email.utils
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote
from xml.sax.saxutils import escape

from scripts import build_conservative_pe as m
from tests.test_conservative_pe_ai import ANSWER, NOW, PUBLIC
from tests.test_conservative_pe_half_year import rss

TODAY = NOW.date()
NAMESPACE = "https://www.bing.com/news/search?format=rss"


def bing(rows):
    body = f'<rss xmlns:News="{NAMESPACE}"><channel>'
    for title, days, url, text in rows:
        stamp = email.utils.format_datetime(dt.datetime.combine(TODAY - dt.timedelta(days=days), dt.time(12), dt.timezone.utc))
        link = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&url=" + quote(url, safe="") + "&c=1"
        body += (f"<item><title>{escape(title)}</title><link>{escape(link)}</link><description>{escape(text)}</description>"
                 f"<pubDate>{stamp}</pubDate><News:Source>Outlet</News:Source></item>")
    return Mock(status_code=200, content=(body + "</channel></rss>").encode())


def session(google, bing_answer):
    def answer(url, params, **kwargs):
        return bing_answer if "bing.com" in url else google
    result = Mock()
    result.get.side_effect = answer
    return result


DOWN = Mock(status_code=503, content=b"")
FINE = ("Test Inc. faces EU antitrust fine over rival drug", 5, "https://news.example.com/a?id=1",
        "<b>Test Inc.</b> may be charged after blocking a competing treatment, a business worth 6% of sales.")


class SecondNewsTests(unittest.TestCase):
    def read(self, google, answer, **kwargs):
        return m.news_items(session(google, answer), "TS", "US", "Test Inc.", TODAY, **kwargs)

    def test_taiwan_meeting_dates_alone_are_not_news(self):
        for name, date in (("合機", "2026-11-19"), ("建碁", "2026-12-18")):
            title = f"{name} {date} 法說會"
            source = session(rss([(title, TODAY)]).get.return_value,
                             bing([(title, 0, "https://news.example.com/date", name + "公告")]))
            self.assertEqual(m.news_items(source, "1234.TW", "TW", name, TODAY), [])

    def test_taiwan_briefing_keeps_latest_extract_without_taking_risk_slots(self):
        def feed(topic, titles):
            return bing([(title, 1, f"https://news.example.com/{topic}/{i}", title)
                         for i, title in enumerate(titles)])

        notices = feed("sales", [f"合機{1 + i % 12}月營收{topic}" for i, topic in enumerate((
            "創歷史新高", "年增一成", "受惠銅價走強", "淡季不淡", "成長動能持續", "回溫", "超越預期", "改寫同期紀錄",
            "出貨暢旺", "基期墊高", "月減兩成", "海外占比大增", "電纜需求旺盛", "新廠貢獻", "外銷轉強", "再攀高峰"))])
        latest = "合機法說會揭露新廠折舊增加"
        calls = bing([("合機法說展望明年訂單", 3, "https://news.example.com/bare", ""),
                      (latest, 20, "https://news.example.com/latest", "合機說明折舊金額"),
                      ("合機法說會分享擴產計畫", 22, "https://news.example.com/older", "合機擴產"),
                      ("建碁法說會客戶延後拉貨", 1, "https://news.example.com/other", "建碁說明")])
        answers = {"合機 財報 營收": notices, "合機 法說會": calls,
                   "合機 訴訟 調查": feed("legal", ["合機專利訴訟判決", "合機污染案遭裁罰"]),
                   "合機 競爭 市占": feed("rivals", ["合機面對海外競爭", "合機電纜市占受挑戰", "合機對手增產"])}
        source = Mock()
        source.get.side_effect = lambda url, params, **kw: answers.get(params["q"], bing([]))
        for days, size in ((30, 8), (m.FIRST_LOOKBACK_DAYS, 16)):
            source.reset_mock()
            news = m.news_items(source, "1234.TW", "TW", "合機", TODAY, days=days)
            self.assertEqual(len(news), size)
            self.assertEqual([row["title"] for row in news if "法說" in row["title"]], [latest])
            self.assertEqual([row["title"] for row in news[:4]],
                             ["合機專利訴訟判決", "合機面對海外競爭", "合機污染案遭裁罰", "合機電纜市占受挑戰"])
            queries = [c.kwargs["params"]["q"] for c in source.get.call_args_list if "bing.com" in c.args[0]]
            self.assertEqual(queries, ["合機 財報 營收", "合機 訴訟 調查", "合機 競爭 市占", "合機 毛利率 衰退", "合機 法說會"])
        public = dict(PUBLIC, market="TW", symbol="1234.TW", companyName="合機")
        self.assertIn("do not turn the briefing into a risk", m.build_prompt(public, news, None)[0])

    def test_a_bare_briefing_does_not_trigger_a_second_request(self):
        source = Mock()
        title = "合機法說會透露客戶延後拉貨"
        call = bing([(title, 1, "https://news.example.com/briefing", "")])
        source.get.side_effect = lambda url, params, **kw: call if params["q"] == "合機 法說會" else bing([])
        row, = m.news_items(source, "1234.TW", "TW", "合機", TODAY)
        self.assertEqual(row["title"], title)
        self.assertEqual(source.get.call_count, 8)  # three Google searches and five Bing searches

    def test_briefing_is_optional_and_never_searched_for_us_stocks(self):
        source = Mock()
        monthly = bing([("合機11月營收創高", 2, "https://news.example.com/sales", "合機營收")])
        source.get.side_effect = lambda url, params, **kw: DOWN if params["q"] == "合機 法說會" else monthly
        news = m.news_items(source, "1234.TW", "TW", "合機", TODAY)
        self.assertEqual([row["title"] for row in news], ["合機11月營收創高"])
        self.assertEqual(source.get.call_count, 8)
        source = session(DOWN, bing([FINE]))
        m.news_items(source, "TS", "US", "Test Inc.", TODAY)
        queries = [c.kwargs["params"]["q"] for c in source.get.call_args_list if "bing.com" in c.args[0]]
        self.assertEqual(queries, ["Test earnings guidance", "Test lawsuit investigation", "Test competition risk", '"Test"'])

    def test_a_google_outage_is_covered_and_links_the_publisher(self):
        row, = self.read(DOWN, bing([FINE]))
        self.assertEqual((row["url"], row["publisher"], row["date"]),
                         ("https://news.example.com/a?id=1", "Outlet", (TODAY - dt.timedelta(days=5)).isoformat()))
        self.assertTrue(row["snippet"].startswith("Test Inc. may be charged"))

    def test_both_feeds_down_or_silent_is_still_an_outage(self):
        for answer in (DOWN, bing([])):
            with self.assertRaises(m.RssUnavailable):
                self.read(DOWN, answer)

    def test_a_second_feed_failure_changes_nothing(self):
        google = rss([("Test Inc. raises its sales guidance", TODAY - dt.timedelta(days=1))]).get.return_value
        self.assertEqual([row["title"] for row in self.read(google, DOWN)], ["Test Inc. raises its sales guidance"])

    def test_the_same_story_keeps_the_copy_with_an_extract(self):
        google = rss([(FINE[0], TODAY - dt.timedelta(days=4))]).get.return_value
        row, = self.read(google, bing([FINE]))
        self.assertIn("snippet", row)

    def test_items_with_an_extract_go_before_newer_bare_titles(self):
        google = rss([(f"Test Inc. {what} lawsuit", TODAY - dt.timedelta(days=1 + i)) for i, what in enumerate(
            ("settles a wage", "loses a patent", "faces a privacy", "appeals an antitrust", "wins a fraud"))]).get.return_value
        self.assertIn("snippet", self.read(google, bing([FINE]))[0])
        self.assertIn("snippet", self.read(google, bing([FINE]), days=m.FIRST_LOOKBACK_DAYS)[0])

    def test_boilerplate_old_foreign_and_unsafe_items_are_dropped(self):
        rows = self.read(DOWN, bing([
            FINE,
            ("Test Inc. cuts guidance", 2, "https://news.example.com/b", "Never miss an update from our site."),
            ("Test Inc. loses a lawsuit", 40, "https://news.example.com/c", "Test Inc. old"),
            ("Other Corp. cuts guidance", 2, "https://news.example.com/d", "Other"),
            ("Test Inc. revenue falls on tariffs", 2, "http://news.example.com/e", "Test Inc. plain http"),
            ("Lost Money on Test Inc. Stock? Law Offices Investigate Fraud", 1, "https://news.example.com/f", "Test Inc. ad")]))
        self.assertEqual({row["url"][-1]: "snippet" in row for row in rows}, {"1": True, "b": False})

    def test_extract_reaches_the_prompt_but_not_the_report(self):
        news = self.read(DOWN, bing([FINE]))
        prompt = m.build_prompt(PUBLIC, news, None)[0]
        self.assertIn("a business worth 6% of sales", prompt)
        self.assertIn("never a quantitativeSource", prompt)
        raw = dict(ANSWER, news=[{"url": news[0]["url"], "date": news[0]["date"]}], segmentEvidence=None,
                   affectedEarningsRatio=None, riskEvidence=None)
        self.assertNotIn("snippet", m.validate_answer(json.dumps(raw), news, None)["news"][0])

    def test_a_tight_prompt_drops_later_extracts_before_headlines(self):
        news = [dict(url=f"https://news.example.com/{i}", date="2026-11-20", title=f"Test Inc. item {i}", snippet="Test Inc. " + "x" * 250)
                for i in range(8)]
        size = len(m.build_prompt(PUBLIC, news, None)[0].encode())
        with patch.object(m, "MAX_PROMPT_BYTES", size - 900):
            kept = json.loads(m.build_prompt(PUBLIC, news, None)[0].rsplit("Input:\n", 1)[1])["news"]
        self.assertEqual(len(kept), 8)
        self.assertEqual(["snippet" in row for row in kept], [True] * 4 + [False] * 4)


if __name__ == "__main__":
    unittest.main()
