"""Offline SEC gap repairs; no Yahoo/SEC access."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import refresh_sec_eps_gaps as gaps

NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
CIK = "0001571996"
END = "2026-10-30"
TAGS = ["Revenues", "NetIncomeLoss", "WeightedAverageNumberOfDilutedSharesOutstanding",
        "EarningsPerShareBasic", "EarningsPerShareDiluted"]
Q2 = [46971000000, 4133000000, 652000000, 6.41, 6.34]
Q3 = [54937000000, 5673000000, 643000000, 8.93, 8.82]
ANNUAL = [10000000000, 600000000, 600000000, 1, 1]


def company():
    # DELL's 13-week Q3 rows and competing YTD duration (10-Q 0001571996-26-000054).
    # The two annual anchors here are synthetic and used for extractor scope checks.
    gaap = {}
    for tag, field, a, b, c in zip(TAGS, gaps.FIELDS, ANNUAL, Q2, Q3, strict=True):
        records = [dict(start=start, end=end, filed=filed, val=value, fp=fp, fy=fy, form=form, accn=accn)
                   for start, end, filed, value, fp, fy, form, accn in [
                       ("2024-02-03", "2025-01-31", "2025-03-15", a, "FY", 2025, "10-K", "0001571996-25-000001"),
                       ("2025-02-01", "2026-01-30", "2026-03-15", a, "FY", 2026, "10-K", "0001571996-26-000001"),
                       ("2026-05-02", "2026-07-31", "2026-09-08", b, "Q2", 2027, "10-Q", "0001571996-26-000041"),
                       ("2026-08-01", END, "2026-12-08", c, "Q3", 2027, "10-Q", "0001571996-26-000054"),
                   ]]
        if field == "epsDiluted":
            records.append(dict(records[-1], start="2026-01-31", val=20.38))
        gaap[tag] = {"units": {gaps.sec_parse.FIELD_UNITS[field]: records}}
    return {"cik": int(CIK), "facts": {"us-gaap": gaap}}


def history(symbol="DELL"):
    return {"version": 1, "symbol": symbol, "market": "US", "currency": "USD",
            "annual": {"end": ["2025-01-31", "2026-01-30"], "fy": [2025, 2026], "src": ["sec", "sec"],
                       "values": {k: [v, v] for k, v in zip(gaps.FIELDS, ANNUAL, strict=True)}},
            "quarterly": {"end": ["2026-07-31"], "fy": [2027], "fq": [2], "src": ["sec"],
                          "values": {k: [v] for k, v in zip(gaps.FIELDS, Q2, strict=True)}},
            "quality": {"issues": [], "quarters": 1, "level": "limited"},
            "q4EpsSources": {"2020-01-31": {"keep": True}}}


class GapTests(unittest.TestCase):
    def test_dell_appends_actual_13_week_filing_only_not_ytd(self):
        old = history()
        doc = gaps.repair(old, "DELL", CIK, END, company(), NOW)
        self.assertEqual(old, history())
        self.assertEqual(doc["annual"], old["annual"])
        self.assertEqual(doc["q4EpsSources"], old["q4EpsSources"])
        self.assertEqual(doc["quality"]["quarters"], 2)
        self.assertEqual(doc["quality"]["level"], "limited")
        q = doc["quarterly"]
        self.assertEqual(q["end"], ["2026-07-31", END])
        self.assertEqual(q["fy"], [2027, 2027])
        self.assertEqual(q["fq"], [2, 3])
        self.assertEqual(q["src"], ["sec", "sec"])
        self.assertEqual(q["epsFiling"][1]["accession"], "0001571996-26-000054")
        self.assertEqual([q["values"][field][-1] for field in gaps.FIELDS], Q3)
        self.assertIsNone(gaps.repair(doc, "DELL", CIK, END, company(), NOW))
        # No duplicate when the Yahoo month-end label is one day later.
        periods, _ = gaps.fin.merge_section(gaps.fin.read_sections(doc)["quarterly"],
                                           [gaps.fin.period("2026-10-31", {"epsDiluted": 8.8})],
                                           "quarterly", "2026-12-13")
        self.assertEqual(len(periods), 2)
        self.assertEqual(periods[-1]["values"]["epsDiluted"], 8.82)

    def test_other_symbol_recover_direct_annual_and_quarterly_gaps_only(self):
        old = history("TEST")
        facts = company()
        facts["cik"] = 123
        for kind in ("annual", "quarterly"):
            for field in gaps.EPS:
                old[kind]["values"][field][-1] = None
        doc = gaps.repair(old, "TEST", "0000000123", "2026-07-31", facts, NOW)
        self.assertEqual(doc["annual"]["values"]["epsDiluted"], [1, 1])
        self.assertEqual(doc["quarterly"]["values"]["epsDiluted"], [6.34])
        self.assertEqual(doc["annual"]["epsFiling"][-1]["form"], "10-K")
        self.assertEqual(doc["quarterly"]["epsFiling"][-1]["form"], "10-Q")
        old["annual"]["values"]["netIncome"][-1] += 1
        old["quarterly"]["values"]["dilutedShares"][-1] += 1
        self.assertIsNone(gaps.repair(old, "TEST", "0000000123", "2026-07-31", facts, NOW))

    def test_no_inference_from_components_or_ytd_no_basis_or_identity_change(self):
        for field in ("currency", "foreignReporter", "split", "fiscal", "ytd", "scope", "accession", "identity"):
            with self.subTest(field=field):
                old, facts = history(), company()
                gaap = facts["facts"]["us-gaap"]
                if field == "currency":
                    old["currency"] = "TWD"
                elif field == "foreignReporter":
                    old["foreignReporter"] = True
                elif field == "split":
                    old["split"] = {"events": [["2026-09-30", 2]]}
                elif field == "fiscal":
                    old["quarterly"]["fq"] = [1]
                elif field == "ytd":
                    gaap[TAGS[-1]]["units"]["USD/shares"].pop(-2)
                elif field == "scope":
                    gaap["IncomeLossFromContinuingOperationsPerDilutedShare"] = gaap.pop(TAGS[-1])
                elif field == "accession":
                    gaap["Revenues"]["units"]["USD"][-1]["accn"] = "0001571996-26-000099"
                else:
                    facts["cik"] = 777
                self.assertIsNone(gaps.repair(old, "DELL", CIK, END, facts, NOW))

    def test_q4_and_protected_rows_not_reclassified_by_the_gap_lane(self):
        old = history()
        q = old["quarterly"]
        for field in gaps.EPS:
            q["values"][field] = [None]
        q["fq"] = [4]
        self.assertEqual(list(gaps.holes(old)), [])
        q["fq"] = [2]
        self.assertEqual(list(gaps.holes(old)), [("quarterly", 0)])
        q["epsQuality"] = [{"epsDiluted": "C"}]
        self.assertIsNone(gaps.repair(old, "DELL", CIK, "2026-07-31", company(), NOW))

    def test_rotation_request_clock_and_normal_refresh_guards(self):
        with TemporaryDirectory() as temp:
            report = Path(temp)
            out = report / "financials"
            keys = ["ONE", "TWO", "THREE", "FOUR"]
            client = Mock()
            client.ticker_map.return_value = dict.fromkeys(keys, CIK)
            client.company_facts.return_value = company()
            gaps.write_atomic(str(report / "universe.json"), {"markets": {"US": {"rows": [[s] for s in keys]}}})
            gaps.write_atomic(str(report / "fundamentals/us-sec.json"),
                              {"version": 1, "asOf": "2026-12-12", "fields": ["symbol", "cik", "qEnd", "f"],
                               "rows": [[s, int(CIK), END, 0] for s in keys]})
            index = {"version": 1, "items": {}}
            for s in keys:
                index["items"][s] = {"currency": "USD", "market": "US", "checkedAt": "2026-12-09",
                                     "latestQuarter": "2026-07-31"}
                gaps.write_atomic(str(out / (s + ".json")), history(s))
            gaps.write_atomic(str(out / "index.json"), index)
            self.assertEqual(gaps.run(report, out, NOW, client, iter([0, 100]).__next__), (0, 0))
            client.ticker_map.assert_not_called()
            with patch.object(gaps, "MAX_FACTS", 2):
                self.assertEqual(gaps.run(report, out, NOW, client), (2, 2))
            self.assertEqual(client.company_facts.call_count, 2)
            self.assertEqual(sum(item.get(gaps.CHECKED) == "2026-12-12" for item in
                                 gaps.read_json(out / "index.json")["items"].values()), 2)
            self.assertEqual(gaps.run(report, out, NOW, client, iter([0, 1, 2, 100]).__next__), (1, 1))
            after = gaps.read_json(out / "index.json")
            self.assertTrue(all(item["checkedAt"] == "2026-12-09" for item in after["items"].values()))
            before = deepcopy(after)
            client.company_facts.side_effect = gaps.sec_client.FetchError()
            self.assertEqual(gaps.run(report, out, NOW, client), (0, 0))
            self.assertEqual(gaps.read_json(out / "index.json"), before)
        workflow = (Path(__file__).parents[1] / ".github/workflows/financials.yml").read_text()
        self.assertLess(workflow.index("scripts/build_financials.py"), workflow.index("scripts/refresh_sec_eps_gaps.py"))
        self.assertIn("if: github.event_name == 'workflow_run'", workflow.split("Check confirmed US EPS gaps")[1].split("run:")[0])
