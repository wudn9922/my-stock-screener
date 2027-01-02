"""A loss caption can carry an unsigned magnitude, not a positive profit."""

from unittest import TestCase

import _test_paths  # noqa: F401
import filed_interim_tables as t


class ScopedIncome(TestCase):
    def read(self, rows):
        # 6-K, SciSparc two-period statement (November 2025).
        heading = "<h2>Consolidated statements of profit or loss and other comprehensive loss</h2>"
        return t.read(
            heading
            + "<table><tr><td></td><td>Six months ended 30 June 2025 US$ thousands</td><td>Six months ended 30 June 2024 US$ thousands</td></tr><tr><td>Revenue</td><td>8</td><td>7</td></tr>"
            + rows
            + "</table>",
            "0001213900-25-112079",
            "ea026308401ex99-1_scisparc.htm",
            "2025-11-18",
            "USD",
        )

    def test_loss_magnitudes_do_not_become_positive_income(self):
        rows = (
            "<tr><td>Loss before income taxes</td><td>9,328</td><td>(3,442)</td></tr>"
            "<tr><td>Attributable to:</td></tr><tr><td>Equity holders of the Company</td><td>9,328</td><td>(3,442)</td></tr>"
        )
        got = {(x["field"], x["end"], x["value"]) for x in self.read(rows)}
        self.assertNotIn(("netIncome", "2025-06-30", 9328000), got)
        self.assertNotIn(("pretaxIncome", "2025-06-30", 9328000), got)
        self.assertIn(("netIncome", "2024-06-30", -3442000), got)

    def test_minorities_can_precede_equity_holders_but_not_comprehensive_attribution(
        self,
    ):
        rows = (
            "<tr><td>Total net profit</td><td>3,579</td><td>3,811</td></tr>"
            "<tr><td>Attributable to:</td></tr><tr><td>Non-controlling interests</td><td>263</td><td>299</td></tr>"
            "<tr><td>Shareholders’ equity</td><td>3,316</td><td>3,512</td></tr>"
            "<tr><td>Other comprehensive income</td></tr>"
            "<tr><td>Attributable to:</td></tr><tr><td>Shareholders’ equity</td><td>500</td><td>700</td></tr>"
        )
        vals = {x["value"] for x in self.read(rows) if x["field"] == "netIncome"}
        self.assertEqual(vals, {3316000, 3512000})

    def test_separate_related_party_sales_require_the_explicit_total(self):
        component = "<tr><td>Revenues – related parties</td><td>2</td><td>3</td></tr>"
        total = "<tr><td>Total revenues</td><td>10</td><td>10</td></tr>"
        self.assertEqual(
            [x for x in self.read(component) if x["field"] == "revenue"], []
        )
        values = {
            (x["end"], x["value"])
            for x in self.read(component + total)
            if x["field"] == "revenue"
        }
        self.assertEqual(values, {("2025-06-30", 10000), ("2024-06-30", 10000)})

    def test_total_including_discontinued_restarts_parent_attribution_section(self):
        # AEG explicitly distinguishes these two lines. The first must not
        # qualify a parent total without the second both-scopes declaration.
        continuing = (
            "<tr><td>Profit from continuing operations</td><td>3</td><td>7</td></tr>"
        )
        disc = "<tr><td>Net result from discontinued operations</td><td>(68)</td><td>(206)</td></tr>"
        total = "<tr><td>Net result from continuing and discontinued operations</td><td>(65)</td><td>(199)</td></tr>"
        parent = "<tr><td>Attributable to:</td></tr><tr><td>Shareholders</td><td>(52)</td><td>(201)</td></tr>"
        self.assertFalse(
            any(
                x["field"] == "netIncome" for x in self.read(continuing + disc + parent)
            )
        )
        self.assertEqual(
            {
                x["value"]
                for x in self.read(continuing + disc + total + parent)
                if x["field"] == "netIncome"
            },
            {-52000, -201000},
        )

    def test_financial_period_parent_is_not_the_continuing_subtotal(self):
        rows = (
            "<tr><td>Profit for the financial period - Continuing operations</td><td>1,052</td><td>1,205</td></tr>"
            "<tr><td>Profit for the financial period - Discontinued operations</td><td>–</td><td>16</td></tr>"
            "<tr><td>Profit for the financial period</td><td>1,052</td><td>1,221</td></tr>"
            "<tr><td>Attributable to:</td></tr><tr><td>- Owners of the parent</td><td>829</td><td>1,064</td></tr>"
        )
        self.assertEqual(
            {x["value"] for x in self.read(rows) if x["field"] == "netIncome"},
            {829000, 1064000},
        )
        self.assertFalse(any(x["field"] == "revenue" for x in self.read(rows)))

    def test_plain_sales_with_service_component_cannot_imply_aggregate(self):
        alternative = "<tr><td>Production service revenue</td><td>305,388</td><td>207,100</td></tr>"
        self.assertFalse(any(x["field"] == "revenue" for x in self.read(alternative)))

    def test_combined_title_accepts_pre_oci_financial_statement_and_stops(self):
        p = (
            "<h2>Condensed Consolidated Statements of Comprehensive Income / (Loss)</h2>"
            "<table><tr><td></td><td>Six months ended 30 June 2025 US$ thousands</td>"
            "<td>Six months ended 30 June 2024 US$ thousands</td></tr>"
            "<tr><td>Net sales</td><td>4,825</td><td>4,828</td></tr>"
            "<tr><td>Operating loss</td><td>(21,237)</td><td>(8,890)</td></tr>"
            "<tr><td>Net loss</td><td>(20,000)</td><td>(10,758)</td></tr>"
            "<tr><td>Other comprehensive loss, net of tax:</td></tr>"
            "<tr><td>Attributable profit</td><td>15</td><td>22</td></tr></table>"
        )

        def result(body):
            return t.read(
                body, "0001193805-25-001277", "e664819_ex99-3.htm", "2025-09-09", "USD"
            )

        self.assertIn(
            4825000, {x["value"] for x in result(p) if x["field"] == "revenue"}
        )
        self.assertFalse(any(x["field"] == "netIncome" for x in result(p)))
        self.assertEqual(
            result(
                p.replace("Net sales", "Cash impact of sales").replace(
                    "Operating loss", "Exchange differences"
                )
            ),
            [],
        )

    def test_combined_statement_true_quarter_is_counterevidence_only(self):
        import filed_interim_evidence as evidence
        from test_filed_halfyear_cadence import fixture
        from test_filed_interim_tables import A, B, YD, ACC

        def original(year, accession):
            return (
                "<h2>Condensed consolidated statements of comprehensive income</h2><table>"
                f"<tr><th></th><th>Three months ended 30 June {year} US$m</th><th>Three months ended 30 June {year - 1} US$m</th></tr>"
                "<tr><td>Net sales</td><td>22</td><td>22</td></tr>"
                "<tr><td>Operating profit</td><td>9</td><td>9</td></tr>"
                "<tr><td>Net income</td><td>13</td><td>13</td></tr>"
                "<tr><td>Other comprehensive income</td></tr></table>"
            )

        cells = []
        for y, acc in [(2025, A), (2026, B)]:
            parsed = t.read(original(y, acc), acc, "ex99.htm", f"{y}-07-14", "USD")
            self.assertTrue(parsed)
            self.assertTrue(
                all(c["kind"] == "quarterly" and c["cadenceOnly"] for c in parsed)
            )
            cells.extend(dict(c, standard="IFRS") for c in parsed)
        d, _ = fixture()
        projected, holds = evidence.project(d, cells, {YD: ACC[0]}, "2027-01-02")
        self.assertIsNone(projected)
        self.assertGreater(holds["quarter-cadence-evidence-only"], 0)
