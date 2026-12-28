"""Offline tests of co-filed sales, series validation and the scheduled bulk entry."""
import json
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import _test_paths  # noqa: F401
import build_financials as fin
import build_growth as growth
from fill_us_legacy_revenue import run
from sec_client import FactsArchive
import sec_parse
import sec_revenue_scope as scope

M = 1_000_000
Q1, Q2, Q3, Q4 = ("2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31")
OLD = "2025-09-30"
SEEN = "2027-03-31"
A, B = "0001840776-26-000045", "0001840776-25-000001"


def add(facts, end, lines, annual=False, accn=A, unit="USD", **extra):
    month = 1 if annual else int(end[5:7]) - 2
    for tag, value in lines.items():
        row = dict(start=f"{end[:4]}-{month:02}-01", end=end, val=value, accn=accn,
                   form="10-K" if annual else "10-Q", filed=(date.fromisoformat(end) + timedelta(days=34)).isoformat())
        facts["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append({**row, **extra})


def example(quarters, annual=None):
    doc = dict(version=1, market="US", symbol="EX", currency="USD", quality={}, secConcepts={"revenue": [scope.EX]})
    for kind, items in (("annual", annual or {}), ("quarterly", quarters)):
        block = dict(end=list(items), fy=[int(d[:4]) for d in items], values={"revenue": list(items.values())},
                     src=["sec"] * len(items))
        if kind == "quarterly":
            block["fq"] = [int(d[5:7]) // 3 for d in items]
        doc[kind] = block
    return doc, {"cik": 42, "facts": {"us-gaap": {}}}


def sales(amount=40):
    return {scope.EX: 10*M, scope.TOTAL: amount*M, "RevenueNotFromContractWithCustomer": (amount-10)*M}


def repair(doc, facts):
    return [p for _, _, p, _ in scope.repair(doc, facts, SEEN) if p]


class ScopeTests(unittest.TestCase):
    def test_hgty_atlc_apld_and_protection_on_next_refresh(self):
        for end, line, total, parts in (
            (Q3, 71_243_000, 354_242_000, {"BenefitsLossesAndExpenses": 312_843_000, scope.PRETAX: 41_399_000}),
            (Q2, 103_712_000, 744_323_000, {"InterestAndDividendIncomeOperating": 744_314_000,
                                           "NoninterestIncome": 9_000, scope.NET: 223_574_000}),
            ("2026-08-31", 262_755_000, 341_875_000, {"OperatingLeaseLeaseIncome": 79_120_000}),
        ):
            with self.subTest(end=end):
                d, f = example({end: line})
                add(f, end, {scope.INC if end == Q2 else scope.EX: line, scope.TOTAL: total, **parts})
                before = deepcopy(d)
                self.assertEqual(len(repair(d, f)), 1)
                r, = d["quality"]["revisions"]
                self.assertEqual((r["old"], r["new"], r["accn"]), (line, total, A))
                self.assertEqual(d["quarterly"]["values"]["revenue"], [total])
                self.assertEqual(repair(d, f), [])
                refreshed = fin.keep_filed_loss_signs(before, SEEN, d)
                self.assertEqual(refreshed, d)
                refreshed["quarterly"]["values"]["revenue"][0] = total + 1
                fin.keep_filed_loss_signs(refreshed, SEEN, d)
                self.assertEqual(refreshed["quarterly"]["values"]["revenue"], [total + 1])

    def test_wrong_context_conflicts_late_comparatives_and_protected_rows(self):
        for extra in (dict(accn=B), dict(start="2026-01-01"), dict(unit="EUR"), dict(segment="West"),
                      dict(end="2025-06-30"), dict(filed="2027-12-30"), dict(dimensions=["X"])):
            d, f = example({Q2: 10*M})
            add(f, Q2, {scope.EX: 10*M, scope.TOTAL: 40*M})
            add(f, extra.pop("end", Q2), {"RevenueNotFromContractWithCustomer": 30*M}, **extra)
            self.assertFalse(repair(d, f))
        for reason in ("duplicate", "recast", "stored-total", "gross", "later-only", "field-source", "tax"):
            d, f = example({Q2: 10*M})
            add(f, Q2, sales(), **({"filed": "2027-02-01"} if reason == "later-only" else {}))
            if reason == "duplicate":
                add(f, Q2, {scope.TOTAL: 41*M})
            elif reason == "recast":
                add(f, Q2, {scope.EX: 10*M}, accn=B, filed="2027-01-10")
            elif reason == "stored-total":
                add(f, Q2, {scope.TOTAL: 10*M}, accn=B, filed="2026-07-10")
            elif reason == "gross":
                d["quarterly"]["values"]["grossProfit"] = [50*M]
            elif reason == "field-source":
                d["quarterly"]["fieldSrc"] = [{"revenue": "yahoo"}]
            elif reason == "tax":
                add(f, Q2, {"ExciseAndSalesTaxes": 30*M})
            self.assertFalse(repair(d, f), reason)

    def test_bank_definition_and_broker_net_anchor(self):
        d, f = example({Q2: 16_405_000})
        add(f, Q2, {scope.EX: 16_405_000, scope.TOTAL: 180_500_000,
                    "InterestAndDividendIncomeOperating": 174_095_000, "NoninterestIncome": 6_405_000,
                    "InterestIncomeExpenseNet": 10*M, "Deposits": 80*M})
        self.assertFalse(repair(d, f))
        d, f = example({OLD: 20*M, Q3: 10*M})
        add(f, Q3, {**sales(), scope.NET: 25*M, "InterestExpenseOperating": 15*M})
        self.assertFalse(repair(d, f))
        add(f, OLD, {scope.NET: 20*M}, accn=B)
        repair(d, f)
        self.assertEqual(d["quarterly"]["values"]["revenue"], [20*M, 25*M])

    def test_complete_year_or_no_change_never_balance_by_deriving_q4(self):
        d, f = example(dict.fromkeys((Q1, Q2, Q3, Q4), 10*M), {Q4: 40*M})
        d["quarterly"]["derived"] = [None, None, None, 1]
        add(f, Q4, {scope.EX: 40*M, scope.TOTAL: 160*M, "CostsAndExpenses": 130*M,
                    "OperatingIncomeLoss": 30*M}, annual=True)
        for end in (Q1, Q2, Q3):
            add(f, end, sales())
        before = deepcopy(d)
        self.assertFalse(repair(d, f))
        self.assertEqual(d, before)
        wrong = deepcopy(f)
        add(wrong, Q4, sales(41))
        self.assertFalse(repair(d, wrong))
        add(f, Q4, sales())
        self.assertEqual(len(repair(d, f)), 5)
        self.assertEqual(d["annual"]["values"]["revenue"], [sum(d["quarterly"]["values"]["revenue"])])

    def test_full_year_needs_matching_9m_and_one_edition(self):
        d, f = example(dict.fromkeys((Q1, Q2, Q3, Q4, "2027-03-31"), 10*M), {Q4: 40*M})
        d["quarterly"]["derived"] = [None, None, None, 1, None]
        add(f, Q4, {scope.EX: 40*M, scope.TOTAL: 170*M, "RevenueNotFromContractWithCustomer": 130*M},
            annual=True, accn=B)
        for i, end in enumerate((Q1, Q2, Q3)):
            add(f, end, sales(), accn=f"0001840776-26-{43+i:06}")
        add(f, "2027-03-31", sales(), accn="0001840776-27-000014", filed="2027-03-31")
        for case in ("missing", "other-document", "wrong-version", "wrong-sum", "recast", "gap", "gross", "other-source", "valid"):
            data, payload = deepcopy(d), deepcopy(f)
            if case != "missing":
                add(payload, Q3, sales(121 if case == "wrong-sum" else 120),
                    start="2026-01-02" if case == "gap" else "2026-01-01", accn=B if case == "other-document" else A)
            if case == "wrong-version":
                for tag in payload["facts"]["us-gaap"].values():
                    for row in tag["units"]["USD"]:
                        if row["end"] == Q1:
                            row["filed"] = "2027-03-30"
            if case == "recast":
                add(payload, Q1, sales(38), accn="0001840776-27-000014", filed="2027-03-31")
            if case == "gross":
                data["quarterly"]["values"]["grossProfit"] = [None, None, None, 51*M, None]
            if case == "other-source":
                data["quarterly"]["src"][2] = "yahoo"
            repair(data, payload)
            if case != "valid":
                self.assertEqual(data["annual"]["values"]["revenue"], [40*M], case)
                self.assertEqual(data["quarterly"]["values"]["revenue"][:4], [10*M]*4, case)
                continue
            self.assertEqual(data["annual"]["values"]["revenue"], [170*M])
            self.assertEqual(data["quarterly"]["values"]["revenue"][:4], [40*M]*3 + [50*M])
            q4 = next(r for r in data["quality"]["revisions"] if r["end"] == Q4 and r["period"] == "quarterly")
            self.assertEqual((q4["old"], q4["accn"], q4["evidence"]["nine"]["accn"]), (10*M, B, A))
            saved = deepcopy(data)
            self.assertEqual(repair(data, payload), [])
            self.assertEqual(data, saved)
            self.assertEqual(fin.keep_filed_loss_signs(deepcopy(d), SEEN, data), saved)

    def test_hgty_original_9m_cannot_be_subtracted_from_recast_fy(self):
        ends = ["2025-03-31", "2025-06-30", OLD, "2025-12-31"]
        fees = [148392, 188431, 189988, 150792]
        d, f = example(dict(zip([*ends, Q3], [x*1000 for x in [*fees, 71243]], strict=True)),
                       {ends[-1]: 677634000})
        d["quarterly"]["derived"] = [None, None, None, 1, None]

        def lines(amount, fee, income=scope.PRETAX):
            return {scope.TOTAL: amount*1000, scope.EX: fee*1000,
                    "BenefitsLossesAndExpenses": (amount-1000)*1000, income: M}

        add(f, ends[-1], lines(1456389, 677634), annual=True, accn="0001840776-26-000002")
        add(f, Q3, lines(354242, 71243), filed="2026-11-03")
        for i, (original, revised, filed) in enumerate(zip(
            [319593, 368699, 379994], [328336, 379309, 391417],
            ["2026-05-06", "2026-08-05", "2026-11-03"], strict=True,
        )):
            add(f, ends[i], lines(original, fees[i], "OperatingIncomeLoss"), accn=f"0001840776-25-{i+1:06}")
            add(f, ends[i], lines(revised, fees[i]), accn=f"0001840776-26-{43+i:06}", filed=filed)
        add(f, OLD, lines(1068286, 526811, "OperatingIncomeLoss"), start="2025-01-01", accn="0001840776-25-000003")
        held = deepcopy(d)
        repair(held, f)
        self.assertEqual(held["annual"]["values"], d["annual"]["values"])
        self.assertEqual(held["quarterly"]["values"]["revenue"][:4], [x*1000 for x in fees])
        add(f, OLD, lines(1099062, 526842), start="2025-01-01", filed="2026-11-03")
        repair(d, f)
        self.assertEqual(d["quarterly"]["values"]["revenue"], [328336000, 379309000, 391417000, 357327000, 354242000])
        self.assertEqual(d["annual"]["values"]["revenue"], [1456389000])
        self.assertEqual(repair(d, f), [])

    def test_scope_break_and_bound_comparative_in_both_python_consumers(self):
        from scripts import build_conservative_pe as pe
        from scripts.conservative_pe_quantitative import comparable_statement
        d, _ = example({OLD: 494_676_000, "2025-12-31": 734_394_000, Q1: 679_589_000,
                        Q2: 744_323_000, Q3: 775_849_000})
        q = d["quarterly"]
        q["values"]["netIncome"] = [M]*5
        q["values"]["operatingIncome"] = [M]*5
        q["yearBasis"] = [{"revenueScope": "before-" + Q3}]*4 + [None]
        q["revenueComparison"] = [None]*4 + [dict(end=Q3, baseEnd=OLD, value=775_849_000,
                                                   stored=494_676_000, comparable=484_653_000)]
        self.assertIn(None, comparable_statement(d)["quarterly"]["values"]["revenue"][-4:])
        with TemporaryDirectory() as folder:
            for expected in (60.1, None):
                Path(folder, "EX.json").write_text(json.dumps(d))
                row = pe.reported_trend("EX", folder)[0]
                self.assertEqual(row.get("revenueYoY"), "+60.1%" if expected else None)
                blocks = growth.financials_blocks(d, date(2026, 12, 1))
                block = blocks and blocks[1]
                self.assertEqual((block["rev"] or [None])[0] if block else None, expected)
                q["revenueComparison"][-1]["stored"] += 1

    def test_new_extraction_corrects_coverage_ranking(self):
        _, f = example({})
        for year in range(2022, 2026):
            add(f, f"{year}-12-31", {scope.EX: 40*M}, annual=True)
        add(f, Q1, sales())
        parsed = sec_parse.extract_periods(f, {"arbiter": {"revenue": [scope.EX]}})
        self.assertEqual(parsed.quarterly[-1]["values"]["revenue"], 40*M)
        self.assertEqual(parsed.period_concepts["quarterly", Q1]["revenue"], [scope.TOTAL])

    def test_same_accession_comparative_is_bound_to_both_raw_cells(self):
        d, f = example({OLD: 189_988_000, Q3: 71_243_000})
        add(f, OLD, {scope.EX: 189_988_000, scope.TOTAL: 379_994_000}, accn=B)
        add(f, OLD, {scope.EX: 189_954_000, scope.TOTAL: 391_417_000,
                     "BenefitsLossesAndExpenses": 378_080_000, scope.PRETAX: 13_337_000}, filed="2026-11-03")
        add(f, Q3, {scope.EX: 71_243_000, scope.TOTAL: 354_242_000,
                    "BenefitsLossesAndExpenses": 312_843_000, scope.PRETAX: 41_399_000})
        repair(d, f)
        q = d["quarterly"]
        self.assertEqual(q["values"]["revenue"], [189_988_000, 354_242_000])
        self.assertFalse(repair(d, f))
        self.assertEqual(growth.financials_blocks(d, date(2026, 12, 1))[1]["rev"], [-9.5])
        reverted = deepcopy(d)
        reverted["quarterly"].pop(scope.COMPARISON)
        reverted["quarterly"]["values"]["revenue"][1] = 71_243_000
        self.assertEqual(fin.keep_filed_loss_signs(reverted, SEEN, d), d)
        q["values"]["revenue"][0] = 200*M
        self.assertEqual(growth.financials_blocks(d, date(2026, 12, 1))[1]["rev"], [77.1])

    def test_bulk_only_idempotent_cik_currency_and_adr(self):
        d, f = example({Q2: 10*M})
        add(f, Q2, sales())
        with TemporaryDirectory() as folder, patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            folder = Path(folder)
            path = folder / "EX.json"
            with ZipFile(folder / "facts.zip", "w") as z:
                for cik in (42, 43):
                    z.writestr(f"CIK{cik:010}.json", json.dumps(f))
            bulk = FactsArchive(folder / "facts.zip")
            try:
                for extra, cik in (({"adrRatio": {"basis": "ADR"}}, 42), ({"currency": "EUR"}, 42), ({}, 43)):
                    path.write_text(json.dumps({**d, **extra}))
                    self.assertEqual(run(folder, bulk, {"EX": str(cik)}, True)["changedCompanies"], 0)
                path.write_text(json.dumps(d))
                with patch("fill_us_legacy_revenue.datetime") as clock:
                    clock.now.return_value.date.return_value = date.fromisoformat(SEEN)
                    self.assertEqual(run(folder, bulk, {"EX": "42"}, True)["changedCompanies"], 1)
                    first = path.read_bytes()
                    self.assertEqual(run(folder, bulk, {"EX": "42"}, True)["changedCompanies"], 0)
                    self.assertEqual(path.read_bytes(), first)
            finally:
                bulk.members.close()
