"""End-to-end fixture replay of the same gate used after each statement import."""
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zipfile

import _test_paths  # noqa: F401
import build_financials as fin
import build_financials_tw_finmind as fm
from fill_us_class_eps import issuer_sics
import filing_gross_profit as gp
import review_gross_profit as gate


DAY = "2026-12-26"
A, B = "0001213900-26-044078", "0001213900-26-044671"
END = "2025-12-31"


def doc(symbol="HCTI", vals=(13891000, 12001000, 1235000000), end=END, kind="annual", market="US"):
    return {"version": 1, "symbol": symbol, "market": market, "currency": "TWD" if market == "TW" else "USD",
            kind: {"end": [end], "src": ["finmind" if market == "TW" else "sec"],
                   "values": dict(zip(gp.FIELDS, ([v] for v in vals), strict=True))}}


def fact(v, acc=A, start="2025-01-01", end=END, **kw):
    return {"start": start, "end": end, "form": "10-K", "filed": "2026-04-18", "accn": acc, "val": v, **kw}


def payload(cik, **values):
    return {"cik": cik, "facts": {"us-gaap": {tag: {"units": {"USD": vs}} for tag, vs in values.items()}}}


def apply(d, raw=None, industry="", cik=1839285, archive=None, pages=None, sic=None):
    return gate.review(d, industry, cik, archive or Mock(company_facts=lambda _: raw), pages or {}, DAY, sic)


