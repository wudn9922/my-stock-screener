"""Net income of the shareholders with co-filed earnings and weighted share evidence. Offline."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import refresh_financials_us_rotation as rotation
import sec_client
import sec_history_heal as history
import sec_parent_exhibit as exhibit
import sec_parent_income as parent
import sec_parse
from test_sec_quarter_append import CIK, NOW, QUARTER_ENDS, company, quarter, stored, year

TOTAL_Q, OURS_Q, OTHERS_Q = 160_000_000, 100_000_000, 60_000_000
YEARS = [year(2024), year(2025)]
FILED = [quarter(f"{number}-{end}") for number in (2024, 2025) for end in QUARTER_ENDS[:3]] + [
    quarter(f"2026-{end}") for end in QUARTER_ENDS[:3]]


def minority(filed=FILED, share=OTHERS_Q):
    """10-Qs with common, total and minority profit, 10-Ks with the shareholders' profit too."""
    facts = company(filed, YEARS)
    gaap = facts["facts"]["us-gaap"]
    ours = gaap["NetIncomeLoss"]["units"]["USD"]
    gaap["NetIncomeLoss"] = {"units": {"USD": [p for p in ours if p["form"] == "10-K"]}}
    parts = {id(p): share * (4 if p["form"] == "10-K" else 1) for p in ours}
    gaap["ProfitLoss"] = {"units": {"USD": [{**p, "val": p["val"] + parts[id(p)]} for p in ours]}}
    gaap[parent.MINORITY[0]] = {"units": {"USD": [{**p, "val": parts[id(p)]} for p in ours]}}
    gaap[parent.COMMON] = {"units": {"USD": [dict(p) for p in ours]}}
    return facts


def mixed_file(filed=FILED):
    """The stored file: total profit in the quarters, the shareholders' in the years."""
    document = stored([{**row, "netIncome": TOTAL_Q} for row in filed], YEARS)
    document["secConcepts"] = {"netIncome": ["NetIncomeLoss", "ProfitLoss"]}
    return document


def extracted(facts):
    return sec_parse.extract_periods(parent.with_parent_income(facts))


