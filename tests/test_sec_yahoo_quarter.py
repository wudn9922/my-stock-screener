"""Upgrade provisional US quarters only from a single verifiable 10-Q."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import refresh_financials_us_rotation as rotation
import sec_history_heal as history
from sec_quarter_append import append_quarters
from test_sec_quarter_append import CIK, NOW, Q1, Q2, Q3, TAGS, YEARS, company, quarter, stored


def provisional(previous=Q2, latest=Q3, key="TEST"):
    doc = stored([previous, latest], YEARS, key)
    doc["quarterly"]["src"][-1] = "yahoo"
    return doc


def points(facts, name):
    return next(iter(facts["facts"]["us-gaap"][TAGS[name]]["units"].values()))


class ProvisionalTests(unittest.TestCase):
    def test_met_one_filing_replaces_entire_quarter_and_records_revisions(self):
        prior = dict(Q2, dilutedShares=646900000, epsDiluted=1.09)
        yahoo = dict(Q3, epsDiluted=1.09, dilutedShares=646900000, netIncome=2351000000,
                     revenue=19892000000, interestExpense=291000000)
        filed = dict(Q3, epsDiluted=3.67, epsBasic=3.70, dilutedShares=639900000, netIncome=2397000000,
                     revenue=20522000000, taxProvision=588000000)
        doc = provisional(prior, yahoo, "MET")
        doc["quality"]["revisions"] = [{"kind": "restated", "end": Q2["end"]}]
        doc["quarterly"]["fieldSrc"] = [None, {"epsBasic": "yahoo"}]
        original = deepcopy(doc)
        facts = company([prior, filed], YEARS)
        facts["cik"] = 1099219
        for name in TAGS:
            if TAGS[name] not in facts["facts"]["us-gaap"]:
                continue
            for point in points(facts, name):
                if point["end"] == Q3["end"]:
                    point.update(accn="0001099219-26-000062", filed="2026-11-06")
        for apply in (append_quarters, history.heal):
            with self.subTest(path=apply.__name__):
                updated, reason = apply(doc, "MET", "0001099219", facts, NOW)[:2]
                self.assertIsNone(reason)
                self.assertEqual(doc, original)
                q = updated["quarterly"]
                self.assertEqual(q["src"], ["sec", "sec"])
                self.assertEqual(q["secEnd"][-1], Q3["end"])
                self.assertEqual(q["epsFiling"][-1]["accession"], "0001099219-26-000062")
                self.assertEqual(q["epsQuality"][-1]["epsDilutedFiled"], "2026-11-06")
                self.assertEqual(q["epsQuality"][-1]["epsDiluted"], "A")
                for name in filed.keys() - {"end"}:
                    self.assertEqual(q["values"][name][-1], filed[name], name)
                self.assertEqual(q["values"]["interestExpense"][-1], 291000000)
                self.assertEqual(q["fieldSrc"][-1], {"interestExpense": "yahoo"})
                revisions = updated["quality"]["revisions"]
                self.assertEqual(revisions[0], doc["quality"]["revisions"][0])
                self.assertEqual({r["field"]: (r["old"], r["new"]) for r in revisions[1:]},
                                 {k: (yahoo[k], filed[k]) for k in yahoo.keys() & filed.keys() if yahoo[k] != filed[k]})
                self.assertIsNone(apply(updated, "MET", "0001099219", facts, NOW)[0])

    def test_a_tagged_part_of_the_debt_does_not_replace_the_total(self):
        for debt, kept in ((23_000_000, True), (9_000_000_000, False)):
            with self.subTest(debt=debt):
                yahoo, filed = dict(Q3, totalDebt=17_678_000_000), dict(Q3, totalDebt=debt)
                facts = company([Q2, filed], YEARS)
                # Keep this assertion about the #1149 relative-size guard,
                # independently of whether the SEC tags describe a complete balance.
                facts["facts"]["us-gaap"]["DebtCurrent"] = {"units": {"USD": [
                    {**points(facts, "totalDebt")[0], "val": 0}]}}
                result, reason = append_quarters(provisional(Q2, yahoo), "TEST", CIK, facts, NOW)
                self.assertIsNone(reason)
                q = result["quarterly"]
                self.assertEqual(q["values"]["totalDebt"][-1], 17_678_000_000 if kept else debt)
                self.assertEqual(((q.get("fieldSrc") or [None])[-1] or {}).get("totalDebt"), "yahoo" if kept else None)

    def test_gpcr_share_count_follows_sec_neighbour(self):
        prior = dict(Q2, dilutedShares=217957000)
        yahoo = dict(Q3, epsDiluted=-1.98, epsBasic=-1.98, dilutedShares=72861333, netIncome=-144757000)
        filed = dict(yahoo, epsDiluted=-.66, epsBasic=-.66, dilutedShares=218584000)
        result, reason = append_quarters(provisional(prior, yahoo), "TEST", CIK, company([prior, filed], YEARS), NOW)
        self.assertIsNone(reason)
        q = result["quarterly"]["values"]
        self.assertEqual((q["epsDiluted"][-1], q["dilutedShares"][-1]), (-.66, 218584000))

    def test_sndk_preserves_carried_eight_for_one_and_sec_date(self):
        previous = quarter("2026-06-30", dilutedShares=1248000000)
        yahoo = dict(Q3, epsDiluted=6.575, epsBasic=6.9363, dilutedShares=1232000000, netIncome=8101000000)
        doc = provisional(previous, yahoo, "SNDK")
        doc["quarterly"]["end"][0] = "2026-07-03"
        doc["quarterly"].update(fq=[4, 1], fy=[2026, 2027])
        doc["split"] = {"events": [["2026-11-20", 8]], "adjusted": True, "carried": "2026-11-20"}
        facts = company([Q1, Q2, dict(yahoo, epsDiluted=52.6, epsBasic=55.49, dilutedShares=154000000)], YEARS)
        for name in Q3.keys() - {"end"}:
            point = points(facts, name)[2]
            point.update(end="2026-10-02", filed="2026-10-30", fy=2027, fp="Q1")
            if "start" in point:
                point["start"] = "2026-07-04"
        updated, reason = append_quarters(doc, "SNDK", CIK, facts, NOW)
        self.assertIsNone(reason)
        q = updated["quarterly"]
        self.assertEqual((q["end"][-1], q["secEnd"][-1]), ("2026-09-30", "2026-10-02"))
        self.assertEqual((q["values"]["epsDiluted"][-1], q["values"]["dilutedShares"][-1]), (6.575, 1232000000))
        doc["split"].pop("carried")
        self.assertEqual(append_quarters(doc, "SNDK", CIK, facts, NOW), (None, "share-basis"))

    def test_unverified_filing_does_not_touch_the_row(self):
        for field, changes in (("epsDiluted", {"accn": "0000000042-26-000099"}),
                               ("epsBasic", {"filed": "2027-01-01"}), ("epsDiluted", {"start": "2026-01-01"}),
                               ("epsDiluted", {"fp": "Q2"}), ("dilutedShares", {"val": 10000000})):
            with self.subTest(field=field, changes=changes):
                doc, facts = provisional(), company([Q2, Q3], YEARS)
                points(facts, field)[1].update(changes)
                updated, reason = append_quarters(doc, "TEST", CIK, facts, NOW)
                self.assertIsNone(updated)
                self.assertIn(reason, ("diluted-eps-unverified", "filing-conflict", "share-basis"))
        facts = company([Q2, Q3], YEARS)
        gaap = facts["facts"]["us-gaap"]
        gaap["ProfitLoss"] = gaap.pop("NetIncomeLoss")
        self.assertEqual(append_quarters(provisional(), "TEST", CIK, facts, NOW), (None, "parent-unverified"))
        self.assertEqual(append_quarters(provisional(), "TEST", CIK, company([Q2], YEARS), NOW),
                         (None, "quarter-not-filed"))

    def test_no_borrowing_from_a_second_accession_or_year_to_date(self):
        filed = dict(Q3, operatingIncome=123000000, operatingCashFlow=14000000)
        doc = provisional(latest=dict(Q3, operatingIncome=101000000, operatingCashFlow=33000000))
        facts = company([Q2, filed], YEARS)
        points(facts, "operatingIncome")[0].update(accn="0000000042-26-000087")
        points(facts, "operatingCashFlow")[0].update(start="2026-01-01")
        result, reason, _ = history.heal(doc, "TEST", CIK, facts, NOW)
        self.assertIsNone(reason)
        q = result["quarterly"]
        self.assertEqual(q["fieldSrc"][-1], {"operatingIncome": "yahoo", "operatingCashFlow": "yahoo"})
        self.assertEqual(q["values"]["operatingIncome"][-1], 101000000)
        self.assertEqual(q["values"]["operatingCashFlow"][-1], 33000000)

    def test_rejection_prevents_later_gap_passes_from_editing_the_row(self):
        doc = provisional(latest=dict(Q3, revenue=None))
        facts = company([Q2, Q3], YEARS)
        points(facts, "epsDiluted")[1].update(accn="0000000042-26-000099")
        result, reason, _ = history.heal(doc, "TEST", CIK, facts, NOW)
        self.assertEqual(reason, "diluted-eps-unverified")
        self.assertEqual((result or doc)["quarterly"], doc["quarterly"])

    def test_verified_anchor_can_be_followed_by_a_new_quarter(self):
        doc = provisional(Q1, dict(Q2, epsDiluted=.8))
        facts = company([Q1, Q2, Q3], YEARS)
        result, reason = append_quarters(doc, "TEST", CIK, facts, NOW)
        self.assertIsNone(reason)
        q = result["quarterly"]
        self.assertEqual(q["src"], ["sec"] * 3)
        self.assertEqual(q["values"]["epsDiluted"], [1.] * 3)
        self.assertEqual(len(result["quality"]["revisions"]), 1)
        self.assertIsNone(append_quarters(result, "TEST", CIK, facts, NOW)[0])

    def test_rotation_checks_same_frame_and_keeps_reason_until_retry(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "financials"
            out.mkdir()
            (root / "fundamentals").mkdir()
            (root / "universe.json").write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {
                "scope": "full", "asOf": "2026-12-21", "rows": [["TEST"]]}}}))
            (root / "fundamentals/us-sec.json").write_text(json.dumps({
                "version": 1, "asOf": "2026-12-21", "fields": ["symbol", "qEnd"], "rows": [["TEST", Q3["end"]]]}))
            path = out / "TEST.json"
            doc = provisional()
            for field in ("epsBasic", "epsDiluted"):
                doc["annual"]["values"][field][-1] = None
            path.write_text(json.dumps(doc))
            index = out / "index.json"
            index.write_text(json.dumps({"version": 1, "items": {"TEST": {
                rotation.ATTEMPT: "2026-12-20", rotation.HELD: "no-newer-quarter"}}}))
            client = Mock()
            client.ticker_map.return_value = {"TEST": CIK}
            client.company_facts.return_value = company([Q2], YEARS)
            rotation.run(root, out, NOW, client)
            # Filling prior years does not mean the provisional quarter advanced.
            self.assertEqual(json.loads(path.read_text())["annual"]["values"]["epsDiluted"][-1], 4.)
            pending = json.loads(index.read_text())["items"]["TEST"]
            self.assertEqual(pending[rotation.OUTCOME], "no-verified-new-quarter")
            rotation.run(root, out, NOW, client)
            self.assertEqual(json.loads(index.read_text())["items"]["TEST"], pending)
            self.assertEqual(json.loads(index.read_text())["items"]["TEST"][rotation.HELD], "quarter-not-filed")
            self.assertEqual(json.loads(path.read_text())["quarterly"]["src"][-1], "yahoo")
            client.company_facts.return_value = company([Q2, Q3], YEARS)
            later = NOW.replace(day=28)
            stats = rotation.run(root, out, later, client)
            self.assertEqual(stats["healed"], 1)
            self.assertNotIn(rotation.HELD, json.loads(index.read_text())["items"]["TEST"])
            self.assertEqual(json.loads(path.read_text())["quarterly"]["src"][-1], "sec")

            # An unrelated historical gap can schedule the just-verified issuer again.
            prior = json.loads(index.read_text())["items"]["TEST"]
            statement = path.read_bytes()
            with patch.object(history, "due", return_value=True):
                again = rotation.run(root, out, later, client)
            self.assertEqual(again["requested"], 1)
            self.assertEqual(path.read_bytes(), statement)
            self.assertEqual(json.loads(index.read_text())["items"]["TEST"], prior)
