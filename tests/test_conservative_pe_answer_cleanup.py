import json
import unittest
from unittest.mock import Mock, patch

from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, m


class AnswerCleanupTest(unittest.TestCase):
    def test_echoed_title_beside_url_and_date_is_dropped_not_rejected(self):
        echoed = dict(ANSWER, news=[dict(NEWS[0], publisher="Example Wire")])
        validated = m.validate_answer(json.dumps(echoed), NEWS, SEGMENTS)
        self.assertEqual([(row["url"], row["date"]) for row in validated["news"]], [(NEWS[0]["url"], NEWS[0]["date"])])
        for bare in ([NEWS[0]["url"]], [{"url": NEWS[0]["url"]}], [{}, {"url": NEWS[0]["url"], "date": NEWS[0]["date"]}]):
            with self.subTest(bare=bare):
                validated = m.validate_answer(json.dumps(dict(ANSWER, news=bare)), NEWS, SEGMENTS)
                self.assertEqual(validated["news"][0]["date"], NEWS[0]["date"])
        for broken, shape in (([{"url": NEWS[0]["url"], "date": 20261125, "secret words": 1}], "dict:date+other+url"),
                              (["https://example.com/absent"], "string"), ([7], "int")):
            with self.subTest(broken=broken), patch("builtins.print") as log, \
                    self.assertRaisesRegex(m.ProviderInvalid, "^validation:citation-schema$"):
                try:
                    m.validate_answer(json.dumps(dict(ANSWER, news=broken)), NEWS, SEGMENTS)
                finally:
                    log.assert_called_once_with(f"citation_schema_shape={shape}", flush=True)

    def test_a_citation_under_another_key_and_a_long_text_are_kept(self):
        renamed = dict(ANSWER, news=[{"link": NEWS[0]["url"], "date": NEWS[0]["date"]}],
                       evidence="第一句。" * 600 + "最後一句沒有句號")
        validated = m.validate_answer(json.dumps(renamed), NEWS, SEGMENTS)
        self.assertEqual([row["url"] for row in validated["news"]], [NEWS[0]["url"]])
        self.assertLessEqual(len(validated["evidence"]), m.TEXT_LIMIT)
        self.assertTrue(validated["evidence"].endswith("。"))
        with patch("builtins.print") as log, self.assertRaisesRegex(m.ProviderInvalid, "^validation:evidence-text$"):
            try:
                m.validate_answer(json.dumps(dict(ANSWER, evidence="見 https://example.com")), NEWS, SEGMENTS)
            finally:
                log.assert_called_once_with("text_shape field=evidence type=str chars=21 link=yes", flush=True)

    def test_extra_keys_are_ignored_and_missing_optional_evidence_is_null(self):
        loose = {key: value for key, value in ANSWER.items() if key != "riskEvidence"} | {"notes": "內部筆記"}
        validated = m.validate_answer(json.dumps(loose), NEWS, SEGMENTS)
        self.assertIsNone(validated["riskEvidence"])
        self.assertNotIn("notes", validated)
        partial = {key: value for key, value in ANSWER.items() if key != "concern"}
        for broken, line, reason in (
                (partial, "schema_shape missing=concern", "missing-field"),
                (dict(ANSWER, segmentEvidence=["a"]), "schema_shape field=segmentEvidence type=list", "schema"),
                ({"concern": "只有一欄"}, None, "schema")):
            with self.subTest(line=line), patch("builtins.print") as log, \
                    self.assertRaisesRegex(m.ProviderInvalid, f"^validation:{reason}$"):
                try:
                    m.validate_answer(json.dumps(broken), NEWS, SEGMENTS)
                finally:
                    log.assert_called_once()
                    if line:
                        log.assert_called_once_with(line, flush=True)

    def test_long_context_routes_get_the_whole_half_year_input(self):
        news = [dict(NEWS[0], url=f"https://news.google.com/rss/articles/{i}", title="Test lawsuit " + "x" * 400)
                for i in range(16)]
        from scripts import conservative_pe_quantitative as quantitative
        evidence = quantitative.EvidenceNews(news, [], window=m.FIRST_LOOKBACK_DAYS)
        small, small_sources, _ = m.build_prompt(PUBLIC, evidence, SEGMENTS)
        for row in (m.aa_orcarouter_provider("deepseek/deepseek-v4.1-flash-1214-free"),
                    m.aa_gemini_provider("gemini-test")):
            with self.subTest(route=row["id"]):
                large, sources, _ = m.build_prompt(PUBLIC, evidence, SEGMENTS, row)
                self.assertEqual(len(sources), 16)
                self.assertLessEqual(len(large.encode("utf-8")), m.LONG_PROMPT_BYTES)
        self.assertLess(len(small_sources), 16)
        self.assertLessEqual(len(small.encode("utf-8")), m.FIRST_PROMPT_BYTES)

    def test_citation_objects_echoed_into_prose_are_removed_for_readers(self):
        for text in ('營收占比 34% [Q1]{"id":"Q1","number":"34%"}；', "營收占比 34% [Q1]（{id:Q1, number:34%}）；",
                     '營收占比 34% [Q1] {"id": "Q1", "number": "34%"}；'):
            with self.subTest(text=text):
                self.assertEqual(m.naturalize_scenario_narrative(text), "營收占比 34% [Q1]；")
        self.assertEqual(m.naturalize_scenario_narrative("集合 {A, B} 保留"), "集合 {A, B} 保留")

    def test_index_wraps_and_personal_finance_explainers_are_noise_but_company_news_is_not(self):
        for title in ("快訊／台股挑戰40K！漲483點至38921點　台積電漲30元",
                      "散戶搶購台積電零股衝241億 杜金龍曝合理價、分批買進區",
                      "圖解》爸爸把台積電股票送給兒子，免繳證交稅還要報贈與稅？"):
            with self.subTest(title=title):
                self.assertIsNotNone(m.news_noise_reason(title))
        for title in ("美國晶片禁令今正式生效！台積電緊急喊停中國16奈米先進製程訂單",
                      "日中韓半導體競爭升溫！台灣不能只靠台積電　完整產業鏈成關鍵"):
            with self.subTest(title=title):
                self.assertIsNone(m.news_noise_reason(title))

    def test_a_filed_stock_asks_the_news_feed_once_more_before_going_on_without_news(self):
        sec = Mock()
        sec.company_name.return_value = "Test Company"
        sec.segments.return_value = dict(SEGMENTS, riskFactors=["Our results could decline."])
        row = {"url": "https://news.google.com/rss/articles/b", "date": "2026-11-26", "title": "Test Company lawsuit"}
        for outcomes, expected in (([m.RssUnavailable("rss-http-503"), [row]], [row]),
                                   ([m.RssUnavailable("rss-http-503"), m.RssUnavailable("rss-http-429")], [])):
            with self.subTest(expected=expected), \
                    patch.object(m, "news_items", side_effect=outcomes) as items, \
                    patch.object(m.time, "sleep") as sleep, \
                    patch("builtins.print") as log:
                _public, news, _segments = m.evidence_for(PUBLIC, Mock(), sec, NOW)
                self.assertEqual(items.call_count, 2)
                sleep.assert_called_once_with(m.RSS_RETRY_WAIT)
                self.assertEqual([dict(item) for item in news if item.get("publisher") != "SEC EDGAR"], expected)
                lines = " ".join(str(call.args[0]) for call in log.call_args_list)
                self.assertIn("news_retry symbol=TEST reason=rss-http-503", lines)
                self.assertEqual("news_unavailable symbol=TEST reason=rss-http-429" in lines, not expected)


if __name__ == "__main__":
    unittest.main()
