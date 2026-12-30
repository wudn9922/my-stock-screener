"""Synthetic guidance extraction cases; real filing verification is recorded in the PR."""
import datetime as dt
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_sec_releases as releases


class GuidanceTests(unittest.TestCase):
    def test_extracts_full_body_past_excerpt_and_retains_old_new_numbers(self):
        filler = "\n".join(f"Example Co delivered its operating results to customers at location {i}." for i in range(40))
        guidance = "For fiscal 2027, the Company raised diluted EPS guidance from $4.20 to $4.50."
        body = filler + "\n" + guidance
        self.assertGreater(body.index(guidance), releases.EXCERPT_LIMIT)
        self.assertNotIn(guidance, releases.excerpt(body))
        self.assertEqual(releases.guidance_lines(body), [guidance])

    def test_omits_conference_schedule_and_safe_harbor(self):
        body = """The Company will discuss its fiscal 2027 guidance on January 10, 2027.
Management expects to announce its fiscal 2027 earnings guidance at 8:30.
Forward-Looking Statements
We expect revenue of $77 million for fiscal 2027. These statements are not guarantees.
Full year guidance
We expect EBITDA of $88 million for fiscal 2027.
"""
        self.assertEqual(releases.guidance_lines(body), [])
        self.assertEqual(releases.guidance_lines("We expect sales to grow in the first quarter."), [])

    def test_heading_and_bullets_supply_period_without_fabricating_figures(self):
        intro = "The Company updated its full year financial outlook for fiscal 2027."
        eps = "•Diluted net earnings per share of $4.40 to $4.50"
        sales = "•Total sales of approximately $900 million"
        body = "\n".join(("Fiscal 2027 Financial Outlook", intro + " We will provide additional details during our call at 8:30.",
                          sales, "•Total capital spending of $5 million", eps, "Conference Call",
                          "Total sales of $12 million during the previous quarter."))
        self.assertEqual(releases.guidance_lines(body), [intro, sales, eps])

    def test_acquisition_context_and_dated_table_columns_are_not_lost(self):
        intro = "The Company updated its full year 2026 guidance to reflect the expected contribution from Example Acquisition."
        header = "As of July 2026 As of October 2026"
        sales = "Product Revenues $1.10B – $1.20B $1.31B – $1.41B"
        body = "\n".join(("Guidance", intro, header, sales, "Adjusted EBITDA $50M – $60M $70M – $80M",
                          "Capital Allocation Update", "Share repurchases of $99 million."))
        self.assertEqual(releases.guidance_lines(body), [intro, header, sales])

    def test_acquisition_table_with_paragraphs_inside_cells(self):
        lead = "The Company revised fiscal 2027 guidance to include the acquired business."
        header = "As of June 2026 As of September 2026"
        revenue = "Product Revenues $1.10B – $1.20B $1.31B – $1.41B"
        html = (f"<p>Guidance</p><p>{lead}</p><table>"
                "<tr><td></td><td><p>As of June 2026</p></td><td><p>As of September 2026</p></td></tr>"
                "<tr><td><p>Product Revenues</p></td><td><p>$1.10B – $1.20B</p></td>"
                "<td><p>$1.31B – $1.41B</p></td></tr></table>")
        body = releases.plain_text(html)
        self.assertIn("Product Revenues\n$1.10B", body)
        self.assertEqual(releases.guidance_lines(body), [lead, header, revenue])

    def test_quantified_guidance_not_historical_results_or_unlabelled_numbers(self):
        body = "\n".join(("Revenue for fiscal 2026 was $3.4 billion.", "Previous guidance for fiscal 2026 was $3.5 billion.",
                          "We expect revenue of $2.2 billion in fiscal 2027.", "Operating profit was $70 million."))
        self.assertEqual(releases.guidance_lines(body), ["We expect revenue of $2.2 billion in fiscal 2027."])

    def test_following_explicit_acquisition_reason_is_kept(self):
        forecast = "We raised our full year 2027 revenue guidance from $200 to $250 million."
        reason = "This increase is due to the acquisition of Example Inc."
        self.assertEqual(releases.guidance_lines(forecast + " " + reason), [forecast, reason])

    def test_late_body_diagnostic_does_not_change_cache_limit(self):
        early = "We expect revenue of $10 million for fiscal 2027."
        late = "We raised the fiscal 2027 EPS guidance from $2 to $3."
        no_guidance = "A long description of operations. " * 400
        self.assertTrue(releases.guidance_outside_body_limit(no_guidance + "\n" + late))
        self.assertFalse(releases.guidance_outside_body_limit(early + "\n" + no_guidance))
        self.assertTrue(releases.guidance_outside_body_limit(early + "\n" + no_guidance + "\n" + late))
        self.assertEqual(releases.BODY_LIMIT, 12000)

    def test_read_release_logs_late_guidance_without_refetch_or_caching_more(self):
        old = releases.BODY_LIMIT
        filing = {"cik": "0000000001", "accession": "0000000001-26-000001", "date": "2026-12-20"}
        url = "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/earnings.htm"
        late = "We expect EPS of $7.50 in the next quarter."
        html = "<p>" + "Our company continues operations. " * 500 + "</p><p>" + late + "</p>"
        http = Mock(get=Mock(side_effect=[b"index", html.encode()]))
        log = StringIO()
        with patch.object(releases, "exhibit_url", return_value=url), patch.object(releases, "keep") as keep, redirect_stdout(log):
            self.assertTrue(releases.read_release(http, None, "EXAM", filing, dt.date(2026, 12, 25)))
        self.assertEqual(http.get.call_count, 2)
        self.assertEqual(len(keep.call_args.args[2]["body"]), old)
        self.assertNotIn(late, keep.call_args.args[2]["body"])
        self.assertIn("sec_guidance_beyond_body_limit symbol=EXAM accession=", log.getvalue())

    def test_max_three_and_six_hundred_chars_with_no_cut_off_sentence(self):
        too_long = "We expect revenue in the next quarter of $2 million " + "and measured growth " * 40
        body = "\n".join([too_long] + [f"We expect revenue of ${i + 1} million in the next quarter." for i in range(9)])
        found = releases.guidance_lines(body)
        self.assertEqual(len(found), 3)
        self.assertLessEqual(len("\n".join(found)), 600)
        self.assertNotIn(too_long[:600], found)
        self.assertTrue(all(line in body for line in found))


if __name__ == "__main__":
    unittest.main()
