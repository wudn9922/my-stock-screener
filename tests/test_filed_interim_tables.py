from datetime import UTC, date, datetime
from unittest import TestCase
from urllib.error import HTTPError

import _test_paths  # noqa: F401
import filed_cadence_release as cadence
import filed_interim_evidence as gate
import filed_interim_tables as tables
import fill_foreign_release_quarters as lane
import foreign_half_years as halves
from test_filed_halfyear_cadence import fixture
from test_foreign_history_fill import ACC

A = "0000000777-25-000002"
B = "0000000777-26-000003"
DATE = "2026-06-30"
YD = "2025-12-31"
NOW = datetime(2027, 1, 2, tzinfo=UTC)


def sample(
    year,
    values,
    *,
    title="Condensed consolidated interim income statement",
    units="US$M",
    duration="Six months ended",
    income="Operating profit",
    year_end=False,
):
    d = "31 December" if year_end else "30 June"
    # Same multi-period geometry as CCEP: a shared heading, date cells spanning
    # adjacent alignment cells, notes before current and comparative columns.
    return (
        f"<p>Prepared in accordance with IAS 34.</p><h2>{title}</h2><table>"
        f"<tr><th></th><th>Notes</th><th colspan='4'>{duration}</th></tr>"
        f"<tr><td></td><td></td><td colspan='2'>{d} {year}</td><td colspan='2'>{d} {year - 1}</td></tr>"
        f"<tr><td></td><td></td><td colspan='2'>{units}</td><td colspan='2'>{units}</td></tr>"
        + "".join(
            f"<tr><td>{label}</td><td>9</td><td></td><td>{v}</td><td></td><td>{prev}</td></tr>"
            for label, v, prev in zip(
                (
                    "Revenue",
                    income,
                    "Profit attributable to owners of the parent",
                    "Diluted earnings per ordinary share (USD)",
                    "Adjusted operating profit",
                ),
                values,
                (21, 3, 2, "0.5", 90),
                strict=True,
            )
        )
        + "</table>"
    )


def receipts(doc, period="Six months ended"):
    docs = ((2025, A, (21, 3, 2, "0.5", 90)), (2026, B, (30, 6, 4, "0.8", 99)))
    return [
        c
        for year, acc, values in docs
        for c in gate.packet(
            sample(year, values, duration=period),
            acc,
            "report.htm",
            f"{year}-07-20",
            doc,
        )
    ]


