"""Local-only receipts. No external prices or filings are requested, even in CI."""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import _test_paths  # noqa: F401
import build_financials as fin
import build_financials_tw_finmind as fm
import build_growth as growth
import build_statement_gaps as gaps
import recent_revenue_faces as faces
import sec_class_eps as share_classes
import recent_quarter_revenue as rev
import recent_tw_insurance as tw
import refresh_recent_revenue as cli
import tw_annual_reconciliation as comparison
from test_tw_annual_reconciliation import page

END = "2026-09-30"
ACC = "0000000001-26-000001"
ENDS = ["2026-03-31", "2026-06-30", END]


def doc(symbol="TEST", market="US", ends=None, revenue=None, income=None):
    ends = ends or ENDS
    return {"market": market, "currency": "USD" if market == "US" else "TWD", "symbol": symbol,
            "quality": {"revisions": [], "issues": []},
            "quarterly": {"end": list(ends), "fy": [2026]*len(ends), "fq": list(range(1, len(ends)+1)),
                          "values": {"netIncome": income if income is not None else [1, 2, 3],
                                     "revenue": revenue if revenue is not None else [10, 20, None]}}}


def fact(tag, value, *, start="2026-07-01", end=END, acc=ACC, unit="USD", **extra):
    return tag, unit, {"start": start, "end": end, "val": value, "accn": acc,
                       "filed": "2026-11-12", "form": "10-Q", **extra}