class TestGrossProfit(unittest.TestCase):
    def test_hcti_actual_filed_amounts_correct_only_gross_audit_idempotent(self):
        d = doc()
        source = payload(1839285, Revenues=[fact(13891000)], CostOfRevenue=[fact(12001000)], GrossProfit=[fact(1235000000)])
        events, changed = apply(d, source)
        self.assertTrue(changed)
        self.assertEqual(events[0]["category"], "gross")
        self.assertEqual(d["annual"]["values"]["grossProfit"], [1890000])
        rev = d["quality"]["revisions"][0]
        self.assertEqual((rev["old"], rev["new"]), (1235000000, 1890000))
        self.assertIn(A, rev["source"])
        before = deepcopy(d)
        self.assertFalse(apply(d, source)[1])
        self.assertEqual(d, before)

    def test_sclx_uses_face_cost_not_contra_sales_footnote(self):
        acc = "0001193125-26-151455"
        d = doc("SCLX", (30253000, 10599000, 125800000))
        raw = payload(1820190, Revenues=[fact(30253000, acc)], CostOfRevenue=[fact(10599000, acc)],
                      CostOfGoodsAndServicesSold=[fact(96262000, acc)], GrossProfit=[fact(125800000, acc)])
        self.assertEqual(apply(d, raw, cik=1820190)[0][0]["after"], 19654000)
        self.assertEqual(d["annual"]["values"]["costOfRevenue"], [10599000])

    def test_uuu_partial_revenue_preserves_filed_gross_and_requires_proved_total(self):
        a, y, start = "0001144204-12-036899", "2012-03-31", "2011-04-01"
        def f(v):
            return [fact(v, a, start, y)]
        raw = payload(102109, SalesRevenueGoodsNet=f(13304602), InvestmentIncomeNonoperating=f(56182), GrossProfit=f(3511198))
        d = doc("UUU", (56182, None, 3511198), y)
        self.assertEqual(apply(d, raw, cik=None)[0][0]["category"], "revenue")
        self.assertEqual(d["annual"]["values"], {"revenue": [13304602], "costOfRevenue": [None], "grossProfit": [3511198]})
        del raw["facts"]["us-gaap"]["SalesRevenueGoodsNet"]
        d = doc("UUU", (56182, None, 3511198), y)
        self.assertEqual(apply(d, raw, cik=None)[0][0]["category"], "revenue-unverified")
        self.assertEqual(d["annual"]["values"]["grossProfit"], [3511198])

    def test_mislabeled_segment_and_total_in_one_period_need_independent_agreement(self):
        d = doc("SAMPLE", (9, 60, 40))
        raw = payload(123, Revenues=[fact(9)], RevenueFromRelatedParties=[fact(9)], GrossProfit=[fact(40)],
                      CostOfGoodsAndServicesSold=[fact(60)], RevenueFromContractWithCustomerExcludingAssessedTax=[fact(100)])
        self.assertEqual(apply(d, raw, cik=123)[0][0]["after"], 100)
        self.assertEqual(d["annual"]["values"]["grossProfit"], [40])
        del raw["facts"]["us-gaap"]["CostOfGoodsAndServicesSold"]
        d = doc("SAMPLE", (9, 60, 40))
        self.assertEqual(apply(d, raw, cik=123)[0][0]["category"], "revenue-unverified")

    def test_never_mix_other_dates_currency_accession_taxonomy_dimensions_or_issuers(self):
        for why in ("end", "start", "currency", "accession", "taxonomy", "axis", "issuer", "form", "collision"):
            with self.subTest(why=why):
                d = doc()
                cf = fact(12001000)
                if why in ("end", "start"):
                    cf[why] = "2025-11-30" if why == "end" else "2025-07-01"
                if why == "accession":
                    cf["accn"] = B
                if why == "axis":
                    cf["segment"] = "International"
                if why == "form":
                    cf["form"] = "8-K"
                raw = payload(10 if why == "issuer" else 1839285, Revenues=[fact(13891000)], CostOfRevenue=[cf],
                              GrossProfit=[fact(1235000000)])
                node = raw["facts"]["us-gaap"]["CostOfRevenue"]
                if why == "currency":
                    node["units"]["EUR"] = node["units"].pop("USD")
                if why == "taxonomy":
                    raw["facts"]["ifrs-full"] = {"CostOfRevenue": raw["facts"]["us-gaap"].pop("CostOfRevenue")}
                if why == "collision":
                    node["units"]["USD"].append(fact(10100))
                e, _ = apply(d, raw)
                self.assertEqual(e[0]["category"], "unverified")
                self.assertIsNone(d["annual"]["values"]["grossProfit"][0])
                before = deepcopy(d)
                self.assertFalse(apply(d, raw)[1])
                self.assertEqual(before, d)
                # Even a rebuilt section that dropped the marker cannot revive the fallback.
                del d["annual"]["grossReview"]
                self.assertTrue(apply(d, raw)[1])
                self.assertEqual(before, d)

    def test_review_revisits_old_holds_after_an_archive_becomes_available(self):
        d = doc()
        apply(d, None)
        rev = d["quality"]["revisions"]
        self.assertEqual(len(rev), 1)
        raw = payload(1839285, Revenues=[fact(13891000)], CostOfRevenue=[fact(12001000)], GrossProfit=[fact(1235000000)])
        self.assertEqual(apply(d, raw)[0][0]["after"], 1890000)
        self.assertNotIn("grossReview", d["annual"])
        self.assertEqual(len(rev), 2)

    def test_verified_filing_replaces_vendor_field_source_and_preserves_other_cells(self):
        d = doc()
        d["annual"]["src"] = ["yahoo"]
        d["annual"]["fieldSrc"] = [{"revenue": "sec", "grossProfit": "yahoo"}]
        raw = payload(1839285, Revenues=[fact(13891000)], CostOfRevenue=[fact(12001000)], GrossProfit=[fact(1235000000)])
        apply(d,raw)
        self.assertEqual(d["annual"]["fieldSrc"], [{"revenue": "sec", "grossProfit": "sec"}])
        self.assertEqual(d["annual"]["src"], ["yahoo"])
        self.assertFalse(apply(d,raw)[1])

    def test_taiwan_financial_formats_ordinary_no_gross_or_fallback(self):
        for symbol in ("6005.TW", "2855.TW", "6016.TWO"):
            with self.subTest(symbol=symbol):
                d = doc(symbol, (70, 20, 50), market="TW")
                self.assertEqual(apply(d, industry="證券業")[0][0]["category"], "format")
                self.assertIsNone(d["annual"]["values"]["grossProfit"][0])
                self.assertTrue(d["grossProfitNotApplicable"])
                before = deepcopy(d)
                self.assertFalse(apply(d, industry="證券業")[1])
                self.assertEqual(before, d)
        for wrong in ("手續費淨收益", "毛利率", "部門毛利"):
            self.assertFalse(any(k == "grossProfit" for k, _ in fm.hits_of("pl", "GrossProfit", wrong)))
        self.assertIn(("grossProfit", 0), fm.hits_of("pl", "GrossProfit", "營業毛利(毛損)"))
        self.assertTrue(gate.noncommercial("Investment Bankers/Brokers/Service", "US", "6211"))
        self.assertFalse(gate.noncommercial("Investment Bankers/Brokers/Service", "US", "6231"))
        # Nasdaq includes many actual insurance agencies in Specialty Insurers.
        self.assertFalse(gate.noncommercial("Specialty Insurers", "US", None))
        self.assertFalse(gate.noncommercial("Specialty Insurers", "US", "6411"))
        self.assertTrue(gate.noncommercial("Specialty Insurers", "US", "6361"))
        for cik in ("913760", "1954269", "1997464"):
            self.assertTrue(gate.noncommercial("Investment Bankers/Brokers/Service", "US", "6200", cik=cik))
            self.assertTrue(gate.BROKER_FILING[cik].startswith("https://www.sec.gov/Archives/edgar/data/"))
        self.assertFalse(gate.noncommercial("Investment Bankers/Brokers/Service", "US", "6200", cik="1674310"))  # an exchange
        self.assertFalse(gate.noncommercial("Investment Bankers/Brokers/Service", "US", "6221"))  # not alone proof of securities brokerage

    def test_insurance_agency_with_filed_gross_is_not_an_insurer(self):
        pages = {"2025Q4:otc": {"5878": {"revenue": [213, "營業收入"], "costOfRevenue": [111, "營業成本"],
                                        "grossProfit": [102, "營業毛利"], "netIncome": [12, "淨利"]}}}
        fmt = gate.mops_formats(pages)
        self.assertEqual(fmt, {"5878.TWO": "commercial"})
        self.assertFalse(gate.noncommercial("金融保險業", "TW", tw_format=fmt["5878.TWO"]))
        self.assertFalse(gate.noncommercial("金融保險業", "TW"))
        self.assertTrue(gate.noncommercial("金融保險業", "TW", tw_format="financial"))

    def test_actual_fhc_and_insurance_mops_shapes_without_pretax_include_ordinary_gross(self):
        from backfill_financials_tw_mops import statement_format
        from build_fundamentals_tw import decode, mops_company_tables, normalise
        import gzip
        from pathlib import Path
        # The actual TWSE table, not an inference from the ticker or a finance name.
        src = Path(__file__).parent / "fixtures/mops/t163sb04_2016Q4_sii.html.gz"
        original = {}
        for header, rows in mops_company_tables(decode(gzip.decompress(src.read_bytes())), 0)[0]:
            column = next(i for i, k in enumerate(header) if normalise(k) == "公司代號")
            for row in rows:
                if len(row) > column:
                    original[row[column]] = (header, statement_format(header))
        self.assertIn("淨收益", original["2885"][0])
        self.assertEqual(original["2851"][1], "保險業")
        # Actual 2026Q2 MOPS-cache column layouts: holding companies have no
        # parsed pretax line, and insurance company parsed cells have no revenue.
        insurance = {"operatingIncome": [7266550, "營業利益(損失)"], "nonOperating": [23780, "營業外收入及支出"],
                     "taxProvision": [961481, "所得稅費用(利益)"], "netIncome": [6328849, "本期淨利(淨損)"]}
        fhc = {"revenue": [101599775, "淨收益"], "netIncome": [36572168, "淨利(淨損)歸屬於母公司業主"]}
        fmts = gate.mops_formats({"2026Q2:sii": {"2885": fhc, "2851": insurance, "0000": {"netIncome": [2,"淨利"]}}})
        self.assertEqual(fmts, {"2885.TW": "financial", "2851.TW": "financial"})
        for sym, fmt in fmts.items():
            d = doc(sym, (70, 20, 50), market="TW")
            self.assertEqual(gate.review(d, "金融保險業", None, None, {}, DAY, tw_format=fmt)[0][0]["category"], "format")
            self.assertIsNone(d["annual"]["values"]["grossProfit"][0])
        self.assertFalse(gate.noncommercial("貿易百貨業", "TW", tw_format=fmts["2851.TW"]))

    def test_2905_not_a_confirmed_singlescope_gross_and_mops_ytd_does_not_resolve_q2(self):
        d = doc("2905.TW", (46343539000, 46856260000, 65330174000), "2025-06-30", "quarterly", "TW")
        e, _ = apply(d, industry="貿易百貨業", pages={"2025Q2:sii": {"2905": {"revenue": [90000000, "營業收入"]}}})
        self.assertEqual(e[0]["category"], "unverified")
        self.assertNotIn("grossProfitNotApplicable", d)
        self.assertIsNone(d["quarterly"]["values"]["grossProfit"][0])

    def test_negative_cost_kept_or_corrected_only_with_witness(self):
        raw = payload(1839285, Revenues=[fact(100)], CostOfRevenue=[fact(-10)], GrossProfit=[fact(110)])
        for cost, expected in ((-10, "keep"), (70, "cost")):
            d = doc(vals=(100, cost, 110))
            self.assertEqual(apply(d, raw)[0][0]["category"], expected)
            self.assertEqual(d["annual"]["values"]["grossProfit"], [110])
            self.assertEqual(d["annual"]["values"]["costOfRevenue"], [-10])
            after = deepcopy(d)
            self.assertFalse(apply(d, raw)[1])
            self.assertEqual(d, after)
        tw = doc("1453.TW", (1375000, -4032000, 5407000), "2024-12-31", market="TW")
        self.assertEqual(apply(tw)[0][0]["reason"], "reported-negative-cost-identity")
        tw["annual"]["fieldSrc"] = [{"costOfRevenue": "yahoo"}]
        self.assertEqual(apply(tw)[0][0]["category"], "unverified")
        normal = doc(vals=(100, 60, 40))
        baseline = deepcopy(normal)
        archive = Mock()
        self.assertFalse(apply(normal, archive=archive)[1])
        archive.company_facts.assert_not_called()
        self.assertEqual(normal, baseline)

    def test_mvis_filed_negative_total_and_separate_product_cost_both_present(self):
        for sales, cost, part_cost, gross in ((1295000, -33000, -281000, 1328000), (1219000, -1000, -10000, 1220000)):
            d = doc("MVIS", (sales, cost, gross))
            raw = payload(65770, Revenues=[fact(sales)], CostOfRevenue=[fact(cost)], CostOfGoodsSold=[fact(part_cost)],
                          GrossProfit=[fact(gross)])
            self.assertEqual(apply(d, raw, cik=65770)[0][0]["category"], "keep")
            before = deepcopy(d)
            self.assertFalse(gate.review(d, "", None, None, {}, DAY)[1])
            self.assertEqual(d, before)
            self.assertFalse(apply(d, None, cik=65770)[1])
            d["annual"]["values"]["revenue"][0] = sales-2
            self.assertTrue(gate.review(d, "", None, None, {}, DAY)[1])
            self.assertIsNone(d["annual"]["values"]["grossProfit"][0])

    def test_missing_bulk_keeps_proved_strict_match_not_mismatched_old_anchors(self):
        d = doc()
        raw = payload(1839285, Revenues=[fact(13891000)], CostOfRevenue=[fact(12001000)], GrossProfit=[fact(1235000000)])
        apply(d, raw)
        # The importer re-offers the very same bad tag on a day without the bulk archive.
        d["annual"]["values"]["grossProfit"][0] = 1235000000
        gate.review(d, "", None, None, {}, DAY)
        self.assertEqual(d["annual"]["values"]["grossProfit"], [1890000])
        self.assertEqual(len(d["quality"]["revisions"]), 1)
        d["annual"]["values"]["grossProfit"][0] = 1235000000
        d["annual"]["values"]["costOfRevenue"][0] = 999
        gate.review(d, "", None, None, {}, DAY)
        self.assertIsNone(d["annual"]["values"]["grossProfit"][0])

    def test_foreign_quarantine_overrides_previous_proof_until_source_releases_field(self):
        d = doc()
        apply(d, None)
        d["quality"]["revisions"].append({"kind": "foreign-filing-basis", "period": "annual", "end": END,
            "field": "grossProfit", "old": 1235000000, "new": None, "why": "annual-perimeter-changed-no-comparable-quarter"})
        raw = payload(1839285, Revenues=[fact(13891000)], CostOfRevenue=[fact(12001000)], GrossProfit=[fact(1235000000)])
        self.assertEqual(apply(d, raw)[0][0]["category"], "foreign-held")
        self.assertIsNone(d["annual"]["values"]["grossProfit"][0])
        self.assertEqual(d["annual"]["grossReview"][0]["held"], ["grossProfit"])
        self.assertFalse(apply(d, raw)[1])
        d["quality"]["revisions"].append({"kind":"foreign-filing-basis", "period":"annual", "end":END,
            "field":"grossProfit", "old":None, "new":1890000})
        d["annual"]["values"]["grossProfit"][0] = 1890000
        apply(d, raw)
        self.assertNotIn("grossReview", d["annual"])

    def test_component_and_cost_cannot_be_used_to_overwrite_proven_filed_gross(self):
        raw = payload(123, Revenues=[fact(20)], InvestmentIncomeNonoperating=[fact(20)], GrossProfit=[fact(85)],
                      CostOfRevenue=[fact(15)])
        d=doc("PART", (20,15,85))
        self.assertEqual(apply(d,raw,cik=123)[0][0]["category"], "revenue-unverified")
        self.assertEqual(d["annual"]["values"]["grossProfit"],[85])

    def test_financial_format_missing_sources_preserve_confirmation_not_unknown_company(self):
        d = doc("S.EX", (70, 20, 50), market="TW")
        gate.review(d,"金融保險業",None,None,{},DAY,None,"financial")
        before = deepcopy(d)
        self.assertFalse(gate.review(d,"金融保險業",None,None,{},DAY,None,None)[1])
        self.assertEqual(before, d)
        d=doc("BROKER", (70,20,50))
        gate.review(d,"Investment Bankers/Brokers/Service",None,None,{},DAY,"6211")
        before=deepcopy(d)
        self.assertFalse(gate.review(d,"Investment Bankers/Brokers/Service",None,None,{},DAY,None)[1])
        self.assertEqual(before,d)
        other = doc("EXCHANGE", (70,20,50))
        self.assertFalse(gate.review(other,"Investment Bankers/Brokers/Service",None,None,{},DAY,None)[1])

    def test_protected_revisions_survive_ordinary_import(self):
        d = doc()
        apply(d, None)
        previous = d["quality"]["revisions"]
        annual = [{"end": END}]
        self.assertEqual(fin.merge_revisions(previous, [], annual, [], {}), previous)

    def test_cli_is_shared_postcondition_and_defaults_to_replay(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = root/"financials"
            files.mkdir()
            p = files/"2855.TW.json"
            d = doc("2855.TW", (60, 3, 110), market="TW")
            p.write_text(json.dumps(d))
            (root/"universe.json").write_text(json.dumps({"fields": ["symbol", "industry"], "markets": {
                "TW": {"rows": [["2855.TW", "證券業"]]}}}))
            args = ["--report", folder, "--market", "TW"]
            with patch("sys.stdout", new_callable=io.StringIO):
                gate.main(args)
                self.assertEqual(json.loads(p.read_text()), d)
                gate.main(args + ["--apply"])
                first = p.read_bytes()
                gate.main(args + ["--apply"])
                self.assertEqual(p.read_bytes(), first)
                self.assertIsNone(json.loads(first)["annual"]["values"]["grossProfit"][0])
                # One unreadable statement keeps its file and must not stop the companies after it.
                broken = files/"1101.TW.json"
                broken.write_text(json.dumps({**d, "symbol": "1101.TW", "annual": {**d["annual"], "values": None}}))
                kept = broken.read_bytes()
                p.write_text(json.dumps(d))
                gate.main(args + ["--apply"])
                self.assertEqual((broken.read_bytes(), p.read_bytes()), (kept, first))
        for flow, producer in (("financials", "refresh_financials_us_rotation.py"), ("fundamentals", "build_financials_tw_finmind.py")):
            text = (Path(__file__).resolve().parents[1]/f".github/workflows/{flow}.yml").read_text()
            self.assertLess(text.index(producer), text.index("review_gross_profit.py"))
            self.assertLess(text.index("review_gross_profit.py"), text.index(f"generated_branch.py publish {flow}"))
            self.assertIn("steps.gross_review.outcome", text)

    def test_reuse_sic_from_quarterly_dataset_without_looking_at_company_names(self):
        with TemporaryDirectory() as td:
            path = Path(td)/"q.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("sub.txt", "cik\tfiled\tform\tsic\n123\t20260502\t10-Q\t6211\n123\t20250210\t10-K\t1111\n"
                           "456\t20260630\t6-K\t6211\n")
            self.assertEqual(issuer_sics(path), {"123": ["20260502", "6211"], "456": ["20260630", "6211"]})


class SicBootstrapTest(unittest.TestCase):
    def test_latest_year_fills_one_archive_per_idle_run_without_reprocessing_eps(self):
        import fill_us_class_eps as step
        from datetime import datetime, timezone
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        names = step.quarters(now.date())
        store = step.empty_store()
        store["done"] = {n: {"on":"2026-11-01", "companies":123} for n in names}
        ask = []
        def fetch(url, _who, target, *_):
            ask.append(url.split("/")[-1])
            with zipfile.ZipFile(target,"w") as z:
                z.writestr("sub.txt", "cik\tfiled\tform\tsic\n123\t20260630\t6-K\t6211\n")
        with patch.object(step,"download",side_effect=fetch), patch.object(step.classes,"read_quarter") as eps:
            for expected in names[:4]:
                prior = len(ask)
                step.read_new_quarters(store, {}, "test", now, lambda:None)
                self.assertEqual(ask[prior:], [expected + ".zip"])
                self.assertEqual(store["done"][expected], {"on":"2026-11-01", "companies":123,"sicRead":True})
            step.read_new_quarters(store,{}, "test",now,lambda:None)
            self.assertEqual(len(ask),4)
            eps.assert_not_called()
        self.assertEqual(store["industrySic"],{"123":["20260630","6211"]})
