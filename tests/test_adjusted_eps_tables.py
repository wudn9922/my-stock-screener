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
            (
                "Numerator used to compute Non-GAAP diluted net income per share",
                "5,760",
            ),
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
            [
                "",
                "Three Months EndedSeptember 30, 2026",
                "Nine Months EndedSeptember 30, 2026",
            ],
            [
                ["GAAP diluted EPS", ".56", ".56"],
                ["Adjusted diluted EPS", ".87", "2.39"],
            ],
        )
        self.assertEqual(values(html), [0.87])


class FiledLayoutRegression(TestCase):
    # Small transcriptions of printed rows, not copies of data files.
    def test_short_dates_and_fiscal_month_dont_promote_sibling_annual_column(self):
        from scripts.adjusted_eps_tables import period

        target = {**TARGET, "end": "2026-03-28", "secEnd": "2026-03-28"}
        self.assertTrue(period("Quarter Ended Fiscal March 2026", target, "2026-05-01"))
        self.assertFalse(period("Year Ended Fiscal March 2026", target, "2026-05-01"))
        self.assertFalse(
            period("Quarter Ended Fiscal April 2026", target, "2026-05-01")
        )
        self.assertFalse(
            period(
                "Quarter Ended Fiscal March 2026",
                {**target, "neighbourEnds": ["2026-03-25"]},
                "2026-05-01",
            )
        )
        html = table(
            ["", "FourteenWeeks Ended 12/31/24", "Year Ended 12/31/24"],
            [
                ["GAAP diluted EPS", "0.76", "0.26"],
                ["Adjusted diluted EPS", "1.04", "1.35"],
            ],
        )
        t = {**TARGET, "end": "2024-12-31", "secEnd": "2024-12-31", "epsDiluted": 0.76}
        self.assertEqual(
            [x["printed"] for x in extract(html, t, "2025-01-22")[0]], [1.04]
        )
        for bad in ("12/30/24", "32/31/24", "12/31/23"):
            self.assertEqual(
                extract(html.replace("12/31/24", bad), t, "2025-01-22")[0], []
            )
        self.assertFalse(period("12/31/24", t, "2025-01-22"))

    def test_alcoa_limited_section_and_real_million_unit_caption(self):
        # AA 0000950170-25-007765, Adjusted Income / Diluted EPS(4) section.
        t = {
            "end": "2024-12-31",
            "fy": 2024,
            "fq": 4,
            "currency": "USD",
            "epsDiluted": None,
            "netIncome": 202000000,
        }
        h = """<p>(in millions, except per-share amounts)</p><table>
        <tr><th></th><th>Quarter ended</th><th>Year ended</th></tr>
        <tr><th></th><th>December 31, 2024</th><th>December 31, 2024</th></tr>
        <tr><td>Net income (loss) attributable to Alcoa Corporation</td><td>202</td><td>60</td></tr>
        <tr><td>Diluted EPS(4):</td></tr>
        <tr><td>Net income (loss) attributable to Alcoa Corporation common shareholders</td><td>0.76</td><td>0.26</td></tr>
        <tr><td>Net income (loss) attributable to Alcoa Corporation common shareholders – as adjusted</td><td>1.04</td><td>1.35</td></tr>
        </table>"""
        out = extract(h, t, "2025-01-22")[0]
        self.assertEqual([r["printed"] for r in out], [1.04])
        self.assertEqual(out[0]["evidence"]["witnesses"][0]["scale"], 1e6)
        for changed in (
            h.replace("Diluted EPS(4):", "Income:"),
            h.replace("202</td>", "204</td>"),
            h.replace("in millions", "in USD"),
            h.replace("as adjusted", "as adjusted (constant currency)"),
        ):
            self.assertEqual(extract(changed, t, "2025-01-22")[0], [])

    def test_two_explicit_quarter_columns_required_across_tables(self):
        # ICHR 0001564590-19-002133: U.S. GAAP Financial Results vs an EPS reconciliation.
        target = {
            **TARGET,
            "end": "2018-12-28",
            "fq": 4,
            "fy": 2018,
            "epsDiluted": 0.15,
        }
        a = table(
            ["", "Q4 2018"], [["U.S. GAAP Financial Results:"], ["Diluted EPS", "0.15"]]
        )
        b = table(
            ["", "Three Months Ended December 28, 2018"],
            [["Non-GAAP adjusted diluted EPS", "0.32"]],
        )
        out = extract(a + b, target, "2019-02-06")[0]
        self.assertEqual([r["printed"] for r in out], [0.32])
        self.assertEqual(out[0]["evidence"]["witnesses"][0]["table"], 0)
        self.assertEqual(out[0]["evidence"]["table"], 1)
        for changed in (
            a.replace("Q4 2018", "Fiscal year 2018") + b,
            a + b.replace("Three Months", "Nine months"),
            a.replace("0.15", "0.21") + b,
            a.replace("GAAP Financial", "non-GAAP Financial") + b,
        ):
            self.assertEqual(extract(changed, target, "2019-02-06")[0], [])

    def test_horizontal_reconciliation_needs_gaap_basis_not_fee_column(self):
        # ABG 0001144980-24-000014: GAAP 2.70, fee 0.12, adjusted 7.12.
        t = {
            **TARGET,
            "end": "2023-12-31",
            "fq": 4,
            "fy": 2023,
            "epsDiluted": 2.70,
            "netIncome": 55500000,
        }
        h = """<table><tr><td></td><th colspan="3">Three Months Ended December 31, 2023</th></tr>
        <tr><td>(in millions)</td><th>GAAP</th><th>Professional fees associated with acquisition</th><th>Non-GAAP adjusted</th></tr>
        <tr><td>Net income</td><td>55.5</td><td>2.4</td><td>146.3</td></tr>
        <tr><td>Diluted EPS</td><td>2.70</td><td>0.12</td><td>7.12</td></tr></table>"""
        self.assertEqual([r["printed"] for r in extract(h, t, "2024-02-08")[0]], [7.12])
        # Original local EPS disagrees in this quarter: its matching income must not override it.
        self.assertEqual(extract(h, {**t, "epsDiluted": 2.84}, "2024-02-08")[0], [])
        for bad in (
            h.replace(">GAAP<", ">fees<"),
            h.replace("Non-GAAP adjusted", "Adjustments"),
            h.replace("Three Months", "Twelve Months"),
            h.replace("Diluted EPS", "Adjusted FFO per diluted share"),
        ):
            self.assertEqual(extract(bad, t, "2024-02-08")[0], [])

    def test_coherent_rowspan_does_not_shift_date_or_year(self):
        # COHR 0001193125-23-213587: label/currency spacers use rowspan;
        # values from the Jun-30 quarter (-1.54 / 0.41) vs fiscal year (-2.93 / 3.00).
        t = {**TARGET, "secEnd": "2023-06-30", "end": "2023-06-30", "epsDiluted": -1.54}
        h = """<table><tr><th rowspan="2"></th><th>Three Months Ended</th><th>Year Ended</th></tr>
          <tr><th>Jun 30,2023</th><th>Jun 30,2023</th></tr>
          <tr><td>GAAP Diluted Earnings (Loss) Per Share</td><td>(1.54)</td><td>(2.93)</td></tr>
          <tr><td>Non-GAAP Diluted Earnings Per Share(1)</td><td>0.41</td><td>3.00</td></tr></table>"""
        self.assertEqual([r["printed"] for r in extract(h, t, "2023-08-15")[0]], [0.41])
        self.assertEqual(extract(h, {**t, "epsDiluted": -1.55}, "2023-08-15")[0], [])
        for bad in ("0", "99", "invalid"):
            self.assertEqual(
                extract(h.replace('rowspan="2"', f'rowspan="{bad}"'), t, "2023-08-15")[
                    0
                ],
                [],
            )

    def test_dilution_is_scoped_and_conflicts_not_collapsed(self):
        # EL 0001001250-22-000117 style: issuer titles the specific reconciliation "Diluted Earnings Per Share".
        title = '<tr><th colspan="2">Reconciliation between GAAP and Non-GAAP - Diluted Earnings Per Share (“EPS”)(Unaudited)</th></tr>'
        h = table(
            ["", "Third Quarter 2026"],
            [["As Reported EPS - GAAP", "0.56"], ["Adjusted EPS - Non-GAAP", "0.87"]],
        ).replace("<table>", "<table>" + title)
        self.assertEqual(values(h), [0.87])
        self.assertEqual(values(h.replace(title, "")), [])
        self.assertEqual(values(h.replace("Third Quarter", "Fiscal Year")), [])
        more = h.replace("0.87", "0.98")
        self.assertEqual(sorted(values(h + more)), [0.87, 0.98])
        self.assertEqual(
            extract(h + more, TARGET, FILED)[1], "conflicting-adjusted-values"
        )

    def test_period_and_metric_cannot_be_borrowed_from_an_unrelated_column_or_outlook(
        self,
    ):
        a = table(["", "Third Quarter 2026"], [["GAAP diluted EPS", "0.56"]])
        for hdr, label in (
            (
                "Third Quarter / 40 weeks ended September 30, 2026",
                "Adjusted diluted EPS",
            ),
            (
                "Third Quarter / nine-months ended September 30, 2026",
                "Adjusted diluted EPS",
            ),
            ("Third Quarter 2026", "Adjusted revenue per diluted common share"),
            ("Third Quarter 2026", "Adjusted operating cash flows per diluted share"),
            ("Three months ended 11/31/26 and 09/30/26", "Adjusted diluted EPS"),
        ):
            with self.subTest(header=hdr, label=label):
                b = table(["", hdr], [[label, "9.88"]])
                self.assertEqual(values(a + b), [])
                self.assertEqual(
                    values(
                        table(
                            ["", hdr], [["GAAP diluted EPS", "0.56"], [label, "9.88"]]
                        )
                    ),
                    [],
                )
        h = table(
            ["", "Third Quarter 2026"],
            [["GAAP diluted EPS", "0.56"], ["Adjusted EPS", "0.87"]],
        )
        self.assertEqual(
            values(
                "<p>Guidance: adjusted EPS is our diluted earnings per share.</p>" + h
            ),
            [],
        )
        self.assertEqual(
            values("<p>Adjusted EPS is our diluted earnings per share.</p>" + h), [0.87]
        )

    def test_gaap_millions_must_belong_to_actual_table_not_a_previous_news_sentence(
        self,
    ):
        h = table(
            ["", "Third Quarter 2026"],
            [["GAAP net income", "3,242"], ["Adjusted diluted EPS", "0.87"]],
        )
        self.assertEqual(
            values(
                "<p>The discussion of the merger was in millions of dollars.</p>" + h
            ),
            [],
        )
        self.assertEqual(
            values("<p>(in millions, except per share amounts)</p>" + h), [0.87]
        )

    def test_same_quarter_non_gaap_group_expires_at_repeated_period_or_new_section(
        self,
    ):
        proof = table(["", "Q3 2026"], [["GAAP diluted EPS", "0.56"]])

        def block(separator, label="Diluted EPS"):
            return table(
                ["", "Q3 2026"],
                [
                    ["Non-GAAP Financial Results:", ""],
                    ["Revenue", "500"],
                    separator,
                    [label, "9.88"],
                ],
            )

        for heading in (["", "Q3 2026"], ["Consolidated statements of income", ""]):
            self.assertEqual(values(proof + block(heading)), [])
        self.assertEqual(values(proof + block(["Revenue", "500"])), [9.88])
        self.assertEqual(
            values(proof + block(["Revenue", "500"], "GAAP diluted EPS")), []
        )
        # A dilution-only title applies to its own statement, not a later
        # adjusted *basic* EPS table that omits the denominator.
        h = table(
            ["", "Q3 2026"],
            [
                ["GAAP diluted EPS", "0.56"],
                ["", "Q3 2026"],
                ["GAAP diluted EPS", "0.56"],
                ["Adjusted EPS", "9.88"],
            ],
        )
        title = "<tr><td>Reconciliation between GAAP and Non-GAAP - Diluted Earnings Per Share</td></tr>"
        self.assertEqual(values(h.replace("<table>", "<table>" + title)), [])

    def test_cross_table_quarters_require_an_unambiguous_date_or_fiscal_period_join(
        self,
    ):
        gaap = lambda hdr: table(["", hdr], [["GAAP diluted EPS", "0.56"]])
        adjusted = lambda hdr: table(["", hdr], [["Adjusted diluted EPS", "0.87"]])
        d1 = "Three months ended September 26, 2026"
        d2 = "Three months ended September 27, 2026"
        self.assertEqual(values(gaap(d1) + adjusted(d2)), [])
        self.assertEqual(values(gaap(d1) + adjusted("Q3 FY26")), [])
        self.assertEqual(values(gaap("Q3 FY26") + adjusted(d1)), [])
        self.assertEqual(values(gaap(d1) + adjusted(d1)), [0.87])
        self.assertEqual(
            values(gaap(d1) + adjusted("Q3 FY26"), {**TARGET, "secEnd": "2026-09-26"}),
            [0.87],
        )
        self.assertEqual(
            values(gaap("Third quarter 2026") + adjusted("Q3 FY26")), [0.87]
        )

    def test_ttmi_unscaled_reconciliation_repeats_exact_statutory_gaap_line(self):
        # TTMI 0001193125-19-029540: both tables say Fourth Quarter 2018.
        # Only the statement of operations says "In thousands, except per share data".
        target = {
            **TARGET,
            "end": "2018-12-31",
            "fy": 2018,
            "fq": 4,
            "epsDiluted": None,
            "netIncome": 52482000,
        }

        def check(html, t=target):
            return extract(html, t, "2019-02-06")[0]

        statement = "<p>(In thousands, except per share data)</p>" + table(
            ["", "Fourth Quarter 2018"],
            [
                ["CONSOLIDATED CONDENSED STATEMENTS OF OPERATIONS", ""],
                ["Net income attributable to stockholders", "52,482"],
            ],
        )
        reconciliation = table(
            ["", "Fourth Quarter 2018"],
            [
                ["GAAP net income attributable to stockholders", "52,482"],
                [
                    "Non-GAAP earnings per diluted share attributable to stockholders",
                    "0.52",
                ],
            ],
        )
        hit = check(statement + reconciliation)
        self.assertEqual([x["printed"] for x in hit], [0.52])
        self.assertEqual(
            hit[0]["evidence"]["witnesses"][0]["unitSource"]["scale"], 1000
        )
        for a, b in (
            (statement.replace("Fourth Quarter", "Full Year"), reconciliation),
            (
                statement.replace("CONSOLIDATED CONDENSED", "PRO FORMA CONSOLIDATED"),
                reconciliation,
            ),
            (statement.replace("thousands", "millions"), reconciliation),
            (statement, reconciliation.replace("52,482", "52,483")),
            (statement, reconciliation.replace("to stockholders", "to parent")),
            (
                statement,
                reconciliation.replace("GAAP net income", "Pro forma net income"),
            ),
            (statement, "<p>(In billions)</p>" + reconciliation),
        ):
            self.assertEqual(check(a + b), [])
        self.assertEqual(
            check(statement + reconciliation, {**target, "epsDiluted": 0.63}), []
        )

    def test_recorded_q4_exhibit_header_needs_its_own_physical_column(self):
        # Exact period strings transcribed in the pre-existing SEC corpus
        # diagnosis (PeriodWordingTests.test_variant_rules_i_to_vi_on_the_recorded_headers).
        from scripts.adjusted_eps_tables import period

        t = {**TARGET, "end": "2013-02-02", "secEnd": "2013-02-02", "fq": 4}
        current = "FourteenWeeks EndedFebruary 2,2013"
        previous = "ThirteenWeeks EndedJanuary 28,2012"
        self.assertTrue(period(current, t, "2013-03-15"))
        self.assertFalse(period(previous, t, "2013-03-15"))
        self.assertFalse(period(current + " " + previous, t, "2013-03-15"))
        t = {**TARGET, "end": "2019-12-31", "secEnd": "2019-12-31", "fq": 4}
        self.assertTrue(period("Quarter ended 12/31/19", t, "2020-02-12"))

    def test_otex_explicit_cc_and_adjustment_columns_never_prove_eps(self):
        # OTEX 0001002638-17-000030: $0.60 actual, $0.61 in CC,
        # 0.43 adjustment bridge; only the actual GAAP/non-GAAP pair counts.
        t = {**TARGET, "end": "2017-06-30", "fy": 2017, "fq": 4, "epsDiluted": 0.17}
        a = table(
            ["", "Q4 FY17", "$ Change", "Q4 FY17 in CC*"],
            [
                ["GAAP-based EPS, diluted", ".17", ".18", ".17"],
                ["Non-GAAP-based EPS, diluted", "0.60", ".15", ".61"],
            ],
        )
        b = table(
            [
                "",
                "Three months ended June 30, 2017 GAAP-basedMeasures",
                "Three months ended June 30, 2017 Adjustments",
                "Three months ended June 30, 2017 Non-GAAP-basedMeasures",
            ],
            [
                [
                    "GAAP-based earnings per share / Non-GAAP-based earnings per share-diluted",
                    ".17",
                    ".43",
                    ".60",
                ],
            ],
        )
        self.assertEqual(
            [x["printed"] for x in extract(a + b, t, "2017-08-03")[0]], [0.60]
        )
        self.assertEqual([x["printed"] for x in extract(b, t, "2017-08-03")[0]], [])

    def test_avtr_fully_diluted_subtotal_requires_explicit_final_share_definition(self):
        # AVTR exact Q4 figures (2020/21); no arithmetic is used.
        for year, gaap, intermediate, adjusted in (
            (2020, 0.06, 0.08, 0.29),
            (2021, 0.13, 0.15, 0.36),
        ):
            t = {
                **TARGET,
                "end": f"{year}-12-31",
                "fq": 4,
                "fy": year,
                "epsDiluted": gaap,
            }
            h = table(
                ["", f"Three months ended December 31, {year}"],
                [
                    ["Diluted earnings per share (GAAP)", f"{gaap:.2f}"],
                    ["Dilutive impact of convertible instruments", "0.02"],
                    [
                        "Fully diluted earnings per share (non-GAAP)",
                        f"{intermediate:.2f}",
                    ],
                    ["Amortization", "0.12"],
                    ["Income tax benefit applicable to pretax adjustments", "(0.02)"],
                    ["Adjusted EPS (non-GAAP)", f"{adjusted:.2f}"],
                ],
            )
            foot = "<p>Adjusted EPS reflects the share count of 642.7, the proforma fully diluted share count that was determined immediately following our IPO.</p>"
            day = f"{year + 1}-02-08"
            self.assertEqual(
                [v["printed"] for v in extract(h + foot, t, day)[0]], [adjusted]
            )
            self.assertEqual(extract(h, t, day)[0], [])
            another = table(
                ["", f"Three months ended December 31, {year}"],
                [["GAAP diluted EPS", f"{gaap:.2f}"], ["Non-GAAP diluted EPS", "0.99"]],
            )
            self.assertEqual(
                set(v["printed"] for v in extract(h + foot + another, t, day)[0]),
                {adjusted, 0.99},
            )

    def test_cohn_pre_tax_is_not_diluted_after_tax_earnings(self):
        for year, gaap, pretax in (
            (2020, 7.64, 4.64),
            (2022, -2.10, -1.13),
            (2023, 2.97, 2.88),
            (2024, -1.21, -1.32),
            (2025, 1.48, 2.97),
        ):
            t = {
                **TARGET,
                "end": f"{year}-12-31",
                "fy": year,
                "fq": 4,
                "epsDiluted": gaap,
            }
            h = table(
                ["", f"Three Months Ended 12/31/{str(year)[-2:]}"],
                [
                    ["Fully diluted net income (loss) per share", f"{gaap:.2f}"],
                    [
                        "Fully diluted adjusted pre-tax income (loss) per share",
                        f"{pretax:.2f}",
                    ],
                ],
            )
            self.assertEqual(extract(h, t, f"{year + 1}-03-01")[0], [])
        for label in (
            "Adjusted diluted pretax income per share",
            "Adjusted income before income taxes per diluted share",
        ):
            self.assertEqual(
                values(
                    table(
                        ["", "Q3 2026"], [["GAAP diluted EPS", "0.56"], [label, "0.87"]]
                    )
                ),
                [],
            )

    def test_cour_htfl_same_quarter_diluted_actual_and_voya_after_tax_section(self):
        for s, year, gaap, actual, label, net in (
            (
                "COUR",
                2021,
                -0.34,
                -0.17,
                "Net loss per share attributable to common stockholders-basic and diluted",
                -47738,
            ),
            (
                "HTFL",
                2025,
                -0.29,
                -0.12,
                "Net loss per share, basic and diluted",
                -24395,
            ),
        ):
            t = {
                **TARGET,
                "end": f"{year}-12-31",
                "fy": year,
                "fq": 4,
                "epsDiluted": gaap,
                "netIncome": net * 1000,
            }
            h = f'<table><tr><th></th><th colspan="3">Three Months Ended December 31, {year}</th></tr><tr><th>(in thousands)</th><th>GAAP</th><th>Adjustments</th><th>Non-GAAP</th></tr><tr><td>Net loss</td><td>{net}</td><td>23</td><td>-24092</td></tr><tr><td>{label}</td><td>{gaap}</td><td>0.23</td><td>{actual}</td></tr></table>'
            self.assertEqual(
                [v["printed"] for v in extract(h, t, f"{year + 1}-03-01")[0]],
                [actual],
                s,
            )
            self.assertEqual(
                extract(
                    h.replace("Non-GAAP", "Other adjustments"), t, f"{year + 1}-03-01"
                )[0],
                [],
            )
        t = {**TARGET, "end": "2022-12-31", "fy": 2022, "fq": 4, "epsDiluted": 1.78}
        h = table(
            [
                "(in millions USD)",
                "Three Months Ended or As of 12/31/2022",
                "Year-to-Date or As of 12/31/2022",
            ],
            [
                ["Net income (loss) available to common shareholders", "190", "474"],
                ["Per common share (diluted)", "1.78", "4.30"],
                ["Adjusted operating earnings: (1)"],
                ["Before income taxes", "206", "908"],
                ["After income taxes", "227", "807"],
                ["Effective tax rate", "-10.2", "11.2"],
                ["Per common share (Adjusted diluted)", "2.13", "7.32"],
            ],
        )
        self.assertEqual([v["printed"] for v in extract(h, t, "2023-03-10")[0]], [2.13])

    def test_original_proof_preferred_only_for_equal_printed_values(self):
        h = table(
            ["", "3Q26"],
            [["GAAP diluted EPS", "0.56"], ["Adjusted diluted EPS", "0.87"]],
        )
        regular = table(
            ["", "Third Quarter 2026"],
            [["GAAP diluted EPS", "0.56"], ["Adjusted diluted EPS", "0.87"]],
        )
        self.assertEqual(
            extract(h + regular, TARGET, FILED)[0][0]["evidence"]["table"], 1
        )
        rowspan = h.replace("3Q26", "Third Quarter 2026").replace(
            "<td></td>", "<td rowspan='2'></td>", 1
        )
        self.assertIn(0.87, values(regular + rowspan))
        self.assertEqual(set(values(h.replace("0.87", "0.89") + regular)), {0.87, 0.89})

    def test_preferred_share_variant_cannot_override_normal_diluted_basis(self):
        # SBCF Q4 FY2025 prints both ordinary and preferred-as-common 0.44.
        h = table(
            ["", "Q4 FY25"],
            [
                ["Earnings per common share-diluted-GAAP basis", "0.31"],
                [
                    "Adjusted earnings per common share-diluted, treating all preferred shares as common1,6",
                    "0.44",
                ],
            ],
        )
        t = {**TARGET, "end": "2025-12-31", "fy": 2025, "fq": 4, "epsDiluted": 0.31}
        self.assertEqual(extract(h, t, "2026-01-22")[0], [])
        standard = h.replace(", treating all preferred shares as common1,6", "")
        self.assertEqual(
            [v["printed"] for v in extract(h + standard, t, "2026-01-22")[0]], [0.44]
        )
