"""Offline catch-up of missing SEC quarters: each period needs its own filing, stored cells never change."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import unittest

import _test_paths  # noqa: F401
import build_financials as fin
import sec_parse
from sec_quarter_append import append_quarters

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
CIK = "0000000042"
TAGS = {name: pairs[0][0] for name, pairs in sec_parse.CONCEPTS.items()}
QUARTER_ENDS = ("03-31", "06-30", "09-30", "12-31")


def quarter(end, **changes):
    """One quarter of a company earning 100 on 1,000 with 100M shares; None leaves a concept untagged."""
    return {"end": end, "revenue": 1_000_000_000, "netIncome": 100_000_000, "epsBasic": 1.0, "epsDiluted": 1.0,
            "dilutedShares": 100_000_000, "equity": 5_000_000_000, "totalAssets": 9_000_000_000, **changes}


def year(number, **changes):
    return quarter(f"{number}-12-31", revenue=4_000_000_000, netIncome=400_000_000, epsBasic=4.0, epsDiluted=4.0,
                   **changes)


def company(quarters, years, *, fy_offset=0, comparatives=True):
    """companyfacts of 10-Qs (three-month values) and 10-Ks (the year and last year's comparatives)."""
    gaap = {}

    def put(name, value, record):
        if value is None:
            return
        if name in sec_parse.INSTANT_FIELDS:
            record = {key: item for key, item in record.items() if key != "start"}
        units = gaap.setdefault(TAGS[name], {"units": {}})["units"]
        units.setdefault(sec_parse.FIELD_UNITS[name], []).append({**record, "val": value})

    def filing(row, start, form, fp, serial):
        end = date.fromisoformat(row["end"])
        return {"start": start, "end": row["end"], "form": form, "fp": fp, "fy": end.year + fy_offset,
                "filed": min(end + timedelta(days=40), NOW.date()).isoformat(), "accn": f"{CIK}-26-{serial:06d}"}

    for serial, row in enumerate(quarters, 1):
        number = QUARTER_ENDS.index(row["end"][5:]) + 1
        start = date(int(row["end"][:4]), 3 * number - 2, 1).isoformat()
        for name in TAGS:
            put(name, row.get(name), filing(row, start, "10-Q", f"Q{number}", serial))
    for serial, row in enumerate(years, 101):
        record = filing(row, row["end"][:4] + "-01-01", "10-K", "FY", serial)
        for name in TAGS:
            put(name, row.get(name), record)
            if comparatives and serial > 101:
                before = years[serial - 102]
                put(name, before.get(name), {**record, "start": before["end"][:4] + "-01-01", "end": before["end"]})
    return {"cik": int(CIK), "facts": {"us-gaap": gaap}}


def section(rows, quarterly):
    names = [name for name in TAGS if any(row.get(name) is not None for row in rows)]
    result = {"end": [row["end"] for row in rows], "fy": [int(row["end"][:4]) for row in rows],
              "src": ["sec"] * len(rows), "values": {name: [row.get(name) for row in rows] for name in names}}
    if quarterly:
        result["fq"] = [QUARTER_ENDS.index(row["end"][5:]) + 1 for row in rows]
    return result


def stored(quarters, years, key="TEST"):
    return {"version": 1, "symbol": key, "market": "US", "currency": "USD", "annual": section(years, False),
            "quarterly": section(quarters, True),
            "quality": {"issues": [], "quarters": len(quarters), "annualYears": len(years), "level": "partial"}}


YEARS = [year(2024), year(2025)]
Q1, Q2, Q3 = (quarter(f"2026-{end}") for end in QUARTER_ENDS[:3])


class QuarterAppendTests(unittest.TestCase):
    def append(self, doc, facts, now=NOW, cik=CIK):
        before = deepcopy(doc)
        result = append_quarters(doc, doc["symbol"], cik, facts, now)
        self.assertEqual(doc, before)
        if result[0]:
            for kind in ("annual", "quarterly"):
                for name, column in before[kind]["values"].items():
                    self.assertEqual(result[0][kind]["values"][name][:len(column)], column)
        return result

    def held(self, doc, facts, reason, **kwargs):
        self.assertEqual(self.append(doc, facts, **kwargs), (None, reason))
        self.assertIn(reason, fin.SEC_MARKET_HELD_REASONS)

    def test_two_missing_quarters_are_appended_in_order_each_with_its_own_filing(self):
        doc = stored([Q1], YEARS)
        updated, reason = self.append(doc, company([Q1, Q2, Q3], YEARS))
        self.assertIsNone(reason)
        q = updated["quarterly"]
        self.assertEqual(q["end"], ["2026-03-31", "2026-06-30", "2026-09-30"])
        self.assertEqual((q["fy"], q["fq"], q["src"]), ([2026] * 3, [1, 2, 3], ["sec"] * 3))
        self.assertEqual([r and r["accession"][-1] for r in q["epsFiling"]], [None, "2", "3"])
        self.assertEqual(updated["quality"]["quarters"], 3)
        self.assertEqual(updated["annual"], doc["annual"])
        self.assertEqual(self.append(updated, company([Q1, Q2, Q3], YEARS)), (None, "no-newer-quarter"))

    def test_a_gap_or_unproven_quarter_stops_the_walk_but_keeps_the_quarters_before_it(self):
        self.held(stored([Q1], YEARS), company([Q1, Q3], YEARS), "quarter-gap")
        facts = company([Q1, Q2, Q3], YEARS)
        facts["facts"]["us-gaap"][TAGS["netIncome"]]["units"]["USD"][2]["accn"] = f"{CIK}-26-000099"
        updated, reason = self.append(stored([Q1], YEARS), facts)
        self.assertEqual((updated["quarterly"]["end"][-1], reason), ("2026-06-30", "filing-unverified"))
        # Two original filings of one period disagree.
        facts = company([Q1, Q2], YEARS)
        records = facts["facts"]["us-gaap"][TAGS["revenue"]]["units"]["USD"]
        records.append({**records[1], "val": 1_100_000_000, "accn": f"{CIK}-26-000050"})
        self.held(stored([Q1], YEARS), facts, "filing-unverified")

    def test_filer_fiscal_year_name_may_differ_from_the_end_year_only_consistently(self):
        updated, reason = self.append(stored([Q1], YEARS), company([Q1, Q2], YEARS, fy_offset=-1))
        self.assertEqual((updated["quarterly"]["fy"][-1], reason), (2026, None))
        facts = company([Q1, Q2], YEARS)
        for concept in facts["facts"]["us-gaap"].values():
            for records in concept["units"].values():
                records[1]["fy"] = 2025
        self.held(stored([Q1], YEARS), facts, "filing-unverified")

    def test_fields_null_on_both_sides_do_not_block_a_bank_without_revenue(self):
        bank = [quarter(row["end"], revenue=None) for row in (Q1, Q2)]
        doc = stored(bank[:1], YEARS)
        updated, reason = self.append(doc, company(bank, YEARS))
        self.assertIsNone(reason)
        self.assertEqual(updated["quarterly"]["values"]["netIncome"], [100_000_000] * 2)
        self.assertNotIn("revenue", updated["quarterly"]["values"])
        # A revenue line that suddenly appears has no stored series to continue: it stays empty.
        bank[1]["revenue"] = 90_000_000
        updated, _ = self.append(doc, company(bank, YEARS))
        self.assertIsNone(updated["quarterly"]["values"].get("revenue", [None])[-1])

    def test_net_income_alone_does_not_identify_the_stored_quarter(self):
        only = dict.fromkeys(("revenue", "epsBasic", "epsDiluted", "dilutedShares", "equity", "totalAssets"))
        self.held(stored([quarter(Q1["end"], **only)], YEARS), company([Q1, Q2], YEARS), "anchor-unverified")

    def test_brk_without_eps_needs_no_eps_and_gets_no_eps_receipt(self):
        rows = [quarter(row["end"], epsBasic=None, epsDiluted=None, dilutedShares=None) for row in (Q1, Q2)]
        years = [{**row, "epsBasic": None, "epsDiluted": None, "dilutedShares": None} for row in YEARS]
        updated, reason = self.append(stored(rows[:1], years, "BRK-B"), company(rows, years))
        self.assertIsNone(reason)
        q = updated["quarterly"]
        self.assertEqual(q["values"]["revenue"][-1], 1_000_000_000)
        self.assertNotIn("epsFiling", q)
        self.assertTrue(all(value is None for name in fin.PER_SHARE_FIELDS for value in q["values"].get(name, [])))

    def test_eps_from_another_filing_is_left_out(self):
        facts = company([Q1, Q2], YEARS)
        facts["facts"]["us-gaap"][TAGS["epsDiluted"]]["units"]["USD/shares"][1]["accn"] = f"{CIK}-26-000099"
        updated, _ = self.append(stored([Q1], YEARS), facts)
        self.assertEqual(updated["quarterly"]["values"]["epsDiluted"], [1.0, None])
        self.assertEqual(updated["quarterly"]["values"]["epsBasic"], [1.0, 1.0])

    def test_contradictions_splits_and_other_bases_are_held(self):
        facts = company([Q1, Q2], YEARS)
        for name in ("revenue", "netIncome", "dilutedShares", "epsDiluted"):
            with self.subTest(name=name):
                doc = stored([Q1], YEARS)
                doc["quarterly"]["values"][name] = [Q1[name] * 1.01]
                self.held(doc, facts, "anchor-conflict")
        doc = stored([Q1], YEARS)
        doc["quarterly"]["values"]["equity"] = [Q1["equity"] * 1.05]
        self.held(doc, facts, "anchor-conflict")
        self.held({**stored([Q1], YEARS), "split": {"events": [["2026-05-01", 2]]}}, facts, "share-basis")
        self.held(stored([Q1], YEARS), company([Q1, {**Q2, "dilutedShares": 200_000_000, "epsDiluted": 0.5,
                                                     "epsBasic": 0.5}], YEARS), "share-basis")
        # The same split shows without share counts, from net income / EPS.
        bare = [{**row, "dilutedShares": None} for row in (Q1, Q2)]
        bare[1].update(epsDiluted=0.5, epsBasic=0.5)
        self.held(stored(bare[:1], YEARS), company(bare, YEARS), "share-basis")
        self.held({**stored([Q1], YEARS), "foreignReporter": True}, facts, "unsupported-basis")
        self.held({**stored([Q1], YEARS), "currency": "CAD"}, facts, "unsupported-basis")
        self.held(stored([Q1], YEARS), facts, "identity-mismatch", cik="0000000043")
        self.held(stored([Q1], YEARS), None, "no-company-facts")
        doc = stored([Q1], YEARS)
        doc["quarterly"]["src"] = ["yahoo"]
        self.held(doc, facts, "anchor-not-sec")

    def test_net_income_including_minorities_cannot_continue_net_income(self):
        facts = company([Q1, {**Q2, "netIncome": None}], YEARS)
        record = facts["facts"]["us-gaap"][TAGS["revenue"]]["units"]["USD"][1]
        facts["facts"]["us-gaap"]["ProfitLoss"] = {"units": {"USD": [{**record, "val": 130_000_000}]}}
        self.held(stored([Q1], YEARS), facts, "concept-changed")

    def test_fourth_quarter_is_the_year_minus_three_quarters_with_its_annual_row(self):
        rows = [quarter(f"2025-{end}", revenue=revenue, netIncome=income, epsBasic=eps, epsDiluted=eps)
                for end, revenue, income, eps in zip(QUARTER_ENDS, (900_000_000, 950_000_000, 1_050_000_000),
                                                     (80_000_000, 90_000_000, 110_000_000), (0.8, 0.9, 1.1),
                                                     strict=False)]
        full = {**year(2025), "equity": 6_000_000_000}
        years = [year(2023), year(2024), full]
        after = quarter("2026-03-31")
        doc = stored(rows, years[:2])
        updated, reason = self.append(doc, company([*rows, after], years))
        self.assertIsNone(reason)
        q, a = updated["quarterly"], updated["annual"]
        self.assertEqual(q["end"][-2:], ["2025-12-31", "2026-03-31"])
        self.assertEqual((q["fy"][-2:], q["fq"][-2:]), ([2025, 2026], [4, 1]))
        self.assertEqual({name: q["values"][name][-2] for name in ("revenue", "netIncome", "equity", "epsDiluted")},
                         {"revenue": 1_100_000_000, "netIncome": 120_000_000, "equity": 6_000_000_000,
                          "epsDiluted": 1.2})
        self.assertIsNone(q["values"]["dilutedShares"][-2])
        self.assertEqual(q["derived"][-2:], [1, None])
        self.assertIsNone(q["epsFiling"][-2])           # subtraction, not a filed EPS
        self.assertIn("q4-derived", updated["quality"]["issues"])
        self.assertEqual((a["end"][-1], a["fy"][-1], a["src"][-1]), ("2025-12-31", 2025, "sec"))
        self.assertEqual(a["values"]["revenue"][-1], 4_000_000_000)
        self.assertEqual(a["epsFiling"][-1]["form"], "10-K")
        self.assertEqual(updated["quality"]["annualYears"], 3)

        # Without one quarter's EPS the existing Q4 EPS rule derives nothing.
        gap = deepcopy(doc)
        gap["quarterly"]["values"]["epsDiluted"][0] = None
        updated, _ = self.append(gap, company(rows, years))
        self.assertEqual(updated["quarterly"]["values"]["netIncome"][-1], 120_000_000)
        self.assertIsNone(updated["quarterly"]["values"]["epsDiluted"][-1])
        # A quarter without revenue: the year minus two quarters is not a fourth quarter.
        gap = deepcopy(doc)
        gap["quarterly"]["values"]["revenue"][0] = None
        updated, _ = self.append(gap, company(rows, years))
        self.assertIsNone(updated["quarterly"]["values"]["revenue"][-1])
        self.assertEqual(updated["annual"]["values"]["revenue"][-1], 4_000_000_000)

    def test_fourth_quarter_holds_on_missing_changed_or_recast_inputs(self):
        rows = [quarter(f"2025-{end}") for end in QUARTER_ENDS[:3]]
        years = [year(2023), year(2024), year(2025)]
        facts = company(rows, years)
        self.held(stored(rows[1:], years[:2]), facts, "q4-unreconciled")
        doc = stored(rows, years[:2])
        doc["quarterly"]["values"]["netIncome"][0] += 30_000_000
        self.held(doc, facts, "q4-unreconciled")
        # The new 10-K shows last year without a discontinued business; the 10-Qs still had it.
        recast = company(rows, years)
        for record in recast["facts"]["us-gaap"][TAGS["revenue"]]["units"]["USD"]:
            if record["end"] == "2024-12-31" and record["accn"].endswith("103"):
                record["val"] = 3_000_000_000
        self.held(stored(rows, years[:2]), recast, "restated")
        # A 10-K alone cannot stand in for the missing third quarter.
        self.held(stored(rows[:2], years[:2]), company(rows[:2], years), "quarter-gap")

    def test_stored_fourth_quarter_may_differ_from_the_subtraction_by_rounding_only(self):
        rows = [quarter(f"2025-{end}", epsBasic=None, epsDiluted=None) for end in QUARTER_ENDS]
        facts = company([*rows[:3], quarter("2026-03-31")], YEARS)
        for income, reason in ((100_001_000, None), (101_000_000, "anchor-conflict")):
            with self.subTest(income=income):
                doc = stored([*rows[:3], {**rows[3], "netIncome": income}], YEARS)
                updated, held = self.append(doc, facts)
                self.assertEqual((bool(updated), held), (reason is None, reason))

    def test_an_annual_row_is_not_appended_across_a_missing_year(self):
        rows = [quarter(f"2025-{end}") for end in QUARTER_ENDS[:3]]
        years = [year(2022), year(2023), year(2024), year(2025)]
        updated, reason = self.append(stored(rows, years[:2]), company(rows, years))
        self.assertIsNone(reason)
        self.assertEqual(updated["quarterly"]["fq"][-1], 4)
        self.assertEqual(updated["annual"], section(years[:2], False))
        self.assertIsNone(updated["quarterly"]["values"]["epsDiluted"][-1])


if __name__ == "__main__":
    unittest.main()
