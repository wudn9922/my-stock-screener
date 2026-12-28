"""Offline comparative 10-Q / 10-K cycles. Amounts in millions unless noted."""
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
from fiscal_reconcile import reconcile
from review_fiscal_years import run
import sec_merge
import sec_parse
from sec_recast_q4 import KIND, review
from test_sec_quarter_append import CIK, NOW, QUARTER_ENDS, quarter, stored, year

TODAY = "2026-12-27"
M = 1_000_000
END = "2024-12-31"


def sample():
    # BDX amounts, shifted to calendar quarters. The comparative Q1 still shows
    # the old business. Only the subsequent H1 and Q2 together prove Q1.
    data = {
        "Revenues": (5168, 5272, 5509, 15949, 21840, 4333, 4480, 4726, 13539, 18544),
        "OperatingIncomeLoss": (453, 546, 882, 1882, 2579, 282, 383, 739, 1405, 1941),
        "NetIncomeLoss": (100, 100, 100, 300, 400, 100, 100, 100, 300, 400),
    }
    gaap = {}
    for tag, (a, b, c, prior, old, x, y, z, nine, full) in data.items():
        rows = []
        for cycle, amounts in enumerate(((a, a + b, b, prior, c, old), (a, x + y, y, nine, z, full))):
            for (fp, month), amount in zip(((1, 1), (2, 1), (2, 4), (3, 1), (3, 7), (4, 1)), amounts, strict=True):
                fy = 2024 + cycle
                rows.append(dict(start=f"2024-{month:02}-01", end=f"2024-{QUARTER_ENDS[fp-1]}",
                                 fy=fy, fp=f"Q{fp}" if fp < 4 else "FY", form="10-Q" if fp < 4 else "10-K",
                                 filed=f"{fy}-{3*fp+2:02}-05" if fp < 4 else f"{fy+1}-02-10",
                                 val=amount*M, accn=f"{CIK}-{fy-2000}-{fp:06}"))
        gaap[tag] = {"units": {"USD": rows}}
    qs = [quarter("2024-" + end, revenue=r*M, operatingIncome=o*M)
          for end, r, o in zip(QUARTER_ENDS, (4333, 4480, 4726, 8301), (282, 383, 739, 1174), strict=True)]
    doc = stored(qs, [{**year(2024), "revenue": 18544*M, "operatingIncome": 1941*M}])
    doc["quarterly"]["derived"] = [1]*4
    return doc, {"cik": int(CIK), "facts": {"us-gaap": gaap}}


def points(payload, tag="Revenues"):
    return payload["facts"]["us-gaap"][tag]["units"]["USD"]


def parsed(payload):
    return next(row for row in sec_parse.extract_periods(payload).quarterly if row["end"] == END)


