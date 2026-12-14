"""Fill-only SEC re-check of empty EPS cells; offline, no Yahoo/SEC access."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import refresh_sec_eps_gaps as gaps

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
CIK = "0000866787"
# AutoZone-shaped: FY2026 (to 2026-08-29) is in a 10-K filed 2026-10-26, the stored year is a Yahoo label
# (2026-08-31) with net income only. FY2025 is a stored SEC year.
YEARS = [
    # start, end, filed, accession, revenue, net income, diluted shares, basic EPS, diluted EPS
    ("2024-09-01", "2025-08-30", "2025-10-27", "0001104659-25-102611",
     18_900_000_000, 2_498_247_000, 17_245_000, 148.8, 144.87),
    ("2025-08-31", "2026-08-29", "2026-10-26", "0001104659-26-118791",
     19_500_000_000, 2_572_777_000, 16_865_000, 156.37, 152.55),
]
TAGS = {"revenue": "Revenues", "netIncome": "NetIncomeLoss",
        "dilutedShares": "WeightedAverageNumberOfDilutedSharesOutstanding",
        "epsBasic": "EarningsPerShareBasic", "epsDiluted": "EarningsPerShareDiluted"}


def company(years=YEARS):
    gaap = {}
    for start, end, filed, accn, *values in years:
        for (field, tag), value in zip(TAGS.items(), values, strict=True):
            units = gaap.setdefault(tag, {"units": {gaps.sec_parse.FIELD_UNITS[field]: []}})["units"]
            units[gaps.sec_parse.FIELD_UNITS[field]].append(
                dict(start=start, end=end, filed=filed, val=value, fp="FY", fy=int(end[:4]), form="10-K", accn=accn))
    return {"cik": int(CIK), "facts": {"us-gaap": gaap}}


def stored(symbol="AZO"):
    return {"version": 1, "symbol": symbol, "market": "US", "currency": "USD",
            "annual": {"end": ["2025-08-30", "2026-08-31"], "fy": [2025, 2026], "src": ["sec", "yahoo"],
                       "values": {"revenue": [18_900_000_000, 19_500_000_000],
                                  "netIncome": [2_498_247_000, 2_572_777_000],
                                  "dilutedShares": [17_245_000, None],
                                  "epsBasic": [148.8, None], "epsDiluted": [144.87, None]}},
            "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}},
            "quality": {"issues": [], "quarters": 0, "level": "partial"}}


class FillTests(unittest.TestCase):
    def test_yahoo_year_gets_the_10k_eps_and_nothing_else_changes(self):
        old = stored()
        doc, filled = gaps.fill(old, "AZO", CIK, company(), NOW)
        self.assertEqual(old, stored())
        a = doc["annual"]
        self.assertEqual(a["end"], old["annual"]["end"])
        self.assertEqual(a["src"], ["sec", "yahoo"])
        self.assertEqual(a["values"]["epsDiluted"], [144.87, 152.55])
        self.assertEqual(a["values"]["epsBasic"], [148.8, 156.37])
        self.assertEqual(a["values"]["dilutedShares"], [17_245_000, 16_865_000])
        self.assertEqual(a["values"]["netIncome"], old["annual"]["values"]["netIncome"])
        self.assertEqual(a["fieldSrc"][1], {"epsDiluted": "sec", "epsBasic": "sec", "dilutedShares": "sec"})
        self.assertIsNone(a["fieldSrc"][0])
        self.assertEqual(a["epsFiling"][1]["accession"], "0001104659-26-118791")
        self.assertEqual(a["epsFiling"][1]["filed"], "2026-10-26")
        self.assertEqual(filled, [("annual", "2026-08-31", ["epsBasic", "epsDiluted", "dilutedShares"])])
        self.assertTrue(gaps.only_filled(old, doc))
        self.assertEqual(gaps.fill(doc, "AZO", CIK, company(), NOW), (None, []))

    def test_the_daily_yahoo_merge_keeps_the_filled_eps(self):
        doc, _ = gaps.fill(stored(), "AZO", CIK, company(), NOW)
        sections = gaps.fin.read_sections(doc)
        periods, _ = gaps.fin.merge_section(
            sections["annual"], [gaps.fin.period("2026-08-31", {"netIncome": 2_572_777_000})], "annual", "2026-12-15")
        self.assertEqual(periods[-1]["values"]["epsDiluted"], 152.55)

    def test_no_fill_without_proof(self):
        cases = {
            "income-differs": lambda doc, facts: doc["annual"]["values"]["netIncome"].__setitem__(1, 2_400_000_000),
            "shares-differ": lambda doc, facts: doc["annual"]["values"]["dilutedShares"].__setitem__(1, 18_000_000),
            "restated-version": lambda doc, facts: facts["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"][
                "USD/shares"].append(dict(facts["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"][-1],
                                          val=150.0, filed="2026-11-20", accn="0001104659-26-200000",
                                          form="10-K/A")),
            "off-basis": lambda doc, facts: [r.__setitem__("val", 100.0) for tag in TAGS.values() if "PerShare" in tag
                                             for r in facts["facts"]["us-gaap"][tag]["units"]["USD/shares"]
                                             if r["end"] == "2026-08-29"],
            "split-after": lambda doc, facts: doc.__setitem__("split", {"events": [["2026-11-01", 2]]}),
            "other-cik": lambda doc, facts: facts.__setitem__("cik", 1),
            "foreign": lambda doc, facts: doc.__setitem__("foreignReporter", True),
            "reviewed": lambda doc, facts: doc["annual"].__setitem__("epsQuality", [None, {"epsDiluted": "C"}]),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                doc, facts = stored(), company()
                change(doc, facts)
                result, filled = gaps.fill(doc, "AZO", CIK, facts, NOW)
                if name == "restated-version":
                    self.assertIsNone(result and result["annual"]["values"]["epsDiluted"][1])
                else:
                    self.assertEqual((result, filled), (None, []))

    def test_fourth_quarters_and_filled_cells_are_left_alone(self):
        doc = stored()
        doc["quarterly"] = {"end": ["2026-08-29"], "fy": [2026], "fq": [4], "src": ["sec"],
                            "values": {"netIncome": [800_000_000], "epsDiluted": [None], "epsBasic": [None]}}
        self.assertNotIn(("quarterly", 0), list(gaps.fillable(doc)))
        doc["annual"]["values"]["epsBasic"][1] = 1.0
        self.assertEqual(list(gaps.fillable(doc)), [])

    def test_partnership_unit_income_only_where_sec_has_no_eps(self):
        facts = company()
        gaap = facts["facts"]["us-gaap"]
        for tag in ("EarningsPerShareBasic", "EarningsPerShareDiluted"):
            gaap.pop(tag)
        gaap[gaps.sec_parse.LP_UNIT_EPS_CONCEPT] = {"units": {"USD/shares": [
            dict(start="2025-08-31", end="2026-08-29", filed="2026-10-26", val=152.4, fp="FY", fy=2026,
                 form="10-K", accn="0001104659-26-118791")]}}
        doc, filled = gaps.fill(stored("EPD"), "EPD", CIK, facts, NOW)
        a = doc["annual"]
        self.assertEqual(a["values"]["epsBasic"][1], 152.4)
        self.assertIsNone(a["values"]["epsDiluted"][1])
        self.assertEqual(a[gaps.fin.EPS_BASIC_CONCEPT][1], gaps.sec_parse.LP_UNIT_EPS_CONCEPT)
        self.assertEqual(filled, [("annual", "2026-08-31", ["epsBasic", "dilutedShares"])])

    def test_guard_refuses_any_change_to_a_stored_value(self):
        old = stored()
        new = deepcopy(old)
        new["annual"]["values"]["revenue"][0] += 1
        self.assertFalse(gaps.only_filled(old, new))
        new = deepcopy(old)
        new["annual"]["end"].append("2027-08-28")
        self.assertFalse(gaps.only_filled(old, new))

    def test_run_rotates_recent_gaps_first_and_records_the_check(self):
        with TemporaryDirectory() as temp:
            report = Path(temp)
            out = report / "financials"
            keys = ["AZO", "OLD", "DONE"]
            gaps.write_atomic(str(report / "universe.json"), {"markets": {"US": {"rows": [[s] for s in keys]}}})
            index = {"version": 1, "items": {}}
            for key in keys:
                doc = stored(key)
                if key == "OLD":   # an older empty year only
                    doc["annual"]["end"][1] = "2024-08-31"
                    doc["annual"]["end"][0] = "2023-08-26"
                if key == "DONE":
                    doc["annual"]["values"]["epsDiluted"][1] = 152.55
                index["items"][key] = {"market": "US", "currency": "USD", "checkedAt": "2026-12-13"}
                gaps.write_atomic(str(out / (key + ".json")), doc)
            gaps.write_atomic(str(out / "index.json"), index)
            self.assertEqual(gaps.fill_candidates(index, out, {}, NOW.date()), ["AZO", "OLD"])
            client = Mock()
            client.ticker_map.return_value = {"AZO": CIK, "OLD": CIK}
            client.company_facts.return_value = company()
            self.assertEqual(gaps.run_fill(report, out, NOW, client), (2, 1))
            saved = gaps.read_json(out / "index.json")["items"]
            self.assertEqual(saved["AZO"][gaps.FILL_CHECKED], "2026-12-14")
            self.assertNotIn(gaps.FILL_CHECKED, saved["DONE"])
            self.assertEqual(gaps.read_json(out / "AZO.json")["annual"]["values"]["epsDiluted"][1], 152.55)
            self.assertEqual(gaps.fill_candidates(saved and {"items": saved}, out, {}, NOW.date()), [])

    def test_a_fill_all_run_has_no_file_cap_and_keeps_the_time_budget(self):
        with TemporaryDirectory() as temp:
            report = Path(temp)
            out = report / "financials"
            keys = [f"S{n:02d}" for n in range(30)]
            gaps.write_atomic(str(report / "universe.json"), {"markets": {"US": {"rows": [[s] for s in keys]}}})
            index = {"version": 1, "items": {}}
            for key in keys:
                index["items"][key] = {"market": "US", "currency": "USD", "checkedAt": "2026-12-13"}
                gaps.write_atomic(str(out / (key + ".json")), stored(key))
            gaps.write_atomic(str(out / "index.json"), index)
            client = Mock()
            client.ticker_map.return_value = dict.fromkeys(keys, CIK)
            client.company_facts.return_value = company()
            self.assertEqual(gaps.run_fill(report, out, NOW, client, max_facts=None, budget=3600), (30, 30))
            self.assertEqual(gaps.fill_candidates(gaps.read_json(out / "index.json"), out, {}, NOW.date()), [])

            ticks = iter(range(0, 10_000, 10))
            for key in keys:
                gaps.write_atomic(str(out / (key + ".json")), stored(key))
            gaps.write_atomic(str(out / "index.json"), index)
            checked, _ = gaps.run_fill(report, out, NOW, client, clock=lambda: next(ticks), max_facts=None, budget=95)
            self.assertLess(checked, 30)


# ACRES-shaped: preferred dividends take most of net income; EPS follows the income available to common.
PREF_CIK = "0001332551"
PREF_YEARS = [("2024-01-01", "2024-12-31", "2025-03-10", "0001332551-25-000010"),
              ("2025-01-01", "2025-12-31", "2026-03-09", "0001332551-26-000012")]
PREF_VALUES = {  # tag: (unit, [2024, 2025])
    "Revenues": ("USD", [90_000_000, 95_000_000]),
    "NetIncomeLoss": ("USD", [28_000_000, 30_000_000]),
    "NetIncomeLossAvailableToCommonStockholdersBasic": ("USD", [2_400_000, 1_000_000]),
    "NetIncomeLossAvailableToCommonStockholdersDiluted": ("USD", [2_400_000, 1_000_000]),
    "WeightedAverageNumberOfSharesOutstandingBasic": ("shares", [7_900_000, 7_500_000]),
    "WeightedAverageNumberOfDilutedSharesOutstanding": ("shares", [8_000_000, 7_600_000]),
    "EarningsPerShareBasic": ("USD/shares", [0.30, 0.13]),
    "EarningsPerShareDiluted": ("USD/shares", [0.30, 0.13]),
}


def preferred_company(values=PREF_VALUES):
    gaap = {}
    for tag, (unit, series) in values.items():
        gaap[tag] = {"units": {unit: [
            dict(start=start, end=end, filed=filed, val=value, fp="FY", fy=int(end[:4]), form="10-K", accn=accn)
            for (start, end, filed, accn), value in zip(PREF_YEARS, series, strict=True)]}}
    return {"cik": int(PREF_CIK), "facts": {"us-gaap": gaap}}


def preferred_stored():
    return {"version": 1, "symbol": "ACR", "market": "US", "currency": "USD",
            "annual": {"end": ["2024-12-31", "2025-12-31"], "fy": [2024, 2025], "src": ["sec", "sec"],
                       "values": {"revenue": [90_000_000, 95_000_000], "netIncome": [28_000_000, 30_000_000],
                                  "dilutedShares": [8_000_000, 7_600_000],
                                  "epsBasic": [0.30, None], "epsDiluted": [0.30, None]}},
            "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}},
            "quality": {"issues": [], "quarters": 0, "level": "partial"}}


class PreferredDividendTests(unittest.TestCase):
    def test_eps_is_proven_against_income_available_to_common(self):
        old = preferred_stored()
        doc, filled = gaps.fill(old, "ACR", PREF_CIK, preferred_company(), NOW)
        a = doc["annual"]
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsBasic", "epsDiluted"])])
        self.assertEqual(a["values"]["epsBasic"], [0.30, 0.13])
        self.assertEqual(a["values"]["epsDiluted"], [0.30, 0.13])
        self.assertEqual(a["values"]["netIncome"], old["annual"]["values"]["netIncome"])
        self.assertEqual(a["epsFiling"][1]["accession"], "0001332551-26-000012")
        self.assertEqual(a["epsFiling"][1]["basis"], "NetIncomeLossAvailableToCommonStockholdersDiluted")
        self.assertNotIn("fieldSrc", a)
        self.assertNotIn(gaps.fin.EPS_BASIC_CONCEPT, a)
        self.assertTrue(gaps.only_filled(old, doc))

    def test_no_fill_without_the_common_proof(self):
        def without(*tags):
            return {tag: v for tag, v in PREF_VALUES.items() if tag not in tags}

        def changed(tag, value):
            unit, series = PREF_VALUES[tag]
            return {**PREF_VALUES, tag: (unit, [series[0], value])}

        cases = {
            "no-common-income": without("NetIncomeLossAvailableToCommonStockholdersBasic",
                                        "NetIncomeLossAvailableToCommonStockholdersDiluted"),
            "common-off-by-more-than-3pct": changed("NetIncomeLossAvailableToCommonStockholdersDiluted", 1_200_000)
            | {"NetIncomeLossAvailableToCommonStockholdersBasic": (
                "USD", [2_400_000, 1_200_000])},
            "common-sign-differs": changed("NetIncomeLossAvailableToCommonStockholdersDiluted", -1_000_000)
            | {"NetIncomeLossAvailableToCommonStockholdersBasic": ("USD", [2_400_000, -1_000_000])},
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertEqual(gaps.fill(preferred_stored(), "ACR", PREF_CIK, preferred_company(values), NOW),
                                 (None, []))

    def test_restated_common_income_is_not_proof(self):
        facts = preferred_company()
        records = facts["facts"]["us-gaap"]["NetIncomeLossAvailableToCommonStockholdersDiluted"]["units"]["USD"]
        records.append({**records[-1], "val": 1_300_000, "filed": "2026-11-02", "accn": "0001332551-26-000040"})
        doc, filled = gaps.fill(preferred_stored(), "ACR", PREF_CIK, facts, NOW)
        # diluted falls back to the basic common figure, which has one version
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsBasic", "epsDiluted"])])
        self.assertEqual(doc["annual"]["epsFiling"][1]["basis"], "NetIncomeLossAvailableToCommonStockholdersBasic")
        basic = facts["facts"]["us-gaap"]["NetIncomeLossAvailableToCommonStockholdersBasic"]["units"]["USD"]
        basic.append({**basic[-1], "val": 1_300_000, "filed": "2026-11-02", "accn": "0001332551-26-000040"})
        self.assertEqual(gaps.fill(preferred_stored(), "ACR", PREF_CIK, facts, NOW), (None, []))

    def test_basic_eps_needs_the_basic_share_count(self):
        values = {tag: v for tag, v in PREF_VALUES.items() if tag != "WeightedAverageNumberOfSharesOutstandingBasic"}
        doc, filled = gaps.fill(preferred_stored(), "ACR", PREF_CIK, preferred_company(values), NOW)
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsDiluted"])])
        self.assertEqual(doc["annual"]["values"]["epsBasic"], [0.30, None])


# ACRES-shaped: preferred dividends take most of net income; EPS follows the income available to common.
PREF_CIK = "0001332551"
PREF_YEARS = [("2024-01-01", "2024-12-31", "2025-03-10", "0001332551-25-000010"),
              ("2025-01-01", "2025-12-31", "2026-03-09", "0001332551-26-000012")]
PREF_VALUES = {  # tag: (unit, [2024, 2025])
    "Revenues": ("USD", [90_000_000, 95_000_000]),
    "NetIncomeLoss": ("USD", [28_000_000, 30_000_000]),
    "NetIncomeLossAvailableToCommonStockholdersBasic": ("USD", [2_400_000, 1_000_000]),
    "NetIncomeLossAvailableToCommonStockholdersDiluted": ("USD", [2_400_000, 1_000_000]),
    "WeightedAverageNumberOfSharesOutstandingBasic": ("shares", [7_900_000, 7_500_000]),
    "WeightedAverageNumberOfDilutedSharesOutstanding": ("shares", [8_000_000, 7_600_000]),
    "EarningsPerShareBasic": ("USD/shares", [0.30, 0.13]),
    "EarningsPerShareDiluted": ("USD/shares", [0.30, 0.13]),
}


def preferred_company(values=PREF_VALUES):
    gaap = {}
    for tag, (unit, series) in values.items():
        gaap[tag] = {"units": {unit: [
            dict(start=start, end=end, filed=filed, val=value, fp="FY", fy=int(end[:4]), form="10-K", accn=accn)
            for (start, end, filed, accn), value in zip(PREF_YEARS, series, strict=True)]}}
    return {"cik": int(PREF_CIK), "facts": {"us-gaap": gaap}}


def preferred_stored():
    return {"version": 1, "symbol": "ACR", "market": "US", "currency": "USD",
            "annual": {"end": ["2024-12-31", "2025-12-31"], "fy": [2024, 2025], "src": ["sec", "sec"],
                       "values": {"revenue": [90_000_000, 95_000_000], "netIncome": [28_000_000, 30_000_000],
                                  "dilutedShares": [8_000_000, 7_600_000],
                                  "epsBasic": [0.30, None], "epsDiluted": [0.30, None]}},
            "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}},
            "quality": {"issues": [], "quarters": 0, "level": "partial"}}


class PreferredDividendTests(unittest.TestCase):
    def test_eps_is_proven_against_income_available_to_common(self):
        old = preferred_stored()
        doc, filled = gaps.fill(old, "ACR", PREF_CIK, preferred_company(), NOW)
        a = doc["annual"]
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsBasic", "epsDiluted"])])
        self.assertEqual(a["values"]["epsBasic"], [0.30, 0.13])
        self.assertEqual(a["values"]["epsDiluted"], [0.30, 0.13])
        self.assertEqual(a["values"]["netIncome"], old["annual"]["values"]["netIncome"])
        self.assertEqual(a["epsFiling"][1]["accession"], "0001332551-26-000012")
        self.assertEqual(a["epsFiling"][1]["basis"], "NetIncomeLossAvailableToCommonStockholdersDiluted")
        self.assertNotIn("fieldSrc", a)
        self.assertNotIn(gaps.fin.EPS_BASIC_CONCEPT, a)
        self.assertTrue(gaps.only_filled(old, doc))

    def test_no_fill_without_the_common_proof(self):
        def without(*tags):
            return {tag: v for tag, v in PREF_VALUES.items() if tag not in tags}

        def changed(tag, value):
            unit, series = PREF_VALUES[tag]
            return {**PREF_VALUES, tag: (unit, [series[0], value])}

        cases = {
            "no-common-income": without("NetIncomeLossAvailableToCommonStockholdersBasic",
                                        "NetIncomeLossAvailableToCommonStockholdersDiluted"),
            "common-off-by-more-than-3pct": changed("NetIncomeLossAvailableToCommonStockholdersDiluted", 1_200_000)
            | {"NetIncomeLossAvailableToCommonStockholdersBasic": (
                "USD", [2_400_000, 1_200_000])},
            "common-sign-differs": changed("NetIncomeLossAvailableToCommonStockholdersDiluted", -1_000_000)
            | {"NetIncomeLossAvailableToCommonStockholdersBasic": ("USD", [2_400_000, -1_000_000])},
        }
        for name, values in cases.items():
            with self.subTest(name):
                self.assertEqual(gaps.fill(preferred_stored(), "ACR", PREF_CIK, preferred_company(values), NOW),
                                 (None, []))

    def test_restated_common_income_is_not_proof(self):
        facts = preferred_company()
        records = facts["facts"]["us-gaap"]["NetIncomeLossAvailableToCommonStockholdersDiluted"]["units"]["USD"]
        records.append({**records[-1], "val": 1_300_000, "filed": "2026-11-02", "accn": "0001332551-26-000040"})
        doc, filled = gaps.fill(preferred_stored(), "ACR", PREF_CIK, facts, NOW)
        # diluted falls back to the basic common figure, which has one version
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsBasic", "epsDiluted"])])
        self.assertEqual(doc["annual"]["epsFiling"][1]["basis"], "NetIncomeLossAvailableToCommonStockholdersBasic")
        basic = facts["facts"]["us-gaap"]["NetIncomeLossAvailableToCommonStockholdersBasic"]["units"]["USD"]
        basic.append({**basic[-1], "val": 1_300_000, "filed": "2026-11-02", "accn": "0001332551-26-000040"})
        self.assertEqual(gaps.fill(preferred_stored(), "ACR", PREF_CIK, facts, NOW), (None, []))

    def test_basic_eps_needs_the_basic_share_count(self):
        values = {tag: v for tag, v in PREF_VALUES.items() if tag != "WeightedAverageNumberOfSharesOutstandingBasic"}
        doc, filled = gaps.fill(preferred_stored(), "ACR", PREF_CIK, preferred_company(values), NOW)
        self.assertEqual(filled, [("annual", "2025-12-31", ["epsDiluted"])])
        self.assertEqual(doc["annual"]["values"]["epsBasic"], [0.30, None])


if __name__ == "__main__":
    unittest.main()
