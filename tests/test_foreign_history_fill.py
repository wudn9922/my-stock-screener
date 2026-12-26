"""No network or mutable reports: exact overlap, official fiscal contexts and the scheduled entry point."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import build_financials as fin
import financials_audit as audit
import foreign_history_fill as history
import refresh_financials_foreign as job
import sec_ifrs
from test_refresh_financials_foreign import CIK, NOW

ENDS = ["2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31"]
STARTS = ["2023-01-01", "2023-04-01", "2023-07-01", "2023-10-01"]
FILED = ["2023-05-01", "2023-08-01", "2023-11-01", "2024-03-31"]
ACC = [f"0000000777-24-{n:06}" for n in range(1, 10)]


def section(rows, kind, src):
    fields = sorted({k for _, vals in rows for k in vals})
    return {"end": [e for e, _ in rows], "fy": [int(e[:4]) for e, _ in rows], "src": [src]*len(rows),
            **({"fq": [int(e[5:7])//3 for e, _ in rows]} if kind == "quarterly" else {}),
            "values": {k: [vals.get(k) for _, vals in rows] for k in fields}}


def doc(symbol="FPI", unit="USD", years=(), quarters=(), *, basis="ifrs", src="sec"):
    tw = symbol.endswith(".TW")
    return {"version": 1, "symbol": symbol, "market": "TW" if tw else "US", "currency": unit,
            "source": "FinMind" if tw else "SEC EDGAR companyfacts (IFRS)", "fyEndMonth": 12,
            "foreignReporter": not tw, "quality": {"issues": [basis], "level": "partial"},
            "annual": section(years, "annual", src), "quarterly": section(quarters, "quarterly", src)}


def money(rev, profit):
    return {"revenue": rev, "netIncome": profit}


def add(payload, name, start, end, val, accession, filed, form, *, unit="USD", basis=sec_ifrs.IFRS_BASIS, **extra):
    tag = basis.concepts[name][0][0]
    pts = payload["facts"].setdefault(basis.taxonomy, {}).setdefault(tag, {"units": {}})["units"].setdefault(unit, [])
    pts.append(dict(val=val, start=start, end=end, filed=filed, form=form, accn=accession, **extra))


def operands(basis=sec_ifrs.IFRS_BASIS):
    p = {"cik": int(CIK), "facts": {}}
    qs = [money(81, 11), money(95, 14), money(104, 15)]
    a = money(400, 50)
    for name in history.AMOUNTS:
        for i in range(3):
            add(p, name, STARTS[i], ENDS[i], qs[i][name], ACC[i], FILED[i], "6-K", basis=basis)
        for acc, filed in [(ACC[3], FILED[3]), (ACC[4], "2025-03-20")]:
            add(p, name, STARTS[0], ENDS[3], a[name], acc, filed, "20-F", basis=basis)
        for acc, filed in [(ACC[2], FILED[2]), (ACC[5], "2024-11-03")]:
            add(p, name, STARTS[0], ENDS[2], sum(q[name] for q in qs), acc, filed, "6-K", basis=basis)
    document = doc(years=[(ENDS[3], {**a, "epsDiluted": 5})],
                   quarters=[(e, {**v, "epsDiluted": n+1}) for n, (e, v) in enumerate(zip(ENDS, qs, strict=False))],
                   basis=basis.code)
    return document, p


def apply(d, p=None, tw=None, cik=CIK):
    before = deepcopy(d)
    result = history.extend(d, tw, p, cik, NOW)
    assert before == d
    return result


def at(doc, kind, end):
    s = doc[kind]
    i = s["end"].index(end)
    return {name: col[i] for name, col in s["values"].items() if col[i] is not None}


def twins(ticker="TSM"):
    base = {"netIncome": 120000, "revenue": 963000, "epsDiluted": 2.07, "epsBasic": 2.08}
    q = [("2012-03-31", base), ("2019-03-31", base), ("2022-03-31", base), ("2022-06-30", base)]
    years = [("2020-12-31", base), ("2021-12-31", base), ("2022-12-31", base)]
    relative = doc(history.TWINS[ticker][0], "TWD", years, q, src="mops")
    for n in range(len(q)):
        relative["quarterly"]["src"][n] = "finmind"
    adr = {**base, "epsDiluted": 10.35, "epsBasic": 10.40}
    receive = doc(ticker, "TWD", [(e, adr) for e, _ in years[1:]], [(e, adr) for e, _ in q[2:]])
    return receive, relative


class AdrFillTest(unittest.TestCase):
    def test_add_older_quarters_years_proven_ads_not_ordinary_and_no_second_change(self):
        d, tw = twins()
        # Independently rounded issuer values round to the same NT$1,000.
        d["quarterly"]["values"]["revenue"][-1] += 399
        d["quarterly"]["values"]["epsBasic"][0] = None
        out, changes, _ = apply(d, tw=tw)
        self.assertEqual(at(out, "quarterly", "2019-03-31")["epsDiluted"], 10.35)
        self.assertNotIn("epsBasic", at(out, "quarterly", "2019-03-31"))  # one common share observation, not two
        self.assertEqual(at(out, "annual", "2020-12-31")["epsDiluted"], 10.35)
        self.assertNotIn("2012-03-31", out["quarterly"]["end"])
        self.assertIn(("quarterly", "2019-03-31", ["epsDiluted", "netIncome", "revenue"], True), changes)
        self.assertEqual(out["quarterly"][history.PROOF][0]["fields"]["epsDiluted"]["ordinarySharesPerADS"], 5)
        self.assertEqual(apply(out, tw=tw)[0], None)
        self.assertEqual(d["quarterly"]["values"]["revenue"][-1], out["quarterly"]["values"]["revenue"][-1])

    def test_each_pair_needs_observed_ratio_and_agreement_with_the_depositary_receipt(self):
        for ticker,(factor, _) in history.TERMS.items():
            adr, tw = twins(ticker)
            for kind in fin.PERIOD_TYPES:
                for field,val in (("epsBasic",2.08), ("epsDiluted",2.07)):
                    adr[kind]["values"][field] = [round(val*factor,2)]*len(adr[kind]["end"])
            out, _, _ = apply(adr, tw=tw)
            self.assertEqual(at(out, "quarterly", "2019-03-31")["epsDiluted"], round(2.07*factor,2))
            for kind in fin.PERIOD_TYPES:
                for field,val in (("epsBasic",2.08), ("epsDiluted",2.07)):
                    adr[kind]["values"][field] = [val]*len(adr[kind]["end"])  # vendor series still per ordinary share
            out, _, _ = apply(adr, tw=tw)
            self.assertNotIn("epsDiluted", at(out, "quarterly", "2019-03-31"))
            self.assertNotIn("epsBasic", at(out, "quarterly", "2019-03-31"))

    def test_one_disagreeing_annual_blocks_even_five_agreeing_interims(self):
        for k in ("quarterly", "annual"):
            d, tw = twins()
            tw[k]["values"]["netIncome"][-1] += 501
            out, _, holds = apply(d, tw=tw)
            self.assertIsNone(out)
            self.assertIn("adr-overlap-conflict", holds)
            self.assertTrue(holds.periods)

    def test_unknown_factor_ignores_vendor_hint_and_cross_split_or_predecessor(self):
        d, tw = twins("ASX")
        tw["quarterly"]["end"][1] = "2018-06-30"  # started before the holding company
        d["adrRatio"] = {"epsFactor": 99, "basis": "ADR"}
        d["quarterly"]["values"]["epsDiluted"][-1] = 48
        d["split"] = {"events": [["2021-01-04", 2]]}
        tw["annual"]["src"] = ["finmind"]*3  # FinMind annual may be four quarters added up
        out, _, _ = apply(d, tw=tw)
        self.assertNotIn("2018-06-30", out["quarterly"]["end"])
        self.assertNotIn("epsDiluted", at(out, "annual", "2020-12-31"))
        self.assertNotIn("epsBasic", at(out, "annual", "2020-12-31"))

    def test_preserves_proven_blocked_null_currency_and_other_gaap(self):
        d, tw = twins()
        for switch in ("currency", "basis", "identity", "flag"):
            x, y = deepcopy(d), deepcopy(tw)
            if switch == "currency":
                y["currency"] = "USD"
            elif switch == "basis":
                x["quality"]["issues"] = ["foreign-gaap"]
            elif switch == "identity":
                y["symbol"] = "2303.TW"
            else:
                x["quality"]["revisions"] = [{"period": "quarterly", "end": "2019-03-31", "kind": "foreign-filing-basis",
                                               "field": "netIncome", "old": 1, "new": None}]
            result = apply(x, tw=y)[0]
            if switch == "flag":
                self.assertNotIn("netIncome", at(result, "quarterly", "2019-03-31"))
            else:
                self.assertIsNone(result)


class FiscalQ4Test(unittest.TestCase):
    def test_both_standards_true_q4_preserve_values_and_metadata_no_derived_eps_even_later(self):
        for basis in (sec_ifrs.IFRS_BASIS, sec_ifrs.US_GAAP_FOREIGN_BASIS):
            d, p = operands(basis)
            out, changes, _ = apply(d, p)
            self.assertEqual(changes, [("quarterly", ENDS[-1], ["netIncome", "revenue"], True)])
            self.assertEqual(at(out, "quarterly", ENDS[-1]), money(120, 10))
            receipt = out["quarterly"][history.PROOF][-1]["fields"]["netIncome"]
            self.assertEqual(receipt["taxonomy"], basis.taxonomy)
            self.assertEqual(receipt["accessions"], sorted(ACC[:6]))
            self.assertEqual(apply(out, p)[0], None)
            old = deepcopy(out)
            fin.repair_q4_document(out)
            self.assertEqual(at(old, "quarterly", ENDS[-1]), at(out, "quarterly", ENDS[-1]))
            self.assertEqual(out["annual"]["values"], d["annual"]["values"])

    def test_partial_q4_zero_preserved_duplicate_financial_year_or_quarter_refused(self):
        d, p = operands()
        q = d["quarterly"]
        q["end"].append(ENDS[-1])
        q["fy"].append(2023)
        q["fq"].append(4)
        q["src"].append("yahoo")
        for n,v in q["values"].items():
            v.append(0 if n == "netIncome" else None)
        out, changes, _ = apply(d, p)
        self.assertEqual(changes, [("quarterly", ENDS[-1], ["revenue"], False)])
        self.assertEqual(at(out, "quarterly", ENDS[-1])["netIncome"], 0)
        for trial in ("fq", "fy"):
            dd = deepcopy(d)
            if trial == "fq":
                dd["quarterly"]["fq"][1] = 1
            else:
                dd["annual"]["fy"] = [2023,2023]
                dd["annual"]["end"] = ["2023-11-30", ENDS[-1]]
            self.assertEqual(list(history.targets(dd)), [])

    def test_reject_restatements_dimensions_perimeter_changes_wrong_units_cik_and_missing_quarters(self):
        for risk in ("restated", "disposal", "other-taxonomy", "ytd-only", "later-nine-only", "one-nine-on-annual-date", "only-annual",
                     "wrong-unit", "wrong-scope", "dimension", "issuer", "row-basis"):
            d, p = operands()
            for name in history.AMOUNTS:
                tag = sec_ifrs.IFRS_CONCEPTS[name][0][0]
                pts = p["facts"]["ifrs-full"][tag]["units"]["USD"]
                if risk == "restated": pts[4]["val"] += 1
                elif risk == "ytd-only": pts[1]["start"] = STARTS[0]
                elif risk == "wrong-unit": p["facts"]["ifrs-full"][tag]["units"]["EUR"] = [pts.pop(1)]
                elif risk == "dimension": pts[2]["dimensions"] = {"ExampleAxis": "SubsidiaryMember"}
                elif risk == "later-nine-only": pts.pop(-2)
                elif risk == "one-nine-on-annual-date":
                    pts.pop(-1)
                    pts[-1]["filed"] = pts[3]["filed"]
                elif risk == "only-annual": pts[:] = [f for f in pts if f["end"] == ENDS[-1]]
            if risk == "other-taxonomy": d["quality"]["issues"] = ["foreign-gaap"]
            if risk == "wrong-scope":
                table = p["facts"]["ifrs-full"]
                table["ProfitLoss"] = table.pop("ProfitLossAttributableToOwnersOfParent")
            if risk == "disposal":
                p["facts"]["ifrs-full"]["ProfitLossFromDiscontinuedOperations"] = {
                    "units": {"USD": [{**pts[3], "val": -9}]}}
            if risk == "issuer": p["cik"] = 78
            if risk == "row-basis": d["annual"]["secFilingBasis"] = [{"restated": True}]
            out, _, holds = apply(d, p)
            if risk == "wrong-scope":
                self.assertEqual(at(out, "quarterly", ENDS[-1]), {"revenue": 120})
            else:
                self.assertIsNone(out, risk)
            self.assertIn("quarterly:"+ENDS[-1], holds.periods, risk)

    def test_direct_quarter_allows_no_nine_months_but_disagreement_forbids_it(self):
        d, p = operands()
        for name in history.AMOUNTS:
            pts = p["facts"]["ifrs-full"][sec_ifrs.IFRS_CONCEPTS[name][0][0]]["units"]["USD"]
            pts[:] = [x for x in pts if x["end"]!=ENDS[2] or x["start"]!=STARTS[0]]
            add(p, name, STARTS[-1], ENDS[-1], 120 if name == "revenue" else 11, ACC[6], FILED[-1], "6-K")
        out, _, holds = apply(d, p)
        self.assertEqual(at(out, "quarterly", ENDS[-1]), {"revenue": 120})
        self.assertEqual(holds.periods["quarterly:"+ENDS[-1]]["netIncome"], "interim-restatement-or-scope-disagreement")


class IntegrationTest(unittest.TestCase):
    def test_domestic_recast_and_foreign_history_flags_independently_block_derived_eps(self):
        def row(end, values, fq=None):
            return {**fin.period(end, values, "sec"), "fy": 2023, "fq": fq}
        year = [row(ENDS[-1], {"netIncome": 40, "dilutedShares": 10, "epsDiluted": 4})]
        qs = [row(end, {"netIncome": 10, "dilutedShares": 10, **({"epsDiluted": 1} if i<4 else {})}, i)
              for i, end in enumerate(ENDS, 1)]
        self.assertEqual(fin.fill_q4_eps(year, deepcopy(qs)), [(ENDS[-1], "epsDiluted")])
        for guard in ({"foreignHistoryFill": {"fields": {"netIncome": {}}}},
                      {"secFilingBasis": {"nineMonthAccn": ACC[2]}},
                      {"foreignHistoryFill": {"fields": {"netIncome": {}}}, "secFilingBasis": {"nineMonthAccn": ACC[2]}}):
            sample = deepcopy(qs)
            sample[-1]["extra"].update(guard)
            self.assertEqual(fin.fill_q4_eps(year, sample), [])
            self.assertIsNone(sample[-1]["values"].get("epsDiluted"))


    def test_actual_schedule_archive_and_second_run_no_report_write(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "financials"
            out.mkdir()
            d, p = operands()
            (root/"universe.json").write_text(json.dumps({"fields": ["symbol", "marketCap"], "markets": {"US": {
                "scope": "full", "asOf": NOW.date().isoformat(), "rows": [["FPI", 50000]]}}}))
            path = out/"FPI.json"
            path.write_text(json.dumps(d))
            (out/"index.json").write_text(json.dumps({"version": 1, "items": {"FPI": fin.index_item(d)}}))
            client = Mock()
            client.ticker_map.return_value = {"FPI": CIK}
            client.archive.company_facts.return_value = p
            client.company_facts.side_effect = AssertionError("no network")
            fetch = Mock(side_effect=AssertionError("no Yahoo"))
            with patch("builtins.print"):
                first = job.run(root, out, NOW, client, fetch, max_facts=0)
                text, stamp = path.read_bytes(), path.stat().st_mtime_ns
                second = job.run(root, out, NOW, client, fetch, max_facts=0)
            self.assertEqual(at(json.loads(text), "quarterly", ENDS[-1]), money(120,10))
            self.assertEqual((text, stamp), (path.read_bytes(), path.stat().st_mtime_ns))
            self.assertEqual(first["requested"], 0)
            self.assertEqual(first["historyFill"], {"issuers":1, "cells":2, "periods":1,
                                                   "byField":{"revenue":1,"netIncome":1}})
            self.assertEqual(second["historyFill"]["cells"], 0)
            self.assertEqual(second["updated"], 0)
            fetch.assert_not_called()

    def test_audit_membership_reports_actual_quarters_not_balance_only_placeholders(self):
        d = doc("TSM", "TWD", [("2023-12-31", money(10,1))], [(e, money(11,2)) for e in ENDS])
        d["quarterly"]["values"]["revenue"][-1] = None
        v = audit.foreign_stock(d, {"freq": "quarterly", "state": "ok"}, date(2024,1,1))[0]
        self.assertEqual((v.group,v.depth), ("short",(3,1)))
        summary = audit.lane("foreign", date(2024,1,1), {"TSM": (6.0,v)}, [])
        self.assertEqual(summary["shortHistory"], [["TSM",3,1]])
        self.assertEqual(summary["groups"]["complete"], 0)
        many = audit.lane("foreign", date(2024,1,1), {f"S{i}": (float(i), v) for i in range(60)}, [])
        self.assertEqual((many["groups"]["short"], len(many["shortHistory"]), many["shortHistory"][0]), (60, 50, ["S59",3,1]))
        self.assertFalse(any(x.group=="short" for x in audit.foreign_stock(d, {"freq":"semiannual"}, date(2024,1,1))))
