from unittest import TestCase

from scripts.adjusted_eps_tables import extract


TARGET = {
    "end": "2026-09-30",
    "fy": 2026,
    "fq": 3,
    "epsDiluted": 0.56,
    "netIncome": 3242000000,
    "currency": "USD",
}
FILED = "2026-11-03"


def table(header, rows):
    return (
        "<table>"
        + "".join(
            "<tr>" + "".join("<td>" + str(c) + "</td>" for c in r) + "</tr>"
            for r in [header, *rows]
        )
        + "</table>"
    )


def values(html, target=TARGET, factor=1):
    return [x["printed"] for x in extract(html, target, FILED, factor)[0]]


class AdjustedTablesTest(TestCase):
    def test_explicit_same_column_and_annual_exclusion(self):
        html = table(
            [
                "",
                "Third Quarter 2026",
                "Nine Months Ended September 30, 2026",
                "Third Quarter 2025",
            ],
            [
                ["GAAP Diluted EPS", ".56", ".56", ".56"],
                ["Adjusted Diluted EPS", ".87", "2.39", ".99"],
            ],
        )
        self.assertEqual(values(html), [0.87])

    def test_wrong_column_and_period_missing_reject(self):
        html = table(
            ["", "Third Quarter 2026", "Third Quarter 2025"],
            [
                ["GAAP Diluted EPS", ".57", ".56"],
                ["Adjusted Diluted EPS", ".87", ".99"],
            ],
        )
        self.assertEqual(values(html), [])
        self.assertEqual(
            values(
                table(
                    ["", "2026"],
                    [["GAAP Diluted EPS", ".56"], ["Adjusted Diluted EPS", ".87"]],
                )
            ),
            [],
        )

    def test_conflicts_and_duplicates(self):
        a = table(
            ["", "Three Months Ended September 30, 2026"],
            [["GAAP diluted EPS", ".56"], ["Core diluted EPS", ".87"]],
        )
        b = a.replace(".87", ".97")
        self.assertEqual(values(a + a), [0.87])
        hits, reason = extract(a + b, TARGET, FILED)
        self.assertEqual({h["printed"] for h in hits}, {0.87, 0.97})
        self.assertEqual(reason, "conflicting-adjusted-values")

    def test_non_eps_and_variants(self):
        for label in (
            "Adjusted EPS",
            "Adjusted Basic EPS",
            "Adjusted diluted EPS (constant currency)",
            "Adjusted diluted EPS excluding the 53rd week",
            "Adjusted diluted EPS forecast",
            "Shares used in computing adjusted diluted EPS",
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    values(
                        table(
                            ["", "Third Quarter 2026"],
                            [["GAAP Diluted EPS", ".56"], [label, ".87"]],
                        )
                    ),
                    [],
                )

    def test_net_income_only_explicit_unit_and_split(self):
        html = table(
            ["(USD in millions)", "Three Months Ended September 30,2026"],
            [["GAAP Net Income", "3,242"], ["Adjusted Diluted EPS", ".87"]],
        )
        self.assertEqual(values(html), [0.87])
        self.assertEqual(values(html, factor=None), [0.87])
        self.assertEqual(values(html.replace("(USD in millions)", "")), [])
        html = table(
            ["", "Three Months Ended September 30,2026"],
            [["GAAP diluted EPS", "1.12"], ["Adjusted diluted EPS", "1.74"]],
        )
        self.assertEqual(values(html, factor=2), [1.74])
        self.assertEqual(values(html, factor=1), [])
        self.assertEqual(values(html, factor=None), [])

    def test_exact_date_and_normalized_date_and_unique_neighbor(self):
        html = table(
            ["", "Three Months Ended September 27,2026"],
            [["GAAP diluted EPS", ".56"], ["Adjusted diluted EPS", ".87"]],
        )
        self.assertEqual(values(html), [0.87])
        self.assertEqual(values(html, {**TARGET, "secEnd": "2026-09-28"}), [])
        self.assertEqual(
            values(html, {**TARGET, "neighbourEnds": ["2026-09-25", "2026-09-30"]}), []
        )

    def test_mixed_income_and_eps_columns_need_dilution_corroboration(self):
        header = ["", "Q3'26", "Q3'26"]
        short = table(
            header,
            [
                ["GAAP net income / earnings per share", "3,242", ".56"],
                ["Non-GAAP net income / earnings per share", "4,985", ".87"],
            ],
        )
        self.assertEqual(values(short), [])
        a = table(["", "Q3'26"], [["Diluted earnings per share", ".56"]])
        b = a.replace(".56", ".87")
        self.assertEqual(values(a + short + b), [0.87])

    def test_fiscal_year_header_is_not_calendar_year(self):
        target = {**TARGET, "end": "2026-10-31", "fy": 2027}
        html = table(
            ["", "Q3 FY26"],
            [["GAAP diluted EPS", ".56"], ["Adjusted diluted EPS", ".87"]],
        )
        self.assertEqual(values(html, target), [])
        self.assertEqual(values(html.replace("FY26", "FY27"), target), [0.87])
        self.assertEqual(
            values(
                html.replace("Q3 FY26", "Three Months Ended October 31,2026"), target
            ),
            [0.87],
        )

    def test_merged_anchor_cannot_prove_two_separate_values(self):
        html = """<table><tr><td></td><td>Q3 2026</td><td>Q3 2026</td></tr>
            <tr><td>GAAP diluted EPS</td><td colspan="2">.56</td></tr>
            <tr><td>Adjusted diluted EPS</td><td>.87</td><td>.87</td></tr></table>"""
        self.assertEqual(values(html), [])

    def test_guidance_caption_blocks_even_matching_anchor(self):
        html = table(
            ["", "Q3 FY26"],
            [["GAAP diluted EPS", ".56"], ["Adjusted diluted EPS", ".87"]],
        )
        self.assertEqual(values("<p>Third quarter outlook</p>" + html), [])
        self.assertEqual(
            values("<p>The following table presents estimated guidance.</p>" + html), []
        )
        self.assertEqual(
            values(
                "<p>Prior guidance was met. Actual results are summarized elsewhere.</p>"
                + html
            ),
            [0.87],
        )

    def test_period_header_reset_blocks_cross_section_witness(self):
        html = """<table><tr><th></th><th>Three months ended September 30, 2026</th></tr>
          <tr><td>GAAP diluted earnings per share</td><td>0.56</td></tr>
          <tr><th></th><th>Nine months ended September 30, 2026</th></tr>
          <tr><td>Non-GAAP diluted earnings per share</td><td>8.88</td></tr></table>"""
        self.assertEqual(values(html), [])
        self.assertEqual(values(html.replace("Nine months", "Three months")), [8.88])

    def test_split_parentheses_are_negative_and_orphan_rejected(self):
        html = """<table><tr><th></th><th colspan="3">Three months ended September 30, 2026</th></tr>
           <tr><td>GAAP diluted EPS</td><td></td><td>0.56</td><td></td></tr>
           <tr><td>Non-GAAP diluted EPS</td><td>(</td><td>2.31</td><td>)</td></tr></table>"""
        self.assertEqual(values(html), [-2.31])
        self.assertEqual(values(html.replace("<td>)</td>", "<td></td>")), [])

    def test_immediate_variant_caption_rejects(self):
        html = table(
            ["", "Q3 FY26"],
            [["GAAP diluted EPS", ".56"], ["Adjusted diluted EPS", ".87"]],
        )
        for caption in (
            "Amounts in CAD",
            "EPS excluding the 53rd week",
            "Constant exchange rates",
            "Constant currency",
        ):
            with self.subTest(caption=caption):
                self.assertEqual(values(f"<p>{caption}</p>" + html), [])

    def test_explicit_conflicting_eps_cannot_be_hidden_by_net_income(self):
        html = table(
            ["(USD in millions)", "Three months ended September 30,2026"],
            [
                ["GAAP net income", "3,242"],
                ["GAAP diluted EPS", "1.13"],
                ["Adjusted diluted EPS", "1.74"],
            ],
        )
        self.assertEqual(values(html, factor=2), [])
        hits, _ = extract(html.replace("1.13", "1.12"), TARGET, FILED, 2)
        self.assertEqual(
            [e["digits"] for e in hits[0]["evidence"]["witnesses"]], [0, 2]
        )

    def test_operational_currency_requires_explicit_filing_definition(self):
        html = table(
            ["", "Q3 2026"],
            [
                ["GAAP diluted EPS", ".56"],
                ["Adjusted diluted EPS", "2.59"],
                ["Operational adjusted diluted EPS", "2.61"],
            ],
        )
        self.assertEqual(values(html), [2.59, 2.61])
        self.assertEqual(
            values(
                html
                + "<p>Operational adjusted EPS excludes the impact of translational currency.</p>"
            ),
            [2.59],
        )

    def test_income_used_for_the_calculation_is_not_a_per_share_amount(self):
        # BAND FY2022 Q4: the numerator sits right above the printed per-share figure.
        for label, amount in (
            ("Numerator used to compute Non-GAAP diluted net income per share", "5,760"),
            ("Numerator for Adjusted Diluted EPS - Adjusted net income", "5,760.25"),
            ("Adjusted diluted EPS", "5,760"),
        ):
            with self.subTest(label=label):
                html = table(
                    ["", "Three months ended September 30, 2026"],
                    [["GAAP diluted EPS", ".56"], [label, amount]],
                )
                self.assertEqual(values(html), [])

    def test_funds_from_operations_are_not_earnings(self):
        for label in (
            "Adjusted FFO per diluted share",
            "Core FFO per share / unit - diluted",
            "Core funds from operations per diluted share",
            "Adjusted EBITDAre per diluted share",
            "Adjusted NAREIT AFFO per diluted share",
        ):
            with self.subTest(label=label):
                html = table(
                    ["", "Three months ended September 30, 2026"],
                    [["GAAP diluted EPS", ".56"], [label, "1.20"]],
                )
                self.assertEqual(values(html), [])

    def test_lost_line_break_before_the_month(self):
        html = table(
            ["", "Three Months EndedSeptember 30, 2026", "Nine Months EndedSeptember 30, 2026"],
            [["GAAP diluted EPS", ".56", ".56"], ["Adjusted diluted EPS", ".87", "2.39"]],
        )
        self.assertEqual(values(html), [0.87])
