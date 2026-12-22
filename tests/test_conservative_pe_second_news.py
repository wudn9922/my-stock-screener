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
