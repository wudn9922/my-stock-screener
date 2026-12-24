"""No network: made-up numbers are labelled fixtures, not issuer observations."""
import csv
import datetime as dt
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as quantitative
from scripts import conservative_pe_tw_mops as mops

NOW = dt.datetime(2026, 12, 18, 10, tzinfo=mops.TAIPEI)
PUBLIC = dict(symbol="2308.TW", market="TW", companyName="測試公司", baseline=dict(
    eps=8, basis="annual", end="2025-12-31", annualEnd="2025-12-31", currency="TWD",
    shareBasis="tw-restated", adrRatio=None))
DOC = "https://doc.twse.com.tw/server-java/t57sb01?step=1&co_id=2308&year=115&mtype=F"
PDF = b"%PDF-1.4 fixture, only Local parsing callback"
META = dict(version=1, symbol="2308.TW", source="official-mops-annual", url=DOC, date="2026-05-10",
            periodEnd="2025-12-31", sha256=sha256(PDF).hexdigest(), riskQuotePermission={
                "basis": "publisher-reviewed-short-quotation", "url": "https://www.twse.com.tw/fixture-permission"})
ANNUAL = """股票代號：2308
民國114年年報
\f風險事項之分析評估
一、重大客戶集中可能增加波動。
二、估計值 2025 年度此處不是可引用的風險
重要契約
\f2025年度 產品別 合併營收占比
甲產品 30.50%
乙產品 69.50%
合計 100%
2025年度 地區別 合併營收占比
台灣 35%
美國 65%
2025年度 主要客戶 合併營收占比
客戶A 23%
2025年度 地區別 合併資產占比
美國 99%
2025 及 2024 年度 產品別 合併營收占比
不合格 99%
2025年度 產品別 合併營收占比
乙產品 68.50%
"""
RISK = "重大客戶集中可能增加波動。"
FIELDS = ["公司代號", "發言日期", "發言時間", "主旨", "說明"]


def daily(path, day="1151217", time="162000"):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(dict(zip(FIELDS, ("2308", day, time, "公司營運重大揭露",
                                         "1.事實發生日：115/12/17\n2.市場訂單減少，公司已調整營運配置。"), strict=True)))
    return path


class TaiwanEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(tmp)
        self.cache = self.root / "cache"
        self.pdf = self.root / "annual.pdf"
        self.pdf.write_bytes(PDF)
        self.meta = self.root / "meta.json"
        self.meta.write_text(json.dumps(META))
        self.rights = self.root / "rights.json"
        self.enterContext(patch.object(mops, "RIGHTS_POLICY", self.rights))
        self.rights.write_text(json.dumps({"version": 1, "riskQuoteGrants": []}))

    def authorize_short_fixture(self):
        self.rights.write_text(json.dumps({"version": 1, "riskQuoteGrants": [
            {"file": DOC, "sha256": META["sha256"], "permission": META["riskQuotePermission"]["url"]}]}))

    def test_annual_cache_once_and_exact_annual_quote(self):
        self.authorize_short_fixture()
        extract = Mock(return_value=ANNUAL)
        self.assertTrue(mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract))
        path = mops.annual_path(self.cache, "2308.TW", dt.date(2025, 12, 31))
        pinned = path.read_bytes()
        self.pdf.unlink()
        self.assertFalse(mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract))
        extract.assert_called_once_with(PDF)
        self.assertEqual(path.read_bytes(), pinned)
        out = mops.load_evidence(PUBLIC, NOW, cache=self.cache)
        self.assertEqual(out.risk[0]["text"], RISK)
        self.assertEqual(out.risk[0]["page"], 2)
        self.assertEqual([(x["kind"], x["number"], x["cap"]) for x in out.facts],
                         [("product", "30.50%", .305), ("geography", "35%", .35),
                          ("geography", "65%", .65), ("customer", "23%", .15)])
        self.assertFalse(mops.load_evidence(PUBLIC | {"symbol": "2308.TWO"}, NOW, cache=self.cache).facts)
        self.rights.write_text("{}")
        self.assertFalse(mops.load_evidence(PUBLIC, NOW, cache=self.cache).risk)

    def test_late_independent_quote_grant_enriches_identical_local_pdf_without_replacement(self):
        first = NOW.date() - dt.timedelta(days=1)
        extract = Mock(return_value=ANNUAL)
        self.assertTrue(mops.ingest_annual(self.cache, self.meta, self.pdf, today=first, extract=extract))
        path = mops.annual_path(self.cache, PUBLIC["symbol"], dt.date(2025, 12, 31))
        original = path.read_bytes()
        self.assertFalse(mops.load_evidence(PUBLIC, NOW, cache=self.cache).risk)
        with self.assertRaisesRegex(ValueError, "independent"):
            mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract, enrich_risk=True, current=NOW)
        self.authorize_short_fixture()
        self.meta.write_text(json.dumps(META | {"date": "2026-05-11"}))
        with self.assertRaisesRegex(ValueError, "identical"):
            mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract, enrich_risk=True, current=NOW)
        self.meta.write_text(json.dumps(META))
        self.pdf.write_bytes(b"%PDF-1.4 different local bytes")
        with self.assertRaisesRegex(ValueError, "digest"):
            mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract, enrich_risk=True, current=NOW)
        extract.assert_called_once_with(PDF)
        self.pdf.write_bytes(PDF)
        self.assertTrue(mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract, enrich_risk=True, current=NOW))
        self.assertEqual(path.read_bytes(), original)
        delta = mops.risk_receipt_path(path)
        pinned = delta.read_bytes()
        self.pdf.unlink()  # A second invocation neither rereads nor reparses an existing add-on.
        self.assertFalse(mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=extract, enrich_risk=True, current=NOW))
        self.assertEqual(extract.call_count, 2)
        self.assertEqual(delta.read_bytes(), pinned)
        self.assertFalse(mops.load_evidence(PUBLIC, NOW - dt.timedelta(days=1), cache=self.cache).risk)
        self.assertFalse(mops.load_evidence(PUBLIC, NOW - dt.timedelta(seconds=1), cache=self.cache).risk)
        self.assertEqual(json.loads(pinned)["observedAt"], NOW.isoformat())
        self.assertEqual(mops.load_evidence(PUBLIC, NOW, cache=self.cache).risk[0]["text"], RISK)
        delta.write_text(pinned.decode().replace(META["sha256"], "9" * 64))
        self.assertFalse(mops.load_evidence(PUBLIC, NOW, cache=self.cache).risk)
        delta.write_bytes(pinned)
        self.rights.write_text(json.dumps({"version": 1, "riskQuoteGrants": []}))
        self.assertFalse(mops.load_evidence(PUBLIC, NOW, cache=self.cache).risk)
        self.assertEqual(path.read_bytes(), original)

    def test_annual_metadata_alone_cannot_approve_prose_and_wrong_period_fails_closed(self):
        record = mops.parse_annual(META, ANNUAL, today=NOW.date())
        self.assertEqual(record["riskFactors"], [])
        self.assertTrue(record["revenue"])
        for patch_ in ({"url": DOC.replace("2308", "2330")}, {"date": "2025-01-01"}, {"date": "2026-12-19"},
                       {"url": DOC.replace("doc.twse.com.tw", "doc.twse.com.tw.bad.example")}):
            with self.subTest(patch_=patch_), self.assertRaises(ValueError):
                mops.parse_annual(META | patch_, ANNUAL, today=NOW.date())
        with self.assertRaises(ValueError):
            mops.parse_annual(META, ANNUAL.replace("股票代號：2308", "股票代號：2330"), today=NOW.date())
        self.assertFalse(mops.load_evidence(PUBLIC, NOW, cache=self.cache).facts)

    def test_true_daily_receipt_keeps_attribution_and_real_stamp_not_report_clock(self):
        feed = daily(self.root / "daily.csv")
        day = dt.date(2026, 12, 17)
        self.assertTrue(mops.ingest_notices(self.cache, "TW", feed, day, source_url=mops.NOTICE_CSV["TW"]))
        self.assertFalse(mops.ingest_notices(self.cache, "TW", feed, day, source_url=mops.NOTICE_CSV["TW"]))
        with self.assertRaises(ValueError):
            mops.ingest_notices(self.cache, "TWO", feed, dt.date(2026, 12, 18), source_url=mops.NOTICE_CSV["TWO"])
        out = mops.load_evidence(PUBLIC, NOW, cache=self.cache)
        self.assertEqual(out.coverage_days, 1)
        self.assertEqual(len(out.notices), 1)
        notice = out.notices[0]
        self.assertEqual((notice["date"], notice["publishedAt"]), ("2026-12-17", "2026-12-17T16:20:00+08:00"))
        self.assertEqual(notice["summary"], "市場訂單減少，公司已調整營運配置。")
        self.assertEqual(notice["license"], "https://data.gov.tw/license")
        self.assertIn("上市公司每日重大訊息", notice["attribution"])
        self.assertEqual(notice["receiptOrigin"], "operator-attested-csv")
        self.assertEqual(mops.load_evidence(PUBLIC, NOW + dt.timedelta(days=89), cache=self.cache).coverage_days, 0)
        earlier = dt.datetime(2026, 12, 17, 8, tzinfo=mops.TAIPEI)
        self.assertFalse(mops.load_evidence(PUBLIC, earlier, cache=self.cache).notices)

    def test_excerpt_keeps_the_substance_of_the_filing_text(self):
        text = ("1.事實發生日:115/12/17\r\n2.公司名稱:測試公司\r\n3.與公司關係(請輸入本公司或子公司):本公司\r\n"
                "4.相互持股比例:不適用\r\n5.發生緣由:(1)主要客戶取消第一季訂單，金額約新台幣3億元。\r\n"
                "6.因應措施:積極開發新客戶。\r\n7.其他應敘明事項:無\r\n"
                "8.發言人:王小明 電話 02-2345-6789\r\n9.詳見 https://example.com\r\n")
        excerpt = mops.notice_excerpt(text)
        self.assertEqual(excerpt, "發生緣由:(1)主要客戶取消第一季訂單，金額約新台幣3億元。\n因應措施:積極開發新客戶。")
        self.assertTrue(mops.valid_excerpt(excerpt))
        long = mops.notice_excerpt("發生緣由:" + "營" * 500 + "\n因應措施:調整。")
        self.assertEqual(len(long), mops.EXCERPT_LIMIT)
        self.assertEqual(mops.notice_excerpt("(一)1.營收減少。"), "營收減少。")
        self.assertFalse(mops.valid_excerpt("電話 02-2345-6789"))

    def test_excerpt_reaches_the_model_but_not_the_report_and_old_receipts_stay_valid(self):
        mops.ingest_notices(self.cache, "TW", daily(self.root / "daily.csv"), dt.date(2026, 12, 17),
                            source_url=mops.NOTICE_CSV["TW"])
        path = self.cache / "daily" / "TW" / "2026-12-17.json"
        stored = json.loads(path.read_text())
        self.assertEqual(stored["rows"][0]["excerpt"], "市場訂單減少，公司已調整營運配置。")
        out = mops.load_evidence(PUBLIC, NOW, cache=self.cache)
        self.assertEqual(out.notices[0]["excerpt"], "市場訂單減少，公司已調整營運配置。")
        receipts = quantitative.EvidenceNews([{"url": "https://example.com/a", "date": "2026-12-17", "title": "台達電新聞"}],
                                                [], announcements=out.notices, announcement_coverage=1)
        prompt, bounded, segments = pe.build_prompt(PUBLIC, receipts, None)
        sent = json.loads(prompt.split(" Input:\n")[1])["officialAnnouncements"][0]
        self.assertEqual(sent["excerpt"], "市場訂單減少，公司已調整營運配置。")
        self.assertNotIn("receiptOrigin", sent)
        response = {"concern": "關注訂單", "evidence": "公告說訂單減少。", "affectedEarningsRatio": None,
                    "confidence": "low", "segmentEvidence": None, "riskEvidence": None,
                    "news": [{"url": "https://example.com/a", "date": "2026-12-17"}], "officialAnnouncements": ["A1"]}
        saved = pe.validate_answer(json.dumps(response), bounded, segments)["officialAnnouncements"][0]
        self.assertEqual(set(saved), {"id", "date", "publishedAt", "title", "summary", "url", "attribution", "license"})
        for row in stored["rows"]:
            del row["excerpt"]
        path.write_text(json.dumps(stored, ensure_ascii=False))
        mops.daily_history.cache_clear()
        old = mops.load_evidence(PUBLIC, NOW, cache=self.cache)
        self.assertEqual((old.coverage_days, old.notices[0]["excerpt"]), (1, ""))

    def test_long_excerpts_shrink_before_announcements_are_dropped(self):
        notices = [mops.official_notice_source("TW") | {
            "date": "2026-12-17", "publishedAt": f"2026-12-17T1{i}:00:00+08:00", "title": f"公告{i}",
            "summary": "", "excerpt": "營" * mops.EXCERPT_LIMIT, "receiptOrigin": "official-api"} for i in range(4)]
        receipts = quantitative.EvidenceNews([{"url": "https://example.com/a", "date": "2026-12-17", "title": "新聞"}],
                                                [], announcements=notices, announcement_coverage=1)
        prompt, bounded, _ = pe.build_prompt(PUBLIC, receipts, None)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        sent = json.loads(prompt.split(" Input:\n")[1])["officialAnnouncements"]
        self.assertGreaterEqual(len(sent), 2)
        self.assertTrue(all(len(row["excerpt"]) <= mops.EXCERPT_LIMIT for row in sent))

    def test_same_shape_csv_requires_market_specific_attestation(self):
        csv_path = daily(self.root / "daily.csv")
        day = dt.date(2026, 12, 17)
        for url in (None, mops.NOTICE_CSV["TWO"], mops.NOTICE_OPEN_API["TW"],
                    mops.NOTICE_CSV["TW"] + "?copy=1", "https://example.net/same.csv"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "attest"):
                mops.ingest_notices(self.cache, "TW", csv_path, day, source_url=url)
        self.assertFalse(self.cache.exists())
        self.assertTrue(mops.ingest_notices(self.cache, "TW", csv_path, day, source_url=mops.NOTICE_CSV["TW"]))

    def test_offline_coverage_distinguishes_licensed_origin_gaps_and_legacy(self):
        end = NOW.date()
        prior = end - dt.timedelta(days=1)
        beginning = end - dt.timedelta(days=mops.TENORS - 1)
        out_of_bounds = beginning - dt.timedelta(days=1)
        manual = daily(self.root / "manual.csv", day=prior.isoformat())
        mops.ingest_notices(self.cache, "TW", manual, prior, source_url=mops.NOTICE_CSV["TW"])
        manual_receipt = self.cache / "daily" / "TW" / f"{prior}.json"
        recorded = manual_receipt.read_bytes()
        legacy = self.cache / "daily" / "TW" / f"{end}.json"
        legacy.write_text(json.dumps(json.loads(recorded) | {"version": 1, "day": end.isoformat()}))
        outside = daily(self.root / "outside.csv", day=out_of_bounds.isoformat())
        mops.ingest_notices(self.cache, "TW", outside, out_of_bounds, source_url=mops.NOTICE_CSV["TW"])
        rows = [{"發言日期": beginning.isoformat(), "發言時間": "163000", "公司代號": "2308",
                 "主旨": "不外傳的測試正文", "說明": "市場訂單減少，公司已調整營運配置。"}]
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.iter_content.return_value = [json.dumps(rows).encode()]
        mops.download_daily_notices(self.cache, "TWO", beginning, get=Mock(return_value=response), today=end)
        with patch.object(mops.requests, "Session", side_effect=AssertionError("network prohibited")):
            audit = mops.notice_coverage(self.cache, end)
        self.assertEqual((audit["calendarDays"], audit["from"], audit["through"]),
                         (mops.TENORS, beginning.isoformat(), end.isoformat()))
        tw, otc = (audit["markets"][key] for key in ("TW", "TWO"))
        self.assertEqual(tw["operatorAttestedCsvDates"], [prior.isoformat()])
        self.assertEqual(tw["officialApiDates"], [])
        self.assertEqual(tw["unverifiedDates"], [end.isoformat()])
        self.assertEqual(len(tw["missingDates"]), mops.TENORS - 2)
        self.assertEqual(otc["officialApiDates"], [beginning.isoformat()])
        self.assertEqual(otc["operatorAttestedCsvDates"], [])
        self.assertEqual(len(otc["missingDates"]), mops.TENORS - 1)
        self.assertNotIn("不外傳", json.dumps(audit, ensure_ascii=False))
        self.assertEqual(manual_receipt.read_bytes(), recorded)
        self.assertTrue(legacy.exists())

    def test_one_known_period_accepts_amount_plus_share_but_not_two_years(self):
        annual_text = ANNUAL.split("\f風險")[0] + """\f2025年度 產品別 合併營收占比
項目 金額 比重
產品甲 1,234,567 32.7%
產品乙 2,540,285 67.3%
合計 3,774,852 100%
2025年度 地區別 合併營收占比
項目 2024年度 金額 比重 2025年度 金額 比重
美國 1,200 12% 4,500 45%
"""
        out = mops.parse_annual(META, annual_text, today=NOW.date())
        self.assertEqual([row["number"] for row in out["revenue"]], ["32.7%", "67.3%"])

    def test_single_daily_fetch_checks_exact_url_venue_body_and_no_retry(self):
        rows = [{"出表日期": "1151218", "發言日期": "1151217", "發言時間": "65326",
                 "公司代號": "2308", "主旨 ": "公司營運重大揭露", "說明": "市場訂單減少，公司已調整營運配置。"}]
        day = dt.date(2026, 12, 17)
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.headers = {"Content-Type": "application/json; charset=utf-8"}
        response.iter_content.return_value = [json.dumps(rows).encode()]
        request = Mock(return_value=response)
        self.assertTrue(mops.download_daily_notices(self.cache, "TWO", day, get=request, today=NOW.date()))
        request.assert_called_once_with("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O", stream=True,
                                        timeout=(5, 30), allow_redirects=False)
        self.assertFalse(mops.download_daily_notices(self.cache, "TWO", day, get=request, today=NOW.date()))
        self.assertEqual(request.call_count, 1)
        self.assertEqual(mops.load_evidence(PUBLIC, NOW, cache=self.cache).coverage_days, 0)
        out = mops.load_evidence(PUBLIC | {"symbol": "2308.TWO"}, NOW, cache=self.cache)
        self.assertEqual(out.notices[0]["publishedAt"], "2026-12-17T06:53:26+08:00")
        self.assertEqual(out.notices[0]["receiptOrigin"], "official-api")
        invalid = self.cache / "daily" / "TWO" / f"{day}.json"
        invalid.write_text(invalid.read_text().replace("2308.TWO", "2308.TW"))
        mops.daily_history.cache_clear()
        self.assertEqual(mops.load_evidence(PUBLIC | {"symbol": "2308.TWO"}, NOW, cache=self.cache).coverage_days, 0)
        response.status_code = 302
        with self.assertRaisesRegex(ValueError, "302"):
            mops.download_daily_notices(self.cache, "TW", day, get=request, today=NOW.date())
        self.assertFalse((self.cache / "daily" / "TW").exists())
        self.assertEqual(request.call_count, 2)
        response.status_code = 200
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            mops.download_daily_notices(self.cache, "TW", NOW.date(), get=request, today=NOW.date())
        self.assertEqual(request.call_count, 3)

    def test_latest_list_is_kept_under_its_own_day_and_today_only_late(self):
        rows = [{"出表日期": "1151218", "發言日期": "1151218", "發言時間": "163000",
                 "公司代號": "2308", "主旨 ": "公司營運重大揭露", "說明": "5.發生緣由:市場訂單減少。"}]
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.iter_content.return_value = [json.dumps(rows).encode()]
        request = Mock(return_value=response)
        afternoon = dt.datetime(2026, 12, 18, 11, 17, tzinfo=mops.TAIPEI)
        self.assertIsNone(mops.download_latest_notices(self.cache, "TW", get=request, now=afternoon))
        self.assertFalse((self.cache / "daily").exists())
        late = afternoon.replace(hour=23, minute=43)
        self.assertTrue(mops.download_latest_notices(self.cache, "TW", get=request, now=late))
        self.assertFalse(mops.download_latest_notices(self.cache, "TW", get=request, now=late))
        stored = json.loads((self.cache / "daily" / "TW" / "2026-12-18.json").read_text())
        self.assertEqual(stored["rows"][0]["excerpt"], "發生緣由:市場訂單減少。")
        # Friday's list read on Saturday morning is a finished day.
        self.assertTrue(mops.download_latest_notices(self.cache, "TWO", get=request,
                                                     now=afternoon + dt.timedelta(days=1)))
        # Late announcements of the evening before belong to their own day; today's wait for the late read.
        response.iter_content.return_value = [json.dumps([rows[0] | {"發言日期": "1151221"}, rows[0] | {"發言日期": "1151220"}]).encode()]
        monday = dt.datetime(2026, 12, 21, 11, 17, tzinfo=mops.TAIPEI)
        self.assertTrue(mops.download_latest_notices(self.cache, "TW", get=request, now=monday))
        self.assertTrue((self.cache / "daily" / "TW" / "2026-12-20.json").exists())
        self.assertFalse((self.cache / "daily" / "TW" / "2026-12-21.json").exists())
        self.assertTrue(mops.download_latest_notices(self.cache, "TW", get=request, now=monday.replace(hour=23)))
        self.assertFalse(mops.download_latest_notices(self.cache, "TW", get=request, now=monday.replace(hour=23)))
        response.iter_content.return_value = [json.dumps([rows[0] | {"發言日期": ""}]).encode()]
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            mops.download_latest_notices(self.cache, "TW", get=request, now=monday)

    def test_tpex_list_names_the_company_code_in_english(self):
        row = {"Date": "1151218", "發言日期": "1151217", "發言時間": "163000", "SecuritiesCompanyCode": "6138",
               "CompanyName": "測試", "主旨": "公司營運重大揭露", "說明": "5.發生緣由:市場訂單減少。"}
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.iter_content.return_value = [json.dumps([row]).encode()]
        now = dt.datetime(2026, 12, 18, 11, 17, tzinfo=mops.TAIPEI)
        slow = Mock(side_effect=[mops.requests.ReadTimeout("slow"), response])  # one slow answer is asked again
        self.assertTrue(mops.download_latest_notices(self.cache, "TWO", get=slow, now=now))
        self.assertEqual(slow.call_count, 2)
        stored = json.loads((self.cache / "daily" / "TWO" / "2026-12-17.json").read_text())
        self.assertEqual(stored["rows"][0]["symbol"], "6138.TWO")
        response.iter_content.return_value = [json.dumps([{"Code": "6138", "Subject": "x"}]).encode()]
        with self.assertRaisesRegex(ValueError, "has Code|Subject") as caught:
            mops.download_latest_notices(self.cache, "TWO", get=Mock(return_value=response), now=now)
        self.assertRegex(str(caught.exception), mops.SAFE_REASON)

    def test_no_rss_required_exact_official_quotes_retained_numeric_admission_still_bounded(self):
        self.authorize_short_fixture()
        mops.ingest_annual(self.cache, self.meta, self.pdf, today=NOW.date(), extract=lambda _: ANNUAL)
        mops.ingest_notices(self.cache, "TW", daily(self.root / "daily.csv"), dt.date(2026, 12, 17),
                            source_url=mops.NOTICE_CSV["TW"])
        sec = Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        sec.segments.return_value = None
        original = mops.load_evidence
        with patch.object(mops, "load_evidence", side_effect=lambda p, c, **k: original(p, c, cache=self.cache, **k)), \
             patch.object(pe, "news_items", side_effect=pe.RssUnavailable("rss-http-503")), \
             patch("scripts.conservative_pe_quantitative.own_size_receipts", return_value=[]), \
             patch("scripts.conservative_pe_quantitative.earnings_history_receipts", return_value=[]):
            public, receipts, segments = pe.evidence_for(PUBLIC, Mock(), sec, NOW)
        self.assertIsNone(segments)
        prompt, bounded, segments = pe.build_prompt(public, receipts, segments)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        self.assertEqual(json.loads(prompt.split(" Input:\n")[1])["officialAnnouncementReceiptDays"], 1)
        self.assertIn(RISK, prompt)
        cited = bounded.quantitative[0]
        response = {"concern": "關注營運波動", "evidence": f"引用 [{cited['id']}] 的 {cited['number']}，假設訂單減少。",
                    "affectedEarningsRatio": .35, "confidence": "high", "segmentEvidence": None,
                    "riskEvidence": RISK, "news": [], "officialAnnouncements": ["A1"],
                    "quantitativeEvidence": [{"id": cited["id"], "number": cited["number"]}]}
        value = pe.validate_answer(json.dumps(response), bounded, segments)
        self.assertIsNone(value["affectedEarningsRatio"])
        self.assertEqual(value["riskSource"]["url"], DOC)
        self.assertEqual(value["officialAnnouncements"][0]["date"], "2026-12-17")
        self.assertEqual(value["confidence"], "low")
        quote = self.root / "report.json"
        pe.write_report(quote, PUBLIC, value, NOW)
        self.assertIsNone(json.loads(quote.read_text())["scenarioEps"])
        for bad, error in (({"riskEvidence": RISK[:-1]}, "risk-not-in-input"),
                           ({"officialAnnouncements": ["A2"]}, "official-announcement-not-in-input")):
            with self.assertRaisesRegex(pe.ProviderInvalid, error):
                pe.validate_answer(json.dumps(response | bad), bounded, segments)
        # The annual 30.50% product share is filing-only: at most half of it.
        over_half = pe.validate_answer(json.dumps(response | {"affectedEarningsRatio": .2}), bounded, segments)
        self.assertIsNone(over_half["affectedEarningsRatio"])
        valid = pe.validate_answer(json.dumps(response | {"affectedEarningsRatio": .15}), bounded, segments)
        self.assertEqual(valid["affectedEarningsRatio"], .15)
        self.assertEqual(valid["confidence"], "low")


if __name__ == "__main__":
    unittest.main()