class RecastFourthTest(unittest.TestCase):
    def test_bdx_synchronized_rounded_operating_income_and_replay(self):
        doc, payload = sample()
        doc["quarterly"]["yearBasis"] = [{"revenue": "A", "netIncome": "other"} for _ in range(4)]
        frozen = deepcopy(doc)
        fixed, rows = review(doc, payload, TODAY)
        self.assertEqual(frozen, doc)
        values = fixed["quarterly"]["values"]
        self.assertEqual(values["revenue"][-1], 5005*M)
        self.assertEqual(values["operatingIncome"][-1], 536*M)  # nine months 1,405, not 1,404
        self.assertEqual(values["epsDiluted"], frozen["quarterly"]["values"]["epsDiluted"])
        self.assertEqual(fixed["quarterly"]["yearBasis"], [{"netIncome": "other"}]*4)
        self.assertEqual(sum(row["old"] != row["new"] for row in rows), 2)
        self.assertEqual(fixed, review(fixed, payload, TODAY)[0])
        rev = next(r for r in fixed["quality"]["revisions"] if r["field"] == "revenue")
        self.assertEqual((rev["kind"], rev["old"], rev["new"]), (KIND, 8301*M, 5005*M))
        self.assertEqual([rev[k] for k in ("originalAccn", "halfYearAccn", "nineMonthAccn", "accn")],
                         [points(payload)[j]["accn"] for j in (5, 7, 9, 11)])
        self.assertEqual(rev["peer"]["concept"], "OperatingIncomeLoss")
        replay = fin.keep_filed_loss_signs(frozen, TODAY, fixed)
        self.assertEqual(replay["quarterly"]["values"]["revenue"][-1], 5005*M)
        replay["quarterly"]["values"]["revenue"][-1] = 5006*M
        self.assertEqual(fin.keep_filed_loss_signs(replay, TODAY)["quarterly"]["values"]["revenue"][-1], 5006*M)

    def test_bdx_retained_gross_profit_uses_both_filing_pairs(self):
        doc, payload = sample()
        cost = "CostOfGoodsAndServicesSold"
        amounts = (2933, 5948, 3015, 8823, 2875, 11915, 2933, 5155, 2619, 7646, 2491, 10285)
        payload["facts"]["us-gaap"][cost] = {"units": {"USD": [
            {**row, "val": value*M} for row, value in zip(points(payload), amounts, strict=True)]}}
        doc["annual"]["values"].update(costOfRevenue=[10285*M], grossProfit=[9925*M])
        doc["quarterly"]["values"].update(costOfRevenue=[2536*M, 2619*M, 2491*M, 4269*M],
                                           grossProfit=[None, None, 2235*M, 2799*M])
        result, _ = review(doc, payload, TODAY)
        self.assertEqual(result["annual"]["values"]["grossProfit"], [8259*M])
        self.assertEqual(result["quarterly"]["values"]["grossProfit"], [None, None, 2235*M, 2366*M])
        revisions = result["quality"]["revisions"]
        gross = [r for r in revisions if r["field"] == "grossProfit"]
        self.assertEqual([(r["old"], r["new"]) for r in gross], [(9925*M, 8259*M), (2799*M, 2366*M)])
        self.assertEqual(gross[1]["components"]["costOfRevenue"]["concept"], cost)
        self.assertEqual(gross[1]["nineMonthAccn"], points(payload)[9]["accn"])
        self.assertEqual(gross[1]["accn"], points(payload)[11]["accn"])
        self.assertEqual(review(result, payload, TODAY)[0], result)
        # An earlier review may already have fixed the other lines.
        legacy = deepcopy(result)
        legacy["quality"]["revisions"] = [r for r in revisions if r not in gross]
        for freq in ("annual", "quarterly"):
            legacy[freq]["values"]["grossProfit"] = doc[freq]["values"]["grossProfit"]
        migrated, _ = review(legacy, payload, TODAY)
        self.assertCountEqual(migrated["quality"]["revisions"], revisions)
        for freq in ("annual", "quarterly"):
            self.assertEqual(migrated[freq], result[freq])
        # A normal refresh drops the untagged gross profit. Reuse the receipt
        # only with both original operands intact, and never duplicate it.
        replay = deepcopy(result)
        for freq in ("annual", "quarterly"):
            del replay[freq]["values"]["grossProfit"]
        for _ in range(2):
            replay = fin.keep_filed_loss_signs(replay, TODAY, result)
            replay, _ = review(replay, payload, TODAY)
            self.assertEqual(replay["annual"]["values"]["grossProfit"], [8259*M])
            self.assertEqual(replay["quarterly"]["values"]["grossProfit"][-1], 2366*M)
            self.assertEqual(replay["quality"]["revisions"], revisions)
        replay["quarterly"]["values"]["costOfRevenue"][-1] += M
        replay["quarterly"]["values"]["grossProfit"][-1] = None
        self.assertIsNone(fin.keep_filed_loss_signs(replay, TODAY, result)["quarterly"]["values"]["grossProfit"][-1])
        payload["facts"]["us-gaap"]["GrossProfit"] = {"units": {"USD": [{**points(payload)[11], "val": 9000*M}]}}
        held, _ = review(doc, payload, TODAY)
        for freq in ("annual", "quarterly"):
            self.assertIsNone(held[freq]["values"]["grossProfit"][-1])
        self.assertIn("conflicting-gross-profit", [r.get("reason") for r in held["quality"]["revisions"]])

    def test_two_disclosed_fourths_and_later_unchanged_annual(self):
        doc, payload = sample()
        del payload["facts"]["us-gaap"]["OperatingIncomeLoss"]
        rows = points(payload)
        # FMC-like. The issuer discloses Q4 under both scopes. The latest
        # annual is a reprint of the second scope, not another recast.
        original = {**rows[5], "start": "2024-10-01", "val": 5891*M}
        recast = {**rows[11], "start": "2024-10-01", "val": 5005*M}
        later = {**rows[11], "filed": "2026-12-01", "fy": 2026, "accn": f"{CIK}-26-000004"}
        rows.extend([original, recast, later])
        doc["annual"]["secFilingBasis"] = [{"accn": later["accn"]}]
        result, _ = review(doc, payload, TODAY)
        self.assertEqual(result["quarterly"]["values"]["revenue"][-1], 5005*M)
        self.assertEqual(result["quality"]["revisions"][0]["directAccn"], recast["accn"])
        self.assertEqual(review(result, payload, TODAY)[0], result)
        recast["val"] += M
        self.assertEqual(review(doc, payload, TODAY)[0], doc)
        recast["val"] -= M
        doc["quarterly"]["values"]["revenue"][-1] = original["val"]
        self.assertEqual(review(doc, payload, TODAY)[0], doc)

    def test_gff_gross_and_jack_loss_turning_to_profit(self):
        for name, tag, sales, companion in [
                ("grossProfit", "GrossProfit",
                 (443453, 426684, 449692, 1200097, 475555), (211387, 198347, 218841, 429430, 219525)),
                ("operatingIncome", "OperatingIncomeLoss",
                 (371064, 265731, 262401, 566118, 254770), (70480, 48283, 48365, -185198, 32062))]:
            doc, payload = sample()
            gaap = payload["facts"]["us-gaap"]
            gaap[tag] = gaap.pop("OperatingIncomeLoss")
            for field, concept, values in [("revenue", "Revenues", sales), (name, tag, companion)]:
                x, y, z, old, expected = [v*1000 for v in values]
                nine = x + y + z
                doc["quarterly"]["values"][field] = [x, y, z, old]
                doc["annual"]["values"][field] = [nine+expected]
                rows = points(payload, concept)
                for index, value in [(5, nine+old), (7, x+y), (8, y), (9, nine), (10, z), (11, nine+expected)]:
                    rows[index]["val"] = value
            fixed, _ = review(doc, payload, TODAY)
            self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], sales[-1]*1000)
            self.assertEqual(fixed["quarterly"]["values"][name][-1], companion[-1]*1000)

    def test_cash_flow_uses_comparative_cumulative_boundaries(self):
        doc, payload = sample()
        tag = "PaymentsToAcquirePropertyPlantAndEquipment"
        rows = points(payload)
        payload["facts"]["us-gaap"][tag] = {"units": {"USD": [
            {**rows[i], "val": value*M} for i, value in
            [(0,105), (1,234), (3,408), (5,760), (6,105), (7,219), (9,383), (11,715)]
        ]}}
        doc["quarterly"]["values"]["capex"] = [105*M, 114*M, 164*M, 377*M]
        doc["annual"]["values"]["capex"] = [715*M]
        fixed, _ = review(doc, payload, TODAY)
        self.assertEqual(fixed["quarterly"]["values"]["capex"][-1], 332*M)
        del points(payload, tag)[4]
        self.assertEqual(review(doc, payload, TODAY)[0], doc)

    def test_multiple_recasts_adp_and_bax(self):
        for interim, full, parts, invalid in [
                (11287.6, 9442, (2632.7, 2742.8, 3109.3), 957.2),
                (14967, 9413, (3364, 3571, 3710), -1232)]:
            doc, payload = sample()
            rows = points(payload)
            x, y, z = [round(value*M) for value in parts]
            nine = x + y + z
            # The new nine months are real, but the second disposal is later.
            for index, value in [(7, x+y), (8, y), (9, nine), (10, z), (11, round(interim*M))]:
                rows[index]["val"] = value
            rows.append({**rows[-1], "val": full*M, "filed": "2026-12-01", "fy": 2026, "accn": f"{CIK}-26-000004"})
            doc["annual"]["values"]["revenue"][0] = full*M
            doc["quarterly"]["values"]["revenue"] = [x, y, z, round(interim*M)-nine]
            self.assertEqual(full*M - nine, round(invalid*M))
            self.assertEqual(review(doc, payload, TODAY)[0], doc)
            self.assertEqual(parsed(payload)["values"]["revenue"], round(interim*M)-nine)

    def test_only_an_independently_verified_residual_can_change(self):
        for fault in ("missing-peer", "interim", "no-nine", "wrong-start", "wrong-cycle", "ambiguous",
                      "direct", "not-derived", "unrelated", "non-sec", "late", "missing", "receipt",
                      "contradictory-basis", "dimensional", "companion"):
            with self.subTest(fault=fault):
                doc, payload = sample()
                rows = points(payload)
                q = doc["quarterly"]
                if fault == "missing-peer":
                    del payload["facts"]["us-gaap"]["OperatingIncomeLoss"]
                elif fault == "interim":
                    q["values"]["revenue"][0] += M
                    q["values"]["revenue"][1] -= M
                elif fault == "no-nine":
                    rows.pop(9)
                elif fault == "wrong-start":
                    rows[9]["start"] = "2024-01-02"
                elif fault == "wrong-cycle":
                    rows[9]["fy"] += 1
                elif fault == "ambiguous":
                    rows.append({**rows[9], "val": 3})
                elif fault == "direct":
                    rows.append({**rows[5], "start": "2024-10-01", "val": 8301*M})
                elif fault == "receipt":
                    q["filedQuarter"] = [None]*3 + [{"fields": {"revenue": "reported"}}]
                elif fault == "contradictory-basis":
                    doc["annual"]["secFilingBasis"] = [{"accn": rows[5]["accn"]}]
                elif fault == "dimensional":
                    rows[9]["dimensions"] = {"Product": "Other"}
                elif fault == "companion":
                    q["values"]["operatingIncome"][1] += M
                elif fault == "not-derived":
                    q["derived"][-1] = None
                elif fault == "unrelated":
                    q["values"]["revenue"][-1] += 1
                elif fault == "non-sec":
                    q["fieldSrc"] = [None, None, None, {"revenue": "yahoo"}]
                elif fault == "late":
                    rows[-1]["filed"] = "2027-02-10"
                elif fault == "missing":
                    q["values"]["revenue"][1] = None
                self.assertEqual(review(doc, payload, TODAY)[0], doc)

    def test_wait_for_comparative_annual_even_without_ytd_then_update(self):
        doc, payload = sample()
        old = fin.period(END, {"revenue": 5891*M, "netIncome": 100*M}, "sec", {"derived": 1})
        for fallback in (False, True):
            early = deepcopy(payload)
            for tag in early["facts"]["us-gaap"]:
                rows = points(early, tag)
                rows.pop()
                if fallback:
                    del rows[9], rows[3]
            # Keep main's extraction, including the YTD fallback. The offline
            # reviewer cannot replace this residual until it has the new 10-K.
            row = parsed(early)
            self.assertEqual(row["values"]["revenue"], 8301*M)
            self.assertEqual(row["values"]["netIncome"], 100*M)
            merged, revisions, *_ = sec_merge._merge_section([old], [row], "quarterly", TODAY)
            self.assertEqual(merged[0]["values"]["revenue"], 8301*M)
            self.assertFalse(revisions)
            self.assertEqual(review(doc, early, TODAY)[0], doc)
        self.assertEqual(parsed(payload)["values"]["revenue"], 5005*M)
        updated, _ = review(doc, payload, TODAY)
        self.assertEqual(updated["quarterly"]["values"]["revenue"][-1], 5005*M)
        revision = next(r for r in updated["quality"]["revisions"] if r["field"] == "revenue")
        self.assertEqual(revision["old"], 8301*M)
        self.assertEqual(revision["accn"], points(payload)[-1]["accn"])
        del payload["facts"]["us-gaap"]["OperatingIncomeLoss"]
        self.assertEqual(review(doc, payload, TODAY)[0], doc)

    def test_refresh_before_then_after_10k_with_year_basis_lock(self):
        _, payload = sample()
        original, interim = deepcopy(payload), deepcopy(payload)
        for tag in payload["facts"]["us-gaap"]:
            del points(original, tag)[6:]
            points(interim, tag).pop()
            for snapshot in (original, interim, payload):
                rows = points(snapshot, tag)
                rows.insert(0, {**rows[5], "val": 1234*M, "start": "2023-01-01", "end": "2023-12-31",
                                "filed": "2024-02-03", "fy": 2023, "accn": f"{CIK}-24-000003"})

        def refresh(previous, snapshot):
            result, _ = sec_merge.merge_into_document(previous, sec_parse.extract_periods(snapshot), "TEST", NOW)
            reviewed, _ = review(result, snapshot, TODAY)
            return reconcile(reviewed, snapshot, TODAY)[0]

        before = refresh(None, original)
        held = refresh(before, interim)
        self.assertEqual(held["quarterly"]["values"]["revenue"], [4333*M, 4480*M, 4726*M, 8301*M])
        # Also cover an older retained original Q4 under the fiscal lock.
        held["quarterly"]["values"]["revenue"][-1] = before["quarterly"]["values"]["revenue"][-1]
        held = reconcile(held, interim, TODAY)[0]
        self.assertEqual(held["quarterly"]["values"]["revenue"], [4333*M, 4480*M, 4726*M, 5891*M])
        self.assertEqual(held["annual"]["yearBasis"][-1]["revenue"], "quarter-versions")
        after = refresh(held, payload)
        self.assertEqual(after["annual"]["values"]["revenue"][-1], 18544*M)
        self.assertEqual(after["quarterly"]["values"]["revenue"][-1], 5005*M)
        self.assertFalse(after["annual"]["yearBasis"][-1])
        records = [r for r in after["quality"]["revisions"] if r["kind"] == KIND and r["field"] == "revenue"]
        self.assertEqual({r["period"] for r in records}, {"annual", "quarterly"})
        self.assertEqual(refresh(after, interim)["quarterly"]["values"]["revenue"][-1], 5005*M)

    def test_conflicting_companion_holds_entire_set(self):
        doc, payload = sample()
        # SMG-like: a third changing line would remain a mixed residual.
        gaap = payload["facts"]["us-gaap"]
        gaap["CostOfGoodsAndServicesSold"] = deepcopy(gaap["Revenues"])
        points(payload, "CostOfGoodsAndServicesSold")[9]["val"] += 200_000
        result, audit = review(doc, payload, TODAY)
        self.assertEqual(result, doc)
        self.assertIn("costOfRevenue", audit[0]["reason"])
        self.assertEqual(parsed(payload)["values"]["revenue"], 5005*M)
        self.assertFalse(any(r["new"] != r["old"] for r in audit))

    def test_offline_nightly_and_second_pass(self):
        doc, payload = sample()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "TEST.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            archive, audit = Mock(), StringIO()
            archive.company_facts.return_value = payload
            first = run(path.parent, archive, {"TEST": CIK}, TODAY, apply=True, q4_audit=audit)
            self.assertEqual(first["q4ChangedCells"], 2)
            self.assertIn("confirmed", audit.getvalue())
            fixed = path.read_bytes()
            self.assertEqual(run(path.parent, archive, {"TEST": CIK}, TODAY, apply=True).get("files", 0), 0)
            self.assertEqual(path.read_bytes(), fixed)


