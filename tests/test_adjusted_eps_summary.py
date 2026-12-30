"""Reduced release layouts with competing periods, measures and share bases."""

from unittest import TestCase

from scripts import adjusted_eps_quarters as q
from tests.test_adjusted_eps_tables import TARGET, table, values
from tests.test_adjusted_eps_us import financial, printed


class SummaryTests(TestCase):
    def test_compact_summary_uses_issued_gaap_eps(self):
        for actual, adjusted in [
            ("GAAP EPS", "Non-GAAP EPS"),
            ("GAAP Earnings Per Share", "Non-GAAP Earnings Per Share(1)"),
        ]:
            html = table(
                ["", "Q3 FY 2026", "Q3 FY 2025"],
                [[actual, "$0.56", "$0.90"], [adjusted, "$0.81", "$0.91"]],
            )
            self.assertEqual(values(html), [0.81])
            for bad in (
                html.replace("0.56", "0.57"),
                html.replace(actual, "Basic EPS"),
                html.replace(adjusted, adjusted + " excluding the 53rd week"),
                "<p>Segment results</p>" + html,
                "<p>Outlook</p>" + html,
                html.replace("Q3 FY 2026", "Fiscal Year 2026"),
            ):
                self.assertEqual(values(bad), [])

    def test_repeated_quarter_and_caption_must_agree(self):
        html = table(
            ["", "Q3 2026", "Q3 2025"],
            [
                ["Diluted EPS", "0.56", "0.51"],
                ["", "Key Non-GAAP Results Q3 2026", "Q3 2025"],
                ["Adjusted diluted EPS", "0.81", "0.70"],
            ],
        )
        self.assertEqual(values(html), [0.81])
        self.assertEqual(values(html.replace("Results Q3", "Results Q2")), [])
        summary = "<p>Q3 2026 Financial Summary</p>" + table(
            ["", "Third Quarter"],
            [["GAAP EPS, Diluted", "0.56"], ["Adjusted EPS, Diluted", "0.81"]],
        )
        self.assertEqual(values(summary), [0.81])
        self.assertEqual(values(summary.replace("Q3", "Q2")), [])
        self.assertEqual(values(summary.replace("Third", "Second")), [])

    def test_explicit_dilution_in_two_tables(self):
        units = "per-share amounts in dollars, diluted"
        header = [
            "",
            "Three Months Ended September 30",
            "Nine months ended September 30",
        ]
        summary = table(
            header,
            [
                [units, "2026", "2026"],
                ["Continuing EPS", "0.62", "1.56"],
                ["Adjusted EPS", "0.81", "2.11"],
            ],
        )
        recon = table(
            header,
            [
                [units, "2026", "2026"],
                ["", "EPS", "EPS"],
                ["Adjusted net income (loss) (Non-GAAP)", "0.81", "2.11"],
            ],
        )
        self.assertEqual(values(summary + recon), [0.81])
        self.assertEqual(values(summary), [])
        self.assertEqual(values(summary + recon.replace("0.81", "0.82")), [])
        self.assertEqual(values(summary + recon.replace("diluted", "basic")), [])
        self.assertEqual(
            values(summary + recon.replace("Three Months", "Nine Months")), []
        )

    def test_letter_and_year_across_rows(self):
        html = table(
            ["", "Third QuarterEnded September 30", "Nine MonthsEnded September 30"],
            [
                ["", "2026", "2026"],
                ["Diluted earnings per share", "0.56", "1.56"],
                ["Adjusted diluted earnings per sharea", "0.81", "2.11"],
            ],
        )
        self.assertEqual(values(html), [0.81])
        self.assertEqual(values(html.replace("sharea", "shareholders")), [])
        self.assertEqual(values(html.replace("Third", "Second")), [])

    def test_interleaved_percentages_are_not_amounts(self):
        html = table(
            [
                "",
                "Three months ended September 30,",
                "% of",
                "Three months ended September 29,",
                "% of",
            ],
            [
                ["", "2026", "Revenues", "2025", "Revenues"],
                [
                    "GAAP diluted EPS attributable to Company",
                    "0.56",
                    "0.56",
                    "0.46",
                    "0.56",
                ],
                ["Adjusted EPS (non-GAAP measure)", "0.81", "3.12", "0.71", "4.12"],
            ],
        )
        self.assertEqual(values(html), [0.81])
        self.assertEqual(values(html.replace("0.56", "0.55", 1)), [])
        self.assertEqual(values(html.replace("0.81", "0.81%")), [])

    def test_annual_before_quarter_side_by_side(self):
        html = """<table><tr><td colspan="4">Fiscal Year</td></tr>
        <tr><td>GAAP</td><td>2026</td><td>Non-GAAP</td><td>2026</td></tr>
        <tr><td>Diluted EPS</td><td>$0.56</td><td>Core EPS</td><td>$4.00</td></tr>
        <tr><td colspan="4">Third Quarter</td></tr>
        <tr><td>GAAP</td><td>2026</td><td>Non-GAAP</td><td>2026</td></tr>
        <tr><td>Diluted EPS</td><td>$0.56</td><td>Core EPS</td><td>$0.81</td></tr></table>"""
        self.assertEqual(values(html), [0.81])
        self.assertEqual(values(html.replace("Third Quarter", "Year to date")), [])
        self.assertEqual(
            values(html.replace("Non-GAAP</td><td>2026", "Non-GAAP</td><td>2025")), []
        )

    def test_split_loss_has_two_parentheses(self):
        html = table(
            ["", "Third Quarter 2026", ""],
            [
                ["GAAP EPS", "(0.54", ")"],
                ["Non-GAAP EPS that excludes certain items3*", "(0.13", ")"],
            ],
        )
        target = dict(TARGET, epsDiluted=-0.54)
        self.assertEqual(values(html, target), [-0.13])
        self.assertEqual(
            values(html.replace("0.13</td><td>)", "0.13</td><td>"), target), []
        )
        self.assertEqual(values(html, dict(target, epsDiluted=0.54)), [])

    def test_prose_pair_only_in_one_actual_sentence(self):
        sentence = "GAAP EPS of $0.56; Adjusted EPS1 of $0.81"
        heading = "Issuer reports third quarter results •"
        text = heading + sentence + " •Q3 FY26 results"
        self.assertEqual(values(text), [0.81])
        self.assertEqual(values("Q3 2026: " + sentence), [0.81])
        for bad in (
            text.replace("third", "second"),
            text.replace("Q3 FY26", ""),
            text.replace(";", "."),
            text.replace("0.56", "0.57"),
            text.replace("0.81", "0.81 to $0.90"),
            text.replace("0.81", "0.81 excluding currency"),
            "Q3 2026 guidance: " + sentence,
            "Q3 2026 segment: " + sentence,
            "Q3 2026 peer: " + sentence,
            "Fiscal year 2026: " + sentence,
        ):
            self.assertEqual(values(bad), [])

    def test_section_title_is_not_a_second_eps_label(self):
        html = table(
            ["", "Third Quarter 2026"],
            [
                ["Reported diluted EPS", "0.56"],
                ["Non-GAAP measures, excluding notable items", ""],
                ["Adjusted diluted EPS", "0.81"],
            ],
        )
        self.assertEqual(values(html), [0.81])
        self.assertEqual(values(html.replace("notable items", "currency")), [])
        for caption in ("Other company", "Peer results", "Consumer segment"):
            self.assertEqual(values(f"<p>{caption}</p>" + html), [])
            self.assertEqual(
                values(html.replace("Third Quarter", caption + " Third Quarter")), []
            )

    def test_words_about_others_near_the_table_do_not_hide_it(self):
        rows = [["Reported diluted EPS", "0.56"], ["Adjusted diluted EPS", "0.81"]]
        html = table(["", "Third Quarter 2026"], rows)
        highlight = "• Full year Property segment combined ratio of 89.7% improved more than 8 points"
        self.assertEqual(values(f"<p>{highlight}</p>" + html), [0.81])
        self.assertEqual(values("<p>• Property segment</p>" + html), [])
        note = "This may differ from that used by other companies. "
        self.assertEqual(values(html.replace("Third Quarter", note + "Third Quarter")), [0.81])

    def test_variants_are_not_competing_totals(self):
        for variant in (
            "excluding Currency",
            "constant currency2",
            "excluding total notable items",
            "excluding unlocking",
        ):
            html = table(
                ["", "Third Quarter 2026"],
                [
                    ["Reported diluted EPS", "0.56"],
                    ["Adjusted diluted EPS", "0.81"],
                    ["Adjusted diluted EPS, " + variant, "0.82"],
                ],
            )
            self.assertEqual(values(html), [0.81])
            self.assertEqual(values(html.replace(variant, "")), [0.81, 0.82])


