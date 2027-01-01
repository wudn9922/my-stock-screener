"""Offline SEC seeder parse tests, using hand-written synthetic payloads."""
import copy
import json
import unittest
from datetime import timedelta

from sec_seed_fixtures import (
    B, D, EXCL, FOREIGN_BYTES, FYS, LEASE, LESSOR_YAHOO, M, NOW, Runner, SHARES, SYNTHETIC,
    annual, annual_eps, by_end, eps, facts, facts_of, fin, item, k, lessor_payload, mini, q4,
    quarters, read_bytes, rev, sec, values_by_end, with_shares, world, write_json,
    yahoo_document, year, ytd,
    setUpModule as setUpModule,
    tearDownModule as tearDownModule,
)


# ---------------------------------------------------------------------------------------------
# Extraction rules
# ---------------------------------------------------------------------------------------------
class ExtractionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = sec.extract_periods(facts())
        cls.A = {p["end"]: p["values"] for p in cls.result.annual}
        cls.Q = {p["end"]: p for p in cls.result.quarterly}

    def test_overall_shape(self):
        result = self.result
        self.assertIsNone(result.skip)
        self.assertEqual(result.cik, "0000320193")
        self.assertEqual(result.entity, "Synthetic Inc.")
        self.assertEqual([p["end"] for p in result.annual], [FYS[y][1][3] for y in range(2020, 2025)])
        self.assertEqual(len(result.quarterly), 23)
        self.assertEqual(result.issues, {"q4-derived", "debt-approx"})
        self.assertTrue(all(p["src"] == "sec" for p in result.annual + result.quarterly))

    def test_extraction_is_deterministic_and_pure(self):
        payload = facts()
        again = sec.extract_periods(payload)
        self.assertEqual(payload, SYNTHETIC)
        self.assertEqual(again.annual, self.result.annual)
        self.assertEqual(again.quarterly, self.result.quarterly)

    def test_form_filtering_10k_10q_only(self):
        # 8-K / 10-K405 / S-1 facts never create or change a period; an 8-K-only year is not a year
        payload = mini({
            "Revenues": [
                k("2019-01-01", "2019-12-31", 100), k("2020-01-01", "2020-12-31", 110),
                k("2020-01-01", "2020-12-31", 777, form="8-K", filed="2030-01-01", accn="z"),
                k("2021-01-01", "2021-12-31", 888, form="8-K", filed="2030-01-01", accn="z"),
                k("2018-01-01", "2018-12-31", 666, form="S-1", filed="2030-01-01", accn="y"),
                k("2017-01-01", "2017-12-31", 555, form="10-K405", filed="2030-01-01", accn="y"),
            ],
        })
        result = sec.extract_periods(payload)
        self.assertEqual([(p["end"], p["values"]["revenue"]) for p in result.annual],
                         [("2019-12-31", 100), ("2020-12-31", 110)])
        # 10-K/A and 10-KT count as annual forms, a 10-Q full-year-length fact does not
        payload = mini({"Revenues": [
            k("2019-01-01", "2019-12-31", 100), k("2020-01-01", "2020-12-31", 110, form="10-K/A"),
            k("2021-01-01", "2021-12-31", 121, form="10-KT"),
            k("2022-01-01", "2022-12-31", 133, form="10-Q"),
        ]})
        self.assertEqual([p["end"] for p in sec.extract_periods(payload).annual],
                         ["2019-12-31", "2020-12-31", "2021-12-31"])

    def test_10q_values_feed_quarters_not_annual(self):
        self.assertEqual(set(self.A), {FYS[y][1][3] for y in range(2020, 2025)})
        self.assertEqual(self.Q["2024-03-30"]["values"]["revenue"], rev(2024, 1))

    def test_noise_facts_do_not_change_values(self):
        # EUR / wrong EPS unit / frame duplicate / NaN / 8-K on FY2020 never win
        self.assertEqual(self.A["2020-09-26"]["revenue"], annual("rev", 2020))
        self.assertEqual(self.A["2020-09-26"]["epsDiluted"], annual_eps(2020))

    def test_restatement_latest_filed_wins(self):
        self.assertEqual(self.A["2021-09-25"]["netIncome"], annual("ni", 2021, True))
        self.assertNotEqual(annual("ni", 2021, True), annual("ni", 2021))
        # Same period: the latest filing wins even when listed first; an accession number breaks a tie
        payload = mini({"Revenues": [
            k("2019-01-01", "2019-12-31", 100, filed="2020-02-01", accn="a-1"),
            k("2020-01-01", "2020-12-31", 999, filed="2023-02-01", accn="a-0"),
            k("2020-01-01", "2020-12-31", 110, filed="2021-02-01", accn="a-9"),
            k("2020-01-01", "2020-12-31", 115, filed="2022-02-01", accn="a-5"),
        ]})
        self.assertEqual({p["end"]: p["values"]["revenue"] for p in sec.extract_periods(payload).annual},
                         {"2019-12-31": 100, "2020-12-31": 999})
        payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"][1] = (
            dict(payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"][3], val=120, accn="a-7"))
        self.assertEqual(sec.extract_periods(payload).annual[1]["values"]["revenue"], 120)   # a-7 > a-5, same day

    def test_q4_is_annual_minus_nine_month_ytd_and_flagged(self):
        for fy in range(2020, 2025):
            ends = FYS[fy][1]
            q4 = self.Q[ends[3]]
            expected = annual("ni", fy, fy == 2021) - sum(item("ni", fy, q) for q in range(3))
            self.assertEqual(q4["values"]["netIncome"], expected, fy)
            self.assertEqual(q4["values"]["revenue"], rev(fy, 3), fy)
            self.assertEqual(q4["extra"]["derived"], 1)
            self.assertIn("q4-derived", self.result.period_issues[("quarterly", ends[3])])
            self.assertIsNone(self.Q[ends[0]]["extra"]["derived"])
            self.assertNotIn("dilutedShares", q4["values"])        # no Q4 share count
            self.assertEqual(q4["values"]["equity"], 70 * B + fy)   # balance sheet from the 10-K
        # A subtraction that would yield diluted 1.59 > basic 1.55 cannot identify either EPS.
        self.assertNotIn("epsDiluted", self.Q["2024-09-28"]["values"])
        self.assertNotIn("epsBasic", self.Q["2024-09-28"]["values"])
        # Preserve the original positive arithmetic test on a single, consistent per-share basis.
        consistent = facts()
        tagged = consistent["facts"]["us-gaap"]
        tagged["EarningsPerShareBasic"]["units"] = copy.deepcopy(tagged["EarningsPerShareDiluted"]["units"])
        matching = {p["end"]: p for p in sec.extract_periods(consistent).quarterly}
        q4 = matching["2024-09-28"]["values"]["epsDiluted"]
        self.assertEqual(q4, fin.clean_value(annual_eps(2024) - sum(eps(2024, q) for q in range(3))))

    def test_q4_without_nine_month_ytd_uses_the_three_quarters(self):
        payload = facts()
        points = payload["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]
        payload["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"] = [
            p for p in points if not (p.get("start") == "2023-10-01" and p["end"] == "2024-06-29")
        ]
        q = {p["end"]: p["values"] for p in sec.extract_periods(payload).quarterly}
        self.assertEqual(q["2024-09-28"]["netIncome"], annual("ni", 2024) - sum(item("ni", 2024, k_) for k_ in range(3)))

    def test_ytd_cash_flow_is_subtracted_for_q2_q3_q4(self):
        for fy in range(2020, 2025):
            ends = FYS[fy][1]
            for q in range(4):
                values = self.Q[ends[q]]["values"]
                self.assertEqual(values["operatingCashFlow"], item("ocf", fy, q), (fy, q))
                self.assertEqual(values["capex"], item("capex", fy, q), (fy, q))
                self.assertGreater(values["capex"], 0)
            # Q1 cash flow is the first year-to-date value itself (not subtracted → not derived)
            self.assertIsNone(self.Q[ends[0]]["extra"]["derived"])
            self.assertEqual(self.Q[ends[1]]["extra"]["derived"], 1)       # Q2 cash flow was subtracted
        q3 = self.Q["2025-06-28"]
        self.assertEqual(q3["values"]["operatingCashFlow"], item("ocf", 2025, 2))
        self.assertEqual(q3["extra"]["derived"], 1)
        self.assertNotIn("q4-derived", self.result.period_issues[("quarterly", "2025-06-28")])

    def test_ytd_subtraction_needs_every_piece(self):
        concept = "NetCashProvidedByUsedInOperatingActivities"
        payload = facts()
        points = payload["facts"]["us-gaap"][concept]["units"]["USD"]
        payload["facts"]["us-gaap"][concept]["units"]["USD"] = [
            p for p in points if not (p.get("start") == "2023-10-01" and p["end"] == "2024-03-30")
        ]
        q = {p["end"]: p["values"] for p in sec.extract_periods(payload).quarterly}
        self.assertNotIn("operatingCashFlow", q["2024-03-30"])      # no 6M YTD
        self.assertNotIn("operatingCashFlow", q["2024-06-29"])      # 9M - 6M impossible, nothing invented
        self.assertEqual(q["2024-09-28"]["operatingCashFlow"], item("ocf", 2024, 3))   # 12M - 9M still fine
        # YTD values that do not start on the same day are never subtracted
        payload = facts()
        for point in payload["facts"]["us-gaap"][concept]["units"]["USD"]:
            if point.get("start") == "2023-10-01" and point["end"] == "2024-06-29":
                point["start"] = "2023-10-02"
        q = {p["end"]: p["values"] for p in sec.extract_periods(payload).quarterly}
        self.assertNotIn("operatingCashFlow", q["2024-06-29"])

    def test_units_are_filtered(self):
        gaap = copy.deepcopy(SYNTHETIC["facts"]["us-gaap"])
        # EUR money facts dropped even next to USD ones
        gaap["Revenues"]["units"]["EUR"] = [
            {"start": "2020-09-27", "end": "2021-09-25", "val": 12345, "form": "10-K", "filed": "2040-01-01", "accn": "e"}]
        # share counts only count in "shares", EPS only in "USD/shares"
        gaap["WeightedAverageNumberOfDilutedSharesOutstanding"]["units"]["pure"] = [
            {"start": "2020-09-27", "end": "2021-09-25", "val": 1, "form": "10-K", "filed": "2040-01-01", "accn": "e"}]
        result = sec.extract_periods({"cik": 1, "facts": {"us-gaap": gaap}})
        a = {p["end"]: p["values"] for p in result.annual}
        self.assertNotEqual(a["2021-09-25"]["revenue"], 12345)
        self.assertEqual(a["2021-09-25"]["revenue"], annual("rev", 2021))
        self.assertEqual(a["2021-09-25"]["dilutedShares"], int(sum(SHARES[2021]) / 4))

    def test_non_usd_only_is_skipped(self):
        payload = facts()
        for entry in payload["facts"]["us-gaap"].values():
            if "USD" in entry["units"]:
                entry["units"]["EUR"] = entry["units"].pop("USD")
        result = sec.extract_periods(payload)
        self.assertEqual(result.skip, "non-usd")
        self.assertEqual(sec.merge_into_document(None, result, "AAPL", NOW)[0], None)

    def test_concept_fallback_is_per_period(self):
        r = self.result
        self.assertEqual(r.period_concepts[("annual", "2020-09-26")]["revenue"], ["Revenues"])
        self.assertEqual(r.period_concepts[("annual", "2023-09-30")]["revenue"],
                         ["RevenueFromContractWithCustomerExcludingAssessedTax"])
        self.assertEqual(r.concepts["revenue"],
                         sorted(["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"]))
        # order of preference inside one period: Revenues beats the later candidates
        payload = mini({
            "Revenues": [k("2019-01-01", "2019-12-31", 100), k("2020-01-01", "2020-12-31", 110)],
            "SalesRevenueNet": [k("2019-01-01", "2019-12-31", 1), k("2020-01-01", "2020-12-31", 2),
                                k("2021-01-01", "2021-12-31", 3)],
        })
        a = {p["end"]: p["values"]["revenue"] for p in sec.extract_periods(payload).annual}
        self.assertEqual(a, {"2019-12-31": 100, "2020-12-31": 110, "2021-12-31": 3})

    def test_debt_cash_and_yahoo_only_fields(self):
        a = self.A
        self.assertEqual(a["2020-09-26"]["totalDebt"], 110 * B)
        self.assertIn("debt-approx", self.result.period_issues[("annual", "2020-09-26")])
        self.assertEqual(a["2021-09-25"]["totalDebt"], 100 * B)
        self.assertNotIn("debt-approx", self.result.period_issues[("annual", "2021-09-25")])
        self.assertEqual(a["2021-09-25"]["cash"], 55 * B)
        self.assertEqual(self.result.concepts["totalDebt"], ["LongTermDebt", "LongTermDebtCurrent", "LongTermDebtNoncurrent"])
        self.assertEqual(set(a["2024-09-28"]), set(sec.CONCEPTS))
        for name in ("operatingIncomeReported", "fcfYahoo"):
            self.assertNotIn(name, a["2024-09-28"])
        payload = facts()           # DebtCurrent next to the noncurrent part replaces LongTermDebtCurrent
        gaap = payload["facts"]["us-gaap"]          # ... of the same filing
        original = next(r for r in gaap["LongTermDebtNoncurrent"]["units"]["USD"]
                        if r["end"] == "2024-09-28" and r["form"] == "10-K")
        gaap["DebtCurrent"] = {"units": {"USD": [{**original, "val": 15 * B}]}}
        a2 = {p["end"]: p["values"] for p in sec.extract_periods(payload).annual}
        self.assertEqual(a2["2024-09-28"]["totalDebt"], 105 * B)

    def test_52_53_week_fiscal_calendar(self):
        # 364 / 371-day years and 91 / 98 / 84-day quarters, measured exactly start → end
        years = [("2018-12-29", "2019-12-28", [100, 100, 100, 100]),
                 ("2019-12-28", "2021-01-02", [110, 110, 110, 130]),      # 53 weeks, 371 days
                 ("2021-01-02", "2022-01-01", [120, 120, 120, 120]),
                 ("2022-01-01", "2022-12-31", [130, 130, 130, 130])]
        quarter_ends = {
            2020: ["2020-03-28", "2020-06-27", "2020-09-26"],
            2021: ["2021-04-03", "2021-07-03", "2021-10-02"],
            2022: ["2022-04-09", "2022-07-02", "2022-10-01"],             # 98, 84, 91 days
        }
        annual_rows, quarter_rows = [], []
        for start, end, quarter_values in years:
            annual_rows.append(k(start, end, sum(quarter_values), filed=end[:4] + "-12-31", accn=end))
        for (start, _end, quarter_values), fy in zip(years[1:], (2020, 2021, 2022), strict=False):
            previous = start
            for q, quarter_end in enumerate(quarter_ends[fy]):
                quarter_rows.append(k(previous, quarter_end, quarter_values[q], form="10-Q", filed=quarter_end, accn=quarter_end))
                previous = quarter_end
        spans = [(D(e) - D(s)).days for s, e, _ in years]
        self.assertEqual(spans, [364, 371, 364, 364])
        self.assertEqual([(D(r[1]) - D(r[0])).days for r in quarter_rows[:1] + quarter_rows[6:9]], [91, 98, 84, 91])
        result = sec.extract_periods(mini({"Revenues": annual_rows + quarter_rows}))
        self.assertIsNone(result.skip)
        self.assertEqual([p["end"] for p in result.annual], ["2019-12-28", "2021-01-02", "2022-01-01", "2022-12-31"])
        doc, info = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertEqual(doc["fyEndMonth"], 12)
        self.assertEqual(doc["annual"]["fy"], [fin.fiscal_year(e) for e in doc["annual"]["end"]])
        self.assertEqual(doc["annual"]["fy"], [2019, 2020, 2021, 2022])
        labels = list(zip(doc["quarterly"]["end"], doc["quarterly"]["fy"], doc["quarterly"]["fq"], strict=False))
        for end, fy, fq in labels:
            self.assertEqual((fy, fq), fin.fiscal_quarter(end, 12), end)
        self.assertEqual(labels, [
            ("2020-03-28", 2020, 1), ("2020-06-27", 2020, 2), ("2020-09-26", 2020, 3), ("2021-01-02", 2020, 4),
            ("2021-04-03", 2021, 1), ("2021-07-03", 2021, 2), ("2021-10-02", 2021, 3), ("2022-01-01", 2021, 4),
            ("2022-04-09", 2022, 1), ("2022-07-02", 2022, 2), ("2022-10-01", 2022, 3), ("2022-12-31", 2022, 4),
        ])
        values = dict(zip(doc["quarterly"]["end"], doc["quarterly"]["values"]["revenue"], strict=False))
        self.assertEqual(values["2021-01-02"], 130)                 # 14-week Q4 = 440 - 3 * 110
        self.assertEqual(values["2022-04-09"], 130)                 # 98-day quarter taken as reported
        self.assertEqual(doc["quarterly"]["derived"][3], 1)
        self.assertNotIn("quarter-annual-mismatch", doc["quality"]["issues"])
        # the Jan 1 year end of FY2021 is labelled with the year before
        self.assertEqual(fin.fiscal_year("2022-01-01"), 2021)

    def test_foreign_filers_are_skipped(self):
        ifrs = sec.extract_periods(json.loads(FOREIGN_BYTES))
        self.assertEqual(ifrs.skip, "foreign-filer")
        document, info = sec.merge_into_document(None, ifrs, "TSM", NOW)
        self.assertIsNone(document)
        self.assertEqual((info["status"], info["reason"]), ("skipped", "foreign-filer"))
        payload = facts()           # us-gaap numbers but filed on 20-F / 6-K forms
        for entry in payload["facts"]["us-gaap"].values():
            for points in entry["units"].values():
                for point in points:
                    point["form"] = {"10-K": "20-F", "10-Q": "6-K"}.get(point["form"], point["form"])
        self.assertEqual(sec.extract_periods(payload).skip, "foreign-filer")
        self.assertEqual(sec.extract_periods({}).skip, "no-us-gaap")
        short = facts()
        for entry in short["facts"]["us-gaap"].values():
            for name in list(entry["units"]):
                entry["units"][name] = [p for p in entry["units"][name]
                                        if p["form"] != "10-K" or p["end"] == "2024-09-28"]
        self.assertEqual(sec.extract_periods(short).skip, "short-history")


class AuditRegressionTest(unittest.TestCase):
    """SYNTHETIC payloads only."""

    def test_partial_revenue_concept_never_replaces_the_total(self):
        # GIS / BLK-like: "Revenues" holds a partial line item (10%), annual only; the total is in
        # RevenueFromContractWithCustomerExcludingAssessedTax, annual + quarterly
        total, partial = "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"
        payload = mini({
            total: [row for y in (2021, 2022, 2023) for row in quarters(y, [100 + 10 * (y - 2021)] * 3)
                    + [year(y, 400 + 40 * (y - 2021))]],
            partial: [year(y, 40 + 4 * (y - 2021)) for y in (2021, 2022, 2023)],
            "NetIncomeLoss": [year(y, 10) for y in (2021, 2022, 2023)],
        })
        result = sec.extract_periods(payload)
        self.assertEqual(by_end(result.annual, "revenue"), {"2021-12-31": 400, "2022-12-31": 440, "2023-12-31": 480})
        self.assertEqual(by_end(result.quarterly, "revenue")["2022-12-31"], 110)          # Q4 = 440 − 330
        self.assertEqual(result.concepts["revenue"], [total])
        doc, _ = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertEqual(doc["secConcepts"]["revenue"], [total])
        self.assertNotIn("quarter-annual-mismatch", doc["quality"]["issues"])

    def test_later_filed_recast_concept_wins_over_older_total(self):
        # EBAY-like: "Revenues" (first candidate) keeps the pre-recast years; SalesRevenueNet carries
        # the recast years (filed later) and their restated quarters (3-month values in the 10-K)
        payload = mini({
            "Revenues": [year(2019, 200, filed="2021-02-15", accn="k2020"), year(2020, 220, filed="2021-02-15", accn="k2020")],
            "SalesRevenueNet": [
                year(2019, 100, filed="2022-02-15", accn="k2021"), year(2020, 110, filed="2022-02-15", accn="k2021"),
                year(2021, 121, filed="2022-02-15", accn="k2021"),
                # the restated 2020 quarters, 3-month values in the same 10-K as the recast years
                *[row[:4] + ("2022-02-15", "k2021") for row in quarters(2020, [25, 27, 28], form="10-K")],
                q4(2020, 30, filed="2022-02-15", accn="k2021"),
                *quarters(2021, [25, 30, 30]),
            ],
            "NetIncomeLoss": [year(y, 10) for y in (2019, 2020, 2021)],
        })
        result = sec.extract_periods(payload)
        self.assertEqual(by_end(result.annual, "revenue"), {"2019-12-31": 100, "2020-12-31": 110, "2021-12-31": 121})
        q = by_end(result.quarterly, "revenue")
        self.assertEqual([q["2020-03-31"], q["2020-06-30"], q["2020-09-30"], q["2020-12-31"]], [25, 27, 28, 30])
        self.assertEqual(q["2021-12-31"], 36)
        self.assertEqual(result.concepts["revenue"], ["SalesRevenueNet"])

    def test_restated_quarter_only_in_a_10k_is_used(self):
        # DD / AIG-like: Q1 2023 restated only inside a later 10-K (3-month context); a 10-K 3-month
        # value equal to the year (mis-tagged context, LHX-like) and a lone 3-month value in a 10-K
        # without the year are ignored
        payload = mini({
            "Revenues": [
                *quarters(2023, [1000, 1000, 1000]), year(2023, 4000),
                *quarters(2024, [1000, 1000, 1000]), year(2024, 4000),
                year(2023, 2400, filed="2025-02-15", accn="k2024"),                  # recast year
                k("2023-01-01", "2023-03-31", 600, filed="2025-02-15", accn="k2024"),  # restated Q1
                q4(2024, 4000),                                                     # = the year: mis-tag
                k("2024-07-01", "2024-09-30", 9999, filed="2025-03-01", accn="lone"),  # no year in its filing
            ],
            "NetIncomeLoss": [row for y in (2023, 2024) for row in quarters(y, [1, 1, 1]) + [year(y, 4)]],
        })
        result = sec.extract_periods(payload)
        q = by_end(result.quarterly, "revenue")
        self.assertEqual(q["2023-03-31"], 600)
        self.assertIsNone(q["2023-12-31"])           # 2400 − (600 + 1000 + 1000) < 0 and mixed versions
        self.assertEqual(q["2024-09-30"], 1000)
        self.assertEqual(q["2024-12-31"], 1000)      # 4000 − 3000, the mis-tagged 4000 is not a quarter
        self.assertEqual(by_end(result.annual, "revenue")["2023-12-31"], 2400)

    def test_mixed_version_q4_is_null_not_fabricated(self):
        # DD / AIG / EBAY / APP-like: the annual value was recast after the 9-month YTD was filed
        rows = [
            *quarters(2022, [100, 100, 100]), ytd(2022, 9, 300), year(2022, 400),
            year(2022, 320, filed="2024-02-15", accn="k2023"),         # recast; Q4 would be 20 > 0
            *quarters(2023, [100, 100, 100]), ytd(2023, 9, 300), year(2023, 410),
            *quarters(2024, [100, 150, 100]), ytd(2024, 9, 300), year(2024, 420),   # Q2 ≠ 9M − 6M version
            *quarters(2025, [100, 100, 100]), ytd(2025, 9, 300), year(2025, 250),   # 250 − 300 < 0
        ]
        income = [row for y in range(2022, 2026) for row in quarters(y, [1, 1, 1]) + [year(y, 4)]]
        result = sec.extract_periods(mini({"Revenues": rows, "NetIncomeLoss": income}))
        q = by_end(result.quarterly, "revenue")
        self.assertIsNone(q["2022-12-31"])          # annual version ≠ the one the YTD saw
        self.assertEqual(q["2023-12-31"], 110)      # consistent: derived and flagged
        self.assertIn("q4-derived", result.period_issues[("quarterly", "2023-12-31")])
        self.assertIsNone(q["2024-12-31"])          # Q1+Q2+Q3 = 350 ≠ 9M 300
        self.assertIsNone(q["2025-12-31"])          # negative revenue is never stored
        self.assertTrue(all(v is None or v >= 0 for v in q.values()))

    def test_derived_negative_outflow_is_null_and_direct_sign_flip_is_abs(self):
        capex = "PaymentsToAcquirePropertyPlantAndEquipment"
        rows = [
            # IVZ-like: annual 10 < 9-month 17 → Q4 would be −7: not stored (and never abs()'d to +7)
            k("2023-01-01", "2023-03-31", 5, form="10-Q", filed="2023-05-10", accn="q20230"),
            ytd(2023, 6, 10), ytd(2023, 9, 17), year(2023, 10),
            # a filer tagging payments negative: reported values are abs()'d, differences of them stay positive
            k("2024-01-01", "2024-03-31", -5, form="10-Q", filed="2024-05-10", accn="q20240"),
            ytd(2024, 6, -10), ytd(2024, 9, -15), year(2024, -20),
        ]
        revenue = [row for y in (2023, 2024) for row in quarters(y, [100, 100, 100]) + [year(y, 400)]]
        result = sec.extract_periods(mini({capex: rows, "Revenues": revenue}))
        q = by_end(result.quarterly, "capex")
        self.assertEqual([q["2023-03-31"], q["2023-06-30"], q["2023-09-30"], q["2023-12-31"]], [5, 5, 7, None])
        self.assertEqual([q["2024-03-31"], q["2024-06-30"], q["2024-09-30"], q["2024-12-31"]], [5, 5, 5, 5])
        self.assertEqual(by_end(result.annual, "capex"), {"2023-12-31": 10, "2024-12-31": 20})
        self.assertIn("capex-sign", result.issues)

    def test_outlier_concept_does_not_win(self):
        # ASTS-like: RevenueFromContractWithCustomerExcludingAssessedTax repeats an older year's value
        # (2024 = 2022) and a stray Q1 2023; the Including concept is complete and consistent
        excl, incl = ("RevenueFromContractWithCustomerExcludingAssessedTax",
                      "RevenueFromContractWithCustomerIncludingAssessedTax")
        payload = mini({
            "Revenues": [year(2023, 0), year(2024, 44), *quarters(2024, [5, 9, 11])],
            excl: [*quarters(2021, [15, 15, 15]), year(2021, 60), *quarters(2022, [30, 30, 30]), year(2022, 138),
                   *quarters(2023, [24, None, None]), year(2024, 138)],
            incl: [*quarters(2021, [15, 15, 15]), year(2021, 60), *quarters(2022, [30, 30, 30]), year(2022, 138),
                   *quarters(2023, [0, 0, 0]), year(2023, 0), *quarters(2024, [5, 9, 11]), year(2024, 44)],
            "NetIncomeLoss": [year(y, -10) for y in range(2021, 2025)],
        })
        result = sec.extract_periods(payload)
        self.assertEqual(by_end(result.annual, "revenue")["2024-12-31"], 44)
        q = by_end(result.quarterly, "revenue")
        self.assertEqual(q["2023-03-31"], 0)
        self.assertEqual(q["2024-12-31"], 19)
        self.assertEqual(result.concepts["revenue"], [incl])

    def test_first_quarter_from_restated_half_year(self):
        # APP-like: a later 10-Q restates the 6-month YTD and Q2 (discontinued operation); Q1 was
        # last reported before the recast → Q1 = restated 6M − restated Q2
        rows = [
            k("2024-01-01", "2024-03-31", 1058, form="10-Q", filed="2025-05-07", accn="q2025a"),
            k("2024-04-01", "2024-06-30", 1080, form="10-Q", filed="2024-08-07", accn="q2024b"),
            ytd(2024, 6, 2138, filed="2024-08-07", accn="q2024b"),
            k("2024-04-01", "2024-06-30", 711, form="10-Q", filed="2025-08-06", accn="q2025b"),
            ytd(2024, 6, 1389, filed="2025-08-06", accn="q2025b"),
            # an unrestated half year never replaces a reported Q1 (rounding noise: 6M − Q2 = 101)
            k("2023-01-01", "2023-03-31", 100, form="10-Q", filed="2023-05-10", accn="q2023a"),
            k("2023-04-01", "2023-06-30", 100, form="10-Q", filed="2023-08-10", accn="q2023b"),
            ytd(2023, 6, 201, filed="2023-08-10", accn="q2023b"),
        ]
        result = sec.extract_periods(mini({"Revenues": rows + [year(2023, 400), year(2024, 3000)]}))
        q = {p["end"]: p for p in result.quarterly}
        self.assertEqual(q["2024-03-31"]["values"]["revenue"], 678)
        self.assertEqual(q["2024-03-31"]["extra"]["derived"], 1)
        self.assertEqual(q["2024-06-30"]["values"]["revenue"], 711)
        self.assertEqual(q["2023-03-31"]["values"]["revenue"], 100)
        self.assertIsNone(q["2023-03-31"]["extra"]["derived"])

    def test_quarters_of_two_reporting_calendars_keep_the_later_filed(self):
        # JCI / KDP-like: one CIK carries the predecessor's quarters (ending the 25th) and the
        # registrant's (month ends, filed later as comparatives)
        rows = [
            k("2015-09-26", "2015-12-25", 2376, form="10-Q", filed="2016-02-01", accn="old1"),
            k("2015-10-01", "2015-12-31", 4696, form="10-Q", filed="2017-02-01", accn="new1"),
            k("2016-01-01", "2016-03-31", 4733, form="10-Q", filed="2017-05-01", accn="new2"),
            year(2015, 18000), year(2016, 19000),
        ]
        result = sec.extract_periods(mini({"Revenues": rows}))
        self.assertEqual(result.dropped_quarters, [D("2015-12-25")])
        self.assertNotIn("2015-12-25", by_end(result.quarterly, "revenue"))
        self.assertEqual(by_end(result.quarterly, "revenue")["2015-12-31"], 4696)
        # a file seeded before the guard loses that stored SEC quarter on the next seed (Yahoo ones stay)
        stale = copy.deepcopy(result)
        stale.quarterly.append(fin.period("2015-12-25", {"revenue": 2376}, "sec"))
        stale.dropped_quarters = []
        stored, _ = sec.merge_into_document(None, stale, "TEST", NOW)
        self.assertIn("2015-12-25", stored["quarterly"]["end"])
        doc, info = sec.merge_into_document(stored, result, "TEST", NOW)
        self.assertNotIn("2015-12-25", doc["quarterly"]["end"])
        self.assertEqual(info["counts"]["droppedSec"], 1)
        again, _ = sec.merge_into_document(copy.deepcopy(doc), result, "TEST", NOW)
        self.assertTrue(fin.same_content(doc, again))

    def test_net_income_and_equity_keep_priority_order_fallback_only_fills_gaps(self):
        # ProfitLoss (includes noncontrolling interests) only fills periods NetIncomeLoss lacks, however many
        # periods it covers (user decision: these two fields are exempt from the coverage criterion)
        ni = [year(y, 100) for y in range(2022, 2024)]
        pl = [year(y, 120) for y in range(2014, 2024)]
        result = sec.extract_periods(mini({"NetIncomeLoss": ni, "ProfitLoss": pl, "Revenues": [year(y, 1000) for y in range(2014, 2024)]}))
        values = by_end(result.annual, "netIncome")
        self.assertEqual((values["2023-12-31"], values["2022-12-31"], values["2020-12-31"]), (100, 100, 120))
        self.assertEqual(result.concepts["netIncome"], ["NetIncomeLoss", "ProfitLoss"])

    def test_new_rules_keep_extraction_deterministic_and_merge_idempotent(self):
        payload = mini({
            "Revenues": [*quarters(2022, [100, 100, 100]), ytd(2022, 9, 300), year(2022, 400),
                         year(2022, 320, filed="2024-02-15", accn="k2023"),
                         *quarters(2023, [100, 100, 100]), ytd(2023, 9, 300), year(2023, 410),
                         k("2023-01-01", "2023-03-31", 90, filed="2024-02-15", accn="k2023"), year(2023, 410, accn="k2023",
                                                                                              filed="2024-02-15")],
            "RevenueFromContractWithCustomerExcludingAssessedTax": [year(2022, 40), year(2023, 41)],
            "NetIncomeLoss": [year(y, 10) for y in (2022, 2023)],
        })
        first = sec.extract_periods(copy.deepcopy(payload))
        shuffled = copy.deepcopy(payload)
        for entry in shuffled["facts"]["us-gaap"].values():
            entry["units"]["USD"].reverse()
        second = sec.extract_periods(shuffled)
        self.assertEqual((first.annual, first.quarterly, first.concepts), (second.annual, second.quarterly, second.concepts))
        doc, _ = sec.merge_into_document(None, first, "TEST", NOW)
        again, info = sec.merge_into_document(copy.deepcopy(doc), second, "TEST", NOW + timedelta(days=1))
        self.assertTrue(fin.same_content(doc, again))
        self.assertEqual(info["counts"]["replacedYahoo"], 0)


class SecondAuditRegressionTest(unittest.TestCase):
    """SYNTHETIC payloads only."""

    def test_narrow_refiled_revenue_is_not_adopted_in_any_table(self):
        # CPT-like (ASC 842): later filings re-use the revenue tag of old periods for a narrow line item
        rows = [
            year(2017, 900, filed="2018-02-15", accn="k2017"),
            year(2017, 8, filed="2020-02-15", accn="k2019"),                        # annual table
            *quarters(2018, [220, 230, None]),
            k("2018-04-01", "2018-06-30", 2, form="10-Q", filed="2019-08-01", accn="q2019b"),  # quarter table
            ytd(2018, 6, 450), ytd(2018, 9, 690),
            ytd(2018, 6, 4, filed="2019-08-01", accn="q2019b"),                      # YTD table
            year(2018, 920),
        ]
        income = [year(2017, 100, filed="2018-02-15", accn="k2017"), year(2017, 5, filed="2020-02-15", accn="k2019"),
                  year(2018, 90)]
        payload = mini({"Revenues": rows, "NetIncomeLoss": income})
        result = sec.extract_periods(payload)
        self.assertEqual(by_end(result.annual, "revenue"), {"2017-12-31": 900, "2018-12-31": 920})
        q = by_end(result.quarterly, "revenue")
        self.assertEqual([q["2018-03-31"], q["2018-06-30"], q["2018-09-30"], q["2018-12-31"]], [220, 230, 240, 230])
        # only revenue concepts are guarded: a net income restated down to 5% is adopted as filed
        self.assertEqual(by_end(result.annual, "netIncome")["2017-12-31"], 5)
        # whatever order the facts arrive in
        for entry in payload["facts"]["us-gaap"].values():
            entry["units"]["USD"].reverse()
        again = sec.extract_periods(payload)
        self.assertEqual((again.annual, again.quarterly), (result.annual, result.quarterly))

    def test_ten_k_quarter_equal_to_its_year_is_a_mistag_whatever_quarter(self):
        # HSIC-like: a 10-K tags the full-year value on the Q3 context (end 3 months before the year end)
        payload = with_shares(mini({
            "Revenues": [*quarters(2019, [600, 620, 640]), year(2019, 2500),
                         k("2019-07-01", "2019-09-30", 2500, filed="2020-02-15", accn="k2019")],
        }), [
            # a share count may equal the year's average for real: the 10-K's Q1 value is kept
            k("2019-01-01", "2019-03-31", 101_000_000, form="10-Q", filed="2019-05-10", accn="q20190"),
            k("2019-01-01", "2019-03-31", 100_000_000, filed="2020-02-15", accn="k2019"),
            year(2019, 100_000_000, accn="k2019", filed="2020-02-15"),
        ])
        result = sec.extract_periods(payload)
        q = {p["end"]: p["values"] for p in result.quarterly}
        self.assertEqual(q["2019-09-30"]["revenue"], 640)
        self.assertEqual(q["2019-12-31"]["revenue"], 640)                   # 2500 − 1860
        self.assertEqual(q["2019-03-31"]["dilutedShares"], 100_000_000)

    def test_sixteen_week_quarters_are_quarters(self):
        # KR-like 16/12/12/12-week fiscal year: Q1 lasts 111 days; its 6- and 9-month YTD stay YTD values
        start, ends = "2023-02-05", ["2023-05-27", "2023-08-19", "2023-11-11", "2024-02-03"]
        starts = [start, "2023-05-28", "2023-08-20", "2023-11-12"]
        revenue = [k(starts[i], ends[i], value, form="10-Q", filed=f"2023-{6 + 3 * i:02d}-20", accn=f"q{i}")
                   for i, value in enumerate([400, 300, 300])]
        revenue += [k(start, ends[2], 1000, form="10-Q", filed="2023-12-10", accn="q2"),
                    k(start, ends[3], 1300, filed="2024-03-20", accn="k")]
        cash = [k(start, ends[0], 40, form="10-Q", filed="2023-06-20", accn="q0"),
                k(start, ends[1], 70, form="10-Q", filed="2023-09-20", accn="q1"),
                k(start, ends[2], 100, form="10-Q", filed="2023-12-10", accn="q2"),
                k(start, ends[3], 140, filed="2024-03-20", accn="k")]
        prior = [k("2022-01-30", "2023-02-04", 1200, filed="2023-03-20", accn="k0")]
        result = sec.extract_periods(mini({"Revenues": revenue + prior,
                                           "NetCashProvidedByUsedInOperatingActivities": cash}))
        q = {p["end"]: p["values"] for p in result.quarterly}
        self.assertEqual([q[end]["revenue"] for end in ends], [400, 300, 300, 300])
        self.assertEqual([q[end]["operatingCashFlow"] for end in ends], [40, 30, 30, 40])
        doc, _ = sec.merge_into_document(None, result, "TEST", NOW)
        labels = list(zip(doc["quarterly"]["fy"], doc["quarterly"]["fq"], strict=False))
        self.assertEqual(labels[-4:], [(2024, 1), (2024, 2), (2024, 3), (2024, 4)])      # FY named by its end

    def test_yahoo_month_end_labels_of_52_53_week_quarters_are_all_replaced(self):
        # COST / AZO / DPZ-like: Yahoo labels quarters with month ends 11-24 days from the SEC end
        result = sec.extract_periods(mini({"Revenues": [
            *[k(s, e, 300, form="10-Q", filed=f, accn=a) for s, e, f, a in (
                ("2023-01-01", "2023-03-25", "2023-05-01", "q1"), ("2023-03-26", "2023-06-17", "2023-08-01", "q2"),
                ("2023-06-18", "2023-09-09", "2023-11-01", "q3"))],
            k("2023-01-01", "2023-12-30", 1300, filed="2024-02-15", accn="k"),
            k("2022-01-02", "2022-12-31", 1200, filed="2023-02-15", accn="k0"),
        ]}))
        sec_ends = [p["end"] for p in result.quarterly]
        self.assertEqual(sec_ends, ["2023-03-25", "2023-06-17", "2023-09-09", "2023-12-30"])
        stored = yahoo_document({"2023-12-31": 1300}, {
            "2023-03-31": 300, "2023-06-30": 300,           # 6 and 13 days away
            "2023-09-30": 300, "2023-10-03": 300,           # 21 and 24 days from 2023-09-09: one is a re-label
            "2023-12-31": 400,
        })
        doc, info = sec.merge_into_document(stored, result, "TEST", NOW)
        ends = doc["quarterly"]["end"]
        # every Yahoo label of the same fiscal quarter goes (the second one, 2023-10-03, too: B3)
        self.assertEqual(ends, sec_ends)
        self.assertEqual(info["counts"]["replacedYahoo"], 1 + 5)
        labels = list(zip(doc["quarterly"]["fy"], doc["quarterly"]["fq"], strict=False))
        self.assertEqual(len(labels), len(set(labels)))
        # annual sections keep the 10-day window (a Yahoo year 12 days off is another period)
        self.assertEqual(sec.YAHOO_MATCH_DAYS, 10)
        self.assertEqual(sec.YAHOO_QUARTER_MATCH_DAYS, 25)

    def test_q4_of_another_scope_in_a_10k_is_rejected(self):
        # GE-like: the 10-K tags a segment's Q4 (118) next to the consolidated year (1470; 9-month YTD 1075)
        payload = mini({
            "Revenues": [*quarters(2012, [350, 360, 365]), ytd(2012, 9, 1075), year(2012, 1470), q4(2012, 118),
                         # in scope: 1500 − 1100 = 400 reported → kept as reported
                         *quarters(2013, [360, 370, 370]), ytd(2013, 9, 1100), year(2013, 1500), q4(2013, 400),
                         # only the 10-K's own quarters as evidence: 1600 − (110 + 115 + 120) ≫ 125 → rejected
                         *[row[:4] + ("2015-02-15", "k2014") for row in quarters(2014, [110, 115, 120], form="10-K")],
                         year(2014, 1600, filed="2015-02-15", accn="k2014"), q4(2014, 125, filed="2015-02-15", accn="k2014")],
            # a Q4 near zero: 12 vs 1000 − 995 = 5 misses by > 25% of itself but by < 1% of the year → kept
            "NetIncomeLoss": [*quarters(2013, [330, 330, 335]), ytd(2013, 9, 995), year(2013, 1000), q4(2013, 12)],
        })
        result = sec.extract_periods(payload)
        q = {p["end"]: p for p in result.quarterly}
        self.assertEqual(q["2012-12-31"]["values"]["revenue"], 395)            # derived instead of 118
        self.assertEqual(q["2012-12-31"]["extra"]["derived"], 1)
        self.assertEqual(q["2013-12-31"]["values"]["revenue"], 400)
        self.assertIsNone(q["2013-12-31"]["extra"]["derived"])
        self.assertEqual(q["2013-12-31"]["values"]["netIncome"], 12)
        self.assertNotEqual(q["2014-12-31"]["values"].get("revenue"), 125)

    def test_new_total_revenue_concepts_fill_where_the_original_four_are_missing(self):
        # MS-like: "Revenues" ends in 2014, total net revenues continue as RevenuesNetOfInterestExpense;
        # DTE-like: RegulatedAndUnregulatedOperatingRevenue; a lessor's lease income is never used alone
        net = "RevenuesNetOfInterestExpense"
        payload = mini({
            "Revenues": [year(y, 300 + y - 2013) for y in (2013, 2014)],
            net: [year(y, 300 + y - 2013) for y in range(2013, 2018)],
            LEASE: [year(y, 7) for y in range(2013, 2018)],
            "NetIncomeLoss": [year(y, 10) for y in range(2013, 2018)],
        })
        result = sec.extract_periods(payload)
        self.assertEqual(by_end(result.annual, "revenue"),
                         {f"{y}-12-31": 300 + y - 2013 for y in range(2013, 2018)})
        self.assertNotIn(LEASE, result.concepts["revenue"])
        lease_only = mini({LEASE: [year(y, 7) for y in range(2015, 2018)],
                           "NetIncomeLoss": [year(y, 10) for y in range(2015, 2018)]})
        self.assertNotIn("revenue", sec.extract_periods(lease_only).concepts)

    def test_yahoo_arbiter_picks_the_total_and_only_the_concept(self):
        payload = lessor_payload()
        # no reference: the concept rules alone (narrow fees), nothing stored
        plain = sec.extract_periods(payload)
        self.assertEqual(by_end(plain.annual, "revenue")["2024-12-31"], 13)
        self.assertEqual(plain.arbiter, {})
        doc, _ = sec.merge_into_document(None, plain, "TEST", NOW)
        self.assertNotIn("arbiter", doc["secConcepts"])
        # with Yahoo's annual revenue: lease income is the series, every value still SEC's
        result = sec.extract_periods(payload, {"annual": LESSOR_YAHOO})
        self.assertEqual(by_end(result.annual, "revenue"), {f"{y}-12-31": 900 + 50 * (y - 2019) for y in range(2019, 2025)})
        self.assertEqual(by_end(result.quarterly, "revenue")["2024-12-31"], 1150 - 3 * 270)
        self.assertEqual(result.arbiter["revenue"][0], LEASE)
        self.assertEqual(result.arbiter["revenue"][-1], EXCL)              # contradicted by Yahoo: last
        doc, _ = sec.merge_into_document(None, result, "TEST", NOW)
        self.assertEqual(doc["secConcepts"]["arbiter"], result.arbiter)
        # a reference that cannot judge (no overlap) changes nothing
        far = sec.extract_periods(payload, {"annual": {"2010-12-31": 5}})
        self.assertEqual((far.annual, far.arbiter), (plain.annual, {}))

    def test_arbiter_decision_is_stored_and_reseeding_is_idempotent(self):
        payload = lessor_payload()
        stored = yahoo_document(dict(LESSOR_YAHOO, **{"2025-12-31": 1200}))
        reference = sec.reference_from_document(stored)
        self.assertEqual(reference["annual"], dict(LESSOR_YAHOO, **{"2025-12-31": 1200}))
        doc1, _ = sec.merge_into_document(stored, sec.extract_periods(payload, reference), "TEST", NOW)
        self.assertEqual(doc1["annual"]["src"], ["sec"] * 6 + ["yahoo"])
        # the re-seed sees no overlapping Yahoo year any more: the stored decision is reused
        again = sec.reference_from_document(doc1)
        self.assertEqual(again["annual"], {"2025-12-31": 1200})
        self.assertEqual(again["arbiter"], doc1["secConcepts"]["arbiter"])
        doc2, info = sec.merge_into_document(copy.deepcopy(doc1), sec.extract_periods(payload, again), "TEST",
                                             NOW + timedelta(days=1))
        self.assertTrue(fin.same_content(doc1, doc2))
        self.assertEqual(info["counts"]["replacedYahoo"], 0)
        # one new overlapping Yahoo year (a later 10-K) does not overturn the stored decision
        later = copy.deepcopy(again)
        later["annual"] = {"2024-12-31": 13}
        self.assertEqual(sec.extract_periods(payload, later).arbiter, doc1["secConcepts"]["arbiter"])
        # a stored decision whose first concept has no data any more is ignored (concept rules)
        gone = {"arbiter": {"revenue": ["SalesRevenueNet", EXCL]}}
        self.assertEqual(sec.extract_periods(payload, gone).annual, sec.extract_periods(payload).annual)

    def test_files_seeded_before_the_arbiter_use_their_yahoo_differs_revisions(self):
        payload = lessor_payload()
        stored = yahoo_document(LESSOR_YAHOO)
        old_seed, _ = sec.merge_into_document(stored, sec.extract_periods(payload), "TEST", NOW)
        differs = {r["end"]: r["new"] for r in old_seed["quality"]["revisions"] if r["field"] == "revenue"}
        self.assertEqual(differs, LESSOR_YAHOO)
        reference = sec.reference_from_document(old_seed)
        self.assertEqual((reference["annual"], reference["differs"]), ({}, LESSOR_YAHOO))
        doc1, _ = sec.merge_into_document(copy.deepcopy(old_seed), sec.extract_periods(payload, reference), "TEST", NOW)
        self.assertEqual(by_end(fin.read_sections(doc1)["annual"], "revenue")["2024-12-31"], 1150)
        doc2, _ = sec.merge_into_document(copy.deepcopy(doc1), sec.extract_periods(
            payload, sec.reference_from_document(doc1)), "TEST", NOW + timedelta(days=1))
        self.assertTrue(fin.same_content(doc1, doc2))

    def test_arbiter_grey_zone_and_unjudged_old_concepts(self):
        years = range(2019, 2025)
        # HAS-like: "Revenues" files 14% above Yahoo, the contract-revenue concept matches it
        payload = mini({
            "Revenues": [row for y in years for row in quarters(y, [114] * 3) + [year(y, 456)]],
            EXCL: [row for y in years for row in quarters(y, [100] * 3) + [year(y, 400)]],
            "NetIncomeLoss": [year(y, 10) for y in years],
        })
        yahoo = {f"{y}-12-31": 400 for y in (2022, 2023, 2024)}
        result = sec.extract_periods(payload, {"annual": yahoo})
        self.assertEqual(result.arbiter["revenue"][0], EXCL)
        self.assertEqual(set(by_end(result.annual, "revenue").values()), {400})
        # Yahoo defining revenue otherwise (every concept > 25% off): the concept rules' order is kept
        # (and stored, so a re-seed repeats it)
        other = sec.extract_periods(payload, {"annual": {e: 200 for e in yahoo}})
        self.assertEqual(other.annual, sec.extract_periods(payload).annual)
        self.assertEqual(other.arbiter["revenue"][0], sec.extract_periods(payload).concepts["revenue"][0])
        # PG / LHX-like: the rules' primary (SalesRevenueNet, quarters included) ended before Yahoo's
        # years; "Revenues" is narrow in its old years. Yahoo cannot judge the old years: kept as they were
        old = mini({
            "SalesRevenueNet": [row for y in range(2015, 2019) for row in quarters(y, [200] * 3) + [year(y, 800)]],
            "Revenues": [year(2015, 28), year(2016, 29)] + [year(y, 800 + y) for y in range(2017, 2025)],
            "NetIncomeLoss": [year(y, 10) for y in range(2015, 2025)],
        })
        judged = sec.extract_periods(old, {"annual": {f"{y}-12-31": 800 + y for y in (2022, 2023, 2024)}})
        self.assertEqual(by_end(judged.annual, "revenue"), by_end(sec.extract_periods(old).annual, "revenue"))
        self.assertEqual(by_end(judged.annual, "revenue")["2015-12-31"], 800)

    def test_cli_reseed_with_force_is_unchanged_after_arbitration(self):
        runner = Runner(self)
        write_json(runner.path("CPTX.json"), yahoo_document(LESSOR_YAHOO, key="CPTX"))
        fake = world({"CPTX": (777, json.dumps(lessor_payload()).encode("utf-8"))})
        code, text = runner.run(fake, "--tickers", "CPTX", "--no-splits")
        self.assertEqual(code, 0, text)
        self.assertIn("CPTX written", text)
        first = read_bytes(runner.path("CPTX.json"))
        document = json.loads(first)
        self.assertEqual(document["secConcepts"]["arbiter"]["revenue"][0], LEASE)
        self.assertEqual(dict(zip(document["annual"]["end"], document["annual"]["values"]["revenue"], strict=False))["2024-12-31"], 1150)
        code, text = runner.run(fake, "--tickers", "CPTX", "--no-splits", "--force", now=NOW + timedelta(days=3))
        self.assertEqual(code, 0, text)
        self.assertIn("CPTX unchanged", text)
        self.assertEqual(first, read_bytes(runner.path("CPTX.json")))


def debt_rows(entries):
    """{end: {concept: value}} → instant rows per concept (10-K at year ends, else 10-Q)."""
    rows = {}
    for end, parts in entries.items():
        form = "10-K" if end.endswith("12-31") else "10-Q"
        for concept, value in parts.items():
            rows.setdefault(concept, []).append((None, end, value, form, f"{int(end[:4]) + 1}-01-20", "d" + end))
    return rows


class DebtTest(unittest.TestCase):
    """B5 (synthetic): no total debt made of a current part alone, no partial quarter next to full ones."""

    def test_current_part_alone_is_null_and_partial_quarters_are_null(self):
        full = {"LongTermDebtNoncurrent": 900 * M, "LongTermDebtCurrent": 100 * M}
        debt = debt_rows({
            "2022-12-31": full,
            "2023-03-31": {"DebtCurrent": 100 * M},                     # ACN-like: current debt only
            "2023-06-30": {"LongTermDebt": 300 * M},                    # APD-like: one line of the debt
            "2023-09-30": full,
            "2023-12-31": full,
            "2024-03-31": {"LongTermDebtNoncurrent": 350 * M, "LongTermDebtCurrent": 50 * M},   # repaid
            "2024-06-30": {"LongTermDebtAndCapitalLeaseObligations": 380 * M, "DebtCurrent": 20 * M},
            "2024-09-30": {"LongTermDebtNoncurrent": 390 * M, "LongTermDebtCurrent": 10 * M},
            "2024-12-31": {"LongTermDebtNoncurrent": 400 * M, "LongTermDebtCurrent": 5 * M},
        })
        income = {"NetIncomeLoss": [row for y in (2022, 2023, 2024) for row in quarters(y, [1, 1, 1]) + [year(y, 4)]]}
        result = sec.extract_periods(facts_of(dict(income, **debt)))
        q = values_by_end(result.quarterly, "totalDebt")
        a = values_by_end(result.annual, "totalDebt")
        self.assertIsNone(q["2023-03-31"])
        self.assertIsNone(q["2023-06-30"])
        self.assertEqual(q["2023-09-30"], 1000 * M)
        self.assertEqual(q["2023-12-31"], 1000 * M)
        self.assertEqual(a["2023-12-31"], 1000 * M)                     # Q4 and the year: one definition
        self.assertEqual(q["2024-03-31"], 400 * M)                      # a real fall, same composition
        self.assertEqual(q["2024-06-30"], 400 * M)                      # noncurrent line incl. finance leases
        self.assertEqual(result.dropped["totalDebt"], 1)                # 2023-06-30 (the current-only one is None)
        self.assertNotIn("totalDebt", result.period_concepts[("quarterly", "2023-06-30")])


class RevenueScopeTest(unittest.TestCase):
    """B6 (synthetic): a revenue series of another scope than Yahoo's is not written at all."""

    @staticmethod
    def bank():
        # HBAN / FITB-like: the only revenue tag is the ASC 606 fee line (20% of the total)
        years = range(2020, 2025)
        return mini({EXCL: [row for y in years for row in quarters(y, [50, 50, 50]) + [year(y, 200)]],
                     "NetIncomeLoss": [row for y in years for row in quarters(y, [20, 20, 20]) + [year(y, 80)]]})

    def test_extraction_skips_and_merge_writes_nothing(self):
        stored = yahoo_document({"2021-12-31": 1000, "2022-12-31": 1000, "2023-12-31": 1000, "2024-12-31": 1000})
        result = sec.extract_periods(self.bank(), sec.reference_from_document(stored))
        self.assertEqual(result.skip, "revenue-scope-mismatch")
        doc, info = sec.merge_into_document(stored, result, "BANK", NOW)
        self.assertIsNone(doc)
        self.assertEqual((info["status"], info["reason"]), ("skipped", "revenue-scope-mismatch"))
        # without a Yahoo reference (a new file) or within the limit, the file is written as before
        self.assertIsNone(sec.extract_periods(self.bank()).skip)
        near = yahoo_document({"2023-12-31": 260, "2024-12-31": 260})
        self.assertIsNone(sec.extract_periods(self.bank(), sec.reference_from_document(near)).skip)

    def test_cli_leaves_the_yahoo_file_untouched_and_logs_the_reason(self):
        runner = Runner(self)
        stored = yahoo_document({"2021-12-31": 1000, "2022-12-31": 1000, "2023-12-31": 1000, "2024-12-31": 1000},
                                key="BANK")
        write_json(runner.path("BANK.json"), stored)
        before = read_bytes(runner.path("BANK.json"))
        payload = json.dumps(self.bank()).encode("utf-8")
        for args in (("--tickers", "BANK", "--no-splits"), ("--tickers", "BANK", "--no-splits", "--force")):
            code, text = runner.run(world({"BANK": (777, payload)}), *args)
            self.assertEqual(code, 0, text)
            self.assertIn("BANK skipped (revenue-scope-mismatch)", text)
            self.assertIn("skip reason revenue-scope-mismatch: 1", text)
            self.assertEqual(read_bytes(runner.path("BANK.json")), before)


if __name__ == "__main__":
    unittest.main()
