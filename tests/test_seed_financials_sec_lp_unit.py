"""A partnership's per-unit EPS (NetIncomeLossPerOutstandingLimitedPartnershipUnitBasicNetOfTax) fills epsBasic gaps only."""
import copy
import json
import unittest

from sec_seed_fixtures import FYS, NOW, facts, fin, sec, setUpModule as setUpModule, tearDownModule as tearDownModule

import sec_parse

LP = sec_parse.LP_UNIT_EPS_CONCEPT
STOPPED = "2022-09-25"      # the synthetic filer tags no EarningsPerShareBasic for FY2023 on (EPD after 2011)


def _without_basic(payload):
    units = payload["facts"]["us-gaap"]["EarningsPerShareBasic"]["units"]
    units["USD/shares"] = [p for p in units["USD/shares"] if p["end"] < STOPPED]
    return payload


def _rows(document, frequency):
    block = document[frequency]
    return {end: {field: column[index] for field, column in block["values"].items()}
            for index, end in enumerate(block["end"])}


def _lp_points(baseline, payload, scale=1.0):
    """LP facts for every annual period and every 10-Q quarter: net income / diluted shares of the baseline file,
    cent-rounded, × scale; tagged like the filer's EPS facts (forms, filing dates, accession numbers)."""
    points = []
    for fact in payload["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]:
        if fact.get("filed", "") >= "2030":
            continue
        frequency = "annual" if fact["form"].startswith("10-K") else "quarterly"
        row = _rows(baseline, frequency).get(fact["end"])
        if not row or not row.get("dilutedShares"):
            continue
        points.append(dict(fact, val=round(row["netIncome"] / row["dilutedShares"] * scale, 2)))
    return points


def _with_lp(payload, points):
    payload = copy.deepcopy(payload)
    payload["facts"]["us-gaap"][LP] = {"label": LP, "units": {"USD/shares": points}}
    return payload


def _merge(payload):
    document, info = sec.merge_into_document(None, sec.extract_periods(payload), "EPD", NOW)
    return json.loads(json.dumps(document)), info


class LpUnitEpsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = _without_basic(facts())
        cls.baseline, _ = _merge(cls.payload)
        cls.points = _lp_points(cls.baseline, cls.payload)
        cls.document, cls.info = _merge(_with_lp(cls.payload, cls.points))

    def test_existing_values_are_unchanged(self):
        for frequency in ("annual", "quarterly"):
            before, after = _rows(self.baseline, frequency), _rows(self.document, frequency)
            self.assertEqual(sorted(before), sorted(after))
            for end, row in before.items():
                for field, value in row.items():
                    if value is not None:
                        self.assertEqual(after[end][field], value, (frequency, end, field))
                for field, value in after[end].items():
                    if field != "epsBasic":
                        self.assertEqual(row.get(field), value, (frequency, end, field))

    def test_only_eps_basic_and_its_provenance_change(self):
        strip = copy.deepcopy(self.document)
        for frequency in ("annual", "quarterly"):
            strip[frequency]["values"]["epsBasic"] = self.baseline[frequency]["values"]["epsBasic"]
            strip[frequency].pop(fin.EPS_BASIC_CONCEPT, None)
        self.assertTrue(fin.same_content(self.baseline, strip))

    def test_gaps_are_filled_from_reported_periods(self):
        annual = _rows(self.document, "annual")
        quarterly = _rows(self.document, "quarterly")
        filled_years = [FYS[fy][1][3] for fy in (2023, 2024)]
        for end in filled_years:
            self.assertIsNone(_rows(self.baseline, "annual")[end]["epsBasic"])
            row = annual[end]
            self.assertAlmostEqual(row["epsBasic"], round(row["netIncome"] / row["dilutedShares"], 2))
        concepts = dict(zip(self.document["annual"]["end"], self.document["annual"][fin.EPS_BASIC_CONCEPT],
                            strict=True))
        self.assertEqual([end for end, concept in concepts.items() if concept == LP], filled_years)
        for fy in (2023, 2024, 2025):
            for end in FYS[fy][1][:3]:
                self.assertIsNotNone(quarterly[end]["epsBasic"], end)
        self.assertEqual(self.info["counts"]["lpUnitEps"], 2 + 9)

    def test_no_fourth_quarter_is_made(self):
        for fy in (2023, 2024):
            q4 = FYS[fy][1][3]
            self.assertIsNone(_rows(self.document, "quarterly")[q4]["epsBasic"], q4)
        repaired = copy.deepcopy(self.document)
        fin.repair_q4_document(repaired)
        for fy in (2023, 2024):
            self.assertIsNone(_rows(repaired, "quarterly")[FYS[fy][1][3]]["epsBasic"])

    def test_value_off_net_income_per_unit_stays_null(self):
        # Pre-split basis (twice the units' value) or a general partner's share of net income
        document, info = _merge(_with_lp(self.payload, _lp_points(self.baseline, self.payload, scale=2.0)))
        self.assertTrue(fin.same_content(self.baseline, document))
        self.assertEqual(info["counts"]["lpUnitEps"], 0)

    def test_stored_document_keeps_the_fill_on_rerun(self):
        again, _ = sec.merge_into_document(copy.deepcopy(self.document), sec.extract_periods(
            _with_lp(self.payload, self.points)), "EPD", NOW)
        self.assertTrue(fin.same_content(self.document, json.loads(json.dumps(again))))

    def test_filer_with_basic_eps_is_untouched(self):
        payload = facts()
        baseline, _ = _merge(payload)
        document, info = _merge(_with_lp(payload, _lp_points(baseline, payload)))
        self.assertTrue(fin.same_content(baseline, document))
        self.assertEqual(info["counts"]["lpUnitEps"], 0)


class LpUnitReaderTest(unittest.TestCase):
    def payload(self, points):
        return {"facts": {"us-gaap": {LP: {"units": {"USD/shares": points}}}}}

    def test_latest_filing_and_forms(self):
        points = [
            {"start": "2011-01-01", "end": "2011-12-31", "val": 2.3, "form": "10-K", "filed": "2012-02-20"},
            {"start": "2011-01-01", "end": "2011-12-31", "val": 1.15, "form": "10-K", "filed": "2014-02-20"},
            {"start": "2012-01-01", "end": "2012-03-31", "val": 0.6, "form": "10-Q", "filed": "2012-05-01"},
            {"start": "2011-10-01", "end": "2011-12-31", "val": 0.5, "form": "10-K", "filed": "2012-02-20"},
            {"start": "2012-01-01", "end": "2012-06-30", "val": 1.1, "form": "10-Q", "filed": "2012-08-01"},
            {"start": "2012-01-01", "end": "2012-12-31", "val": 9.0, "form": "8-K", "filed": "2013-01-30"},
        ]
        self.assertEqual(sec_parse.lp_unit_eps(self.payload(points)),
                         {"annual": {"2011-12-31": 1.15}, "quarterly": {"2012-03-31": 0.6}})

    def test_two_values_in_the_latest_filing_are_left_out(self):
        points = [
            {"start": "2011-01-01", "end": "2011-12-31", "val": 2.3, "form": "10-K", "filed": "2012-02-20"},
            {"start": "2011-01-01", "end": "2011-12-31", "val": 2.1, "form": "10-K", "filed": "2012-02-20"},
        ]
        self.assertEqual(sec_parse.lp_unit_eps(self.payload(points)), {"annual": {}, "quarterly": {}})

    def test_missing_concept(self):
        self.assertEqual(sec_parse.lp_unit_eps({"facts": {}}), {"annual": {}, "quarterly": {}})
        self.assertEqual(sec_parse.lp_unit_eps(None), {"annual": {}, "quarterly": {}})


if __name__ == "__main__":
    unittest.main()
