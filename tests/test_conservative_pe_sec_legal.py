"""No network: a made-up 10-Q with a tagged contingencies note, not an issuer's real text."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_sec_discussion as discussion
from scripts import conservative_pe_sec_legal as legal
from scripts import conservative_pe_sec_releases as releases
from tests.test_conservative_pe_sec_releases import BASELINE, NOW

TODAY = dt.date(2026, 12, 20)
CIK = "0000352915"
Q3 = "0000352915-26-000210"
DOC = "https://www.sec.gov/Archives/edgar/data/352915/000035291526000210/abc-20260930.htm"
LAWSUIT = ("In the Cumbria matter, plaintiffs alleged that the hospital failed to protect a patient; in August 2026 the "
           "parties reached a tentative settlement and we recorded a $26 million reserve in the third quarter.")
INQUIRY = ("We received a civil investigative demand from the Department of Justice concerning admissions practices "
           "at several behavioral health facilities and are cooperating with the investigation.")
NOTE = f"""<html><body><div style="display:none"><ix:header>hidden facts</ix:header></div>
<p>Item 2. Management's Discussion</p>
<ix:nonNumeric name="us-gaap:CommitmentsAndContingenciesDisclosureTextBlock" contextRef="c1" continuedAt="k1">
<p><b>7. Commitments and Contingencies</b></p>
<p>We lease office space under operating leases that expire through 2034 and have purchase commitments for equipment.</p>
<p>{LAWSUIT}</p>
</ix:nonNumeric>
<table><tr><td>Total</td><td>$1,234</td></tr></table>
<ix:continuation id="k1"><p>{INQUIRY}</p></ix:continuation>
</body></html>"""
UNTAGGED = f"""<html><body><p>PART II. OTHER INFORMATION</p><p>Item 1. Legal Proceedings</p><p>{LAWSUIT}</p>
<p>Item 1A. Risk Factors</p><p>Our business could be harmed by litigation brought by competitors and patients.</p>
</body></html>"""


def submissions(*rows, cik=CIK):
    columns = dict(form=[], accessionNumber=[], filingDate=[], primaryDocument=[], items=[])
    for form, accession, day, document in rows:
        for key, value in zip(columns, (form, accession, day, document, ""), strict=True):
            columns[key].append(value)
    return {"cik": cik.lstrip("0"), "filings": {"recent": columns}}


class LegalNoteTests(unittest.TestCase):
    def test_newest_quarterly_or_annual_filing_of_the_window(self):
        data = submissions(("8-K", "0000352915-26-000220", "2026-12-01", "a.htm"),
                           ("10-Q/A", "0000352915-26-000215", "2026-11-20", "b.htm"),
                           ("10-Q", Q3, "2026-10-28", "abc-20260930.htm"),
                           ("10-K", "0000352915-26-000020", "2026-02-25", "abc-20251231.htm"))
        self.assertEqual(legal.legal_filing(data, CIK, TODAY),
                         dict(form="10-Q", accession=Q3, date="2026-10-28", url=DOC))
        self.assertIsNone(legal.legal_filing(data, CIK, TODAY + dt.timedelta(days=300)))
        self.assertIsNone(legal.legal_filing(data, "0000000001", TODAY))

    def test_tagged_note_keeps_litigation_paragraphs_with_continuations(self):
        text = legal.legal_text(NOTE.encode())
        self.assertEqual(text.split("\n"), [LAWSUIT, INQUIRY])
        self.assertNotIn("leases", text)
        self.assertNotIn("hidden facts", text)

    def test_untagged_filing_falls_back_to_the_legal_proceedings_item(self):
        self.assertEqual(legal.legal_text(UNTAGGED), LAWSUIT)
        self.assertEqual(legal.legal_text("<html><body><p>No contingencies.</p></body></html>"), "")

    def test_excerpt_puts_amounts_first_but_keeps_filing_order(self):
        filler = [f"Plaintiffs in a separate matter {i} allege breach of contract and the case is at an early stage." for i in range(30)]
        body = "\n".join([*filler, LAWSUIT])
        text = legal.legal_excerpt(body, limit=400)
        self.assertLessEqual(len(text), 400)
        self.assertIn("$26 million reserve", text)
        self.assertEqual(legal.legal_excerpt(f"{INQUIRY}\n{LAWSUIT}").split("\n"), [INQUIRY, LAWSUIT])

    def test_verdicts_outrank_insurance_boilerplate(self):
        insurance = ("Our subsidiaries are self-insured for professional and general liability up to $20 million per "
                     "occurrence, with commercial insurance above $3 million, $10 million and $5 million per occurrence.")
        verdict = ("In September 2025 a jury returned a verdict against the hospital, including punitive damages; "
                   "we have appealed the judgment.")
        text = legal.legal_excerpt("\n".join([insurance, verdict]), limit=len(verdict) + 5)
        self.assertEqual(text, verdict)


class LegalFetchTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.cache, self.reports, self.financials = root / "cache", root / "reports", root / "financials"
        self.reports.mkdir()
        self.financials.mkdir()
        (self.financials / "UHS.json").write_text("{}")
        (self.reports / "UHS.json").write_text(json.dumps({"halfYearReviewedOn": "2026-12-20"}))
        self.radar = root / "radar.json"
        self.radar.write_text(json.dumps({"events": [], "checkedSymbols": {"UHS": {"cik": CIK}}}))
        self.pages = {"https://data.sec.gov/submissions/CIK" + CIK + ".json":
                      json.dumps(submissions(("10-Q", Q3, "2026-10-28", "abc-20260930.htm"))).encode(),
                      DOC: NOTE.encode()}
        self.http = Mock(get=Mock(side_effect=lambda url: self.pages[url]))

    def fetch(self, today=TODAY):
        return releases.fetch(self.cache, self.radar, self.reports, http=self.http, today=today,
                              financials=self.financials)

    def test_reviewed_stock_gets_its_note_once_and_load_is_offline(self):
        self.assertEqual(self.fetch(), (1, 0))
        self.assertEqual(self.http.get.call_count, 2)
        self.assertEqual(self.fetch(), (0, 0))
        self.assertEqual(self.http.get.call_count, 2)
        found = releases.load_legal({"symbol": "UHS", "market": "US"}, TODAY, cache=self.cache)
        self.assertEqual((found["url"], found["date"], found["form"]), (DOC, "2026-10-28", "10-Q"))
        self.assertIn("$26 million reserve", found["excerpt"])
        self.assertIsNone(releases.load_legal({"symbol": "2330.TW", "market": "TW"}, TODAY, cache=self.cache))

    def test_a_quarter_later_the_list_is_read_again_and_a_new_filing_replaces_the_note(self):
        self.fetch()
        self.assertEqual(self.fetch(TODAY + dt.timedelta(days=20)), (0, 0))  # looked up less than a month ago
        self.assertEqual(self.http.get.call_count, 2)
        self.assertEqual(self.fetch(TODAY + dt.timedelta(days=75)), (0, 0))  # the list again; no newer filing yet
        self.assertEqual(self.http.get.call_count, 3)
        newer = "0000352915-27-000030"
        url = "https://www.sec.gov/Archives/edgar/data/352915/000035291527000030/abc-20261231.htm"
        self.pages["https://data.sec.gov/submissions/CIK" + CIK + ".json"] = json.dumps(submissions(
            ("10-K", newer, "2027-02-25", "abc-20261231.htm"), ("10-Q", Q3, "2026-10-28", "abc-20260930.htm"))).encode()
        self.pages[url] = NOTE.replace("$26 million", "$40 million").encode()
        self.assertEqual(self.fetch(TODAY + dt.timedelta(days=105)), (1, 0))
        found = releases.load_legal({"symbol": "UHS", "market": "US"}, TODAY + dt.timedelta(days=105), cache=self.cache)
        self.assertEqual((found["form"], found["url"]), ("10-K", url))
        self.assertIn("$40 million", found["excerpt"])

    def test_a_note_cut_by_an_older_reader_is_read_again_once(self):
        self.fetch()
        document = json.loads((self.cache / "UHS.json").read_text())
        document.pop("legalReader")
        (self.cache / "UHS.json").write_text(json.dumps(document))
        self.assertEqual(self.fetch(TODAY + dt.timedelta(days=1)), (1, 0))  # same filing, read again
        self.assertEqual(self.http.get.call_count, 4)
        self.assertEqual(self.fetch(TODAY + dt.timedelta(days=2)), (0, 0))
        self.assertEqual(self.http.get.call_count, 4)

    def test_focus_only_reads_just_the_named_stocks(self):
        # A CIK alone does not make a stock eligible without a local financial file.
        self.radar.write_text(json.dumps({"events": [], "checkedSymbols": {"UHS": {"cik": CIK}, "ZTS": {"cik": "0000000123"}}}))
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=self.http, today=TODAY,
                                        financials=self.financials, focus=("ZTS",), focus_only=True), (0, 0))
        self.http.get.assert_not_called()
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=self.http, today=TODAY,
                                        financials=self.financials, focus=("UHS",), focus_only=True), (1, 0))

    def test_note_and_releases_share_the_cache_file(self):
        self.fetch()
        releases.keep(self.cache, "UHS", None, TODAY, history_read_on="2026-12-20")
        self.assertTrue(releases.history_read("UHS", self.cache))
        self.assertIsNotNone(releases.load_legal({"symbol": "UHS", "market": "US"}, TODAY, cache=self.cache))

    def test_a_stock_outside_the_segment_file_gets_the_risk_headings_of_its_10k(self):
        listed = submissions(("10-Q", Q3, "2026-10-28", "abc-20260930.htm"),
                             ("10-K", "0000352915-26-000020", "2026-02-25", "abc-20251231.htm"))
        listed["filings"]["recent"]["reportDate"] = ["2026-09-30", "2025-12-31"]
        self.pages["https://data.sec.gov/submissions/CIK" + CIK + ".json"] = json.dumps(listed).encode()
        url = "https://www.sec.gov/Archives/edgar/data/352915/000035291526000020/abc-20251231.htm"
        heading = "A significant portion of our revenue comes from facilities in Texas and Nevada."
        self.pages[url] = (f"<h1>Item 1A. Risk Factors</h1><p><b>{heading}</b></p><p>Explanation.</p>"
                           "<h1>Item 2. Properties</h1>").encode()
        public = dict(symbol="UHS", market="US", baseline=BASELINE)
        for rows, expected in (({}, None), ({"OTHER": {}}, [heading])):  # no segment file: nothing extra is read
            with patch.object(pe, "SecSegments", return_value=Mock(rows=rows)):
                self.fetch()
                found = releases.load_risks(public, TODAY, cache=self.cache)
                self.assertEqual(found and found["riskFactors"], expected)
                calls = self.http.get.call_count
                self.assertEqual(self.fetch(), (0, 0))
                self.assertEqual(self.http.get.call_count, calls)
        self.assertEqual((found["url"], found["date"], found["periodEnd"], found["facts"]),
                         (url, "2026-02-25", "2025-12-31", {}))
        self.assertIsNotNone(releases.load_legal(public, TODAY, cache=self.cache))  # shares the cache file
        other_year = dict(public, baseline=dict(BASELINE, annualEnd="2024-12-31"))
        self.assertIsNone(releases.load_risks(other_year, TODAY, cache=self.cache))

    def test_management_s_own_reasons_are_kept_beside_the_note(self):
        part = ("<p>Item 2. Management's Discussion and Analysis of Financial Condition</p>"
                "<p>Net income decreased 24% to $80 million, primarily due to higher claims costs in our health segment.</p>"
                "<p>Cash used in operating activities decreased $30 million due to working capital.</p>"
                "<p>Revenue increased 9% driven by new hospitals and a better mix of services across our regions.</p>"
                "<p>Item 3. Quantitative and Qualitative Disclosures About Market Risk</p>"
                "<p>Net income would be lower by $5 million due to a one point move in rates.</p>")
        self.pages[DOC] = NOTE.replace("</body>", part + "</body>").encode() if "</body>" in NOTE else (NOTE + part).encode()
        self.fetch()
        found = releases.load_discussion({"symbol": "UHS", "market": "US"}, TODAY, cache=self.cache)
        self.assertEqual((found["url"], found["form"]), (DOC + "#mdna", "10-Q"))
        self.assertEqual(found["excerpt"], "Net income decreased 24% to $80 million, primarily due to higher claims costs in our health segment.")
        self.pages[DOC] = NOTE.encode()

    def test_good_news_gives_way_to_what_got_worse(self):
        good = ["Net income increased 31% to $847 million, primarily driven by lower expenses across the group.",
                "Depreciation and amortization expense decreased $12 million primarily due to lower amortization."]
        bad = ["The increase in net income was partially offset by $18.6 million of higher depreciation expense due to new software.",
               "Net income decreased 24% to $80 million, primarily due to higher claims costs in our health segment."]
        self.assertEqual(discussion.discussion_excerpt("\n".join(good + bad), limit=240), "\n".join(bad))
        lucky = "Net income increased 31% to $847 million, primarily driven by $104 million of lower catastrophes."
        self.assertGreater(discussion.weight(lucky), discussion.weight(good[0]))

    def test_nothing_without_a_discussion(self):
        self.fetch()
        self.assertIsNone(releases.load_discussion({"symbol": "UHS", "market": "US"}, TODAY, cache=self.cache))

    def test_note_comes_right_after_releases_and_is_cited_like_news(self):
        self.fetch()
        public = dict(symbol="UHS", market="US", companyName="Universal Health Services", baseline=BASELINE)
        sec = Mock()
        sec.company_name.return_value = "Universal Health Services"
        sec.segments.return_value = None
        headlines = [{"url": f"https://news.google.com/rss/articles/{i}", "date": "2026-12-10",
                      "title": f"Universal Health Services headline {i}", "publisher": "Wire"} for i in range(9)]
        original = releases.load_legal
        with patch.object(releases, "load_legal", side_effect=lambda p, today: original(p, today, cache=self.cache)), \
             patch.object(releases, "load", return_value=[]), patch.object(pe, "news_items", return_value=headlines):
            public, receipts, segments = pe.evidence_for(public, Mock(), sec, NOW)
        self.assertEqual(len(receipts), 8)
        self.assertEqual((receipts[0]["url"], receipts[0]["publisher"]), (DOC, "SEC EDGAR"))
        prompt, bounded, segments = pe.build_prompt(public, receipts, segments)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        self.assertIn("lawsuits and contingencies note", prompt)
        sent = json.loads(prompt.split(" Input:\n")[1])["news"]
        self.assertIn("$26 million reserve", sent[0]["excerpt"])
        answer = {"concern": "行為健康醫院訴訟", "evidence": "10-Q 附註說已提列和解準備，假設另有調查風險。",
                  "affectedEarningsRatio": None, "confidence": "low", "segmentEvidence": None, "riskEvidence": None,
                  "news": [sent[0]["id"]]}
        saved = pe.validate_answer(json.dumps(answer), bounded, segments)["news"]
        self.assertEqual(saved[0]["url"], DOC)
        self.assertNotIn("excerpt", saved[0])


class SoldBusinessLineTest(unittest.TestCase):
    def test_only_a_total_revenue_fall_caused_by_a_sold_business_is_named(self):
        from scripts.conservative_pe_sec_discussion import sold_business_line
        sold = ("Consolidated revenue decreased for the quarter primarily driven by a decrease due to the Versant Separation and "
                "the sale of our Sky operations in Germany, partially offset by growth in parks.")
        self.assertEqual(sold_business_line("Costs were flat.\n" + sold), sold)
        for other in ("Segment revenue decreased due to the sale of our food business.",
                      "Net sales decreased due to lower volumes, partially offset by the net impact of acquisitions and divestitures.",
                      "Revenue decreased due to lower sale of products.", ""):
            self.assertIsNone(sold_business_line(other))

if __name__ == "__main__":
    unittest.main()
