"""Bare headlines get an extract by title, and monthly revenue notices make room for other stories."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts import build_conservative_pe as m

TODAY = m.dt.date(2026, 12, 23)


def row(title, day, url, **extra):
    return dict(url=url, title=title, date=day, **extra)


class ExtractTests(unittest.TestCase):
    def test_same_story_extract_replaces_the_bare_headline_only(self):
        rows = [row("測試法說會下修明年展望", "2026-12-10", "https://news.google.com/rss/articles/1"),
                row("測試11月營收月減4.1%", "2026-12-07", "https://news.google.com/rss/articles/2"),
                row("測試擴廠計畫延後", "2026-11-10", "https://news.google.com/rss/articles/3", snippet="已有摘要")]
        found = {"https://a.example/1": row("測試法說會 下修明年展望", "2026-12-10", "https://a.example/1", snippet="測試預估明年訂單減少"),
                 "https://a.example/9": row("測試董事會通過配息", "2026-12-10", "https://a.example/9", snippet="測試配息")}
        with patch.object(m, "bing_rows", return_value=found) as search:
            result = m.add_extracts(None, rows, True, "測試", "1234", TODAY, 183)
        self.assertEqual(search.call_count, 1)  # neither a notice of one month's figure nor a row that has one
        self.assertEqual(result[0]["snippet"], "測試預估明年訂單減少")
        self.assertEqual(result[0]["url"], "https://a.example/1")
        self.assertNotIn("snippet", result[1])

    def test_monthly_notices_give_way_when_there_is_more_to_read(self):
        notices = {f"https://n.example/{i}": row(f"測試{i}月營收{i}億元", f"2026-{i:02d}-28", f"https://n.example/{i}") for i in range(7, 12)}
        words = ("擴廠", "新產品", "法說會", "展望", "訂單", "董事會", "配息", "併購", "海外布局", "人事", "工廠", "報價", "合作", "投資", "股東會", "回購")
        stories = {f"https://s.example/{i}": row(f"{word}測試{word}{word}", f"2026-{7 + i % 5:02d}-1{i % 10}", f"https://s.example/{i}")
                   for i, word in enumerate(words)}
        with patch.object(m, "bing_rows", return_value={}), patch.object(m, "news_feed", return_value=notices | stories):
            result = m.news_items(SimpleNamespace(), "1234.TW", "TW", "測試", TODAY, days=m.FIRST_LOOKBACK_DAYS)
        kept = [item["title"] for item in result if m.monthly_notice(item)]
        self.assertEqual(len(result), m.FIRST_NEWS_LIMIT)
        self.assertLessEqual(len(kept), 2)
        self.assertTrue(m.monthly_notice(row("【2026/08月營收公告】測試", "2026-09-01", "x")))
        self.assertFalse(m.monthly_notice(row("測試法說會：毛利率下滑", "2026-09-01", "x")))


if __name__ == "__main__":
    unittest.main()
