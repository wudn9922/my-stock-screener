"""First-file evidence, identity, bounded turn-taking and the real downstream readers."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build_growth
import build_valuation_us as val
import filing_only_seed as filing
import fill_us_sec_coverage as coverage
import sec_listing_directory as directory
from tests import test_filing_only_seed as fixture
from tests.test_fill_us_sec_coverage import FakeSec


class ShortFilingTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SeedTests()
        self.f.sample()
        del self.f.gaap["Revenues"]
        self.f.gaap["OperatingIncomeLoss"] = {"units": {"USD": [dict(self.f.fact, val=-38)]}}

    def build(self):
        f = self.f
        return filing.build("EXAM", f.cik, f.doc, f.facts, f.now, short_period=True)

    def test_one_filed_operating_period_does_not_invent_sales_eps_or_growth(self):
        doc = self.build()
        self.assertEqual(doc["quarterly"]["values"], {"netIncome": [-39], "operatingIncome": [-38]})
        self.assertEqual(doc["quarterly"]["filingAccession"], [self.f.acc])
        self.assertEqual(doc["annual"]["end"], [])
        self.assertIn("short-history", doc["quality"]["issues"])
        self.assertIsNone(build_growth.build_row("EXAM", doc, self.f.now.date()))
        with TemporaryDirectory() as out:
            (Path(out) / "EXAM.json").write_text(json.dumps(doc))
            items = {"EXAM": {"epsTtm": 4, "epsAnnual": 3, "asOf": "2026-08-31"}}
            val.apply_newer_annuals(items, {}, out)
            self.assertIsNone(items["EXAM"]["epsTtm"])
            self.assertIsNone(items["EXAM"]["epsAnnual"])
            self.assertFalse(val.apply_newer_annuals(items, {}, out))

    def test_other_issuer_currency_ytd_dimension_or_comparative_cannot_seed(self):
        f = self.f
        partial = deepcopy(f.gaap["OperatingIncomeLoss"]["units"]["USD"][0])
        for changes in ({"accn": "0000000001-26-000001"}, {"segment": "Subsidiary"},
                        {"start": "2026-01-01"}, {"end": "2025-06-30"}):
            with self.subTest(changes=changes):
                f.gaap["OperatingIncomeLoss"]["units"]["USD"] = [partial | changes]
                self.assertIsNone(self.build())
        f.gaap["OperatingIncomeLoss"]["units"]["USD"] = [partial]
        f.gaap["NetIncomeLoss"]["units"]["EUR"] = [dict(f.fact, val=-44)]
        self.assertIsNone(self.build())
        del f.gaap["NetIncomeLoss"]["units"]["EUR"]
        f.doc["tickers"] = ["OTHER"]
        self.assertIsNone(self.build())

    def test_preserve_receipt_next_date_once_and_refuse_conflicting_cik_or_overlap(self):
        old = self.build()
        new = deepcopy(old)
        new["quarterly"]["end"] = ["2026-09-30"]
        new["quarterly"]["filingAccession"] = ["0000123456-26-000003"]
        joined = filing.preserve_history(old, new)
        self.assertEqual(joined["quarterly"]["end"], ["2026-06-30", "2026-09-30"])
        self.assertEqual(filing.preserve_history(joined, new), joined)
        self.assertIsNone(filing.preserve_history(old, new | {"secFirstFilingCik": "0000000003"}))
        new["quarterly"]["end"] = ["2026-06-28"]
        self.assertIsNone(filing.preserve_history(old, new))

    def test_verified_full_seed_preserves_first_receipts_and_hands_back_to_regular_updates(self):
        old = self.build()
        fresh = deepcopy(old)
        fresh["_firstFilingPromotion"] = True
        fresh["quarterly"]["values"]["epsDiluted"] = [.25]
        upgraded = filing.preserve_history(old, fresh)
        self.assertNotIn("secFirstFilingCik", upgraded)
        self.assertNotIn("_firstFilingPromotion", upgraded)
        self.assertEqual(upgraded["quarterly"]["filingAccession"], [self.f.acc])
        self.assertEqual(upgraded["quarterly"]["values"]["epsDiluted"], [.25])
        fresh["quarterly"]["values"]["netIncome"] = [100]
        self.assertIsNone(filing.preserve_history(old, fresh))

    def test_other_first_filing_paths_bound_to_successor_and_short_history(self):
        f = self.f
        # The new short-history guard also covers the previously supported total-pair route.
        f.gaap["Revenues"] = {"units": {"USD": [dict(f.fact, val=100)]}}
        seeded = filing.build("EXAM", f.cik, f.doc, f.facts, f.now)
        self.assertEqual(seeded["secFirstFilingCik"], f.cik)
        self.assertIsNone(filing.preserve_history(seeded, seeded | {"secFirstFilingAfter": "2026-05-01"}))
        self.assertIsNone(filing.preserve_history(seeded | {"secFirstFilingAfter": "2025-01-01"}, seeded))
        rec = {"epsTtm": 5, "epsAnnual": 4}
        self.assertTrue(val.guard_first_filing_pe(rec, seeded | {"foreignReporter": True}, "2026-12-31"))
        self.assertEqual(rec, {"epsTtm": None, "epsAnnual": None})

    def test_post_merger_loss_is_available_on_first_pass_not_second(self):
        f = self.f
        recent = f.doc["filings"]["recent"]
        recent["items"] = [""]
        for k, v in {"accessionNumber": "0000123456-26-000010", "form": "8-K",
                     "filingDate": "2026-03-20", "reportDate": "2026-03-19",
                     "items": "2.01,5.06", "fileNumber": "001-04999"}.items():
            recent[k].append(v)
        client = FakeSec({"EXAM": self.info()})
        listing = {"name": "Example Corp.", "bars": 60, "cap": 123}
        def run(**kwargs):
            return coverage.check_listing("EXAM", f.cik, listing, client, f.now, None, **kwargs)
        initial, reason, _ = run()
        self.assertEqual(reason, "written")
        self.assertEqual(initial["secFirstFilingAfter"], "2026-03-20")
        self.assertEqual(initial["quarterly"]["values"], {"netIncome": [-39], "operatingIncome": [-38]})
        rechecked, _, _ = run(managed_cik=f.cik, managed_after="2026-03-20")
        self.assertEqual(rechecked, initial)
        self.assertEqual(run(managed_cik=f.cik, managed_after="2025-01-01")[1], "successor-unverified")

    def test_full_period_annuals_and_ordinary_company_are_unaffected(self):
        d = self.build()
        r = {"epsTtm": 2, "epsAnnual": 1}
        self.assertFalse(val.guard_first_filing_pe(r, {}, "2026-12-31"))
        d["annual"] = {"end": ["2025-12-31"], "fy": [2025], "src": ["sec"], "values": {"epsDiluted": [1]}}
        d["quarterly"] = {"end": ["2026-03-31","2026-06-30","2026-09-30","2026-12-31"], "fy": [2026]*4,
                          "fq": [1,2,3,4], "src":["sec"]*4, "values":{"epsDiluted":[.4,.4,.5,.7]}}
        self.assertFalse(val.guard_first_filing_pe(r,d,"2026-12-31"))
        self.assertEqual(r, {"epsTtm":2,"epsAnnual":1})
        self.assertFalse(val.guard_first_filing_pe(r, d | {"foreignReporter": True}, "2026-12-31"))
        d["quarterly"]["fq"] = [1,2,2,4]
        self.assertTrue(val.guard_first_filing_pe(r,d,"2026-12-31"))
        self.assertEqual(r, {"epsTtm":None, "epsAnnual":1})

    def test_cap_exhausted_no_cik_bank_classified_and_not_requested_daily(self):
        with TemporaryDirectory() as temp:
            p = Path(temp); state={}; ix={"items":{}}
            client=FakeSec({"ONE":self.info()})
            listed={"ONE":{"name":"Example","cap":9e9,"bars":252},
                    "NBN":{"name":"Northeast Bank","cap":100,"bars":252}}
            run = lambda: coverage.run_files(p, ix, state, listed, self.f.now, client, lambda:0, max_checks=0)
            self.assertEqual(run()["held"],{"bank-reports":1})
            self.assertEqual(state["files"]["NBN"]["outcome"],"bank-reports")
            self.assertEqual(run()["held"],{})
            self.assertFalse(client.calls)
            self.assertIsNone(directory.bank_reason("NBN","Unrelated issuer"))

    def info(self):
        return self.f.cik, self.f.doc, self.f.facts

    def test_db_name_requires_ticker_and_same_cik_not_merely_similar(self):
        f=self.f
        listing={"name":"D/B/A Compass Diversified Holdings","bars":100}
        f.doc.update(name="Compass Diversified Holdings",tickers=["EXAM"])
        self.assertIsNone(coverage.screen(f.doc, f.cik, "EXAM", listing, f.now.date()))
        f.doc["tickers"]=["FORMER"]
        self.assertEqual(coverage.screen(f.doc, f.cik, "EXAM", listing, f.now.date()),"issuer-unverified")

    def test_reused_directory_preserves_unique_issuer_fact_capture(self):
        client = object.__new__(coverage.SecClient)
        with patch.dict("os.environ", {"ATLAS_BASIS_FACTS_DIR": "/test-only"}):
            client.bind_basis_symbols({"A": "0000000001", "A-B": "0000000001", "UNIQUE": "0000000002"})
        self.assertEqual(client.basis_symbols, {"0000000001": None, "0000000002": "UNIQUE"})

    def test_immutable_backfill_receipts_even_when_current_directory_changes(self):
        with TemporaryDirectory() as temp:
            root=Path(temp); (root/"fundamentals").mkdir()
            dest=root/"fundamentals/us-market-progress.json"; observed=root/"tickers.json"
            raw=[{"ticker":"T"+str(i),"cik_str":i+11} for i in range(5100)]
            raw += [{"ticker":"AMB","cik_str":4},{"ticker":"AMB","cik_str":8}]
            observed.write_text(json.dumps(raw))
            original={"tickerMap":{"OLD":"0000000001"},"issuers":{"old":{"cik":"0000000001"}},
                      "snapshotAt":"2026-10-15","pendingIndexSymbols":["OLD"]}
            dest.write_text(json.dumps(original))
            self.assertTrue(directory.update_progress(root, observed, self.f.now))
            saved=json.loads(dest.read_bytes())
            self.assertEqual(saved["issuers"],original["issuers"])
            self.assertEqual(saved["pendingIndexSymbols"],["OLD"])
            self.assertNotIn("AMB",saved["tickerMap"])
            self.assertEqual(saved["tickerMap"]["T0"],"0000000011")
            contents=dest.read_bytes()
            self.assertFalse(directory.update_progress(root,observed,self.f.now))
            observed.write_text(json.dumps(raw[:7]))
            self.assertFalse(directory.update_progress(root,observed,self.f.now))
            self.assertEqual(dest.read_bytes(),contents)

    def test_royalty_trust_not_any_reit_or_recycled_ticker(self):
        f = self.f
        key,listing="EXAM",{"name":"Abcd Royalty Trust"}
        sub=f.doc|{"name":listing["name"],"sic":"6792"}
        self.assertEqual(coverage.screen(sub,f.cik,key,listing,f.now.date()),"royalty-trust")
        self.assertIsNone(coverage.screen(sub|{"sic":"6798"},f.cik,key,listing,f.now.date()))
        self.assertNotEqual(coverage.screen(sub|{"tickers":["OLD"]},f.cik,key,listing,f.now.date()),"royalty-trust")
