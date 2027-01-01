"""Local EDGAR shapes, no network. Numeric fixtures are not a market replay."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import _test_paths  # noqa: F401
import build_financials as fin
import domestic_conflicts as d
from review_domestic_conflicts import run
from sec_client import FactsArchive

NOW = "2027-01-01"
ACC = "0001234567-23-000001"
OLD = "0001234567-24-000002"
END = "2022-12-31"


def period(ends, values, fq=None):
    return {"end": ends, "fy": [2022]*len(ends), "src": ["sec"]*len(ends), "values": values,
            **({"fq": fq} if fq else {})}


def document(net=-2086, sh=5256227, eps=-.40):
    return {"version": 1, "market": "US", "symbol": "TEST", "foreignReporter": False, "currency": "USD",
            "quality": {"revisions": []},
            "annual": period([END], {"netIncome": [net], "epsDiluted": [eps], "dilutedShares": [sh]}),
            "quarterly": period([], {})}


def payload():
    return {"cik": 1234567, "facts": {"us-gaap": {}}}


def filing(p, values, *, start="2022-01-01", end=END, acc=ACC, filed="2023-03-01", form="10-K", additional=None):
    facts = p["facts"]["us-gaap"]
    for tag, value in values.items():
        facts.setdefault(tag, {"units": {d.TAGS[tag]: []}})["units"][d.TAGS[tag]].append(
            {"start": start, "end": end, "filed": filed, "accn": acc, "form": form, "val": value, **(additional or {})})


def scale_facts(val, eps, shares, prior, later_extra=None):
    p = payload()
    filing(p, {d.NET: val, d.EPS: eps, d.SH: shares})
    filing(p, {d.NET: prior, **(later_extra or {})}, filed="2024-04-01", acc=OLD, form="10-K/A")
    return p


class Conflicts(unittest.TestCase):
    def test_scale_source_not_multiplication_and_million(self):
        for old, new, eps, sh in [(-2086,-2086000,-.40,5256227),(-48400,-47454000,-36.18,1311519),
                                  (-12406,-12406000,-.22,56413000), (20,20000000,2,10000000)]:
            with self.subTest(old=old):
                x = document(old,sh,eps)
                p = scale_facts(new,eps,sh,old)
                got = d.review(x,p,1234567,NOW)
                self.assertEqual((got[0]["old"],got[0]["new"],got[0]["accn"]),(old,new,ACC))
                self.assertEqual(x["annual"]["values"]["epsDiluted"],[eps])
                self.assertEqual(x["quality"]["revisions"][0]["filedShares"],sh)
                before = deepcopy(x)
                d.review(x,p,1234567,NOW)
                self.assertEqual(before,x)
                x["annual"]["values"]["netIncome"] = [old]
                fin.keep_filed_loss_signs(x, NOW, previous=before)
                self.assertEqual(x,before)

    def test_independently_supported_restated_value_or_different_income_basis_stays(self):
        for mod in ("restatement","preferred","dimension","foreign","cik","currency","other-period"):
            x = document()
            p = scale_facts(-2086000,-.40,5256227,-2086, {d.EPS: -.40, d.SH: 5256} if mod == "restatement" else {})
            if mod == "preferred":
                filing(p,{d.COMMON[0]:-1686000})
            if mod == "dimension":
                p['facts']['us-gaap'][d.NET]['units']['USD'][0]['segment'] = "Subsidiary"
            if mod == "other-period":
                p['facts']['us-gaap'][d.NET]['units']['USD'][0]['start'] = "2022-10-01"
            if mod == "foreign":
                x['foreignReporter'] = True
            if mod == "currency":
                x['currency'] = 'CAD'
            before = deepcopy(x)
            d.review(x,p,123 if mod == "cik" else 1234567,NOW)
            self.assertEqual(x,before,mod)

    def test_signed_filed_eps_preferred_claim_and_missing_proof(self):
        for mode in ("correct", "preferred", "no-filed-eps", "wrong-shares"):
            x = document(48600000,97200000,-.50)
            p = payload()
            vals = {d.NET:48600000,d.EPS:.50,d.SH:97200000, d.COMMON[0]:48600000}
            if mode == "preferred":
                vals[d.EPS],vals[d.COMMON[0]] = -.50,-48600000
            if mode == "no-filed-eps":
                del vals[d.EPS]
            if mode == "wrong-shares":
                vals[d.SH] *= 100
            filing(p,vals)
            d.review(x,p,1234567,NOW)
            self.assertEqual(x["annual"]["values"]["epsDiluted"],[.5 if mode == "correct" else -.5], mode)

    def test_matching_income_and_shares_do_not_override_split_or_new_receipt(self):
        x = document(48600000,97200000,-.50)
        p = payload()
        filing(p,{d.NET:48600000,d.EPS:.50,d.SH:97200000})
        d.review(x,p,1234567,NOW)
        for field, val in [('split',{'events':[['2026-01-01',.1]]}), ('epsClass',[{'epsDiluted':{'accession':OLD}}])]:
            y = deepcopy(x)
            y["annual"]["values"]["epsDiluted"] = [-.5]
            (y if field=='split' else y["annual"])[field] = val
            d.protect(y,x)
            self.assertEqual(y["annual"]["values"]["epsDiluted"],[-.5],field)

    def test_q4_receipts_are_per_field_and_require_filed_operands(self):
        for mode in ("derived", "no-packet", "not-equal", "filed-q4", "filed-8k", "receipt", "only-other-field", "legacy-receipt", "duplicate-quarter"):
            x = document()
            x["annual"]["values"].update(epsDiluted=[8])
            ends = ["2022-03-31","2022-06-30","2022-09-30",END]
            vals = {"netIncome":[20]*4,"dilutedShares":[10]*4,"epsBasic":[1,1,1,2],"epsDiluted":[1,1,1,5]}
            x["quarterly"] = b = period(ends,vals, [1,2,3,4])
            b.update(derived=[None,None,None,1],epsQuality=[None,None,None,{"epsDiluted":"Y","epsBasic":"A"}])
            x["secQ4EpsFacts"] = {END:{"epsBasic":{"value":2}}}
            p = payload()
            filing(p,{d.EPS:8})
            for i,(start,end) in enumerate(zip(["2022-01-01","2022-04-01","2022-07-01"],ends[:3],strict=True)):
                filing(p,{d.EPS:1},start=start,end=end,form="10-Q", filed=str(date.fromisoformat(end)+timedelta(days=45)),
                       acc=f"0001234567-22-00000{i}")
            if mode == "not-equal":
                b['values']['epsDiluted'][-1] = 57.35
            if mode in ("filed-q4","filed-8k"):
                filing(p,{d.EPS:5},start="2022-10-01",form="8-K" if mode == "filed-8k" else "10-K")
            if mode == "only-other-field":
                x["q4EpsSources"] = {END:{"reported":{"epsBasic":2}}}
            if mode == "legacy-receipt":
                x["q4EpsSources"] = {END:{"accession":ACC}}
            if mode == "receipt":
                x["secQ4EpsFacts"][END]["epsDiluted"] = {"value":5}
            if mode == "duplicate-quarter":
                b["fq"][1] = 1
            out = d.review(x,p if mode != "no-packet" else None,1234567,NOW)
            self.assertEqual(b["values"]["epsBasic"][-1],2)
            self.assertEqual(b["values"]["epsDiluted"][-1],None if mode in ('derived','only-other-field') else 57.35 if mode=='not-equal' else 5)
            if mode == "derived":
                self.assertEqual(next(r for r in out if r.get("kind"))['accn'],ACC)
                self.assertEqual(len(x["quality"]["revisions"][-1]["operands"]),4)
                from fill_us_q4_eps import cells
                self.assertIn(END,[r['end'] for r in cells(x)])

    def test_scale_on_other_line_requires_two_other_explicit_cofiled_totals(self):
        for reported in (1000000, 999000):  # same magnitude alone cannot prove a correction
            x = document()
            x["annual"]["values"].update(revenue=[1000],grossProfit=[400000],costOfRevenue=[600000])
            p = payload()
            filing(p,{"Revenues":reported,"GrossProfit":400000,"CostOfRevenue":600000})
            filing(p,{"Revenues":1000},acc=OLD,filed="2024-01-01")
            d.review(x,p,1234567,NOW)
            self.assertEqual(x["annual"]["values"]["revenue"],[1000000 if reported==1000000 else 1000])
            self.assertEqual(x["annual"]["values"]["grossProfit"],[400000])

    def test_first_unproven_restating_proposal_keeps_published_year_and_quarters(self):
        import seed_financials_sec as sec
        from test_sec_restatements import fixture, original_only, NOW as instant
        raw = fixture("synthetic-quarterly.json")
        original = sec.extract_periods(original_only(raw))
        original.skip = None
        previous, _ = sec.merge_into_document(None, original, "TEST", instant)
        for tag, val in raw["facts"]["us-gaap"].items():
            for facts in val["units"].values():
                for r in facts:
                    r["accn"] = {"original-2023":ACC, "restated-2024":OLD}.get(r["accn"],r["accn"])
                    if (r.get("start"),r["end"],r["accn"],tag) == ("2023-01-01","2023-12-31",OLD,d.NET):
                        r["val"] = .4  # Other columns in this accession do not support this.
        original_bytes = deepcopy(raw)
        result = sec.extract_periods(raw,prefer_latest_filing=True,current=previous)
        annual = result.annual[-1]
        self.assertEqual((annual["values"]["revenue"],annual["values"]["netIncome"]), (2000,400))
        self.assertEqual([q["values"]["netIncome"] for q in result.quarterly],previous["quarterly"]["values"]["netIncome"])
        receipt = next(r for r in result.restatement_revisions if r["period"]=="annual" and r["field"]=="netIncome")
        self.assertEqual((receipt["kind"],receipt["old"],receipt["new"],receipt["proposed"],receipt["accn"]),
                         ("basis-unrestated",400,400,.4,OLD))
        self.assertEqual(original_bytes,raw)

    def test_new_sign_with_independent_common_earnings_can_be_accepted(self):
        # Negative parent NI alone cannot substantiate a negative EPS.
        row = {"netIncome":200,"dilutedShares":100,"epsDiluted":-2}
        vals = {d.NET:200,d.SH:100,d.EPS:-2,d.COMMON[0]:-200}
        self.assertTrue(d.proposed_is_supported(vals,"epsDiluted",-2,row))
        vals.pop(d.COMMON[0])
        self.assertFalse(d.proposed_is_supported(vals,"epsDiluted",-2,row))

    def test_a_cent_of_subtraction_rounding_is_no_conflict(self):
        for diluted, basic, conflict in [(1.24, 1.23, False), (.06, .05, False), (.22, .20, False), (5.14, 5.0, False),
                                         (.37, .07, True), (1.82, 1.67, True), (1.0, 1.1, False), (-.2, -.3, False),
                                         (None, 1, False)]:
            self.assertEqual(d.dilution_conflict(diluted, basic), conflict, (diluted, basic))

    def test_an_original_that_entered_its_loss_as_a_gain_is_not_restored(self):
        # PROF 2025: net loss, but EPS and the common numerator were both tagged positive.
        row = {"netIncome": -200, "dilutedShares": 100, "epsDiluted": -2, "epsBasic": -2}
        slip = ("2022-01-01", "2023-02-01", OLD, "10-K", {d.NET: -200, d.SH: 100, d.EPS: 2, d.COMMON[0]: 200})
        self.assertIsNone(d.check_filed(row, "epsDiluted", slip, [slip]))
        # QUIT 2012Q3: later filings turned both profit and EPS around; shares are not repeated there.
        row = {"netIncome": -200, "dilutedShares": 100, "epsDiluted": 2, "epsBasic": 2}
        first = ("2022-01-01", "2023-02-01", OLD, "10-K", {d.NET: 200, d.SH: 100, d.EPS: 2})
        later = ("2022-01-01", "2024-02-01", ACC, "10-K", {d.NET: -200, d.BOTH: -2})
        self.assertIsNone(d.check_filed(row, "netIncome", first, [first, later]))
        later[-1][d.BOTH] = 2                                   # profit alone turned negative: a slip of the later one
        self.assertEqual(d.check_filed(row, "netIncome", first, [first, later])[0], 200)

    def test_repair_does_not_reinsert_bad_q4_after_extraction(self):
        from test_repair_q4_eps import stored_document
        for is_foreign in (False, True):
            x = stored_document()
            x["foreignReporter"] = is_foreign
            x["quarterly"]["values"]["epsBasic"][-1] = .15
            fin.repair_q4_document(x)
            self.assertEqual(x["quarterly"]["values"]["epsBasic"][-1], .15)
            self.assertEqual(x["quarterly"]["values"]["epsDiluted"][-1], .21 if is_foreign else None)

    def test_real_cli_path_bulk_dryrun_etag_and_no_network(self):
        with TemporaryDirectory() as root, patch("urllib.request.urlopen",side_effect=AssertionError("network")):
            dest = Path(root)
            file = dest / "TEST.json"
            untouched = json.dumps(document()).encode()
            file.write_bytes(untouched)
            with ZipFile(dest / "facts.zip","w") as z:
                z.writestr("CIK0001234567.json",json.dumps(scale_facts(-2086000,-.4,5256227,-2086)))
            archive = FactsArchive(dest/"facts.zip")
            self.addCleanup(archive.members.close)
            args = {"archive":archive,"mapping":{"TEST":1234567},"day":NOW}
            self.assertEqual(run(dest,**args).get("changedFiles"),1)
            self.assertEqual(file.read_bytes(),untouched)
            self.assertEqual(run(dest,apply=True,**args).get("changedFiles"),1)
            updated = file.read_bytes()
            self.assertFalse(run(dest,apply=True,**args).get("changedFiles"))
            self.assertEqual(file.read_bytes(),updated)