class StatutoryTablesTests(TestCase):
    def test_printed_and_verified_independent_comparison_and_no_derived_h2(self):
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        cells = receipts(d)
        n, why = gate.project(d, cells, {YD: ACC[0]}, "2027-01-01")
        self.assertIsNotNone(n, why)
        h = n["halfYear"]
        self.assertEqual(h["end"], ["2025-06-30", DATE])
        self.assertEqual(h["values"]["revenue"], [21_000_000, 30_000_000])
        self.assertEqual(h["values"]["netIncome"], [2_000_000, 4_000_000])
        self.assertEqual(h["values"]["epsDiluted"], [0.5, 0.8])
        receipt = h["filedInterim"][1]["epsDiluted"]
        self.assertEqual(
            [receipt[k] for k in ("epsBasis", "raw", "file", "accession")],
            ["ordinary", "0.8", "report.htm", B],
        )
        self.assertEqual(receipt["comparison"]["accession"], A)
        self.assertEqual(n["quarterly"], d["quarterly"])
        self.assertIsNone(gate.project(n, cells, {YD: ACC[0]}, "2027-01-01")[0])

    def test_contradictions_no_single_publication_and_negative_implied_h2(self):
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        cells = receipts(d)
        self.assertIsNone(
            gate.project(d, [c for c in cells if c["accession"] == B], {YD: A}, DATE)[0]
        )
        for c in cells:
            if (
                c["accession"] == B
                and c["end"] == "2025-06-30"
                and c["field"] == "operatingIncome"
            ):
                c["value"] += 1
        d["annual"]["values"]["revenue"][0] = 19_000_000
        n, why = gate.project(d, cells, {YD: A}, "2027-01-01")
        self.assertIn("negative-implied-second-half-revenue", why)
        self.assertEqual(n["halfYear"]["end"], [DATE])
        self.assertNotIn("operatingIncome", n["halfYear"]["values"])

    def test_quarterly_printed_income_only_and_raw_share_basis_outside_ttm(self):
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        cells = receipts(d, "Three months ended") + receipts(d)
        d["annual"]["values"]["revenue"][0] = 100_000_000
        n, why = gate.project(d, cells, {YD: A}, "2027-01-01")
        self.assertNotIn("halfYear", n)
        q = n["quarterly"]
        self.assertEqual(q["fq"], [2, 2])
        self.assertNotIn("epsDiluted", q["values"])
        self.assertEqual(q["reportedPerShare"][1]["epsDiluted"]["value"], 0.8)
        self.assertIn("quarter-or-ytd-not-half-only", why)

    def test_excludes_annual_9m_wrong_currency_unverified_gaap_and_nonstatutory(self):
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        vals = (20, 5, 3, "0.5", 80)
        for html in [
            sample(2026, vals, duration="Nine months ended"),
            sample(2026, vals, duration="Year ended"),
            sample(2026, vals, units="EURm"),
            sample(2026, vals, title="Adjusted consolidated income statement"),
            sample(2026, vals).replace("IAS 34", "Indian Accounting Standards"),
        ]:
            self.assertFalse(gate.packet(html, B, "report.htm", "2026-08-01", d))
        raw = tables.read(sample(2026, vals), B, "report.htm", "2026-08-01", "USD")
        self.assertNotIn("Adjusted operating profit", [c["label"] for c in raw])
        self.assertNotIn(9000000, [c["value"] for c in raw])
        self.assertIsNone(tables.numeric("1,2,11"))
        self.assertIsNone(tables.numeric("1234,000"))

    def test_balance_and_cash_flow_require_tied_period_attachment(self):
        d, _ = fixture()
        d["annual"]["values"]["revenue"][0] = 100_000_000
        c = receipts(d)
        for x in list(c):
            if x["field"] != "revenue":
                continue
            c += [
                dict(x, field="operatingCashFlow", value=-x["value"]),
                dict(x, kind="instant", field="totalLiabilities"),
            ]
        n, _ = gate.project(d, c, {YD: A}, "2027-01-01")
        self.assertEqual(n["halfYear"]["values"]["operatingCashFlow"][-1], -30_000_000)
        self.assertEqual(n["halfYear"]["values"]["totalLiabilities"][-1], 30_000_000)
        self.assertNotIn("totalDebt", n["halfYear"]["values"])

    def test_printed_only_switch_leaves_companyfacts_behavior_intact(self):
        d, archive = fixture()
        self.assertIn(
            "2025-12-31", halves.apply(d, 777, archive, NOW)[0]["halfYear"]["end"]
        )
        self.assertNotIn(
            "2025-12-31",
            halves.apply(d, 777, archive, NOW, printed_h2_only=True)[0]["halfYear"][
                "end"
            ],
        )

    def test_previous_success_becomes_due_on_new_period_not_on_stale_history_cutoff(
        self,
    ):
        d = {"halfYear": {"end": ["2025-12-31"], "values": {"netIncome": [7]}}}
        self.assertFalse(cadence.due_interim(d, date(2026, 3, 1), True))
        self.assertTrue(cadence.due_interim(d, date(2026, 7, 5), True))
        self.assertFalse(cadence.due_interim(d, date(2026, 7, 5), False))
        self.assertTrue(
            cadence.due_interim(
                {"quarterly": {"end": ["2026-06-30"], "values": {"totalAssets": [42]}}},
                date(2026, 7, 5),
                False,
            )
        )

    def test_429_aborts_without_retries(self):
        def deny(req):
            raise HTTPError(req.full_url, 429, "Too many requests", {}, None)

        sec = lane.Sec(
            "test", 500, opener=deny, sleep=lambda seconds: self.fail("must stop")
        )
        with self.assertRaises(lane.releases.Forbidden):
            sec.get("https://www.sec.gov/test")
        self.assertEqual(sec.requests, 1)