def sources(facts):
    """How each added NetIncomeLoss was obtained."""
    return {p.get("parentSource") for p in parent.with_parent_income(facts)["facts"]["us-gaap"][parent.PARENT]["units"]["USD"]}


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
        del fits_total["facts"]["us-gaap"][parent.COMMON]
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
        gaap[parent.BASIC_SHARES] = deepcopy(gaap[parent.SHARES])
        self.assertEqual({q["values"]["netIncome"] for q in extracted(facts).quarterly if not q["end"].endswith("12-31")}, {OURS_Q})
        gaap[parent.COMMON] = {"units": {"USD": [{**p, "val": OURS_Q - 2_000_000} for p in gaap["ProfitLoss"]["units"]["USD"]]}}
        # Common after a preferred allocation is not parent: only total minus minority gives it.
        self.assertEqual({q["values"]["netIncome"] for q in extracted(facts).quarterly
                          if not q["end"].endswith("12-31")}, {OURS_Q})
        self.assertNotIn(parent.COMMON, sources(facts))

    def test_a_quarter_filed_without_the_shareholders_line_is_still_read(self):
        # MA, CAT, F, PNC and SPG tag their 10-Qs with total and minority interest only.
        facts = minority()
        del facts["facts"]["us-gaap"][parent.COMMON]
        self.assertEqual({q["values"]["netIncome"] for q in extracted(facts).quarterly}, {OURS_Q})
        document = stored(FILED[:-1], YEARS)
        healed, reason, _ = history.heal(document, "TEST", CIK, parent.with_parent_income(facts), NOW)
        self.assertIsNone(reason)
        self.assertEqual((healed["quarterly"]["end"][-1], healed["quarterly"]["values"]["netIncome"][-1]),
                         (FILED[-1]["end"], OURS_Q))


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
        self.assertEqual(len(revisions), len(FILED) - 1)
        self.assertEqual(revisions[-1], {"kind": "parent-income", "period": "quarterly", "end": "2026-06-30",
                                         "field": "netIncome", "concept": parent.COMMON, "eps": 1.0,
                                         "epsTag": parent.EPS, "shareTag": parent.SHARES, "shares": 100_000_000,
                                         "accession": f"{CIK}-26-000008", "filed": "2026-08-09",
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


class FilingTests(unittest.TestCase):
    def test_a_difference_or_cross_filing_eps_never_corrects_a_stored_value(self):
        for tag in (parent.COMMON, parent.EPS, parent.SHARES, parent.MINORITY[0]):
            for mode in ("missing", "other", "conflict"):
                with self.subTest(tag=tag, mode=mode):
                    facts = minority()
                    gaap = facts["facts"]["us-gaap"]
                    values = gaap[tag]["units"][parent.UNITS[tag]]
                    if mode == "missing":
                        del gaap[tag]
                    elif mode == "other":
                        for point in values:
                            point["accn"] = "0000000042-26-999999"
                    else:
                        values.extend([{**p, "val": p["val"] + 1} for p in values])
                    self.assertNotIn(parent.COMMON, sources(facts))
                    read = parent.with_parent_income(facts)
                    self.assertIsNone(parent.repair_document(mixed_file(), extracted(facts), read, "2026-12-21"))

    def test_basic_and_diluted_counts_do_not_mix(self):
        v = {parent.PARENT: -10_635_000, parent.TOTAL: -232_694_000, parent.BASIC: -0.08,
             parent.EPS: -0.09, parent.SHARES: 1_987_457_044}
        self.assertIsNone(parent.verified(v))
        v[parent.BASIC_SHARES] = 133_597_434
        self.assertEqual(parent.verified(v), (-10_635_000, parent.BASIC, parent.BASIC_SHARES))
        v[parent.TOTAL] = -10_636_000
        self.assertIsNone(parent.verified(v))  # both amounts would round to the printed EPS

    def test_continuing_eps_requires_proof_that_all_income_is_continuing(self):
        v = {parent.COMMON: 2_204_000_000, parent.TOTAL: 4_152_000_000, parent.MINORITY[0]: 1_948_000_000,
             parent.CONT_BASIC: 1.53, parent.BASIC_SHARES: 1_440_000_000}
        self.assertIsNone(parent.verified(v))
        v[parent.CONTINUING] = v[parent.TOTAL] - 1
        self.assertIsNone(parent.verified(v))
        v[parent.CONTINUING] = v[parent.TOTAL]
        self.assertEqual(parent.verified(v)[0], v[parent.COMMON])

    def annual_case(self):
        # A proxy has NetIncomeLoss. The 10-K states common earnings, total and outside interests.
        facts = minority()
        g = facts["facts"]["us-gaap"]
        for p in g[parent.PARENT]["units"]["USD"]:
            p.update(form="DEF 14A", val=1234)
        totals = g[parent.TOTAL]["units"]["USD"]
        q3 = next(p for p in totals if p["end"] == "2025-09-30")
        totals.append({**q3, "start": "2025-01-01", "val": 3 * TOTAL_Q})
        d = stored([*FILED[3:6], quarter("2025-12-31", netIncome=TOTAL_Q)],
                   [{**year(2025), "netIncome": 4 * TOTAL_Q}])
        d["secConcepts"] = {"netIncome": [parent.PARENT, parent.TOTAL]}
        return d, parent.with_parent_income(facts)

    def test_proxy_cannot_veto_annual_filing_and_year_changes_atomically(self):
        d, facts = self.annual_case()
        parsed = sec_parse.extract_periods(facts)
        self.assertEqual(parsed.annual[-1]["values"]["netIncome"], 4 * OURS_Q)
        before = deepcopy(d)
        args = parsed, facts, "2026-12-21"
        self.assertIsNone(parent.repair_document(d, *args))  # never annual minus nine months
        self.assertIsNone(parent.repair_document(d, *args, Mock(return_value={"new": OURS_Q - 1})))
        read = Mock(return_value={"new": OURS_Q, "accession": "0000000042-26-000010"})
        new = parent.repair_document(d, *args, read)
        read.assert_called_once_with("2025-12-31", 4 * TOTAL_Q, 4 * OURS_Q, TOTAL_Q)
        self.assertEqual(d, before)
        self.assertEqual(new["annual"]["values"]["netIncome"], [4 * OURS_Q])
        self.assertEqual(new["quarterly"]["values"]["netIncome"], [OURS_Q] * 4)
        self.assertEqual(new["quarterly"]["values"]["revenue"], d["quarterly"]["values"]["revenue"])
        self.assertEqual(len(new["quality"]["revisions"]), 2)
        self.assertIsNone(parent.repair_document(new, *args, read))

    def test_rounded_comparative_needs_an_exact_original_filing_and_printed_q4(self):
        d, facts = self.annual_case()
        d["annual"]["values"]["netIncome"][0] = OURS_Q * 4
        gaap = facts["facts"]["us-gaap"]
        for tag, delta in ((parent.TOTAL, 80_000), (parent.PARENT, 100_000), (parent.MINORITY[0], -20_000),
                           (parent.EPS, 0), (parent.SHARES, 0)):
            points = gaap[tag]["units"][parent.UNITS[tag]]
            p = next(p for p in points if p["end"] == "2025-12-31" and p["form"] == "10-K")
            points.append({**p, "accn": "0000000042-26-000009", "filed": "2026-01-31", "val": p["val"] + delta})
        read = Mock(return_value={"new": OURS_Q + 100_000})
        new = parent.repair_document(d, sec_parse.extract_periods(facts), facts, "2026-12-21", read)
        read.assert_called_once_with("2025-12-31", 4 * TOTAL_Q + 80_000, 4 * OURS_Q + 100_000, TOTAL_Q + 80_000)
        self.assertEqual(new["annual"], d["annual"])
        self.assertEqual(new["quality"]["revisions"][0]["annualAccession"], "0000000042-26-000009")
        self.assertEqual(sum(new["quarterly"]["values"]["netIncome"]), 4 * OURS_Q + 100_000)

    def test_wrong_period_or_non_sec_origin_is_held(self):
        for key, value in (("fq", 3), ("src", "yahoo"), ("fy", 2026), ("secEnd", "2025-12-30")):
            d, facts = self.annual_case()
            d["quarterly"].setdefault(key, [None] * 4)[-1] = value
            read = Mock(return_value={"new": OURS_Q})
            self.assertIsNone(parent.repair_document(d, sec_parse.extract_periods(facts), facts, "2026-12-21", read))
            read.assert_not_called()

    def test_all_corrections_are_recorded(self):
        d = mixed_file()
        facts = parent.with_parent_income(minority())
        new = parent.repair_document(d, extracted(facts), facts, "2026-12-21")
        self.assertEqual(len(new["quality"]["revisions"]), len(FILED))


class ExhibitTests(unittest.TestCase):
    def setUp(self):
        rows = [["Three Months Ended December 31,", "Year Ended December 31,"], ["2025", "2024", "2025", "2024"],
                ["Net income", "160", "10", "640", "40"],
                ["Net income attributable to noncontrolling interests", "(60)", "(1)", "(240)", "(4)"],
                ["Net income attributable to common stockholders", "100", "9", "400", "36"],
                ["Diluted net income per share", "1.00", "0.09", "4.00", "0.36"],
                ["Diluted weighted-average common shares outstanding", "100", "100", "100", "100"]]
        self.html = "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in rows) + "</table>"
        self.args = "2025-12-31", 4 * TOTAL_Q, 4 * OURS_Q, TOTAL_Q

    def test_only_current_quarter_from_matching_gaap_statement(self):
        self.assertEqual(exhibit.extract(self.html, *self.args)["new"], OURS_Q)
        for old, new in (("2025", "2023"), ("1.00", "1.60"), ("(60)", "(61)"), ("640", "645"),
                         ("Net income attributable to common", "Adjusted income attributable to common"),
                         ("weighted-average", "ending")):
            self.assertIsNone(exhibit.extract(self.html.replace(old, new), *self.args), old)
        self.assertIsNone(exhibit.extract(self.html * 2, *self.args))

    def test_item_202_identity_budget_and_audit_link(self):
        client = Mock()
        accn = "0000000042-26-000001"
        recent = {"accessionNumber": [accn], "form": ["8-K"], "items": ["2.02,9.01"], "filingDate": ["2026-01-31"]}
        client.get_json.return_value = {"cik": 42, "filings": {"recent": recent}}
        client.get_html.side_effect = ["<table><tr><td>EX-99.1</td><td>release.htm</td></tr></table>", self.html]
        read = exhibit.reader(client, CIK, "2026-02-01", lambda: True)
        result = read(*self.args)
        self.assertEqual(result["accession"], accn)
        self.assertTrue(result["url"].endswith("/000000004226000001/release.htm"))
        self.assertIsNone(exhibit.reader(client, CIK, "2026-02-01", lambda: False)(*self.args))
        self.assertIsNone(exhibit.reader(client, "0000000043", "2026-02-01", lambda: True)(*self.args))
        recent["items"][0] = "9.01"
        self.assertIsNone(read(*self.args))
        self.assertEqual(client.get_html.call_count, 2)

    def test_sec_transport_observes_rate_limit_and_stops_on_refusal(self):
        wait = Mock()
        client = sec_client.SecClient("test", opener=Mock(side_effect=[(200, b"<html>"), (403, b"")]),
                                      sleeper=wait, stop_on_forbidden=True)
        url = "https://www.sec.gov/Archives/example.htm"
        self.assertEqual(client.get_html(url), "<html>")
        with self.assertRaises(sec_client.SecForbidden):
            client.get_html(url)
        self.assertEqual(wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
