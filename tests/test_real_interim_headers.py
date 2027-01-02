"""Small structural excerpts from the 2027-01-02 replay pack, not source documents."""

from unittest import TestCase

import _test_paths  # noqa: F401
import filed_interim_tables as t

ACC = "0000000777-26-000003"


def read(title, rows, *, context="", currency="USD", symbol=None, issuer_names=(), filed="2025-09-01"):
    return t.read(
        f"<p>{context}</p><h2>{title}</h2><table>{rows}</table>",
        ACC,
        "ex99.htm",
        filed,
        currency,
        issuer_symbol=symbol, issuer_names=issuer_names,
    )


def values(cells, field):
    return {(c["end"], c["value"]) for c in cells if c["field"] == field}


class OriginalTableHeaders(TestCase):
    def test_wds_glued_year_currency_and_missing_comparison_date(self):
        # WDS 2025-08-19 d18162dex991.htm; comparative period also printed in text.
        title = "Condensed consolidated income statement for the half-year ended 30 June 2025"
        rows = """<tr><th>Notes</th><th colspan="2">2025US$m</th><th colspan="2">2024US$m</th></tr>
<tr><td>Operating revenue</td><td></td><td>6,590</td><td></td><td>5,988</td></tr>
<tr><td>Profit attributable to:</td></tr>
<tr><td>Equity holders of the parent</td><td></td><td>1,316</td><td></td><td>1,937</td></tr>"""
        # Geometry of financial values must fit the header coordinates.
        # This excerpt omits spacer columns but not header boundaries.
        good = read(
            title, rows, context="Comparisons are to half-year ended 30 June 2024."
        )
        self.assertEqual(
            values(good, "revenue"),
            {("2025-06-30", 6590000000), ("2024-06-30", 5988000000)},
        )
        self.assertEqual(
            values(good, "netIncome"),
            {("2025-06-30", 1316000000), ("2024-06-30", 1937000000)},
        )
        self.assertEqual(
            values(read(title, rows), "revenue"), {("2025-06-30", 6590000000)}
        )

    def test_snn_shifted_dates_and_wrong_scope(self):
        # SNN 2025-08-05 snn-20250805x6k.htm
        title = "Unaudited Group Income Statement for the Half Year ended 28 June 2025"
        rows = """<tr><td></td><th>Half year</th><th>Half year</th></tr>
<tr><td></td><td>2025</td><td>2024</td></tr>
<tr><td>Notes</td><td>$m</td><td>$m</td></tr>
<tr><td>Revenue</td><td>2,961</td><td>2,827</td></tr>
<tr><td>Operating profit</td><td>429</td><td>328</td></tr>
<tr><td>Attributable profit for the period</td><td>293</td><td>214</td></tr>
<tr><td>Earnings per ordinary share</td></tr>
<tr><td>Basic</td><td>33.5</td><td>24.5</td></tr>
<tr><td>Diluted</td><td>33.3</td><td>24.5</td></tr>"""
        context = "All results are presented in US dollars. For the half year ended 29 June 2024. Basic earnings per share was 33.5¢."
        good = read(title, rows, context=context)
        self.assertEqual(
            values(good, "revenue"),
            {("2025-06-28", 2961000000), ("2024-06-29", 2827000000)},
        )
        self.assertEqual(
            values(good, "netIncome"),
            {("2025-06-28", 293000000), ("2024-06-29", 214000000)},
        )
        self.assertEqual(
            values(good, "epsDiluted"), {("2025-06-28", 0.333), ("2024-06-29", 0.245)}
        )
        self.assertFalse(read("Adjusted " + title, rows, context=context))
        self.assertFalse(
            values(
                read(
                    title,
                    rows,
                    context=context.replace("Basic earnings per share was 33.5¢", ""),
                ),
                "epsDiluted",
            )
        )

    def test_puk_half_not_full_year(self):
        # PUK hyprelimreport.htm 2026: one year header spans H1 and full-year comparison.
        rows = """<tr><td></td><th>2026 $m</th><th colspan="2">2025 $m</th></tr>
<tr><td>Note</td><td>Half year</td><td>Half year</td><td>Full year</td></tr>
<tr><td>Insurance revenue</td><td>5,904</td><td>5,326</td><td>11,080</td></tr>
<tr><td>Attributable to:</td></tr>
<tr><td>Equity holders of the Company</td><td>954</td><td>1,284</td><td>3,978</td></tr>"""
        context = "All results are presented in US dollars. Six months ended 30 June 2026. Six months ended 30 June 2025."
        good = read(
            "Condensed consolidated income statement",
            rows,
            context=context,
            filed="2026-09-01",
        )
        self.assertEqual(
            values(good, "netIncome"),
            {("2026-06-30", 954000000), ("2025-06-30", 1284000000)},
        )
        self.assertFalse(values(good, "revenue"))
        self.assertNotIn(3978000000, [c["value"] for c in good])

    def test_pso_continuing_only_and_annual_rejected(self):
        # PSO 2026-07-31: continuing operations is expressly a subtotal scope.
        rows = """<tr><td>all figures in £ millions</td><th>2026</th><th>2025</th><th>2025</th></tr>
<tr><td>note</td><td>half year</td><td>half year</td><td>full year</td></tr>
<tr><td>Continuing operations</td></tr>
<tr><td>Revenue</td><td>1,779</td><td>1,722</td><td>3,577</td></tr>
<tr><td>Operating profit</td><td>252</td><td>240</td><td>507</td></tr>"""
        title = (
            "Condensed consolidated income statement for the period ended 30 June 2026"
        )
        ctx = "Six months ended 30 June 2026. Six months ended 30 June 2025."
        self.assertFalse(
            read(title, rows, context=ctx, currency="GBP", filed="2026-09-01")
        )
        good = read(
            title,
            rows.replace("<tr><td>Continuing operations</td></tr>", ""),
            context=ctx,
            currency="GBP",
            filed="2026-09-01",
        )
        self.assertEqual(
            values(good, "revenue"),
            {("2025-06-30", 1722000000), ("2026-06-30", 1779000000)},
        )

    def test_aeg_1h_header_and_nonordinary_class(self):
        # AEG 2025 d13937d6k.htm: insurance has separate revenues, no single total.
        rows = """<tr><td>Amounts in EUR millions (except per share data)</td><th>1H 2025</th><th>1H 2024</th></tr>
<tr><td>Insurance revenue</td><td>4,769</td><td>5,043</td></tr>
<tr><td>Net income/ (loss) attributable to:</td></tr>
<tr></tr>
<tr><td>Owners of Aegon Ltd.</td><td>584</td><td>(52)</td></tr>
<tr><td>Earnings per share (EUR per share)</td></tr>
<tr><td>Basic earnings per common share</td><td>0.36</td><td>(0.05)</td></tr>
<tr><td>Diluted earnings per common share</td><td>0.36</td><td>(0.05)</td></tr>
<tr><td>Diluted earnings per common share B</td><td>0.01</td><td>0.10</td></tr>"""
        ctx = "Aegon Ltd. six-month period ended June 30, 2025; six months ended June 30, 2024."
        good = read(
            "Condensed consolidated income statement",
            rows,
            context=ctx,
            currency="EUR",
            symbol="AEG", issuer_names=("AEGON LTD.",),
        )
        self.assertEqual(
            values(good, "netIncome"),
            {("2025-06-30", 584000000), ("2024-06-30", -52000000)},
        )
        self.assertNotIn(0.01, [c["value"] for c in good])
        self.assertFalse(values(good, "revenue"))
        self.assertFalse(
            read(
                "Core profit consolidated income statement",
                rows,
                context=ctx,
                currency="EUR",
                symbol="AEG", issuer_names=("AEGON LTD.",),
            )
        )

    def test_sbsw_dual_currency_half_year_columns_and_negative(self):
        # SBSW 2025 form6-kh135.htm: left dollar, right rand, label in middle.
        rows = """<tr><th colspan="2">US dollar</th><td></td><th colspan="2">SA rand</th></tr>
<tr><th colspan="2">Six months ended</th><td></td><th colspan="2">Six months ended</th></tr>
<tr><td>Jun 2024</td><td>Jun 2025</td><td>Notes</td><td>Jun 2025</td><td>Jun 2024</td></tr>
<tr><td>2,949</td><td>2,978</td><td>Revenue</td><td>54,767</td><td>55,204</td></tr>
<tr><td></td><td></td><td>(Loss)/profit for the period attributable to:</td></tr>
<tr><td>(390)</td><td>(194)</td><td>- Owners of Sibanye-Stillwater</td><td>(3,591)</td><td>(7,335)</td></tr>"""
        ctx = "Sibanye-Stillwater: Six months ended 30 June 2025 compared with six months ended 30 June 2024."
        title = "Condensed consolidated interim income statement Figures are in millions unless otherwise stated"
        good = read(title, rows, context=ctx, currency="ZAR", symbol="SBSW", issuer_names=("Sibanye Stillwater Ltd",))
        self.assertEqual(
            values(good, "revenue"),
            {("2025-06-30", 54767000000), ("2024-06-30", 55204000000)},
        )
        self.assertEqual(
            values(good, "netIncome"),
            {("2025-06-30", -3591000000), ("2024-06-30", -7335000000)},
        )
        self.assertFalse(read(title, rows, context=ctx, currency="EUR", symbol="SBSW"))

    def test_rowspan_and_split_parentheses(self):
        # Structural excerpt: label and date span rows, close parenthesis in adjacent cell.
        rows = """<tr><th rowspan="2">Notes</th><th colspan="2">Six months ended 30 June 2025</th></tr>
<tr><th colspan="2">US$m</th></tr>
<tr><td>Profit attributable to owners of the parent</td><td>(3,272</td><td>)</td></tr>"""
        title = "Condensed consolidated income statement"
        self.assertEqual(
            values(read(title, rows), "netIncome"), {("2025-06-30", -3272000000)}
        )
        self.assertFalse(read(title, rows.replace('rowspan="2"', 'rowspan="20"')))

    def test_ihg_currency_symbol_proved_by_matching_statutory_summary(self):
        # IHG 2025-08-07 a3165u.htm; the $1:£ note belongs to this summary,
        # whose two total-revenue amounts match the statutory report.
        headers = """<tr><th></th><th>2025</th><th>2024</th></tr>
<tr><td></td><td>6 months ended 30 June</td><td>6 months ended 30 June</td></tr>
<tr><td></td><td>$m</td><td>$m</td></tr>"""
        total = "<tr><td>Total revenue</td><td>2,519</td><td>2,322</td></tr>"
        end = "<tr><td>Operating profit</td><td>623</td><td>525</td></tr>"
        summary = (
            "Income statement summary<table>"
            + headers
            + total
            + "<tr><td>Average US dollar to sterling exchange rate</td><td>$1: £0.77</td><td>$1: £0.79</td></tr></table>"
        )
        title = "Group income statement for the six months ended 30 June 2025"
        good = read(
            title,
            headers + total + end,
            context="Comparative six months ended 30 June 2024. " + summary,
        )
        self.assertEqual(
            values(good, "revenue"),
            {("2025-06-30", 2519000000), ("2024-06-30", 2322000000)},
        )
        self.assertFalse(
            read(
                title,
                headers + total + end,
                context="Average US dollar to sterling exchange rate $1: £0.77",
            )
        )
        self.assertFalse(
            read(
                title, headers + total + end, context=summary.replace("2,519", "2,520")
            )
        )
        self.assertFalse(
            read(
                "Adjusted unaudited group consolidated income statement for the six months ended 30 June 2025",
                headers + total + end,
                context="All results are presented in US dollars.",
            )
        )
        # An unrelated statement elsewhere in the caption isn't an adjusted label.
        self.assertTrue(
            read(
                title,
                headers + total + end,
                context="Adjusted operating profit is a non-GAAP metric. All results are presented in US dollars.",
            )
        )

    def test_rto_unlabelled_continuing_revenue_not_group_total(self):
        # RTO 2026 a4551o.htm: initial revenue row lacks the prior year's
        # 'Continuing operations' section heading, but both profit scopes follow.
        rows = """<tr><th></th><th>Six months ended 30 June 2026 USDm</th><th>Six months ended 30 June 2025 USDm</th></tr>
<tr><td>Revenue</td><td>3,589</td><td>3,364</td></tr>
<tr><td>Operating profit</td><td>349</td><td>304</td></tr>
<tr><td>Profit before income tax</td><td>263</td><td>216</td></tr>
<tr><td>Profit from continuing operations</td><td>196</td><td>164</td></tr>
<tr><td>Profit from discontinued operations</td><td>-</td><td>24</td></tr>
<tr><td>Profit for the period</td><td>196</td><td>188</td></tr>
<tr><td>Profit for the period attributable to:</td></tr>
<tr><td>Equity holders of the Company</td><td>196</td><td>188</td></tr>"""
        cells = read(
            "Condensed consolidated statement of profit or loss",
            rows,
            filed="2026-09-01",
        )
        self.assertFalse(values(cells, "revenue"))
        self.assertFalse(values(cells, "operatingIncome"))
        self.assertFalse(values(cells, "pretaxIncome"))
        self.assertEqual(
            values(cells, "netIncome"),
            {("2026-06-30", 196000000), ("2025-06-30", 188000000)},
        )