class RealLayouts(TestCase):
    def test_ownership_geometry_not_comprehensive_income_or_negative_assets(self):
        d, _ = fixture()
        html = sample(2026, (30, 6, 4, "0.8", 80)).replace(
            "Profit attributable to owners of the parent",
            "Attributable to BHP shareholders",
        )
        c = tables.read(html, B, "report.htm", "2026-07-20", "USD", issuer_symbol="BHP")
        self.assertEqual(
            [x["value"] for x in c if x["field"] == "netIncome"], [4e6, 2e6]
        )
        self.assertFalse(
            any(
                x["field"] == "netIncome"
                for x in tables.read(
                    html, B, "report.htm", "2026-07-20", "USD", issuer_symbol="RIO"
                )
            )
        )
        h = html.replace(
            "<tr><td>Attributable to BHP shareholders",
            "<tr><td>Attributable to:</td></tr><tr><td>Equity holders of the parent",
        ).replace(
            "</table>",
            "<tr><td>Other comprehensive income:</td></tr><tr><td>Attributable to:</td></tr><tr><td>Shareholders</td><td>9</td><td></td><td>100</td><td></td><td>95</td></tr></table>",
        )
        self.assertEqual(
            [
                x["value"]
                for x in gate.packet(h, B, "report.htm", "2026-07-20", d)
                if x["field"] == "netIncome"
            ],
            [4e6, 2e6],
        )
        balance = sample(
            2026,
            ("25", "(8)", 4, "0.8", 80),
            title="Consolidated balance sheet",
            income="Total liabilities",
        ).replace("Revenue", "Total assets")
        self.assertFalse(
            [
                x
                for x in tables.read(balance, B, "report.htm", "2026-07-20", "USD")
                if x["field"] == "totalLiabilities" and x["value"] < 0
            ]
        )

    def test_ifrs_uk_statement_and_coexisting_annual_basis_reference(self):
        text = "Prepared in accordance with UK adopted IAS 34. The annual statements are prepared in accordance with UK adopted International Accounting Standards and IFRS Accounting Standards as issued by the International Accounting Standards Board."
        self.assertEqual(gate.standard(text), "IFRS")
        self.assertNotEqual(
            gate.standard(
                text.replace(
                    "as issued by the International Accounting Standards Board", ""
                )
            ),
            "IFRS",
        )

    def test_relx_prior_first_and_separate_annual_column(self):
        # RELX H1 2026: annual / label / note / previous half / current half,
        # as printed in SEC accession 0000929869-26-000054; amounts in GBPm.
        html = """<h2>Condensed consolidated income statement</h2><table>
        <tr><td>Year ended 31 December</td><td></td><td></td><td colspan=2>Six months ended 30 June</td></tr>
        <tr><td>2025</td><td></td><td></td><td>2025</td><td>2026</td></tr>
        <tr><td>GBPm</td><td></td><td>Note</td><td>GBPm</td><td>GBPm</td></tr>
        <tr><td>9,590</td><td>Revenue</td><td>2</td><td>4,741</td><td>4,871</td></tr>
        <tr><td>3,027</td><td>Operating profit</td><td></td><td>1,490</td><td>1,585</td></tr>
        </table>"""
        cells = tables.read(
            html,
            "0000929869-26-000054",
            "relx-20260723xex99d1.htm",
            "2026-07-23",
            "GBP",
        )
        self.assertEqual(
            [(c["field"], c["end"], c["value"]) for c in cells],
            [
                ("revenue", "2025-06-30", 4741000000),
                ("revenue", "2026-06-30", 4871000000),
                ("operatingIncome", "2025-06-30", 1490000000),
                ("operatingIncome", "2026-06-30", 1585000000),
            ],
        )

    def test_ccep_52_week_ends_and_currency_cells_from_original(self):
        # CCEP H1 2026, accession 0001650107-26-000096: distinct fiscal days,
        # not 30 June; first column is current, not the last column.
        html = """<h2>Condensed Consolidated Interim Income Statement</h2><table>
        <tr><td></td><td></td><td colspan=2>Six Months Ended</td></tr>
        <tr><td></td><td></td><td>3 July 2026</td><td>27 June 2025</td></tr>
        <tr><td></td><td>Note</td><td>€ million</td><td>€ million</td></tr>
        <tr><td>Revenue</td><td>2</td><td>10,724</td><td>10,274</td></tr>
        <tr><td>Profit attributable to owners of the parent</td><td></td><td>967</td><td>913</td></tr></table>"""
        cells = tables.read(
            html,
            "0001650107-26-000096",
            "ccep2026half-yearreportx2n.htm",
            "2026-08-04",
            "EUR",
        )
        self.assertEqual(
            [(c["end"], c["value"]) for c in cells if c["field"] == "netIncome"],
            [("2026-07-03", 967000000), ("2025-06-27", 913000000)],
        )
        self.assertEqual(
            gate.fiscal_key("2026-07-03", "halfYear", {"2025-12-31": A}), (2026, 1)
        )

    def test_bhp_distinct_annual_column_and_cents_and_split_signs(self):
        html = """<h3>Consolidated Income Statement for the half year ended 31 December 2025</h3>
        <table><tr><td></td><td>Half year ended 31 Dec 2025 US$M</td>
        <td>Half year ended 31 Dec 2024 US$M</td><td>Year ended 30 June 2025 US$M</td></tr>
        <tr><td>Revenue</td><td>27,902</td><td>25,176</td><td>51,262</td></tr>
        <tr><td>Diluted earnings per ordinary share (cents)</td><td>110.8</td><td>86.9</td><td>177.4</td></tr>
        <tr><td>Operating profit</td><td>(</td><td>45</td><td>)</td></tr>
        <tr><td>Continuing operations</td></tr><tr><td>Operating profit</td><td>6</td><td>5</td><td>9</td></tr>
        </table>"""
        facts = tables.read(
            html, "0001193125-26-052851", "d104139d6k.htm", "2026-02-17", "USD"
        )
        self.assertEqual(
            set((c["end"], c["value"]) for c in facts),
            {
                ("2025-12-31", 27902000000),
                ("2024-12-31", 25176000000),
                ("2025-12-31", 1.108),
                ("2024-12-31", 0.869),
            },
        )

    def test_indian_gaap_and_quarter_capex_no_assuming_currency(self):
        d, _ = fixture()
        q = sample(2026, (30, 6, 5, "1", 99)).replace(
            "IAS 34", "Indian Accounting Standards"
        )
        self.assertEqual(gate.packet(q, B, "report.htm", "2026-08-21", d), [])
        usd = (
            sample(2026, (30, 6, 5, "1", 99)).replace("US$M", "$m")
            + " Subsidiary sold US dollars."
        )
        self.assertEqual(tables.read(usd, B, "report.htm", "2026-08-21", "USD"), [])