def payload(*records, cik=1):
    result = {"cik": cik, "facts": {"us-gaap": {}}}
    for tag, unit, row in records:
        result["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)
    return result


def value(d):
    return d["quarterly"]["values"]["revenue"][-1]


class RecentRevenue(unittest.TestCase):
    def test_exact_direct_quarter_and_as_filed_zero_only(self):
        for val in (45, 0):
            d = doc()
            original = deepcopy(d["quarterly"]["values"]["netIncome"])
            facts = payload(fact("Revenues", val), fact("NetIncomeLoss", 3))
            self.assertTrue(rev.apply(d, 1, facts)[0])
            self.assertEqual(value(d), val)
            self.assertEqual(d["quarterly"][rev.PROOF][-1]["accn"], ACC)
            self.assertEqual(d["quarterly"]["values"]["netIncome"], original)
            snapshot = deepcopy(d)
            self.assertFalse(rev.apply(d, 1, facts)[0])
            self.assertEqual(d, snapshot)

    def test_ambiguous_currency_wrong_issuer_disagreeing_revision_and_dimensions_do_not_fill(self):
        for records in (
            [fact("Revenues", 45, segment={"business":"one"}), fact("NetIncomeLoss", 3)],
            [fact("Revenues", 45), fact("NetIncomeLoss", 3), fact("Revenues", 45, unit="CAD")],
            [fact("Revenues", 45), fact("NetIncomeLoss", 3), fact("Revenues", 46, acc="0000000001-26-000002")],
            [fact("Revenues", 45), fact("NetIncomeLoss", -3)],
            [fact("Revenues", 45), fact("NetIncomeLoss", 3), fact("CostOfRevenue", 20), fact("GrossProfit", 24)],
            [fact("Revenues", 45), fact("NetIncomeLoss", 3), fact("SalesRevenueNet", 46)],
        ):
            d = doc()
            rev.apply(d, 1, payload(*records))
            self.assertIsNone(value(d))
        d = doc()
        self.assertFalse(rev.apply(d, 9, payload(fact("Revenues", 45), fact("NetIncomeLoss", 3)))[0])

    def test_revenue_from_a_note_does_not_become_a_statement_line(self):
        # VWAV 2025-12-31: the statement has no revenue, yet a note tags 10,000,000 as Revenues.
        def filled(revenue, operating, *more):
            d = doc(income=[1, 2, -6_935_915])
            rev.apply(d, 1, payload(fact("Revenues", revenue), fact("NetIncomeLoss", -6_935_915),
                                    fact("OperatingExpenses", 6_567_681), fact("OperatingIncomeLoss", operating), *more))
            return value(d), (d["quarterly"].get(rev.PENDING) or [None])[-1]
        self.assertEqual(filled(10_000_000, -6_567_681), (None, rev.CURRENT))
        self.assertEqual(filled(0, -6_567_681), (0, None))
        self.assertEqual(filled(450_000, -6_117_681), (450_000, None))
        # Costs shown apart from operating expenses can happen to equal revenue.
        self.assertEqual(filled(450_000, -6_567_681, fact("CostOfRevenue", 450_000)), (450_000, None))

    def test_later_comparative_is_not_an_original_quarter_but_can_contradict_it(self):
        for fc, form in (("2027-11-12", "10-Q"), ("2026-11-12", "10-K"), ("2026-11-12", "10-Q/A")):
            d = doc()
            comp = [fact("Revenues", 45, filed=fc, form=form), fact("NetIncomeLoss", 3, filed=fc, form=form)]
            rev.apply(d, 1, payload(*comp))
            self.assertIsNone(value(d))
        d = doc()
        comparative = fact("Revenues", 46, filed="2027-11-12", acc="0000000001-27-000001")
        rev.apply(d, 1, payload(fact("Revenues", 45), fact("NetIncomeLoss", 3), comparative))
        self.assertIsNone(value(d))

    def test_conflict_with_stored_scope_and_refuted_amount(self):
        for protective in (True, False):
            d = doc()
            if protective:
                d["quarterly"]["secFilingBasis"] = [None, None, {"accn":"0000000001-26-000009"}]
            else:
                d["quality"]["revisions"].append({"kind":"bank-revenue", "period":"quarterly", "end":END,
                                                  "field":"revenue", "old":45, "new":None})
            rev.apply(d, 1, payload(fact("Revenues", 45), fact("NetIncomeLoss", 3)))
            self.assertIsNone(value(d))

    def test_same_accession_same_start_cumulative_ties_revenue_and_income(self):
        def records(start="2026-01-01", acc=ACC, earlier=30, ni=6, total=65):
            return payload(fact("Revenues", total, start="2026-01-01"),
                           fact("NetIncomeLoss", ni, start="2026-01-01"),
                           fact("Revenues", earlier, start=start, end=ENDS[1], acc=acc),
                           fact("NetIncomeLoss", 3, start=start, end=ENDS[1], acc=acc))
        d = doc()
        facts = records()
        rev.apply(d, 1, facts)
        self.assertEqual(value(d), 35)
        self.assertEqual(d["quarterly"][rev.PROOF][-1]["method"], "same-filing-ytd")
        for unsafe in (records(acc="0000000001-26-000002"), records(start="2026-01-02"),
                       records(earlier=28), records(ni=12), records(total=30)):
            d = doc()
            rev.apply(d, 1, unsafe)
            self.assertIsNone(value(d))
        for other in (fact("Revenues", 66, start="2026-01-01", acc="0000000001-26-000002"),
                      fact("Revenues", 65, start="2026-01-01", unit="CAD")):
            data = records()
            name, unit, row = other
            data["facts"]["us-gaap"][name]["units"].setdefault(unit, []).append(row)
            d = doc()
            rev.apply(d, 1, data)
            self.assertIsNone(value(d))
        d = doc(revenue=[None, 20, None])
        rev.apply(d, 1, facts)
        self.assertIsNone(value(d))

    def test_bank_does_not_use_noninterest_or_fee_only_asc606_and_absence_is_not_zero(self):
        d = doc()
        data = [fact(rev.ASC606, 12), fact("NetIncomeLoss", 3), fact(rev.NET_INTEREST, 33),
                fact(rev.NONINTEREST, 12)]
        rev.apply(d, 1, payload(*data))
        self.assertIsNone(value(d))
        data += [fact(rev.BANK_EXP, 30), fact(rev.PRETAX[0], 14), fact(rev.PROVISION[0], 1)]
        rev.apply(d, 1, payload(*data))
        self.assertEqual(value(d), 45)
        self.assertNotIn(rev.PENDING, d["quarterly"])

    def test_filing_explicitly_no_revenue_vs_not_verified(self):
        receipt = tw.load_receipts()["usa"]["RCKT"]
        d = doc(income=[1, 2, -49_234_000])
        rev.apply(d, 1281895, payload(cik=1281895), receipt)
        self.assertIsNone(value(d))
        self.assertEqual(d["quarterly"][rev.PENDING][-1], rev.NO_REVENUE)
        snapshot = deepcopy(d)
        self.assertFalse(rev.apply(d, 1281895, payload(cik=1281895), receipt)[0])
        self.assertEqual(d, snapshot)
        d = doc()
        rev.apply(d, 1, payload())
        self.assertEqual(d["quarterly"][rev.PENDING][-1], rev.MISSING)

    def test_independent_filing_receipts_and_dates(self):
        for symbol, rows in tw.load_receipts()["usa"].items():
            for p in rows:
                self.assertIn(str(p["cik"]), p["url"])
                self.assertIn(p["accn"].replace("-", ""), p["url"])
                if "netInterest" in p:
                    self.assertEqual(p["netInterest"] + p["noninterest"], p["value"])
                if "provision" in p:
                    self.assertEqual(p["pretax"] + p["noninterestExpense"] + p["provision"], p["value"])
                if "expenses" in p:
                    self.assertEqual(p["expenses"] + p["operatingIncome"], p["value"])
                single = doc(symbol, ends=[p["end"]], revenue=[None], income=[p["netIncome"]])
                rev.apply(single, p["cik"], payload(cik=p["cik"]), rows)
                self.assertEqual(value(single), p["value"], symbol)

    def test_five_insurers_actual_quarters_crossfoot_filing_ytd_and_refuse_wrong_scope(self):
        reviewed = tw.load_receipts()["taiwan"]
        self.assertEqual(set(reviewed), tw.INSURERS)
        for code, rows in reviewed.items():
            rows = sorted(rows, key=lambda x: x["end"])
            self.assertEqual([p["end"] for p in rows], ["2026-03-31", "2026-06-30", "2026-09-30"])
            d = doc(code+".TW", "TW", ends=[p["end"] for p in rows], revenue=[None]*3,
                    income=[p["netIncome"] for p in rows])
            d["quarterly"]["values"]["operatingIncome"] = [p["operatingIncome"] for p in rows]
            docs = {code: (code+".TW", d)}
            self.assertEqual(tw.fill(docs, None, date(2026,12,30), reviewed)[0], {code})
            self.assertEqual(d["quarterly"]["values"]["revenue"], [p["value"] for p in rows])
            total = 0
            for p in rows:
                total += p["value"]
                if "filedYtd" in p:
                    self.assertEqual(total, p["filedYtd"])
            self.assertEqual(d["quarterly"]["yearBasis"], [{"revenueScope": tw.SCOPE}]*3)
            self.assertFalse(tw.fill(docs, None, date(2026,12,30), reviewed)[0])
            d["quarterly"]["values"]["revenue"][-1] = None
            d["quarterly"]["values"]["netIncome"][-1] += 1
            self.assertEqual(tw.fill(docs, None, date(2026,12,30), reviewed)[0], {code})
            self.assertEqual(d["quarterly"]["yearBasis"], [{"revenueScope": tw.SCOPE}]*2 + [None])

    def test_insurance_revenue_filled_earlier_gets_its_scope_and_no_growth_over_the_break(self):
        ends = [f"{y}-{md}" for y in (2025, 2026) for md in ("03-31", "06-30", "09-30")]
        d = doc("2816.TW", "TW", ends=ends, revenue=[2484, 2671, 2947, 3566, 3683, 3864], income=[1]*6)
        q = d["quarterly"]
        q["insuranceRevenueProof"] = [None]*3 + [{"end": e, "value": v, "basis": "IFRS17"} for e, v in
                                                 zip(ends[3:], q["values"]["revenue"][3:], strict=True)]
        q["fy"], q["fq"] = [2025]*3 + [2026]*3, [1, 2, 3]*2
        docs = {"2816": ("2816.TW", d)}
        before = deepcopy(q["values"])
        self.assertEqual(tw.fill(docs, None, date(2026, 12, 30), {})[0], {"2816"})
        self.assertEqual(q["values"], before)
        self.assertEqual(q["yearBasis"], [None]*3 + [{"revenueScope": tw.SCOPE}]*3)
        self.assertFalse(tw.fill(docs, None, date(2026, 12, 30), {})[0])
        periods = growth.read_periods(q, True, "TW")
        self.assertIsNone(growth.default_pair(periods[5], periods[2], [])[2])
        self.assertIsNotNone(growth.default_pair(dict(periods[5], revenueScope=None), dict(periods[2], revenueScope=None), [])[2])

    def test_tw_ifrs17_reads_insurance_revenue_not_service_result_or_half_year(self):
        labels = ["115年第2季", "115年01月01日至115年06月30日"]
        html = page(2026, 2, labels, ([2357128, 4677048], [273659, 575556], [1, 2]))
        with self.assertRaises(ValueError):
            comparison.filing(html.replace("營業收入合計","保險服務結果"), "1234", 2026, 2, detailed="insurance")
        html = html.replace("營業收入合計", "41101 保險收入")
        read = comparison.filing(html, "1234", 2026, 2, detailed="insurance")
        d = doc("2852.TW", "TW", ends=[ENDS[1]], revenue=[None], income=[273659000])
        docs = {"2852": ("2852.TW", d)}
        self.assertEqual(tw.fill(docs, lambda *args, **kw: read, date(2026,12,30), {})[0], {"2852"})
        self.assertEqual(value(d), 2357128000)
        self.assertEqual(tw.fill(docs, None, date(2026,12,30), {})[0], set())
        d["quarterly"]["values"]["revenue"][0] = None
        tw.fill(docs, lambda *args, **kw: {labels[1]: read[labels[1]]}, date(2026,12,30), {})
        self.assertIsNone(value(d))
        self.assertNotIn("yearBasis", d["quarterly"])

    def test_future_extension_from_same_is_table_uses_existing_fsds_read_and_exact_bulk_period(self):
        # Shape of SEC FSDS primary IS. In particular, different dates, report
        # numbers, segment members and year-to-date columns must not authenticate a total.
        def archive(path, label="Total net revenue", ni_report="4", segment="", other=None, *, extra_table=False):
            head = "adsh\treport\tline\tstmt\tinpth\trfile\ttag\tversion\tplabel\tnegating\n"
            presentation = (f"{ACC}\t4\t12\tIS\t0\tH\tIssuerTotal\t{ACC}\t{label}\t0\n"
                            f"{ACC}\t{ni_report}\t60\tIS\t0\tH\tNetIncomeLoss\tus-gaap/2026\tNet income\t0\n")
            if extra_table:
                presentation += f"{ACC}\t9\t12\tIS\t0\tH\tIssuerTotal\t{ACC}\t{label}\t0\n"
            num = (f"{ACC}\tIssuerTotal\t{ACC}\t20260930\t1\tUSD\t{segment}\t\t45.0000\t\n"
                   f"{ACC}\tNetIncomeLoss\tus-gaap/2026\t20260930\t1\tUSD\t\t\t3\t\n"
                   f"{ACC}\tIssuerTotal\t{ACC}\t20260930\t3\tUSD\t\t\t100\t\n"
                   f"{ACC}\tIssuerTotal\t{ACC}\t20260930\t1\tUSD\tSector=member\t\t2\t\n")
            if other:
                num += f"{ACC}\tIssuerTotal\t{ACC}\t20260930\t1\t{other[0]}\t\t\t{other[1]}\t\n"
            with ZipFile(path, "w") as z:
                z.writestr("sub.txt", "adsh\tcik\tform\tfiled\tperiod\n"
                            + f"{ACC}\t1\t10-Q\t20261112\t20260930\n")
                z.writestr("pre.txt", head+presentation)
                z.writestr("num.txt", "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote\n"+num)

        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"already-downloaded.zip"
            archive(path)
            before = share_classes.read_quarter(path, {1})
            cache = {}
            self.assertEqual(share_classes.read_quarter(path, {1}, recent_revenue=cache), before)
            p, = faces.read_store({faces.CACHE: {"2026q4": cache}})["1"]
            self.assertEqual((p["value"], p["netIncome"], p["label"]), (45, 3, "Total net revenue"))
            self.assertIn("/R4.htm", p["url"])
            d = doc()
            rev.apply(d, 1, payload(fact("NetIncomeLoss", 3, start="2026-01-01")), [p])
            self.assertIsNone(value(d))  # FSDS alone has no exact start: do not accept nine-month income.
            rev.apply(d, 1, payload(fact("NetIncomeLoss", 3)), [p])
            self.assertEqual(value(d), 45)
            self.assertEqual(d["quarterly"][rev.PROOF][-1]["method"], "sec-face-extension")
            snapshot = deepcopy(d)
            self.assertFalse(rev.apply(d, 1, payload(fact("NetIncomeLoss", 3)), [p])[0])
            self.assertEqual(d, snapshot)
            for args in ({"label":"Rental revenue"}, {"label":"Total revenue (non-GAAP)"},
                         {"ni_report":"5"}, {"segment":"Region=US"}, {"other":("EUR", 45)},
                         {"other":("USD", 46)}, {"extra_table":True}):
                archive(path, **args)
                supplied = {}
                share_classes.read_quarter(path, {1}, recent_revenue=supplied)
                self.assertFalse(supplied, args)

    def test_dated_quarter_label_is_not_ytd_and_other_stored_anchors_must_tie(self):
        labels = ["115年04月01日至115年06月30日", "115年01月01日至115年06月30日"]
        html = page(2026, 2, labels, ([2357128, 4677048], [273659, 575556], [337750, 732712]))
        html = (html.replace("合併綜合損益表", "個別綜合損益表").replace("REPORT_ID=C", "REPORT_ID=A")
                .replace("母公司業主（淨利∕損）", "66000 本期淨利")
                .replace("營業收入合計", "41101 保險收入").replace("基本每股盈餘", "61000 營業利益"))
        filing = comparison.filing(html, "1234", 2026, 2, detailed="insurance")
        d = doc("2852.TW", "TW", ends=[ENDS[1]], revenue=[None], income=[273659000])
        ds = {"2852": ("2852.TW", d)}
        d["quarterly"]["values"]["operatingIncome"] = [0]
        self.assertFalse(tw.fill(ds, lambda *a, **kw: filing, date(2026,12,30), {})[0])
        d["quarterly"]["values"]["operatingIncome"] = [337750000]
        self.assertEqual(tw.fill(ds, lambda *a, **kw: filing, date(2026,12,30), {})[0], {"2852"})
        self.assertEqual(value(d), 2357128000)

    def test_published_no_revenue_blank_survives_yahoo_not_a_later_filed_zero(self):
        r = tw.load_receipts()["usa"]["SANA"]
        for source in ("yahoo", "sec"):
            d = doc("SANA", ends=[END], revenue=[None], income=[r[0]["netIncome"]])
            d["quarterly"]["src"] = [source]
            rev.apply(d, r[0]["cik"], payload(cik=r[0]["cik"]), r)
            periods, _ = fin.read_section(d["quarterly"])
            merged, _ = fin.merge_section(periods, [fin.period(END, {"revenue": 0})], "quarterly", END)
            self.assertIsNone(merged[0]["values"].get("revenue"))
            self.assertEqual(merged[0]["extra"][rev.PROOF], r[0])
        facts = payload(fact("Revenues", 0), fact("NetIncomeLoss", r[0]["netIncome"]), cik=r[0]["cik"])
        rev.apply(d, r[0]["cik"], facts, r)
        self.assertEqual(value(d), 0)
        self.assertNotIn(rev.PENDING, d["quarterly"])

    def test_official_insurance_evidence_survives_actual_finmind_rebuild(self):
        now = datetime(2026, 12, 30, tzinfo=timezone.utc)
        p = tw.load_receipts()["taiwan"]["2852"][0]
        with TemporaryDirectory() as root:
            source = {"netIncome": p["netIncome"], "operatingIncome": p["operatingIncome"]}
            annual = [fin.period("2025-12-31", {"netIncome": 10}, "finmind")]
            q = [fin.period(p["end"], source, "finmind")]
            fm.write_stock(root, "2852.TW", annual, q, set(), now, now.date())
            path = Path(root)/"2852.TW.json"
            doc = json.loads(path.read_bytes())
            tw.fill({"2852": ("2852.TW", doc)}, None, now.date(), {"2852": [p]})
            path.write_text(json.dumps(doc))
            fm.write_stock(root, "2852.TW", annual, q, set(), now, now.date())
            file = json.loads(path.read_bytes())
            self.assertEqual(file["quarterly"]["insuranceRevenueProof"], doc["quarterly"]["insuranceRevenueProof"])
            self.assertEqual(value(file), p["value"])
            self.assertFalse(tw.fill({"2852": ("2852.TW", file)}, None, now.date(), {})[0])  # the scope survives too

    def test_q4_inventory_does_not_infer_nonfiling_from_listing_date(self):
        class Evidence:
            def filed(self, code, season):
                return {"Q4":True, "Q3":False}[season[-2:]]
        with TemporaryDirectory() as tmp:
            d = doc("2237.TW", "TW", ends=["2025-06-30","2025-12-31"], revenue=[760,None], income=[12,None])
            Path(tmp,"2237.TW.json").write_text(json.dumps(d))
            found = cli.taiwan_q4_inventory(Path(tmp), Evidence(), 2025)
            self.assertIn("有年報", found["2237"])
            self.assertIn("不能用全年減上半年", found["2237"])

    def test_published_reader_receives_distinct_reasons_not_a_numeric_zero(self):
        with TemporaryDirectory() as root:
            folder = Path(root)/"financials"
            folder.mkdir()
            keys = {"SANA":"filed-no-revenue", "TEST":"recent-revenue-unverified"}
            (folder/"index.json").write_text(json.dumps({
                fin.SEC_GAPS_KEY: {"items": {k: {"on":"2026-12-30", "gaps":{"not-reported":[f"q:{END}:revenue"]}}
                                            for k in keys}},
                "recentRevenueGaps": {k: {END: code} for k, code in keys.items()}}))
            for k in keys:
                d = doc(k, ends=[END], revenue=[None], income=[-23])
                d["version"] = 1
                d["quarterly"]["src"] = ["sec"]
                (folder/(k+".json")).write_text(json.dumps(d))
            report = gaps.build(Path(root), date(2026,12,30))
            for k, code in keys.items():
                self.assertEqual(report["companies"][k]["gaps"], {code:[f"q:{END}:revenue"]})
                self.assertEqual(json.loads((folder/(k+".json")).read_bytes())["quarterly"]["values"]["revenue"], [None])

    def test_offline_driver_twice_and_zero_overwrite(self):
        class Bulk:
            def company_facts(self, cik):
                return payload(fact("Revenues", 45), fact("NetIncomeLoss", 3), cik=cik)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"TEST.json"
            path.write_text(json.dumps(doc()))
            baseline = cli.run(Path(tmp))
            self.assertEqual((baseline["beforeCompanies"], baseline["priorSalesCompanies"]), (1, 1))
            first = cli.run(Path(tmp), Bulk(), {"TEST":1}, apply=True)
            self.assertEqual(first["filledQuarters"], 1)
            self.assertEqual((first["eligibleDomesticUSDBlankQuarters"], first["remainingEligibleDomesticUSDQuarters"],
                              first["remainingEligibleDomesticUSDCompanies"]), (1, 0, 0))
            blob = path.read_bytes()
            second = cli.run(Path(tmp), Bulk(), {"TEST":1}, apply=True)
            self.assertEqual(second["changedFilesIncludingGapReasons"], 0)
            self.assertEqual(path.read_bytes(), blob)

    def test_repository_snapshot_sources_and_independent_before_after(self):
        # This read-only test also runs on the data-free checkout. Fixture tests
        # above always execute; a records checkout additionally measures all rows.
        directory = cli.ROOT/"docs/report/financials"
        candidates = cli.inventory(directory)
        self.assertTrue(all(1 <= n <= 4 for _, _, n, _ in candidates))
        self.assertEqual(len(candidates), len({p for _, p, _, _ in candidates}))
        wanted = tw.load_receipts()
        methods = []
        completely_filled = set()
        for _priority, path, _count, eligible in candidates:
            if not eligible or path.stem not in wanted["usa"]:
                continue
            data = json.loads(path.read_bytes())
            before = deepcopy(data["quarterly"]["values"])
            rows = wanted["usa"][path.stem]
            identifier = rows[0]["cik"]
            _, changes = rev.apply(data, identifier, payload(cik=identifier), rows)
            for end, proof, _reason in changes:
                if proof:
                    methods.append((path.stem, end, proof["value"]))
            if not rev.targets(data):
                completely_filled.add(path.stem)
            snapshot = deepcopy(data)
            self.assertFalse(rev.apply(data, identifier, payload(cik=identifier), rows)[0])
            self.assertEqual(data, snapshot)
            for k, col in before.items():
                if k != "revenue":
                    self.assertEqual(col, data["quarterly"]["values"][k])
        print("Recent-revenue inventory (all US, past sales, eligible, blank cells; reviewed receipts only):",
              len(candidates), sum(p for p, _, _, _ in candidates), sum(ok for _, _, _, ok in candidates),
              sum(n for _, _, n, _ in candidates), methods)
        print("Filed receipts only, remaining eligible US issuers/quarters:",
              sum(ok for _, _, _, ok in candidates) - len(completely_filled),
              sum(n for _, _, n, ok in candidates if ok) - len(methods),
              "no remaining gaps:", sorted(completely_filled))
        print("Eligible domestic USD with prior sales, blank cells:",
              sum(p and ok for p, _, _, ok in candidates), sum(n for _, _, n, ok in candidates if ok))
        twdocs = {}
        for code in sorted(tw.INSURERS):
            path = directory/(code+".TW.json")
            if path.is_file():
                twdocs[code] = (path.stem, json.loads(path.read_bytes()))
        old = {code: deepcopy(doc["quarterly"]["values"]) for code, (_, doc) in twdocs.items()}
        changed, _held = tw.fill(twdocs, None, date(2026, 12, 30), wanted["taiwan"])
        filled = []
        for code, (_, doc) in twdocs.items():
            for k, col in old[code].items():
                if k != "revenue":
                    self.assertEqual(col, doc["quarterly"]["values"][k])
            for i, (a, b) in enumerate(zip(old[code].get("revenue", []),
                                           doc["quarterly"]["values"].get("revenue", []), strict=True)):
                if a != b:
                    self.assertIsNone(a)
                    filled.append((code, doc["quarterly"]["end"][i], b))
        snapshot = deepcopy(twdocs)
        self.assertFalse(tw.fill(twdocs, None, date(2026, 12, 30), wanted["taiwan"])[0])
        self.assertEqual(snapshot, twdocs)
        print("Taiwan original IFRS17 receipts, changed issuers/quarters (other columns and second run unchanged):",
              len(changed), filled)
        official = directory.parent/"fundamentals/tw.json"
        if official.is_file():
            from tw_statement_gaps import Evidence
            ev = Evidence(json.loads(official.read_bytes()), {}, {"fetch": {}}, date(2026, 12, 30))
            cases = cli.taiwan_q4_inventory(directory, ev, 2025)
            self.assertTrue(all(isinstance(why, str) and why for why in cases.values()))
            print("Taiwan Q4 filing evidence:", json.dumps(cases, ensure_ascii=False, sort_keys=True))