def series(fy, amounts, focus):
    """Q1, Q2, Q3, nine months and year, in thousands. May be a later comparison."""
    first, second, third, nine, full = amounts
    rows = []
    for n, month, value in [(1, 1, first), (2, 4, second), (3, 7, third), (3, 1, nine), (4, 1, full)]:
        if value is None:
            continue
        rows.append(dict(start=f"{fy}-{month:02}-01", end=f"{fy}-{QUARTER_ENDS[n-1]}", val=value*1000,
                         form="10-K" if n == 4 else "10-Q", fp="FY" if n == 4 else f"Q{n}", fy=focus,
                         filed=f"{focus+1}-02-10" if n == 4 else f"{focus}-{n*3+2:02}-05",
                         accn=f"{CIK}-{focus-2000}-{n:06}"))
    return rows


class SharedReaderTest(unittest.TestCase):
    """Comparative Q4 checks must not change coverage or series-wide concept choice."""

    def assert_outputs(self, symbol, end, data, expected):
        gaap = {tag: {"units": {"USD": rows}} for tag, rows in data.items()}
        result = sec_parse.extract_periods({"cik": int(CIK), "facts": {"us-gaap": gaap}})
        fresh, _ = sec_merge.merge_into_document(None, result, symbol, NOW)
        refreshed, _ = sec_merge.merge_into_document(fresh, result, symbol, NOW)
        for doc in (fresh, refreshed):
            self.assertIsNotNone(doc, result.skip)
            q = doc["quarterly"]
            for name, amount in expected.items():
                self.assertEqual(q["values"][name][q["end"].index(end)], amount*1000)
        return result

    def test_ess_total_revenue_wins_over_management_fees(self):
        # Losing the 2019 Q4 residual introduces a cross-check mismatch on
        # Revenues. That used to change the winning tag even seven years later.
        fees = "RevenueFromContractWithCustomerExcludingAssessedTax"
        data = {
            "Revenues": [*series(2019, (None, None, None, None, 1460155), 2019),
                         *series(2019, (356223, 361635, 366932, 1084790, 1460155), 2020),
                         *series(2025, (None, None, None, None, 1800000), 2025),
                         *series(2026, (484756, 489049, None, None, None), 2026)],
            fees: [*series(2019, (2335, 2260, 2428, 7023, 9527), 2020),
                   *series(2026, (2313, 2318, None, None, None), 2026)],
        }
        result = self.assert_outputs("ESS", "2026-06-30", data, {"revenue": 489049})
        quarters = {p["end"]: p["values"] for p in result.quarterly}
        self.assertEqual(quarters["2019-12-31"]["revenue"], 375365000)
        self.assertEqual(quarters["2026-03-31"]["revenue"], 484756000)
        self.assertEqual(result.period_concepts["quarterly", "2026-06-30"]["revenue"], ["Revenues"])

    def test_vyx_and_mye_retain_existing_fourth(self):
        tag = "RevenueFromContractWithCustomerExcludingAssessedTax"
        for symbol, amounts, recast, result in [
            ("VYX", (617000, 666000, 684000, 1967000, 2687000), (612000, 660000, 677000, 1949000, None),
             {"revenue": 738000, "operatingIncome": 20000}),
            ("MYE", (206750, 209583, 205435, 621768, 825742), (161667, 163232, 158474, 483373, None),
             {"revenue": 342369}),
        ]:
            with self.subTest(symbol=symbol):
                data = {tag: [*series(2024, (None, None, None, None, amounts[-1]-1), 2024),
                              *series(2025, amounts, 2025), *series(2025, recast, 2026)]}
                if symbol == "VYX":
                    data["OperatingIncomeLoss"] = [*series(2025, (-20000, 14000, 15000, 9000, 26000), 2025),
                                                   *series(2025, (-21000, 13000, 14000, 6000, None), 2026)]
                self.assert_outputs(symbol, "2025-12-31", data, result)

    def test_wsc_later_consistent_difference_is_retained(self):
        rows = series(2020, (-3544, 11490, 16252, 24198, 70666), 2020)
        rows.append({**rows[-1], "start": "2020-10-01", "val": 46468000})
        rows.extend(series(2020, (91785, -15473, -6051, 70261, None), 2021))
        rows.extend(series(2020, (None, None, None, None, 74000), 2023))
        rows.extend(series(2023, (None, None, None, None, 95000), 2023))
        self.assert_outputs("WSC", "2020-12-31", {"NetIncomeLoss": rows}, {"netIncome": 3739})