class ProjectionTests(TestCase):
    def pair(self, end, first, reprint):
        doc = financial(end=end)
        a = printed(end, first)
        b = printed(end, reprint, accession="other", url="other.htm")
        a["sources"][0]["filed"] = "2026-04-29"
        b["sources"][0]["filed"] = "2026-07-28"
        doc["quarterly"]["end"].append("2026-06-30")
        return doc, a, b

    def test_split_proof_and_repeat(self):
        d, a, b = self.pair("2026-03-31", 9.40, 0.94)
        today = "2026-12-27"
        self.assertIsNone(q.merge_record(a, b, d, today)["adjusted"])
        d["split"] = {"adjusted": True, "events": [["2026-06-12", 10]]}
        saved = q.merge_record(b, a, d, today)
        self.assertEqual(saved["adjusted"], 0.94)
        self.assertNotIn("revisions", saved)
        self.assertEqual(q.merge_record(saved, b, d, today), saved)
        d["split"]["events"][0][1] = 5
        self.assertIsNone(q.project(saved, d, today)["adjusted"])

    def test_original_release_and_subsequent_comparative(self):
        for end, first, next_value in [
            ("2026-03-31", 3.09, 2.90),
            ("2026-01-25", 1.62, 1.59),
        ]:
            d, a, b = self.pair(end, first, next_value)
            for record in (a, b):
                record["sources"][0]["evidence"]["witnesses"].append(
                    dict(kind="gaap-diluted-eps", printed=2.47, digits=2)
                )
            if end == "2026-01-25":
                d["quarterly"]["end"][-1] = "2026-04-26"
                a["sources"][0]["filed"] = "2026-02-25"
                b["sources"][0]["filed"] = "2026-05-20"
            today = "2026-12-27"
            saved = q.merge_record(b, a, d, today)
            self.assertEqual(saved["adjusted"], first)
            self.assertEqual(
                saved["revisions"],
                [
                    dict(
                        printed=next_value,
                        accession="other",
                        filed=b["sources"][0]["filed"],
                    )
                ],
            )
            self.assertEqual(q.merge_record(saved, b, d, today), saved)
            b["sources"][0]["filed"] = a["sources"][0]["filed"]
            self.assertIsNone(q.merge_record(a, b, d, today)["adjusted"])
