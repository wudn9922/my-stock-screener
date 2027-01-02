"""Small table-header excerpts from named original SEC filings, no whole documents."""

from unittest import TestCase

import _test_paths  # noqa: F401
import filed_interim_tables as t

ACC = "0000000777-26-000003"


def read(body, currency="GBP", *, filed="2026-11-05", names=()):
    return t.read(body, ACC, "ex99.htm", filed, currency, issuer_names=names)


def values(result, field):
    return {(c["end"], c["value"]) for c in result if c["field"] == field}


class OriginalHeaderVariants(TestCase):
    def test_ul_title_only_table_first_half_with_printed_equity_dates(self):
        # UL 2026-07-28 ul-20260630.htm: title printed separately; labels are
        # first-half, not dates; exact open/close dates below in equity statement.
        profit = """<table><tr><td>Consolidated income statement</td></tr></table>
<table><tr><th>€ million</th><th colspan="3">First Half</th></tr>
<tr><td>(unaudited)</td><th>2026</th><th>2025(a)</th><th>Change</th></tr>
<tr><td>Turnover</td><td>25,623</td><td>25,506</td><td>0.5%</td></tr>
<tr><td>Operating profit</td><td>4,885</td><td>4,762</td><td>2.6%</td></tr></table>"""
        equity = """<table><tr><td>Consolidated statement of changes in equity</td></tr></table>
<table><tr><td>First half - 2026</td></tr>
<tr><td>1 January 2026</td><td>17,587</td></tr>
<tr><td>30 June 2026</td><td>18,307</td></tr>
<tr><td>First half - 2025</td></tr>
<tr><td>1 January 2025</td><td>22,555</td></tr>
<tr><td>30 June 2025</td><td>17,613</td></tr></table>"""
        note = "<p>(a) 2025 comparatives have been re-presented to reflect the demerger of the Ice Cream Business Group.</p>"
        got = read(profit + note + equity, "EUR", filed="2026-07-28")
        self.assertEqual(
            values(got, "revenue"),
            {("2026-06-30", 25623000000), ("2025-06-30", 25506000000)},
        )
        self.assertTrue(all(x.get("restated") for x in got if x["end"] == "2025-06-30"))
        self.assertFalse(
            any(x.get("restated") for x in got if x["end"] == "2026-06-30")
        )
        self.assertFalse(read(profit, "EUR", filed="2026-07-28"))
        self.assertFalse(
            read(
                profit.replace(
                    "Consolidated income statement",
                    "Consolidated statement of comprehensive income",
                )
                + equity,
                "EUR",
                filed="2026-07-28",
            )
        )
        self.assertFalse(
            read(
                profit.replace("First Half", "Full year") + equity,
                "EUR",
                filed="2026-07-28",
            )
        )
        # A stray title cannot carry across an unrelated intervening narrative.
        self.assertFalse(
            read(
                profit.replace(
                    "</table>\n<table>", "</table>\n<p>Segment review</p><table>", 1
                )
                + equity,
                "EUR",
                filed="2026-07-28",
            )
        )

    def test_ngg_two_stacked_year_panels_only_statutory_total(self):
        # NGG 2026-11-05 nggtf-20260930.htm: 2026 and 2025 are stubs in two
        # separate row panels in ONE HTML table. Older 2025 layout also
        # prints exceptional-item component columns; those never substitute.
        body = """<p>UNAUDITED CONDENSED CONSOLIDATED INTERIM FINANCIAL STATEMENTS</p>
<table><tr><td colspan="3">Consolidated income statement</td></tr>
<tr><td colspan="3">for the six months ended 30 September</td></tr>
<tr><td>2026</td><td>Notes</td><td>Before exceptional items and remeasurements £m</td><td>Exceptional items and remeasurements £m</td><td>Total£m</td></tr>
<tr><td>Revenue</td><td>2(a),3</td><td>7,996</td><td>142</td><td>8,138</td></tr>
<tr><td>Operating profit</td><td>2(b)</td><td></td><td></td><td>2,359</td></tr>
<tr><td>2025</td><td>Notes</td><td>Before exceptional items and remeasurements £m</td><td>Exceptional items and remeasurements £m</td><td>Total£m</td></tr>
<tr><td>Revenue</td><td>2(a),3</td><td></td><td></td><td>7,065</td></tr>
<tr><td>Operating profit</td><td>2(b)</td><td></td><td></td><td>1,526</td></tr></table>"""
        got = read(body)
        self.assertEqual(
            values(got, "revenue"),
            {("2026-09-30", 8138000000), ("2025-09-30", 7065000000)},
        )
        self.assertFalse(
            values(
                read(body.replace("six months ended", "nine months ended")), "revenue"
            )
        )
        self.assertFalse(
            values(
                read(body.replace("Total£m", "Before exceptional items £m")), "revenue"
            )
        )
        self.assertFalse(
            values(
                read(
                    body.replace(
                        "for the six months ended 30 September", "for the period"
                    )
                ),
                "revenue",
            )
        )

    def test_tlx_thousands_and_change_columns(self):
        # TLX 2026-08-20 tlx-20260630_d2.htm. Primary statement contains P&L
        # then a separate OCI boundary. The adjacent Change columns are not amounts.
        body = """<h2>Interim consolidated statement of comprehensive income for the half-year ended June 30, 2026</h2>
<table><tr><td></td><th colspan="2">Half-year ended</th><th colspan="2">HY 2026 vs. 2025</th></tr>
<tr><td></td><th>June 30 2026</th><th>June 30 2025</th><th>Change</th><th>Change</th></tr>
<tr><td></td><td>US$'000</td><td>US$'000</td><td>US$'000</td><td>%</td></tr>
<tr><td>Revenue from contracts with customers</td><td>477,350</td><td>390,359</td><td>86,991</td><td>22</td></tr>
<tr><td>Profit/(loss) for the period</td><td>38,330</td><td>(2,292)</td><td>40,622</td><td>*</td></tr>
<tr><td>Profit/(loss) for the period attributable to:</td></tr>
<tr><td>Owners of Telix Pharmaceuticals Limited</td><td>38,330</td><td>(2,292)</td><td>40,622</td><td>*</td></tr>
<tr><td>Other comprehensive income:</td></tr>
<tr><td>Total comprehensive income for the period</td><td>9,458</td><td>3,255</td><td>6,203</td><td>191</td></tr>
<tr><td>Owners of Telix Pharmaceuticals Limited</td><td>9,458</td><td>3,255</td><td>6,203</td><td>191</td></tr></table>"""
        got = read(
            body, "USD", filed="2026-08-20", names=("Telix Pharmaceuticals Ltd",)
        )
        self.assertEqual(
            values(got, "revenue"),
            {("2026-06-30", 477350000), ("2025-06-30", 390359000)},
        )
        self.assertFalse(
            read(
                body.replace("Other comprehensive income:", "Income detail:"),
                "USD",
                filed="2026-08-20",
            )
        )
        self.assertFalse(
            read(
                body.replace("half-year", "nine months").replace(
                    "Half-year", "Nine months"
                ),
                "USD",
                filed="2026-08-20",
            )
        )
        self.assertFalse(read(body, "AUD", filed="2026-08-20"))
        # Even if a numeric change column also prints a date, it is still change.
        dated_change = body.replace(
            "<th>Change</th><th>Change</th>",
            "<th>June 30 2026 Change</th><th>Change</th>",
        )
        self.assertEqual(
            values(read(dated_change, "USD", filed="2026-08-20"), "revenue"),
            values(got, "revenue"),
        )

    def test_pso_half_year_and_full_year_total_attribution(self):
        # PSO 2026-07-31 a6516o.htm. Statutory statement has a continuing
        # operations scope, but the separate overall Profit for the period
        # and attribution identify total NI. Unlike that net amount, the
        # revenue row and EPS from continuing operations are not full entity.
        body = """<h2>CONDENSED CONSOLIDATED INCOME STATEMENT for the period ended 30 June 2026</h2>
<table><tr><th>all figures in £ millions</th><th>note</th><th>2026</th><th>2025</th><th>2025</th></tr>
<tr><td></td><td></td><td>half year</td><td>half year</td><td>full year</td></tr>
<tr><td>Continuing operations</td></tr>
<tr><td>Revenue</td><td>2</td><td>1,779</td><td>1,722</td><td>3,577</td></tr>
<tr><td>Operating profit</td><td>2</td><td>252</td><td>240</td><td>507</td></tr>
<tr><td>Profit for the period</td><td></td><td>149</td><td>166</td><td>336</td></tr>
<tr><td>Attributable to:</td></tr>
<tr><td>Equity holders of the company</td><td></td><td>148</td><td>164</td><td>335</td></tr>
<tr><td>Non-controlling interest</td><td></td><td>1</td><td>2</td><td>1</td></tr>
<tr><td>Earnings per share from continuing operations (in pence per share)</td></tr>
<tr><td>Basic</td><td>5</td><td>24.0p</td><td>24.8p</td><td>51.4p</td></tr>
</table><p>Six months ended 30 June 2026. Six months ended 30 June 2025.</p>"""
        got = read(body, filed="2026-07-31")
        self.assertEqual(
            values(got, "netIncome"),
            {("2026-06-30", 148000000), ("2025-06-30", 164000000)},
        )
        self.assertFalse(values(got, "revenue"))
        self.assertFalse(values(got, "epsBasic"))
        self.assertFalse(
            read(
                body.replace(
                    "Profit for the period", "Profit from continuing operations"
                ),
                filed="2026-07-31",
            )
        )

    def test_dual_currency_and_literal_scale_in_original_statement(self):
        # ZYBT ea026916401ex99-1_zhengye.htm, 2025-12-12: printed shared
        # magnitude and currency labels. US$ convenience is not the filed RMB.
        body = """<h2>UNAUDITED CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS AND COMPREHENSIVE INCOME (LOSS) (Amounts in thousands of RMB and US$, except for number of shares and per share data)</h2>
<table><tr><td></td><td colspan="3">For the six months ended June 30,</td></tr>
<tr><td></td><td>2024</td><td colspan="2">2025</td></tr>
<tr><td></td><td>RMB</td><td>RMB</td><td>USD</td></tr>
<tr><td>Income (loss) before income taxes</td><td>13,283</td><td>(30,890)</td><td>(4,310)</td></tr></table>
<p>Translations of balances in the consolidated financial statements and statements of cash flows from RMB into US$ as of and for the six months ended June 30, 2025 are solely for the convenience of the reader.</p>"""
        good = read(body, "CNY", filed="2025-12-12")
        self.assertEqual(
            values(good, "pretaxIncome"),
            {("2024-06-30", 13283000), ("2025-06-30", -30890000)},
        )
        self.assertFalse(read(body, "USD", filed="2025-12-12"))
        self.assertFalse(
            read(
                body.replace("thousands of RMB and US$", "RMB and US$"),
                "CNY",
                filed="2025-12-12",
            )
        )
        self.assertFalse(
            read(body.replace("<td>RMB</td>", "<td></td>"), "CNY", filed="2025-12-12")
        )
        self.assertFalse(
            read(
                body.replace("six months ended", "years ended"),
                "CNY",
                filed="2025-12-12",
            )
        )

    def test_full_dollars_not_thousands_or_unlabelled_dollars(self):
        # AHG ea027108701ex99-1_akso.htm, filed 2026-02-10, explicit full
        # dollars caption. The statutory gross revenue row is not to be
        # substituted for net revenues; this clipped row retains Net Revenues.
        body = """<h2>AKSO HEALTH GROUP AND SUBSIDIARIES UNAUDITED CONDENSED CONSOLIDATED STATEMENTS OF OPERATIONS AND COMPREHENSIVE (LOSS) (Expressed in U.S. dollars, except for shares)</h2>
<table><tr><td></td><td colspan="4">For the six months ended September 30,</td></tr>
<tr><td></td><td colspan="2">2025</td><td colspan="2">2024</td></tr>
<tr><td>LOSS BEFORE INCOME TAXES</td><td>$</td><td>(1,439,967)</td><td>$</td><td>(513,923)</td></tr></table>"""
        self.assertEqual(
            values(read(body, "USD", filed="2026-02-10"), "pretaxIncome"),
            {("2025-09-30", -1439967), ("2024-09-30", -513923)},
        )
        self.assertFalse(
            read(
                body.replace("(Expressed in U.S. dollars, except for shares)", ""),
                "USD",
                filed="2026-02-10",
            )
        )
        self.assertFalse(read(body, "CAD", filed="2026-02-10"))
        # A filing note describing a reconciliation of disposed entities,
        # not the principal consolidated statement, never supplies revenue.
        note = body.replace(
            "AKSO HEALTH GROUP AND SUBSIDIARIES UNAUDITED CONDENSED",
            "The following is a reconciliation of the amounts of major classes of operations of disposed entities in the",
        )
        self.assertFalse(read(note, "USD", filed="2026-02-10"))

    def test_zgn_semi_annual_statement_of_profit(self):
        # ZGN 0001193125-26-000036 zgn-20260630.htm, 2026-09-03.
        body = """<h2>SEMI-ANNUAL CONDENSED CONSOLIDATED STATEMENT OF PROFIT for the six months ended June 30, 2026 and 2025 (Unaudited)</h2>
<table><tr><td></td><td colspan="2">For the six months ended June 30,</td></tr>
<tr><td>(€ thousands)</td><td>2026</td><td>2025</td></tr>
<tr><td>Revenues</td><td>987,290</td><td>927,690</td></tr></table>"""
        self.assertEqual(
            values(read(body, "EUR", filed="2026-09-03"), "revenue"),
            {("2026-06-30", 987290000), ("2025-06-30", 927690000)},
        )
        self.assertFalse(
            read(
                body.replace(
                    "STATEMENT OF PROFIT", "STATEMENT OF PROFIT APPROPRIATION"
                ),
                "EUR",
                filed="2026-09-03",
            )
        )
        self.assertFalse(
            read(
                body.replace("SEMI-ANNUAL", "ANNUAL").replace(
                    "six months", "twelve months"
                ),
                "EUR",
                filed="2026-09-03",
            )
        )

    def test_no_borrowing_sibling_column_unit_or_duration(self):
        body = """<h2>Consolidated income statement</h2><table>
<tr><td></td><td>Six months ended 30 June 2026 US$m</td><td>Six months ended 30 June 2025</td></tr>
<tr><td>Revenue</td><td>120</td><td>110</td></tr></table>"""
        self.assertEqual(
            values(read(body, "USD"), "revenue"), {("2026-06-30", 120000000)}
        )
        no_duration = body.replace("Six months ended 30 June 2025", "30 June 2025 US$m")
        self.assertEqual(
            values(read(no_duration, "USD"), "revenue"), {("2026-06-30", 120000000)}
        )

    def test_psocash_flow_shared_million_scale_not_invented_currency(self):
        # PSO a6516o.htm primary cash flow table's heading is followed by
        # 'Cash flows from operating activities'; the word "from" must not
        # be misinterpreted as currency FRO times m.
        body = """<h2>CONDENSED CONSOLIDATED CASH FLOW STATEMENT for the period ended 30 June 2026</h2>
<table><tr><td>all figures in £ millions</td><td>2026</td><td>2025</td><td>2025</td></tr>
<tr><td></td><td>half year</td><td>half year</td><td>full year</td></tr>
<tr><td>Cash flows from operating activities</td></tr>
<tr><td>Profit before tax</td><td>205</td><td>218</td><td>457</td></tr>
<tr><td>Net cash generated from operating activities</td><td>342</td><td>192</td><td>500</td></tr>
<tr><td>Purchase of property, plant and equipment</td><td>(26)</td><td>(14)</td><td>(62)</td></tr></table>
<p>Six months ended 30 June 2026. Six months ended 30 June 2025.</p>"""
        got = read(body, filed="2026-07-31")
        self.assertEqual(
            values(got, "operatingCashFlow"),
            {("2026-06-30", 342000000), ("2025-06-30", 192000000)},
        )
        self.assertEqual(
            values(got, "capex"), {("2026-06-30", 26000000), ("2025-06-30", 14000000)}
        )
        self.assertFalse(read(body.replace("£ millions", "millions")))
        self.assertFalse(read(body.replace("£ millions", "US$ millions")))

    def test_no_arbitrary_prior_year_calendar_date(self):
        body = """<p>Board appointment occurred on 27 June 2025.</p>
<h2>Consolidated income statement for the six months ended 30 June 2026</h2>
<table><tr><td>US$ millions</td><td>2026</td><td>2025</td></tr>
<tr><td>Revenue</td><td>98</td><td>99</td></tr></table>"""
        self.assertEqual(
            values(read(body, "USD", filed="2026-08-01"), "revenue"),
            {("2026-06-30", 98000000)},
        )
        self.assertEqual(
            values(
                read(
                    body.replace(
                        "Board appointment occurred on", "Comparative half-year ended"
                    ),
                    "USD",
                    filed="2026-08-01",
                ),
                "revenue",
            ),
            {("2026-06-30", 98000000), ("2025-06-27", 99000000)},
        )

    def test_lanv_euro_thousands_split_stub_and_segment_exclusions(self):
        # LANV tm2421921d1_ex99-1.htm: scale printed in the label stub.
        body = """<h2>Unaudited condensed consolidated income statement</h2><table>
<tr><td>Euro thousands</td><td>Six months ended 30 June 2024</td><td>Six months ended 30 June 2023</td></tr>
<tr><td>except for loss per share</td></tr>
<tr><td>Revenue</td><td>170,976</td><td>215,491</td></tr></table>"""
        got = read(body, "EUR", filed="2024-08-26")
        self.assertEqual(
            values(got, "revenue"),
            {("2024-06-30", 170976000), ("2023-06-30", 215491000)},
        )
        self.assertFalse(read(body, "USD", filed="2024-08-26"))
        for scope in ("segment A", "segment results", "by reportable segment"):
            self.assertFalse(
                read(
                    body.replace(
                        "income statement</h2>", f"income statement – {scope}</h2>"
                    ),
                    "EUR",
                    filed="2024-08-26",
                )
            )

    def test_no_q2_inherited_half_year_or_unrelated_restatement(self):
        body = """<p>(a) 2025 comparatives have been restated to reflect adjusted measures in our separate segmental results.</p>
<h2>Consolidated income statement for half-year ended 30 June 2026</h2><table>
<tr><td>US$m</td><td>Six months ended 30 June 2026</td><td>June 30, 2025(a)</td></tr>
<tr><td>Revenue</td><td>98</td><td>99</td></tr></table>"""
        good = read(body, "USD")
        self.assertEqual(
            values(good, "revenue"),
            {("2026-06-30", 98000000), ("2025-06-30", 99000000)},
        )
        self.assertFalse(any(x.get("restated") for x in good))
        self.assertEqual(
            values(
                read(body.replace("June 30, 2025(a)", "June 30, 2025 Q2"), "USD"),
                "revenue",
            ),
            {("2026-06-30", 98000000)},
        )

    def test_explicit_convenience_column_and_conflicting_primary_currency(self):
        body = """<p>The financial statements are presented in Renminbi. Translation into US dollars is provided for convenience of the reader.</p>
<h2>Consolidated income statement</h2><table><tr><td></td><td>Six months ended 30 June 2026 RMB millions</td><td>Six months ended 30 June 2026 US$ millions (convenience translation)</td></tr>
<tr><td>Revenue</td><td>700</td><td>98</td></tr></table>"""
        self.assertFalse(read(body, "USD"))
        self.assertEqual(
            values(read(body, "CNY"), "revenue"), {("2026-06-30", 700000000)}
        )

    def test_mob_adjacent_three_row_statutory_title_full_dollars(self):
        # MOB ea025145501ex99-1_mobilicom.htm, 2025-08-12: actual title
        # occupies three rows in a separate immediately preceding table.
        body = """<table><tr><td>Mobilicom Limited</td></tr>
<tr><td>Unaudited interim condensed consolidated statement of profit or loss and other comprehensive income</td></tr>
<tr><td>For the half-year ended June 30, 2025 (In US dollars, except for EPS data)</td></tr></table>
<table><tr><td>Note</td><td>June 30, 2025</td><td>June 30, 2024</td></tr>
<tr><td></td><td>$</td><td>$</td></tr>
<tr><td>Revenue</td><td>1,450,561</td><td>1,804,765</td></tr>
<tr><td>Net loss</td><td>(68,746)</td><td>(1,653,875)</td></tr>
<tr><td>Other comprehensive income/ (loss)</td></tr>
<tr><td>Total comprehensive income/ (loss) for the half-year attributable to the owners of Mobilicom Limited</td><td>140,727</td><td>(1,824,465)</td></tr></table>"""
        good = read(body, "USD", filed="2025-08-12", names=("Mobilicom Limited",))
        self.assertEqual(
            values(good, "revenue"), {("2025-06-30", 1450561), ("2024-06-30", 1804765)}
        )
        self.assertFalse(values(good, "netIncome"))
        self.assertFalse(
            read(
                body.replace(
                    "</table>\n<table>",
                    "</table>\n<p>Analysis of a segment</p><table>",
                    1,
                ),
                "USD",
                filed="2025-08-12",
            )
        )
        self.assertFalse(
            read(
                body.replace("June 30, 2024</td>", "2024</td>"),
                "USD",
                filed="2025-08-12",
            )
        )

    def test_puk_wide_year_column_balance_date_proves_comparison(self):
        # PUK 2026-08-27 hyprelimreport.htm. Income table's 2025 $m
        # spans half-year and full-year columns; the matching statutory
        # balance sheet prints exact June and December days under that year.
        body = """<p>All results are presented in US dollars.</p>
<h2>Condensed consolidated income statement</h2><table>
<tr><td>Note</td><th>2026 $m</th><th colspan="2">2025 $m</th></tr>
<tr><td></td><td>Half year</td><td>Half year</td><td>Full year</td></tr>
<tr><td>Insurance revenue</td><td>5,904</td><td>5,326</td><td>11,080</td></tr>
<tr><td>Profit for the period</td><td>995</td><td>1,359</td><td>4,119</td></tr>
<tr><td>Attributable to:</td></tr>
<tr><td>Equity holders of the Company</td><td>954</td><td>1,284</td><td>3,978</td></tr></table>
<h2>Condensed consolidated statement of financial position</h2><table>
<tr><td>Note</td><td>2026 $m</td><td colspan="2">2025 $m</td></tr>
<tr><td></td><td>30 Jun</td><td>30 Jun</td><td>31 Dec</td></tr>
<tr><td>Assets</td><td>999</td><td>888</td><td>777</td></tr></table>
<p>Six months ended 30 June 2026.</p>"""
        good = read(body, "USD", filed="2026-08-27")
        self.assertEqual(
            values(good, "netIncome"),
            {("2026-06-30", 954000000), ("2025-06-30", 1284000000)},
        )
        self.assertFalse(values(good, "revenue"))
        # Remove exact prior date from the balance sheet: cannot infer
        # that a prior date mentioned elsewhere is the same half-year.
        ambiguous = (
            body.replace("<td>30 Jun</td><td>31 Dec</td>", "<td></td><td>31 Dec</td>")
            + "<p>Board meeting on 30 June 2025.</p>"
        )
        self.assertEqual(
            values(read(ambiguous, "USD", filed="2026-08-27"), "netIncome"),
            {("2026-06-30", 954000000)},
        )
