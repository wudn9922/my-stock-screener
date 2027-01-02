"""End-to-end annual EPS evidence via the production reviewer, publisher and offline ZIP CLI."""
import json
import subprocess
import sys
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import _test_paths  # noqa: F401
import build_valuation_us as valuation
import foreign_filed_eps as eps

DAY = "2027-01-02"
ACC = "0000000777-26-000007"
ROOT = Path(__file__).resolve().parents[1]


def sample(raw=(1, 2, 3), stored=(5, None, 15), basis="ADR", factor=5,
           years=(2023, 2024, 2025), split=(), acc=ACC, filing="2026-02-10", form="20-F",
           key="ZZZ", cik=777):
    ends = [f"{y}-12-31" for y in years]
    incomes = [1000 * n for n in range(1, len(ends) + 1)]
    doc = {"version": 1, "symbol": key, "market": "US", "foreignReporter": True, "currency": "USD",
           "adrRatio": {"basis": basis, "epsFactor": factor}, "split": {"events": list(split)},
           "fyEndMonth": 12, "annual": {"end": ends, "src": ["sec"]*len(ends), "fy": list(years),
           "values": {"netIncome": incomes, "epsBasic": [None]*len(ends), "epsDiluted": list(stored)}},
           "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}}, "quality": {"issues": ["foreign-gaap"]}}
    common = [{"start": end[:4] + "-01-01", "end": end, "accn": acc, "filed": filing, "form": form} for end in ends]
    tags = {tag: {"units": {unit: [p | {"val": n} for p, n in zip(common, nums, strict=True)]}}
            for tag, unit, nums in (("NetIncomeLoss", "USD", incomes),
                ("NetIncomeLossAvailableToCommonStockholdersDiluted", "USD", [n if r else 0 for n,r in zip(incomes, raw, strict=True)]),
                ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", [abs(n/r) if r else 1000 for n,r in zip(incomes, raw, strict=True)]),
                ("EarningsPerShareDiluted", "USD/shares", raw))}
    return doc, {"cik": cik, "facts": {"us-gaap": tags}}


def review(d, f, covers=None):
    held = {}
    updated, _ = eps.review(d, f, f["cik"], covers or {}, DAY, annual_holds=held)
    return updated, held


class AnnualGaps(unittest.TestCase):
    def test_two_stored_years_same_basis_only_fill_missing_split_once_and_second_pass_zero(self):
        d, f = sample(stored=(2.5, None, 7.575), split=(("2026-10-01", 2),))
        before = deepcopy(d)
        u, held = review(d, f)
        self.assertEqual(d, before)
        self.assertFalse(held)
        self.assertEqual(u["annual"]["values"]["epsDiluted"], [2.5, 5, 7.575])
        self.assertEqual(u["adrRatio"], d["adrRatio"])
        self.assertEqual(u["quarterly"], d["quarterly"])
        self.assertEqual(len(u["quality"]["revisions"]), 1)
        s = u["quality"]["revisions"][0]["filedEps"]
        self.assertEqual((s["accn"], s["amount"], s["listedRatio"], s["splitDivisor"]), (ACC, 2, 5, 2))
        self.assertEqual(review(u, f), (None, {}))
        for changes in ({"stored": (2.5, None, 7.577)}, {"stored": (None, None, 7.5)},
                        {"basis": "Yahoo"}, {"stored": (0, None, 7.5), "raw": (0, 2, 3)}):
            args = {"stored": (2.5, None, 7.5), "split": (("2026-10-01", 2),)} | changes
            self.assertIsNone(review(*sample(**args))[0])

    def test_distinct_annual_filings_can_bracket_but_not_cross_changed_terms_or_standard(self):
        d, f = sample()
        for tag in f["facts"]["us-gaap"].values():
            for i, row in enumerate(next(iter(tag["units"].values()))):
                row["accn"], row["filed"] = f"0000000777-{24+i}-000007", f"{2024+i}-02-10"
        self.assertEqual(review(d, f)[0]["annual"]["values"]["epsDiluted"][1], 10)
        cover = {"symbol": "ZZZ", "cik": "777", "accession": "0000000777-25-000007", "underlying": "ordinary",
                 "factor": 3, "end": "2024-12-31", "filed": "2025-02-10"}
        self.assertIsNone(review(d, f, {cover["accession"]: cover})[0])
        d["annual"]["financialBasis"] = [None, {"standard": "ifrs-full"}, None]
        self.assertIsNone(review(d, f)[0])

    def test_yahoo_factor_not_a_cover_canadian_ordinary_not_guessed_from_form(self):
        for ticker, issuer, acc, form in (
            ("TRP", 1232384, "0001232384-26-000015", "40-F"),
            ("CNQ", 1017413, "0001017413-26-000018", "40-F"),
            ("ENB", 895728, "0001193125-26-049810", "10-K")):
            with self.subTest(ticker=ticker):
                d, f = sample(key=ticker, cik=issuer, acc=acc, form=form, stored=(None,)*3,
                              factor=1, basis="Yahoo", split=(("2026-10-01", 2),))
                u, _ = review(d, f)
                self.assertEqual(u["annual"]["values"]["epsDiluted"], [.5, 1, 1.5])
                self.assertTrue(u["quality"]["revisions"][0]["filedEps"]["coverUrl"].endswith("R1.htm"))
                d["symbol"] = "NOT-THAT-SECURITY"
                self.assertIsNone(review(d, f)[0])

    def test_different_income_currency_ambiguous_edition_and_wrong_cik_stay_blank(self):
        d, f = sample()
        d["currency"] = "CAD"
        self.assertIsNone(review(d, f)[0])
        d["currency"] = "USD"
        d["annual"]["values"]["netIncome"][1] += 1
        self.assertIsNone(review(d, f)[0])
        d["annual"]["values"]["netIncome"][1] -= 1
        rows = f["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
        rows.append(rows[1] | {"val": 200})
        self.assertIsNone(review(d, f)[0])
        self.assertIsNone(eps.review(d, f, 778, {}, DAY)[0])

    def test_annual_only_wrong_currency_duration_filing_or_missing_fact_audit(self):
        d, f = sample()
        d["currency"] = "CAD"
        self.assertEqual(review(d, f)[1]["2024-12-31"], "filed-diluted-eps-different-currency-or-unit")
        d["currency"] = "USD"
        rows = f["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"]
        rows[1]["start"] = "2024-07-01"
        self.assertEqual(review(d, f)[1]["2024-12-31"], "filed-diluted-eps-not-full-year")
        rows[1].update(start="2024-01-01", form="6-K")
        self.assertEqual(review(d, f)[1]["2024-12-31"], "annual-length-eps-only-in-nonannual-filing")
        rows.pop(1)
        self.assertEqual(review(d, f)[1]["2024-12-31"], "no-filed-standard-diluted-eps-for-period")

    def test_prior_yahoo_tigo_uses_only_same_accession_official_security_proof(self):
        tigo = "0001628280-24-010449"
        for accession in (tigo, ACC):
            with self.subTest(accession=accession):
                d, f = sample(key="TIGO", cik=912958, acc=accession, filing="2024-03-12",
                              years=(2021, 2022, 2023), raw=(4.57, 1.27, -.48), stored=(None, 1.27, .48),
                              basis="Yahoo", factor=1)
                incomes = [590000000, 177000000, -82000000]
                d["annual"]["values"]["netIncome"] = incomes
                d["quality"]["issues"] = ["ifrs", "eps-yahoo-only"]
                facts = f["facts"].pop("us-gaap")
                for row, income in zip(facts["NetIncomeLoss"]["units"]["USD"], incomes, strict=True):
                    row["val"] = income
                f["facts"]["ifrs-full"] = {"DilutedEarningsLossPerShare": facts["EarningsPerShareDiluted"],
                                           "ProfitLossAttributableToOwnersOfParent": facts["NetIncomeLoss"]}
                ifrs = f["facts"]["ifrs-full"]
                ifrs["ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity"] = deepcopy(facts["NetIncomeLoss"])
                amounts = (4.57, 1.27, -.48)
                ifrs["AdjustedWeightedAverageShares"] = {"units": {"shares": [
                    dict(row, val=row["val"]/raw) for row, raw in zip(facts["NetIncomeLoss"]["units"]["USD"], amounts, strict=True)]}}
                updated, held = review(d, f)
                self.assertEqual(updated["annual"]["values"]["epsDiluted"],
                                 [4.57, 1.27, -.48] if accession == tigo else [None, 1.27, -.48])
                if accession == tigo:
                    proof = updated["annual"]["filedEps"][0]["epsDiluted"]
                    self.assertEqual(proof["overlapYears"], ["2022-12-31", "2023-12-31"])
                    self.assertEqual(proof["coverUrl"], updated["adrRatio"]["proof"])
                else:
                    self.assertEqual(held["2021-12-31"], "listed-security-cover-required")
                self.assertIsNone(review(updated, f)[0])

    def test_annual_fill_does_not_veto_the_next_quarter_eps_write(self):
        d, f = sample()
        prior, _ = review(d, f)
        out = deepcopy(prior)
        out["quarterly"] = {"end": ["2026-03-31"], "fy": [2026], "fq": [1], "src": ["sec"],
                            "values": {"netIncome": [700], "epsDiluted": [1.27], "epsBasic": [1.29]}}
        eps.protect(out, prior)
        self.assertEqual(out["quarterly"]["values"]["epsDiluted"], [1.27])

    def test_late_split_or_new_terms_do_not_resurrect_yesterdays_receipt(self):
        d, f = sample(split=(("2026-10-01", 2),), stored=(2.5, None, 7.5))
        prior, _ = review(d, f)
        for changes in ({"split": {"events": [["2026-08-01", 2], ["2026-10-01", 2]]}},
                        {"adrRatio": {"basis": "ADR", "epsFactor": 3}}):
            new = deepcopy(prior)
            new.update(changes)
            new["annual"]["values"]["epsDiluted"][1] = None
            eps.protect(new, prior)
            self.assertIsNone(new["annual"]["values"]["epsDiluted"][1])

    def test_publisher_keeps_previous_numeric_pe_when_gap_fill_lacks_fx_or_is_out_of_range(self):
        for currency, raw in (("CAD", (1, 2, 3)), ("USD", (1, 2, 100))):
            with self.subTest(currency=currency), TemporaryDirectory() as tmp:
                d, f = sample(raw=raw, stored=(5, 10, None))
                d["currency"] = currency
                for t in f["facts"]["us-gaap"].values():
                    unit, rows = t["units"].popitem()
                    t["units"][unit.replace("USD", currency)] = rows
                before = {"ZZZ": {"epsAnnual": 2, "epsTtm": 4, "annualPeriodEnd": "2025-12-31",
                                  "fiscalYear": 2025, "asOf": DAY}}
                q = {"ZZZ": {"priceDate": DAY, "price": 25}}
                def publish(doc, before=before, q=q, tmp=tmp):
                    items = deepcopy(before)
                    Path(tmp, "ZZZ.json").write_text(json.dumps(doc))
                    valuation.apply_newer_annuals(items, q, tmp, {"USD": 1})
                    return items["ZZZ"]
                control = publish(d)
                self.assertEqual(control["epsAnnual"], 2)
                filled, _ = review(d, f)
                self.assertEqual(publish(filled), control)
                self.assertEqual(filled["annual"]["values"]["epsDiluted"][-1], raw[-1]*5)

    def test_offline_zip_cli_reports_every_unfilled_end_and_second_pass(self):
        with TemporaryDirectory() as tmp:
            report = Path(tmp)
            (report/"financials").mkdir()
            (report/"fundamentals").mkdir()
            d, f = sample()
            (report/"financials/Z.json").write_text(json.dumps(d))
            missing = deepcopy(d) | {"symbol": "UNC"}
            (report/"financials/UNC.json").write_text(json.dumps(missing))
            (report/"fundamentals/us-market-progress.json").write_text(json.dumps({"tickerMap": {"ZZZ": 777,"UNC": 888}}))
            with zipfile.ZipFile(report/"facts.zip", "w") as archive:
                archive.writestr("CIK0000000777.json", json.dumps(f))
            cmd = [sys.executable, str(ROOT/"atlas/scripts/audit_foreign_eps.py"), "--archive", str(report/"facts.zip"),
                   "--report", tmp, "--as-of", DAY]
            p = subprocess.run(cmd, capture_output=True, check=True)
            summary = json.loads(p.stdout)
            self.assertTrue(summary["archiveUsed"])
            self.assertEqual(summary["secondPassChanges"], 0)
            self.assertEqual((summary["totals"]["annualMissingBefore"], summary["totals"]["annualMissingAfter"]), (2,1))
            entries = {e["symbol"]: e for e in summary["issuers"]}
            self.assertEqual(entries["UNC"]["annualEpsHoldsByEnd"], {"2024-12-31": "no-local-companyfacts-for-this-cik"})
            self.assertEqual(json.loads((report/"financials/Z.json").read_text()), d)
