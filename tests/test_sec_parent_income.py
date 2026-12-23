"""Net income of the shareholders where a filing states only the total and the minority interest (FCX, SPG). Offline."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import refresh_financials_us_rotation as rotation
import sec_history_heal as history
import sec_parent_income as parent
import sec_parse
from test_sec_quarter_append import CIK, NOW, QUARTER_ENDS, company, quarter, stored, year

TOTAL_Q, OURS_Q, OTHERS_Q = 160_000_000, 100_000_000, 60_000_000
YEARS = [year(2024), year(2025)]
FILED = [quarter(f"{number}-{end}") for number in (2024, 2025) for end in QUARTER_ENDS[:3]] + [
    quarter(f"2026-{end}") for end in QUARTER_ENDS[:3]]


def minority(filed=FILED, share=OTHERS_Q):
    """10-Qs with only the total profit and the minority part, 10-Ks with the shareholders' profit too."""
    facts = company(filed, YEARS)
    gaap = facts["facts"]["us-gaap"]
    ours = gaap["NetIncomeLoss"]["units"]["USD"]
    gaap["NetIncomeLoss"] = {"units": {"USD": [p for p in ours if p["form"] == "10-K"]}}
    parts = {id(p): share * (4 if p["form"] == "10-K" else 1) for p in ours}
    gaap["ProfitLoss"] = {"units": {"USD": [{**p, "val": p["val"] + parts[id(p)]} for p in ours]}}
    gaap[parent.MINORITY[0]] = {"units": {"USD": [{**p, "val": parts[id(p)]} for p in ours]}}
    return facts


def mixed_file(filed=FILED):
    """The stored file: total profit in the quarters, the shareholders' in the years."""
    document = stored([{**row, "netIncome": TOTAL_Q} for row in filed], YEARS)
    document["secConcepts"] = {"netIncome": ["NetIncomeLoss", "ProfitLoss"]}
    return document


def extracted(facts):
    return sec_parse.extract_periods(parent.with_parent_income(facts))


class PayloadTests(unittest.TestCase):
    def test_the_filing_s_own_minority_line_gives_the_shareholders_income(self):
        facts = minority()
        before = deepcopy(facts)
        result = extracted(facts)
        self.assertEqual(facts, before)
        self.assertEqual({q["values"]["netIncome"] for q in result.quarterly}, {OURS_Q})
        self.assertEqual({y["values"]["netIncome"] for y in result.annual}, {4 * OURS_Q})
        self.assertEqual(result.concepts["netIncome"], ["NetIncomeLoss"])
        # the filed income is never replaced or listed twice
        again = parent.with_parent_income(parent.with_parent_income(facts))
        self.assertEqual(again, parent.with_parent_income(facts))

    def test_unproven_payloads_are_returned_unchanged(self):
        plain = company(FILED, YEARS)
        no_line = minority()
        del no_line["facts"]["us-gaap"][parent.MINORITY[0]]
        # EPS counts the total (units exchangeable into shares), or the line has the opposite sign
        fits_total = minority()
        for point in fits_total["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]:
            point["val"] *= 1.6
        other_filing = minority()
        for point in other_filing["facts"]["us-gaap"][parent.MINORITY[0]]["units"]["USD"]:
            point["accn"] = "another"
        for facts in (None, {}, {"facts": None}, plain, no_line, fits_total, other_filing):
            self.assertIs(parent.with_parent_income(facts), facts)

    def test_income_for_common_shares_is_the_better_witness_than_eps(self):
        facts = minority()
        gaap = facts["facts"]["us-gaap"]
        for point in gaap["EarningsPerShareDiluted"]["units"]["USD/shares"]:
            point["val"] *= 1.6
        gaap[parent.COMMON] = {"units": {"USD": [{**p, "val": OURS_Q - 2_000_000} for p in gaap["ProfitLoss"]["units"]["USD"]]}}
        self.assertEqual({q["values"]["netIncome"] for q in extracted(facts).quarterly if not q["end"].endswith("12-31")}, {OURS_Q})


class StoredFileTests(unittest.TestCase):
    def setUp(self):        # the synthetic company files no cash flow statement
        watched = patch.object(history, "WATCHED", tuple(n for n in history.WATCHED if n != "operatingCashFlow"))
        watched.start()
        self.addCleanup(watched.stop)

    def heal(self, document, facts):
        return history.heal(document, "TEST", CIK, parent.with_parent_income(facts), NOW)[0]

    def test_a_stored_total_becomes_the_shareholders_income_and_new_quarters_follow(self):
        document = mixed_file(FILED[:-1])
        healed = self.heal(document, minority())
        block = healed["quarterly"]
        self.assertEqual(block["end"][-1], "2026-09-30")
        self.assertEqual(set(block["values"]["netIncome"]), {OURS_Q})
        self.assertEqual(healed["annual"], {**healed["annual"], "end": document["annual"]["end"], "values": document["annual"]["values"]})
        self.assertEqual(healed["secConcepts"]["netIncome"], ["NetIncomeLoss"])
        revisions = healed["quality"]["revisions"]
        self.assertEqual(len(revisions), parent.NOTED["quarterly"])
        self.assertEqual(revisions[-1], {"kind": "parent-income", "period": "quarterly", "end": "2026-06-30", "field": "netIncome",
                                         "old": TOTAL_Q, "new": OURS_Q, "seen": NOW.date().isoformat()})
        self.assertFalse(parent.mixed(healed))

    def test_only_a_figure_equal_to_sec_s_total_changes(self):
        document = mixed_file()
        document["quarterly"]["values"]["netIncome"][0] = 123_000_000
        document["quarterly"]["values"]["netIncome"][1] = None
        facts = parent.with_parent_income(minority())
        fixed = parent.repair_document(document, extracted(minority()), facts, "2026-12-22")
        self.assertEqual(fixed["quarterly"]["values"]["netIncome"][:3], [123_000_000, None, OURS_Q])
        document["secConcepts"]["netIncome"] = ["NetIncomeLoss"]
        self.assertIsNone(parent.repair_document(document, extracted(minority()), facts, "2026-12-22"))

    def test_a_complete_mixed_file_is_asked_once(self):
        with TemporaryDirectory() as root:
            report, out = Path(root), Path(root) / "financials"
            out.mkdir()
            document = mixed_file()
            (out / "TEST.json").write_text(json.dumps(document))
            (out / "index.json").write_text(json.dumps({"version": 1, "items": {"TEST": {}}}))
            (report / "universe.json").write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {
                "scope": "full", "asOf": "2026-12-21", "rows": [["TEST"]]}}}))
            sec = Mock()
            sec.ticker_map.return_value = {"TEST": CIK}
            sec.company_facts.return_value = no_line = minority()
            del no_line["facts"]["us-gaap"][parent.MINORITY[0]]      # nothing to prove: the file keeps its figures
            entry = {"on": NOW.date().isoformat(), "gaps": {"not-reported": history.gaps(document)}}
            for day in range(2):
                index = json.loads((out / "index.json").read_text())
                index[rotation.GAPS] = {"version": 1, "items": {"TEST": entry}}
                index["items"]["TEST"][rotation.ATTEMPT] = NOW.date().isoformat()
                (out / "index.json").write_text(json.dumps(index))
                rotation.run(report, out, NOW, sec)
                self.assertEqual(sec.company_facts.call_count, 1, day)
            self.assertEqual(json.loads((out / "index.json").read_text())[rotation.fin.PARENT_INCOME_KEY], {"TEST": "2026-12-21"})


if __name__ == "__main__":
    unittest.main()
