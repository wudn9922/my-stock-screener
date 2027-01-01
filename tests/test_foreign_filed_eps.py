from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import build_valuation_us as valuation
import foreign_eps_receipts as receipts
import foreign_filed_eps as eps
import refresh_financials_foreign as refresh
from scripts import foreign_eps_covers as covers
from scripts.us_market_cap_covers import filed_date

DAY = "2027-01-01"
ACC = "0000000777-26-000007"


def document(key, end, income, basic=None, diluted=None, currency=None, quarterly=False):
    term = receipts.CONTRACTS.get(key)
    sec = {"end": [end], "fy": [int(end[:4])], "src": ["sec"], "values":
           {"netIncome": [income], "epsBasic": [basic], "epsDiluted": [diluted]}}
    empty = {"end": [], "fy": [], "src": [], "values": {}}
    return {"version": 1, "symbol": key, "market": "US", "foreignReporter": True,
            "currency": currency or (term.currency if term else "USD"), "quality": {"revisions": []},
            "fyEndMonth": int(end[5:7]), "annual": empty if quarterly else sec,
            "quarterly": {**sec, "fq": [1]} if quarterly else {**empty, "fq": []}}


class Originals(unittest.TestCase):
    def checked(self, key, end, n, b, d, quarterly=False):
        doc = document(key, end, n, b, d, quarterly=quarterly)
        result, _ = eps.review(doc, None, receipts.CONTRACTS[key].cik, {}, DAY)
        self.assertIsNotNone(result)
        self.assertIsNone(eps.review(result, None, receipts.CONTRACTS[key].cik, {}, DAY)[0])
        self.assertTrue(all(r["url"].startswith("https://www.sec.gov/Archives/") for r in result["quality"]["revisions"]))
        return result

    def test_banks_same_filed_standard_split_and_negative_numerator(self):
        for key, date, income, old, expected in [
            ("SMFG", "2025-03-31", 478132000000, 180.88, 73.416),
            ("MUFG", "2026-03-31", 1729359000000, 212.33, 151.09),
            ("MUFG", "2025-03-31", 1266933000000, 159.47, 108.18),
            ("MFG", "2023-03-31", -14009000000, 43.838, -1.104),
            ("MFG", "2026-03-31", 1158031000000, 100.584, 93.218),
            ("SMFG", "2026-03-31", 1582973000000, 247.128, 177.594),
        ]:
            with self.subTest(key=key, date=date):
                doc = self.checked(key, date, income, None, old)
                self.assertEqual(doc["annual"]["values"]["epsDiluted"], [expected])
                if key == "SMFG" and date.startswith("2026"):
                    self.assertEqual(doc["annual"]["values"]["netIncome"], [1137557000000])
                    self.assertEqual(doc["adrRatio"]["epsFactor"], 1.2)

    def test_common_numerator_and_currency_scope(self):
        for key, income, old, expected in (("TIGO", -82000000, .48, -.48), ("GFL", 45400000, .13, -.13)):
            doc = self.checked(key, "2023-12-31", income, None, old)
            self.assertEqual(doc["annual"]["values"]["epsDiluted"], [expected])
            if key == "GFL":
                self.assertEqual(doc["quality"]["revisions"][-1]["commonIncome"], -46800000)
            raw = document(key, "2023-12-31", income + 2, None, old)
            self.assertIsNone(eps.review(raw, None, receipts.CONTRACTS[key].cik, {}, DAY)[0])
            raw["currency"] = "XXX"
            self.assertIsNone(eps.review(raw, None, receipts.CONTRACTS[key].cik, {}, DAY)[0])

    def test_tv_per_cpo_not_rounded_ordinary_or_nine_months(self):
        doc = self.checked("TV", "2025-12-31", -9168271000, -17.55, -17.55)
        self.assertEqual(doc["annual"]["values"]["epsDiluted"], [-17.1])
        for end, income, value in (("2026-03-31", 1031900000, 1.95), ("2026-06-30", -497400000, -.95),
                                   ("2026-09-30", 882700000, 1.5)):
            q = self.checked("TV", end, income, None, None, quarterly=True)
            self.assertEqual(q["quarterly"]["values"]["epsBasic"], [value])
            self.assertEqual(q["quarterly"]["values"]["epsDiluted"], [None])

    def test_direct_cni_fills_real_eps_and_hdb_preserves_diluted(self):
        cni = self.checked("CNI", "2025-12-31", 4720000000, None, None)
        self.assertEqual(cni["annual"]["values"]["epsDiluted"], [7.57])
        self.assertEqual(cni["adrRatio"]["epsFactor"], 1)
        hdb = self.checked("HDB", "2023-03-31", 495446900000, 267.06, 132.7)
        self.assertEqual(hdb["annual"]["values"]["epsBasic"], [133.53])
        self.assertEqual(hdb["annual"]["values"]["epsDiluted"], [132.7])

    def test_protection_same_receipt_restore_but_do_not_apply_after_split(self):
        doc = self.checked("MUFG", "2025-03-31", 1266933000000, None, 159.47)
        prev = deepcopy(doc)
        doc["annual"]["values"]["epsDiluted"][0] = 159.47
        doc["annual"].pop("filedEps")
        eps.protect(doc, prev)
        self.assertEqual(doc["annual"]["values"]["epsDiluted"], [108.18])
        self.assertEqual(doc["annual"]["filedEps"][0]["epsDiluted"]["value"], 108.18)
        doc["split"] = {"events": [["2027-01-10", 2]]}
        doc["annual"]["values"]["epsDiluted"][0] = 159.47
        eps.protect(doc, prev)
        self.assertEqual(doc["annual"]["values"]["epsDiluted"], [159.47])
        self.assertEqual(valuation.foreign_filed_annual(doc, {}, {"priceDate": "2027-01-12"}, {"JPY": 150})[
            "annualAssessment"]["status"], "review")

    def test_new_quarters_keep_their_eps_unless_the_listed_unit_changed_over_time(self):
        for ratio, source, expected in [
            ({"epsFactor": 8, "basis": "ADR", "pairs": 9}, "sec", 2.5),          # one settled factor: as before
            ({"epsFactor": 1.2, "basis": "filed-period", "periodScoped": True}, "yahoo", 2.5),
            ({"epsFactor": 1.2, "basis": "filed-period", "periodScoped": True}, "sec", None),
        ]:
            with self.subTest(ratio=ratio, source=source):
                old = document("ZZZ", "2026-06-30", 100, 2, 2, quarterly=True)
                old["adrRatio"] = ratio
                new = deepcopy(old)
                quarter = new["quarterly"]
                for column, value in ((quarter["end"], "2026-09-30"), (quarter["fy"], 2026), (quarter["fq"], 3),
                                      (quarter["src"], source)):
                    column.append(value)
                for name, column in quarter["values"].items():
                    column.append(110 if name == "netIncome" else 2.5)
                eps.protect(new, old)
                self.assertEqual(quarter["values"]["epsDiluted"], [2, expected])

    def test_existing_scheduler_applies_without_bulk_or_calls(self):
        now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        doc = document("CNI", "2025-12-31", 4720000000)
        with TemporaryDirectory() as directory:
            report = Path(directory)
            (report / "fundamentals").mkdir()
            (report / "financials").mkdir()
            (report/"fundamentals/us-market-progress.json").write_text(json.dumps({"tickerMap": {"CNI": "0000016868"}}))
            (report/"universe.json").write_text(json.dumps({"markets": {"US": {"scope": "full", "asOf": DAY,
                                                  "rows": [["CNI", 42]]}}, "fields": ["symbol", "marketCap"]}))
            out = report/"financials"
            (out/"CNI.json").write_text(json.dumps(doc))
            (out/"index.json").write_text(json.dumps({"version": 1, "items": {"CNI": fin.index_item(doc)}}))
            fetch = Mock(side_effect=AssertionError("network not allowed"))
            first = refresh.run(report, out, now, None, fetch)
            second = refresh.run(report, out, now, None, fetch)
            fetch.assert_not_called()
            self.assertEqual(first["corrected"], 2)
            self.assertEqual(second["corrected"], 0)
            self.assertEqual(json.loads((out/"CNI.json").read_text())["annual"]["values"]["epsDiluted"], [7.57])

    def test_valuation_uses_a_proven_filed_eps_and_fx_once_else_keeps_the_estimate(self):
        doc = self.checked("MFG", "2026-03-31", 1158031000000, None, 100.584)
        q = {"priceDate": DAY, "price": 10}
        val = valuation.foreign_filed_annual(doc, {}, q, {"JPY": 150})
        self.assertEqual(val["epsAnnual"], .6215)
        self.assertEqual(valuation.foreign_filed_annual(doc, val, q, {}), val)
        doc["annual"].pop("filedEps")
        old = {"method": "net income / ADR count", "epsAnnual": .7}
        self.assertIsNone(valuation.foreign_filed_annual(doc, old, q, {"JPY": 150}))     # no receipt: today's P/E stays
        doc["foreignReporter"] = False
        self.assertIsNone(valuation.foreign_filed_annual(doc, old, q, {}))

    def test_matching_observations_keep_amounts_but_gain_filed_provenance(self):
        doc = document("TSM", "2025-12-31", 1697604000000, 327.35, 327.35)
        doc["annual"]["src"] = ["yahoo"]
        doc["adrRatio"] = {"epsFactor": 5, "basis": "ADR", "pairs": 4}
        checked, _ = eps.review(doc, None, 1046179, {}, DAY)
        self.assertEqual(checked["annual"]["values"], doc["annual"]["values"])
        self.assertIn("www.sec.gov", checked["adrRatio"]["proof"])
        self.assertEqual(checked["adrRatio"]["epsFactor"], 5)
        self.assertEqual(checked["annual"]["fieldSrc"][0]["epsDiluted"], "sec")
        result = valuation.foreign_filed_annual(checked, {"method": "net income / ADR count"},
                                                {"priceDate": DAY, "price": 330}, {"TWD": 33.0668})
        self.assertEqual(result["annualAssessment"]["status"], "filed")
        self.assertEqual(result["epsAnnual"], round(327.35/33.0668, 4))

    def test_same_standard_new_original_releases_only_our_interim_hold(self):
        doc = document("MUFG", "2026-06-30", 100, 1, .99, quarterly=True)
        eps.bank_interims(doc, 67088)
        q = doc["quarterly"]
        self.assertIn("epsDiluted", q["yearBasis"][0])
        q["yearBasis"][0]["revenue"] = "unverified-scope"
        q["filedEps"] = [{"epsDiluted": {"standard": "us-gaap", "accn": ACC, "url": eps.original(67088, ACC),
                                         "value": .99, "income": 100, "currency": "JPY"}}]
        eps.bank_interims(doc, 67088)
        self.assertEqual(q["yearBasis"], [{"revenue": "unverified-scope"}])
        self.assertEqual(q["financialBasis"][0]["standard"], "us-gaap")

    def test_unknown_and_correct_historical_multipliers_are_not_changed(self):
        for key in ("BABA", "TSM", "SHEL", "TS", "TEO", "TGS", "CP", "CNQ", "CM", "NVO", "UNKNOWN"):
            doc = document(key, "2015-12-31", 3, 1.1, 1)
            self.assertIsNone(eps.review(doc, None, receipts.CONTRACTS[key].cik if key in receipts.CONTRACTS else 123, {}, DAY)[0])


