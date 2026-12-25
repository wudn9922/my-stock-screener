"""Subject-preserving MD&A and bounded bank-only numerical evidence (synthetic filings)."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_sec_discussion as discussion
from scripts import conservative_pe_sec_releases as releases


TODAY = dt.date(2026, 12, 25)
FILED = "2026-11-04"
START = "<p>Item 2. Management's Discussion and Analysis of Financial Condition</p>"
END = "<p>Item 3. Quantitative and Qualitative Disclosures About Market Risk</p>"
PREVIOUS = "Total noninterest expenses were $20 million this quarter, compared with $12 million a year earlier."
CAUSE = "The increase was primarily driven by $8 million of higher costs and expenses across the business."
EXPLICIT = "The decline in net interest income was driven by $5 million of higher provisions across the business."
BANK = ["Commercial real estate loans represented 47% of our total loan portfolio.",
        "Total nonaccrual loans increased to $31 million from $25 million at year-end.",
        "Classified and criticized loans represented $15 million as of quarter-end.",
        "Net charge-offs in the quarter amounted to $1 million.",
        "Uninsured deposits represented 22% of all customer deposits."]


def filing(*paragraphs, before="", after=""):
    return ("<html><body>" + before + START + "".join(f"<p>{p}</p>" for p in paragraphs)
            + END + after + "</body></html>")


class SubjectTests(unittest.TestCase):
    def test_implicit_subject_retains_same_paragraph_antecedent(self):
        self.assertEqual(discussion.discussion_text(filing(PREVIOUS + " " + CAUSE)), PREVIOUS + " " + CAUSE)

    def test_explicit_named_item_needs_no_context(self):
        report = filing(PREVIOUS + " " + EXPLICIT)
        self.assertEqual(discussion.discussion_text(report), EXPLICIT)

    def test_heading_fallback_but_not_another_paragraph(self):
        self.assertEqual(discussion.discussion_text(filing("Noninterest Expense", CAUSE)),
                         "Noninterest Expense: " + CAUSE)
        self.assertEqual(discussion.discussion_text(filing(PREVIOUS, CAUSE)), "")
        self.assertEqual(discussion.discussion_text(filing("Table of Contents", CAUSE)), "")

    def test_plural_reference_and_abbreviation_keeps_the_antecedent(self):
        previous = "Total noninterest expenses in the U.S. business were $20 million this quarter."
        cause = "These increases were driven by $8 million in higher costs and expenses across the business."
        self.assertEqual(discussion.discussion_text(filing(previous + " " + cause)), previous + " " + cause)

    def test_combined_sentence_over_500_is_not_truncated_or_retained(self):
        long_previous = "Total noninterest expenses were " + "recurring expenses in the business and " * 12 + "salary expenses."
        self.assertGreater(len(long_previous) + len(CAUSE) + 1, 500)
        self.assertEqual(discussion.discussion_text(filing("Noninterest Expense", long_previous + " " + CAUSE)), "")


class BankTests(unittest.TestCase):
    def test_bank_only_extra_sentences_without_a_decline_cause(self):
        report = filing(*BANK)
        for sic in ("6021", "6022", "6035", "6036"):
            with self.subTest(sic=sic):
                general, bank = discussion.discussion_parts(report, sic)
                self.assertEqual(general, "")
                self.assertEqual(len(bank.splitlines()), 4)
                self.assertLessEqual(len(bank), 700)
                self.assertTrue(all(line in BANK for line in bank.splitlines()))
                self.assertEqual(bank, discussion.discussion_excerpt(general, bank=bank))
        for sic in (None, "", "6211", "6311", "6020"):
            self.assertEqual(discussion.discussion_parts(report, sic), ("", ""))

    def test_only_actual_mdna_figures_not_table_of_contents_or_other_sections(self):
        outside = "<p>Uninsured deposits represented 90% of all deposits.</p>"
        report = filing("At September 30, 2026, loans past due for 90 days are placed on nonaccrual status.",
                        BANK[0], before=outside, after=outside)
        general, bank = discussion.discussion_parts(report, "6022")
        self.assertEqual(general, "")
        self.assertEqual(bank, BANK[0])

    def test_all_categories_and_lending_abbreviations(self):
        for sentence in [*BANK, "CRE loans represented 48% of the total loan portfolio.",
                         "Classified C&I and CRE loans were $25 million at quarter-end."]:
            with self.subTest(sentence=sentence):
                _, bank = discussion.discussion_parts(filing(sentence), "6022")
                self.assertEqual(bank, sentence)
        policy = "Uninsured deposits are the portion of customer accounts exceeding the $250,000 FDIC limit."
        _, bank = discussion.discussion_parts(filing(policy, BANK[-1]), "6022")
        self.assertEqual(bank, BANK[-1])

    def test_numeric_sentences_fit_whole_and_append_without_duplicates(self):
        bank = "\n".join(BANK[:2])
        general = discussion.discussion_excerpt(EXPLICIT + "\n" + BANK[0], bank=bank)
        self.assertEqual(general, EXPLICIT + "\n" + bank)
        oversized = "Commercial real estate loans represented 47% of our total loan portfolio and " + "many loans " * 50 + "more."
        self.assertGreater(len(oversized), 500)
        _, extracted = discussion.discussion_parts(filing(oversized, *BANK), "6022")
        self.assertNotIn(oversized, extracted)
        self.assertLessEqual(len(extracted), 700)
        # Three individually eligible long sentences cannot all fit the shared 700-character limit.
        lines = [line[:-1] + " and " + "several additional financing activities " * 7 + "other activities." for line in BANK]
        _, extracted = discussion.discussion_parts(filing(*lines), "6022")
        self.assertTrue(extracted)
        self.assertLess(len(extracted.splitlines()), 4)
        self.assertLessEqual(len(extracted), 700)
        self.assertTrue(all(line in lines for line in extracted.splitlines()))


class BankCacheTests(unittest.TestCase):
    def test_old_reader_is_migrated_within_existing_legal_history_limit(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache, reports, financials = root / "cache", root / "reports", root / "financials"
            for path in (cache, reports, financials):
                path.mkdir()
            radar = root / "radar.json"
            radar.write_text('{"events": []}')
            ciks, pages = {}, {}
            for i, symbol in enumerate(("BANKA", "BANKB"), 1):
                cik = f"{i:010d}"
                accession = f"{cik}-26-000001"
                primary = "quarter.htm"
                doc_url = f"https://www.sec.gov/Archives/edgar/data/{i}/{accession.replace('-', '')}/{primary}"
                document = {"version": 1, "symbol": symbol, "sic": "6022", "releases": [],
                            "historyReadOn": TODAY.isoformat(), "legalReader": 3, "legalCheckedOn": TODAY.isoformat(),
                            "legal": {"accession": accession, "date": FILED, "form": "10-Q", "url": doc_url,
                                      "body": "", "discussion": CAUSE}}
                (cache / f"{symbol}.json").write_text(json.dumps(document))
                (reports / f"{symbol}.json").write_text("{}")
                (financials / f"{symbol}.json").write_text("{}")
                pages[f"https://data.sec.gov/submissions/CIK{cik}.json"] = json.dumps({"cik": i, "sic": 6022,
                    "filings": {"recent": {"form": ["10-Q"], "accessionNumber": [accession],
                                           "filingDate": [FILED], "primaryDocument": [primary]}}}).encode()
                pages[doc_url] = filing(PREVIOUS + " " + CAUSE, *BANK).encode()
                ciks[symbol] = cik
            http = Mock(get=Mock(side_effect=pages.__getitem__))
            public = dict(symbol="BANKA", market="US")
            before = releases.load_discussion(public, TODAY, cache=cache)
            self.assertTrue(before["bank"])
            self.assertEqual(before["bankExcerpt"], "")
            with patch.object(releases, "sec_ciks", return_value=ciks), \
                 patch.object(releases, "waiting_symbols", return_value=list(ciks)), \
                 patch.object(releases, "outside_segments", return_value=[]), \
                 patch.object(releases, "losses_due", return_value=False):
                def run():
                    return releases.fetch(cache, radar, reports, http=http, today=TODAY,
                                          financials=financials, history=1)
                # Failure after fetching the index but before re-reading the unchanged filing:
                # preserve the previous discussion AND its version, so the next bounded round can retry.
                cached_before = releases.read_document(cache, "BANKA")
                held_page = pages.pop(cached_before["legal"]["url"])
                self.assertEqual(run(), (0, 1))
                self.assertEqual(releases.read_document(cache, "BANKA"), cached_before)
                self.assertEqual(releases.load_discussion(public, TODAY, cache=cache), before)
                self.assertEqual(releases.read_document(cache, "BANKB")["legalReader"], 3)
                self.assertEqual(http.get.call_count, 2)
                pages[cached_before["legal"]["url"]] = held_page
                http.get.reset_mock()
                self.assertEqual(run(), (1, 0))
                self.assertEqual(http.get.call_count, 2)
                self.assertEqual(releases.read_document(cache, "BANKA")["legalReader"], releases.LEGAL_READER)
                self.assertEqual(releases.read_document(cache, "BANKB")["legalReader"], 3)
                self.assertEqual(run(), (1, 0))
                self.assertEqual(http.get.call_count, 4)
                self.assertEqual(run(), (0, 0))
                self.assertEqual(http.get.call_count, 4)
            after = releases.load_discussion(public, TODAY, cache=cache)
            self.assertTrue(after["bankExcerpt"])
            self.assertTrue(after["excerpt"].endswith(after["bankExcerpt"]))
            self.assertIn(PREVIOUS + " " + CAUSE, after["excerpt"])
            self.assertEqual(http.get.call_count, 4)  # both loads offline
            releases.keep(cache, "BANKA", None, TODAY, sic="6211")
            nonbank = releases.load_discussion(public, TODAY, cache=cache)
            self.assertFalse(nonbank["bank"])
            self.assertEqual(nonbank["bankExcerpt"], "")


if __name__ == "__main__":
    unittest.main()
