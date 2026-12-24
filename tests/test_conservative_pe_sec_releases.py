"""No network: a made-up filing index and press release, not an issuer's real text."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_sec_releases as releases

TODAY = dt.date(2026, 12, 20)
BASELINE = dict(eps=8, basis="annual", end="2025-12-31", annualEnd="2025-12-31", currency="USD",
                shareBasis="sec", adrRatio=None)
NOW = dt.datetime(2026, 12, 20, 3, 17, tzinfo=dt.timezone.utc)
CIK, ACC = "0000796343", "0000796343-26-000177"
FOLDER = "/Archives/edgar/data/796343/000079634326000177/"
INDEX = f"""<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
<tr><td>1</td><td>8-K</td><td><a href="/ix?doc={FOLDER}abc-20261209.htm">abc-20261209.htm</a></td><td>8-K</td></tr>
<tr><td>2</td><td>PRESS RELEASE</td><td><a href="{FOLDER}abc-ex991.htm">abc-ex991.htm</a></td><td>EX-99.1</td></tr>
<tr><td>3</td><td>SLIDES</td><td><a href="{FOLDER}abc-ex992.htm">abc-ex992.htm</a></td><td>EX-99.2</td></tr>
</table>"""
RELEASE = """<html><body><p><b>Example Corp Reports Fourth Quarter Results</b></p>
<p>SAN JOSE, Calif., Dec. 9, 2026 &mdash; Example Corp today reported revenue of $5.2 billion, down 4% year over year,
as demand from its largest cloud customer slowed during the quarter.</p>
<table><tr><td>Revenue</td><td>$5,200</td><td>$5,410</td></tr></table>
<p>&ldquo;We expect the slowdown to continue into the first half of fiscal 2027,&rdquo; said the chief executive.</p>
<p>Forward-Looking Statements</p><p>This press release contains forward-looking statements about future results.</p>
</body></html>"""


def radar(*events):
    return {"events": [dict(form="8-K", cik=CIK, accession=ACC, date="2026-12-09", items=["2.02", "9.01"],
                            symbol="ABC", symbols=["ABC"]) | event for event in events]}


class SecReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cache, self.reports = self.root / "cache", self.root / "reports"
        self.reports.mkdir()
        for name in ("ABC", "2330.TW", "XYZ"):
            (self.reports / f"{name}.json").write_text("{}")
        self.radar = self.root / "radar.json"
        self.enterContext(patch.dict(releases.ADR_CIKS, clear=True))  # ADR 6-Ks have their own test
        self.enterContext(patch.object(releases, "US_SEC", self.root / "us-sec.json"))  # not the restored file

    def http(self):
        pages = {"https://www.sec.gov" + FOLDER + ACC + "-index.htm": INDEX.encode(),
                 "https://www.sec.gov" + FOLDER + "abc-ex991.htm": RELEASE.encode()}
        return Mock(get=Mock(side_effect=lambda url: pages[url]))

    def test_index_points_to_exhibit_99_1_in_the_same_filing(self):
        self.assertEqual(releases.exhibit_url(INDEX, CIK, ACC), "https://www.sec.gov" + FOLDER + "abc-ex991.htm")
        other = INDEX.replace(f'href="{FOLDER}abc-ex991.htm"', 'href="/Archives/edgar/data/1/000000000000000001/x.htm"')
        self.assertIsNone(releases.exhibit_url(other, CIK, ACC))

    def test_excerpt_is_the_narrative_without_tables_or_boilerplate(self):
        text = releases.excerpt(releases.plain_text(RELEASE))
        self.assertIn("revenue of $5.2 billion, down 4%", text)
        self.assertIn("slowdown to continue", text)
        self.assertNotIn("$5,410", text)
        self.assertNotIn("forward-looking", text.lower())
        self.assertLessEqual(len(releases.excerpt("Example Corp sales fell sharply. " * 200)), releases.EXCERPT_LIMIT)

    def test_excerpt_keeps_what_got_worse_further_down_the_release(self):
        good = "\n".join(f"Example Corp opened store number {n} and thanked its team members for the record result." for n in range(40))
        weak = "Segment earnings decreased 12% to $80 million due to higher freight costs and softer demand."
        text = releases.excerpt(good + "\n" + weak + "\nForward-looking statements\nSales fell 99% in a made-up case.")
        self.assertTrue(text.startswith("Example Corp opened store number 0"))
        self.assertTrue(text.endswith(weak))
        self.assertNotIn("99%", text)
        self.assertLessEqual(len(text), releases.EXCERPT_LIMIT)

    def test_excerpt_leaves_out_file_names_contacts_and_accounting_notes(self):
        story = "Example Corp reported net income of $389.3 million for the third quarter of 2026."
        text = releases.excerpt("\n".join((
            "a2026q3exampleearningsreleasee.htm", "EXAMPLE CORP Q3 2026 EXHIBIT 99.1", "From: Pat Example (media relations)",
            "pat.example@example.com and others", "Sam Example (investment community)", "$ in millions, except per share data",
            "Note: The metrics included within the outlook are non-GAAP financial measures.", story)))
        self.assertEqual(text, story)

    def test_candidates_are_recent_earnings_filings_of_covered_us_symbols(self):
        data = radar({}, {"accession": "0000796343-26-000100", "date": "2026-11-01"},
                      {"symbol": "XYZ", "symbols": ["XYZ"], "items": ["5.02"]},
                      {"symbol": "NEW", "symbols": ["NEW"]})
        rows = releases.candidates(data, releases.report_symbols(self.reports), TODAY)
        self.assertEqual([(r["symbol"], r["accession"]) for r in rows], [("ABC", ACC)])

    def test_fetch_keeps_each_filing_once_and_load_is_offline(self):
        self.radar.write_text(json.dumps(radar({})))
        http = self.http()
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=http, today=TODAY), (1, 0))
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=http, today=TODAY), (0, 0))
        self.assertEqual(http.get.call_count, 2)
        [found] = releases.load({"symbol": "ABC", "market": "US"}, TODAY, cache=self.cache)
        self.assertEqual((found["url"], found["date"]), ("https://www.sec.gov" + FOLDER + "abc-ex991.htm", "2026-12-09"))
        self.assertEqual(releases.load({"symbol": "ABC", "market": "US"}, TODAY + dt.timedelta(days=31), cache=self.cache), [])
        self.assertEqual(len(releases.load({"symbol": "ABC", "market": "US"}, TODAY + dt.timedelta(days=31),
                                           cache=self.cache, days=183)), 1)
        self.assertEqual(releases.load({"symbol": "2330.TW", "market": "TW"}, TODAY, cache=self.cache), [])

    def test_a_cooldown_stops_the_run_and_other_errors_skip_one_filing(self):
        class Cooldown(Exception):
            pass
        self.radar.write_text(json.dumps(radar({})))
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, today=TODAY,
                                        http=Mock(get=Mock(side_effect=Cooldown()))), (0, 0))
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, today=TODAY,
                                        http=Mock(get=Mock(side_effect=OSError()))), (0, 1))
        self.assertFalse(self.cache.exists())

    def test_release_is_read_first_cited_like_news_and_not_saved_in_the_report(self):
        self.radar.write_text(json.dumps(radar({})))
        releases.fetch(self.cache, self.radar, self.reports, http=self.http(), today=TODAY)
        public = dict(symbol="ABC", market="US", companyName="Example Corp", baseline=BASELINE)
        sec = Mock()
        sec.company_name.return_value = "Example Corp"
        sec.segments.return_value = None
        headline = {"url": "https://news.google.com/rss/articles/x", "date": "2026-12-10",
                    "title": "Example Corp shares slide", "publisher": "Wire"}
        original = releases.load
        with patch.object(releases, "load", side_effect=lambda p, today, **k: original(p, today, cache=self.cache, **k)), \
             patch.object(pe, "news_items", return_value=[headline]):
            public, receipts, segments = pe.evidence_for(public, Mock(), sec, NOW)
        self.assertEqual(receipts[0]["publisher"], "SEC EDGAR")
        prompt, bounded, segments = pe.build_prompt(public, receipts, segments)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        self.assertIn("SEC filing: an earnings release", prompt)
        sent = json.loads(prompt.split(" Input:\n")[1])["news"]
        self.assertIn("revenue of $5.2 billion", sent[0]["excerpt"])
        answer = {"concern": "雲端客戶需求放緩", "evidence": "公司新聞稿說營收年減，假設需求續弱。",
                  "affectedEarningsRatio": None, "confidence": "low", "segmentEvidence": None, "riskEvidence": None,
                  "news": [sent[0]["id"]]}
        saved = pe.validate_answer(json.dumps(answer), bounded, segments)["news"]
        self.assertEqual(saved[0]["url"], "https://www.sec.gov" + FOLDER + "abc-ex991.htm")
        self.assertNotIn("excerpt", saved[0])

    def test_exhibit_99_01_and_described_releases_are_found(self):
        padded = INDEX.replace("<td>EX-99.1</td>", "<td>EX-99.01</td>").replace("<td>EX-99.2</td>", "<td>EX-99.02</td>")
        self.assertEqual(releases.exhibit_url(padded, CIK, ACC), "https://www.sec.gov" + FOLDER + "abc-ex991.htm")
        renamed = (INDEX.replace("<td>EX-99.1</td>", "<td>EX-99.3</td>")
                   .replace("<td>PRESS RELEASE</td>", "<td>EARNINGS PRESS RELEASE</td>"))
        self.assertEqual(releases.exhibit_url(renamed, CIK, ACC), "https://www.sec.gov" + FOLDER + "abc-ex991.htm")
        unnamed = renamed.replace("EARNINGS PRESS RELEASE", "EXHIBIT")
        self.assertIsNone(releases.exhibit_url(unnamed, CIK, ACC))
        self.assertEqual(releases.exhibit_types(unnamed), ["EX-99.3", "EX-99.2"])

    def test_a_lone_exhibit_typed_with_a_trailing_dot_is_the_release(self):
        dotted = (INDEX.replace("<td>PRESS RELEASE</td>", "<td>EX-99.</td>").replace("<td>EX-99.1</td>", "<td>EX-99.</td>")
                  .replace(INDEX.splitlines()[3] + "\n", ""))
        self.assertEqual(releases.exhibit_url(dotted, CIK, ACC), "https://www.sec.gov" + FOLDER + "abc-ex991.htm")

    def test_a_filing_an_older_reader_kept_without_text_is_read_once_more(self):
        self.radar.write_text(json.dumps({"events": []}))
        base = "https://www.sec.gov" + FOLDER
        releases.keep(self.cache, "ABC", dict(accession=ACC, date="2026-12-09", url=base + ACC + "-index.htm",
                                              body=None), TODAY)
        self.assertEqual(releases.load({"symbol": "ABC", "market": "US"}, TODAY, cache=self.cache), [])
        http = self.http()
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=http, today=TODAY,
                                        financials=self.root / "none"), (1, 0))
        [found] = releases.load({"symbol": "ABC", "market": "US"}, TODAY, cache=self.cache)
        self.assertEqual(found["url"], base + "abc-ex991.htm")
        # A filing this reader also finds without text is not read a third time.
        releases.keep(self.cache, "ABC", dict(accession=ACC, date="2026-12-09", url=base + ACC + "-index.htm",
                                              body=None, reader=releases.READER), TODAY)
        self.assertEqual(releases.unread_releases(self.cache, ["ABC"], TODAY), [])

    def test_a_long_release_is_shortened_to_fit_the_free_request(self):
        rows = [{"url": "https://www.sec.gov" + FOLDER + "abc-ex991.htm", "date": "2026-12-09", "title": "release",
                 "excerpt": "Example Corp revenue declined in every region. " * 40}]
        rows += [{"url": f"https://news.google.com/rss/articles/{i}", "date": "2026-12-10",
                  "title": "Example Corp headline " * 8} for i in range(7)]
        prompt, bounded, _ = pe.build_prompt(dict(symbol="ABC", market="US", companyName="Example Corp", baseline=BASELINE),
                                             rows, None)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        sent = json.loads(prompt.split(" Input:\n")[1])["news"]
        self.assertEqual((sent[0]["id"], bounded[0]["url"]), ("N1", rows[0]["url"]))
        self.assertGreater(len(sent[0]["excerpt"]), pe.ANNOUNCEMENT_EXCERPT_FLOOR)


    def test_tsmc_results_6k_is_read_for_the_taiwan_stock_and_other_6ks_are_skipped(self):
        releases.ADR_CIKS["2330.TW"] = "0001046179"
        self.radar.write_text(json.dumps({"events": []}))
        tsm = "/Archives/edgar/data/1046179/"
        submissions = {"cik": "1046179", "filings": {"recent": {
            "form": ["6-K", "6-K", "6-K", "6-K"],
            "accessionNumber": ["0001046179-26-000801", "0001046179-26-000726", "0001046179-26-000680",
                                "0001046179-26-000451"],
            "filingDate": ["2026-11-12", "2026-10-15", "2026-10-08", "2026-07-16"],
            "primaryDocument": ["tsm-20261112x6k.htm", "tsm-20261015x6k.htm", "tsm-revenue20261008.htm",
                                "tsm-20260716x6k.htm"]}}}

        def index(accession, name):
            folder = tsm + accession.replace("-", "") + "/"
            return (f'<table class="tableFile"><tr><td>2</td><td>EX-99.1</td><td><a href="{folder}{name}">{name}</a></td>'
                    f"<td>EX-99.1</td></tr></table>").encode()
        results = ("<p>TSMC Reports Third Quarter EPS of NT$19.50</p><p>HSINCHU, Taiwan, Oct. 15, 2026 - TSMC today "
                   "announced consolidated revenue of NT$1,000 billion for the third quarter, up 40% year over year.</p>")
        pages = {"https://data.sec.gov/submissions/CIK0001046179.json": json.dumps(submissions).encode()}
        for accession, name, body in (("0001046179-26-000801", "board.htm",
                                       "<p>TSMC board of directors approved capital appropriations of about US$15 billion.</p>"),
                                      ("0001046179-26-000726", "q3.htm", results)):
            folder = "https://www.sec.gov" + tsm + accession.replace("-", "") + "/"
            pages[folder + accession + "-index.htm"] = index(accession, name)
            pages[folder + name] = body.encode()
        http = Mock(get=Mock(side_effect=lambda url: pages[url]))
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=http, today=TODAY), (1, 0))
        [found] = releases.load({"symbol": "2330.TW", "market": "TW"}, TODAY, cache=self.cache, days=183)
        self.assertEqual((found["date"], found["form"]), ("2026-10-15", "6-K"))
        self.assertIn("Third Quarter", found["excerpt"])
        self.assertEqual(releases.fetch(self.cache, self.radar, self.reports, http=http, today=TODAY,
                                        focus=["MMS"], focus_only=True), (0, 0))


if __name__ == "__main__":
    unittest.main()
