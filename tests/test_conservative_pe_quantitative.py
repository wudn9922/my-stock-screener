"""Offline public inputs and writer contract; no model/RSS/issuer connections."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe, conservative_pe_quantitative as q
from test_conservative_pe_ai import BASELINE, NEWS, PUBLIC, model_answer


NOW = datetime(2026, 12, 17, 18, 30, tzinfo=timezone.utc)
HEADLINE = NEWS[0] | {"date": "2026-12-15", "title": "TEST reported a revenue change of 12%"}
TSMC = PUBLIC | {"symbol": "2330.TW", "market": "TW", "companyName": "台積電",
                 "baseline": BASELINE | {"currency": "TWD", "shareBasis": "tw-restated"}}
DELTA = TSMC | {"symbol": "2308.TW", "companyName": "台達電"}


def response_for(ratio, number=None, *, news=(), source="Q1", evidence=None):
    return json.dumps(dict(concern="風險說明仍保留", affectedEarningsRatio=ratio, confidence="high",
                           evidence=evidence if evidence is not None else f"假設縮減規模；引用 [{source}] 的 {number}。",
                           news=[{"url": row["url"], "date": row["date"]} for row in news],
                           segmentEvidence=None, riskEvidence=None,
                           quantitativeEvidence=[] if number is None else [{"id": source, "number": number}]))


class QuantitativeReports(unittest.TestCase):
    def validate(self, public, facts, ratio, number, *, news=(), **details):
        prompt, actual, included = pe.build_prompt(public, q.EvidenceNews(news, facts), None)
        return pe.validate_answer(response_for(ratio, number, news=news, **details), actual, included), prompt

    def test_verified_taiwan_exact_issuer_releases_carry_terms_and_publication_dates(self):
        tsmc = q.curated_issuer_receipts(TSMC, NOW.date())
        delta = q.curated_issuer_receipts(DELTA, NOW.date())
        self.assertEqual([(row["number"], row["cap"], row["date"]) for row in tsmc],
                         [("19%", .15, "2026-04-16"), ("17%", .15, "2026-04-16")])
        self.assertEqual([(row["number"], row["cap"], row["date"], row["period"]) for row in delta],
                         [("34%", .34, "2026-12-09", "2026-11"), ("53%", .53, "2026-12-09", "2026-11")])
        self.assertFalse(q.curated_issuer_receipts(DELTA, date(2026, 12, 8)))
        self.assertFalse(q.curated_issuer_receipts(DELTA, date(2027, 3, 1)))
        self.assertFalse(q.curated_issuer_receipts(TSMC | {"symbol": "2330.TWO"}, NOW.date()))
        self.assertFalse(q.curated_issuer_receipts(TSMC | {"market": "US"}, NOW.date()))
        # Delta FY2025 audited note 21, PDF page 77, in NT$1,000. These
        # exact figures are a reference calculation, not a released-today
        # input: Feb 25 is authorization, not a verified PDF publication day.
        numerator, denominator = 181_995_608, 554_885_168
        self.assertAlmostEqual(numerator / denominator, .327988, places=6)
        self.assertTrue(all(row["period"] != "2025-12-31" for row in delta))

    def test_only_headline_date_ids_and_synthetic_quantitative_citations_do_not_release_ratio(self):
        for number in ("12%", "2026", "2330", None):
            with self.subTest(number=number):
                result, _ = self.validate(PUBLIC, [], .9, number, news=[HEADLINE])
                self.assertEqual((result["affectedEarningsRatio"], result["confidence"]), (None, "low"))
                self.assertEqual(result["concern"], "風險說明仍保留")
                self.assertEqual(result["quantitativeCitations"], [])

    def test_customer_cap_and_product_cap_preserve_only_valid_estimates(self):
        # Without corroborating adverse evidence each exposure allows at most
        # half its disclosed share (FILING_ONLY_MAX_SHARE), within the kind cap.
        for company, literal, good, bad in ((TSMC, "19%", .095, .095001), (DELTA, "34%", .17, .170001)):
            with self.subTest(symbol=company["symbol"]):
                facts = q.curated_issuer_receipts(company, NOW.date())
                score, _ = self.validate(company, facts, good, literal)
                self.assertEqual(score["affectedEarningsRatio"], good)
                self.assertEqual(score["confidence"], "low")
                too_high, _ = self.validate(company, facts, bad, literal)
                self.assertIsNone(too_high["affectedEarningsRatio"])
                self.assertEqual(too_high["concern"], score["concern"])
                self.assertEqual(too_high["quantitativeCitations"], score["quantitativeCitations"])
                invented, _ = self.validate(company, facts, .03, "4%", news=[HEADLINE], evidence="假設是 34% [Q1]")
                self.assertEqual((invented["affectedEarningsRatio"], invented["quantitativeCitations"]), (None, []))
                mismatched, _ = self.validate(company, facts, .03, literal, news=[HEADLINE], source="Q2")
                self.assertIsNone(mismatched["affectedEarningsRatio"])
                missing, _ = self.validate(company, facts, .03, literal, news=[HEADLINE], evidence="假設但沒有括號或原數")
                self.assertIsNone(missing["affectedEarningsRatio"])

    def test_filing_only_half_cap_covers_every_exposure_kind(self):
        def row(kind, number, cap, **extra):
            return q.source_row(kind, "official-mops-annual", "https://doc.twse.com.tw/server-java/t57sb01?co_id=2308",
                                "2026-03-31", f"占比 {number}", number, cap, period="2025-12-31") | extra
        product, region, customer = row("product", "60%", .60), row("geography", "40%", .40), row("customer", "40%", .15)
        self.assertEqual(q.supported_cap(None, [product]), .30)
        self.assertEqual(q.supported_cap(None, [region]), .20)
        # Half the disclosed 40% is 20%, still within the 15% customer cap.
        self.assertEqual(q.supported_cap(None, [customer]), .15)
        self.assertEqual(q.supported_cap(None, [row("customer", "19%", .15)]), .095)
        self.assertEqual(q.supported_cap(None, []), 0.0)
        proxy = q.source_row("revenue-proxy", "official-monthly", "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
                             "2026-12-10", "x", "940", .06, period="2026-11")
        # An official adverse measurement corroborates; the lowest cited cap still binds.
        self.assertEqual(q.supported_cap(None, [product, proxy]), .06)
        self.assertTrue(q.corroborated([product, proxy]))
        self.assertFalse(q.corroborated([product, proxy | {"url": "https://example.com/monthly"}]))
        segment = {"url": "https://www.sec.gov/Archives/edgar/data/1/a.htm", "maxRatio": .4}
        self.assertEqual(q.supported_cap(segment, []), .2)
        self.assertEqual(q.supported_segment_cap(segment, []), .2)
        self.assertEqual(q.supported_cap(segment, [proxy]), .06)

    def test_non_null_ratio_requires_a_cited_source(self):
        facts = q.curated_issuer_receipts(DELTA, NOW.date())
        # Same estimate without any [Qn] citation: the narrative stays, the ratio does not.
        bare, _ = self.validate(DELTA, facts, .1, None, news=[HEADLINE], evidence="假設基礎設施營收減少 34%。")
        self.assertEqual((bare["affectedEarningsRatio"], bare["quantitativeCitations"]), (None, []))
        cited, _ = self.validate(DELTA, facts, .1, "34%")
        self.assertEqual(cited["affectedEarningsRatio"], .1)
        self.assertTrue(cited["quantitativeCitations"])

    def test_raw_publisher_body_can_corroborate_medium_not_title_or_other_issuer(self):
        real = {"url": "https://publisher.example.org/articles/checked", "date": "2026-12-16",
                "title": "Test news on current operations", "kind": "article",
                "body": "Test Inc. revenue declined 8% on 2026-12-15 as orders fell. Management confirmed the decline."}
        statements = q.prose_receipts(PUBLIC, [real], NOW.date())
        self.assertEqual([(row["source"], row["number"], row["cap"]) for row in statements],
                         [("article", "8%", 0.08)])
        positive, _ = self.validate(PUBLIC, statements, .04, "8%")
        self.assertEqual((positive["affectedEarningsRatio"], positive["confidence"]), (.04, "medium"))
        for replacement in ({"date": "2026-11-01"}, {"date": "2026-12-18"},
                            {"url": "https://news.google.com/rss/articles/redirect"},
                            {"url": "https://p.example.org@127.0.0.1/finance"},
                            {"title": real["body"]}, {"body": "Test Inc. launched the 2026 unit in plant number 53."},
                            {"body": "Test Inc. is on the watchlist. Competing Rival revenue declined 8% yesterday."},
                            {"body": "Test Inc. helped a rival whose revenue declined 8% on 2026-12-15."},
                            {"body": "Test Inc. revenue declined 8% on 2025-12-15 as orders fell."},
                            {"body": "Test Inc. revenue declined 8% on 2026-12-18 as orders fell."},
                            {"body": "Test Inc. revenue declined 8% as orders fell."}):
            self.assertFalse(q.prose_receipts(PUBLIC, [real | replacement], NOW.date()), replacement)

    def test_optional_article_transport_failure_preserves_baseline_and_rss_titles(self):
        request, sec = Mock(), Mock()
        sec.company_name.return_value = PUBLIC["companyName"]
        sec.segments.return_value = None
        news = [HEADLINE]
        with patch.object(pe, "news_items", return_value=news), patch(
                "scripts.conservative_pe_research.research_for_repository", side_effect=OSError("publisher unavailable")) as fetch:
            public, evidence, filing = pe.evidence_for(PUBLIC, request, sec, NOW)
        self.assertEqual(public, PUBLIC)
        self.assertEqual(evidence, news)
        self.assertEqual(evidence.quantitative, [])
        self.assertIsNone(filing)
        self.assertEqual(fetch.call_count, 1)
        answer, _ = self.validate(PUBLIC, evidence.quantitative, .5, None, news=news)
        self.assertIsNone(answer["affectedEarningsRatio"])

    def test_monthly_and_same_ytd_quarter_proxies_are_dated_but_not_earnings(self):
        with TemporaryDirectory() as folder:
            report = Path(folder)
            (report / "fundamentals").mkdir()
            row = {"month": "2026-11", "reported": True, "revenue": 940, "priorYearRevenue": 1000}
            (report / "tw-monthly-revenue.json").write_text(json.dumps({
                "version": 1, "unit": "TWD", "generatedAt": "2026-12-09T00:00:00Z",
                "asOf": "2026-11", "items": {"2308.TW": {"rows": [row]}},
            }))
            (report / "fundamentals/tw.json").write_text(json.dumps({
                "version": 1, "units": "rev, ni: NT$ thousand; eps: NT$; year-to-date",
                "fields": ["rev"], "seasons": ["2025Q3", "2026Q3"], "data": {"2308": [[100], [80]]},
                "fetch": {"2025Q3": {"sii": {"src": "mops", "at": "2025-11-16"}},
                          "2026Q3": {"sii": {"src": "mops", "at": "2026-11-16"}}},
            }))
            rows = q.taiwan_receipts(DELTA, NOW, report=report)
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["cap"], .06)
            self.assertEqual((rows[0]["period"], rows[1]["period"], rows[1]["cap"]), ("2026-11", "2026Q3", .10))
            self.assertIn("累計", rows[1]["excerpt"])
            self.assertFalse(any(row["corroborates"] for row in rows))

    def test_monthly_checked_day_is_taipei_but_never_uses_future_snapshot(self):
        with TemporaryDirectory() as folder:
            report = Path(folder)
            p = report / "tw-monthly-revenue.json"
            snapshot = {"version": 1, "unit": "TWD", "asOf": "2026-11",
                        "items": {"2308.TW": {"rows": [
                            {"month": "2026-11", "reported": True, "revenue": 940, "priorYearRevenue": 1000}]}},
                        "generatedAt": "2026-12-17T20:26:38.607228+00:00"}
            p.write_text(json.dumps(snapshot))
            instant = datetime.fromisoformat(snapshot["generatedAt"])
            self.assertEqual(q.taiwan_receipts(DELTA, instant - timedelta(seconds=1), report=report), [])
            tables = q.taiwan_receipts(DELTA, instant, report=report)
            self.assertEqual([(r["source"], r["date"], r["period"]) for r in tables],
                             [("official-monthly", "2026-12-18", "2026-11")])
            p.write_text(json.dumps(snapshot | {"generatedAt": "2026-12-17T20:26:38.607228"}))
            self.assertEqual(q.taiwan_receipts(DELTA, instant, report=report), [])

    def test_real_provider_validation_and_writer_with_taiwan_25_day_replacement(self):
        state = pe.empty_budget(NOW)
        ledger = Mock()
        session = Mock()
        curated = q.curated_issuer_receipts(DELTA, NOW.date())
        session.post.return_value = model_answer("gemini", response_for(.15, "34%"))
        row = next(row for row in pe.load_providers() if row["id"] == "gemini-flash")
        provider = pe.Providers(session, {"GEMINI_API_KEY": "offline fixture"}, state=state,
                                publish=ledger, current=lambda: NOW, sleep=Mock(), config=[row])
        sec = Mock()
        sec.segments.return_value = None
        with TemporaryDirectory() as folder, patch.object(pe, "evidence_for",
                return_value=(DELTA, q.EvidenceNews([], curated), None)):
            output = Path(folder)
            path = output / "2308.TW.json"
            initial = pe.plan_reports({"2308.TW": DELTA}, state, 2, output, NOW, sec=sec)
            counts = pe.refresh_reports(initial, output, state, Mock(), sec, provider, ledger, current=lambda: NOW)
            self.assertEqual(counts["written"], 1)
            report = json.loads(path.read_text())
            self.assertEqual(report["affectedEarningsRatio"], .15)
            self.assertEqual(report["scenarioEps"], 8.5)
            self.assertEqual(report["confidence"], "low")
            self.assertEqual(report["quantitativeCitations"][0]["date"], "2026-12-09")
            self.assertIsNone(report["segment"])
            # In the owner fill lane, a 25-day-old unaffiliated TW report is
            # a stale candidate. Valid published EPS is not mutated by that queue.
            from scripts import conservative_pe_replacement as replacement
            book = replacement.load()
            own_route = replacement.Route("own", report["model"], None, None)
            self.assertIsNone(replacement.classify(path, own_route, book, NOW + timedelta(days=24)))
            self.assertEqual(replacement.classify(path, own_route, book, NOW + timedelta(days=25))[0], "stale")
            self.assertEqual(json.loads(path.read_text()), report)
            session.post.assert_called_once()
            session.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()


RELEASE_URL = "https://www.sec.gov/Archives/edgar/data/352915/000035291526000050/ex991.htm"
RELEASE_BODY = (
    "Universal Health Services, Inc. reported today that its reported net income attributable to UHS was "
    "$308.7 million, or $5.22 per diluted share, during the third quarter of 2026, as compared to $373.0 million, "
    "or $5.86 per diluted share, during the third quarter of 2025. Our results include the following items: "
    "(i) a favorable net pre-tax impact of $47 million recorded in connection with Medicaid supplemental payment "
    "programs, partially offset by; (ii) an unfavorable pre-tax impact of $26 million resulting from an increase to "
    "our reserves for self-insured professional and general liability claims due primarily to the tentative settlement "
    "agreement reached during the third quarter of 2026 in the matter discussed below in Legal Proceedings Update. "
    "Separately, an unfavorable impact of $5 million resulting from higher supply costs reduced margins.")


class EarningsCharges(unittest.TestCase):
    def receipts(self, body=RELEASE_BODY, **item):
        retrieved = [dict(url=RELEASE_URL, date="2026-10-27", title="UHS earnings press release", body=body,
                          kind="official-filing") | item]
        return q.earnings_charge_receipts(PUBLIC | {"symbol": "UHS"}, retrieved, date(2026, 12, 21))

    def test_legal_reserve_charge_becomes_share_of_that_quarters_net_income(self):
        row, = self.receipts()
        self.assertEqual((row["kind"], row["source"], row["number"], row["cap"], row["period"]),
                         ("earnings-charge", "official-filing", "8.4%", .084, "2026Q3"))
        self.assertIn("26 million USD", row["excerpt"])
        self.assertIn("308.7 million USD", row["excerpt"])
        self.assertIn("tentative settlement", row["excerpt"])
        self.assertNotIn("supply costs", row["excerpt"])
        self.assertIn("tentative settlement agreement; net income", row["excerpt"])

    def test_only_issuer_sec_release_within_age_counts(self):
        self.assertFalse(self.receipts(kind="article"))
        self.assertFalse(self.receipts(url="https://www.example.com/uhs.htm"))
        self.assertFalse(self.receipts(date="2025-01-02"))
        self.assertFalse(self.receipts(body=RELEASE_BODY.replace("net income attributable to UHS", "revenues")))
        self.assertFalse(self.receipts(body=RELEASE_BODY.replace("liability claims", "costs")
                                       .replace("settlement", "agreement").replace("Legal", "Other")))

    def test_cited_charge_share_caps_the_ratio(self):
        facts = self.receipts()
        evidence = "假設官司和醫療責任準備金再增加，相當於該季淨利 8.4% [Q1]。"
        good = pe.validate_answer(response_for(.084, "8.4%", evidence=evidence),
                                  *pe.build_prompt(PUBLIC, q.EvidenceNews([], facts), None)[1:])
        self.assertEqual(good["affectedEarningsRatio"], .084)
        self.assertEqual(good["quantitativeCitations"][0]["kind"], "earnings-charge")
        high = pe.validate_answer(response_for(.09, "8.4%", evidence=evidence),
                                  *pe.build_prompt(PUBLIC, q.EvidenceNews([], facts), None)[1:])
        self.assertIsNone(high["affectedEarningsRatio"])

    def test_hypothesis_label_may_sit_in_the_concern(self):
        facts = self.receipts()
        prompt = pe.build_prompt(PUBLIC, q.EvidenceNews([], facts), None)
        answer = json.loads(response_for(.08, "8.4%", evidence="該季準備增加相當於該季淨利 8.4% [Q1]。"))
        answer["concern"] = "下行情境：假設再出現同量級準備增加。"
        self.assertEqual(pe.validate_answer(json.dumps(answer, ensure_ascii=False), *prompt[1:])["affectedEarningsRatio"], .08)
        answer["concern"] = "準備增加。"
        self.assertIsNone(pe.validate_answer(json.dumps(answer, ensure_ascii=False), *prompt[1:])["affectedEarningsRatio"])