class ParsedCover(unittest.TestCase):
    def test_title_class_currency_and_receipt(self):
        for title, expected in [
            ("American Depositary Shares, each representing five ordinary shares, par value US$0.00005 per share", ("ordinary", 5)),
            ("American Depositary Shares, each representing one-tenth of one ordinary share", ("ordinary", .1)),
            ("Common Shares", ("direct", 1)), ("American Depositary Shares, each representing two preferred shares", None),
            ("Common Shares, also representing 2 preferred shares", None),
        ]:
            self.assertEqual(covers.instrument(title), expected)
        rows = [["Entity Central Index Key", "777"], ["Document Type", "20-F"],
                ["Document Period End Date", "Dec. 31, 2025"], ["Ordinary [Member]"],
                ["Title of 12(b) Security", "Common Shares"], ["Trading Symbol", "ZZZ"]]
        f = {"cik": "777", "accession": ACC, "form": "20-F", "filed": "2026-03-03"}
        proof = covers.read_cover(rows, f, {"ZZZ"}, filed_date)
        self.assertEqual(proof["ZZZ"]["factor"], 1)
        self.assertFalse(covers.read_cover(rows, f | {"cik": "778"}, {"ZZZ"}, filed_date))

    def test_machine_facts_require_same_accession_income_currency_and_listed_unit(self):
        key, lo, end = "ZZZ", "2025-01-01", "2025-12-31"
        f = {"accn": ACC, "filed": "2026-03-03", "form": "20-F", "start": lo, "end": end}
        facts = {"cik": 777, "facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [dict(f, val=1.24)]}},
                     "NetIncomeLoss": {"units": {"USD": [dict(f, val=10000)]}}}}}
        c = {"symbol": key, "cik": "777", "accession": ACC, "underlying": "ordinary", "factor": 5,
             "filed": "2026-03-03", "end": end}
        doc = document(key, end, 10000)
        self.assertIsNone(eps.review(doc, facts, "777", {ACC: c}, DAY)[0])
        c["printedUnits"] = {f"us-gaap:earningspersharediluted|{lo}|{end}": "ordinary"}
        updated, _ = eps.review(doc, facts, "777", {ACC: c}, DAY)
        self.assertEqual(updated["annual"]["values"]["epsDiluted"], [6.2])
        self.assertIsNone(eps.review(updated, facts, "777", {ACC: c}, DAY)[0])
        c["underlying"] = "direct"
        self.assertIsNone(eps.review(doc, facts, "778", {ACC: c}, DAY)[0])

    def test_only_an_actual_single_quarter_in_a_20f_may_fill_quarterly_eps(self):
        end = "2025-09-30"
        cover = {"symbol": "ZZZ", "cik": "777", "accession": ACC, "underlying": "direct", "factor": 1,
                 "filed": "2026-03-03", "end": "2025-12-31"}
        f = {"accn": ACC, "filed": cover["filed"], "form": "20-F", "start": "2025-07-01", "end": end}
        def facts(f):
            return {"cik": 777, "facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [dict(f, val=.47)]}},
                   "NetIncomeLoss": {"units": {"USD": [dict(f, val=1000)]}}}}}
        doc = document("ZZZ", end, 1000, quarterly=True)
        checked, _ = eps.review(doc, facts(f), "777", {ACC: cover}, DAY)
        self.assertEqual(checked["quarterly"]["values"]["epsDiluted"], [.47])
        self.assertIsNone(eps.review(checked, facts(f), "777", {ACC: cover}, DAY)[0])
        for start in ("2025-01-01", "2025-04-01"):
            self.assertIsNone(eps.review(doc, facts(f | {"start": start}), "777", {ACC: cover}, DAY)[0])

    def test_source_override_in_one_period_does_not_change_other_certified_rows_on_second_pass(self):
        section = {"end": ["2024-03-31", "2025-03-31"], "src": ["sec", "yahoo"]}
        eps.stamp_source(section, 0, "epsBasic")
        eps.stamp_source(section, 1, "epsBasic")
        stable = deepcopy(section)
        eps.stamp_source(section, 0, "epsBasic")
        self.assertEqual(stable, section)

    def test_old_cover_without_intermediate_and_current_contracts_does_not_fill(self):
        end = "2022-12-31"
        c = {"symbol": "ZZZ", "cik": "777", "accession": ACC, "underlying": "direct", "factor": 1,
             "filed": "2023-03-03", "end": end}
        f = {"accn": ACC, "filed": c["filed"], "form": "20-F", "start": "2022-01-01", "end": end}
        facts = {"cik": 777, "facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": [dict(f, val=1.5)]}},
                "NetIncomeLoss": {"units": {"USD": [dict(f, val=100)]}}}}}
        doc = document("ZZZ", end, 100)
        recent = {"2026": c | {"filed": "2026-03-03", "accession": "2026"}}
        self.assertIsNone(eps.review(doc, facts, "777", {ACC: c, **recent}, DAY)[0])
        for yr in ("2024", "2025"):
            recent[yr] = c | {"filed": yr+"-03-03", "accession": yr}
        repaired, _ = eps.review(doc, facts, "777", {ACC: c, **recent}, DAY)
        self.assertEqual(repaired["annual"]["values"]["epsDiluted"], [1.5])
        recent["2025"]["factor"] = 5
        self.assertIsNone(eps.review(doc, facts, "777", {ACC: c, **recent}, DAY)[0])

    def test_inline_context_checks_issuer_dim_and_period(self):
        html = '''<xbrli:context id="c"><xbrli:identifier>0000777</xbrli:identifier><xbrli:startdate>2025-01-01</xbrli:startdate>
        <xbrli:enddate>2025-12-31</xbrli:enddate></xbrli:context>
        <table><tr><td>Diluted earnings per ordinary share</td><td><ix:nonfraction name="us-gaap:EarningsPerShareDiluted" contextref="c">2</ix:nonfraction></td></tr></table>'''
        self.assertEqual(len(covers.printed_units(html, "777")), 1)
        self.assertFalse(covers.printed_units(html, "778"))
        self.assertFalse(covers.printed_units(html.replace("per ordinary share", "per share"), "777"))
        self.assertFalse(covers.printed_units(html.replace("<xbrli:startdate>", "<xbrldi:explicitMember>Class B</xbrldi:explicitMember><xbrli:startdate>"), "777"))
