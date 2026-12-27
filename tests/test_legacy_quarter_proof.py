"""Historical quarter identity, scope and direct-filed-value tests; no HTTP or report writes."""

import sys
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
import filed_quarter_recovery as qr  # noqa: E402
import filed_quarter_sources as src  # noqa: E402

CIK = 46129
PREV, END, NEXT = "2011-09-30", "2011-12-31", "2012-03-31"
START = "2011-01-01"
TARGET = f"q:{PREV}/{NEXT}"
F = src.Filing(CIK, END, "0000046129-12-000012", "10-K", "2012-03-10", "allient-20111231.txt")
ANNUAL_START, QUARTER_START = START, "2011-10-01"


def sample_doc():
    return {
        "market": "US",
        "symbol": "ALNT",
        "currency": "USD",
        "quality": {},
        "split": {"adjusted": False, "events": []},
        "quarterly": {
            "end": [PREV, NEXT],
            "fy": [2011, 2012],
            "fq": [3, 1],
            "values": {"revenue": [15, 20], "netIncome": [3, 4]},
        },
        "annual": {"end": [END], "fy": [2011], "values": {"revenue": [47], "netIncome": [16]}},
    }


def rows_for_listing(*, target=F, forms=(), older=()):
    rows = [
        ("10-Q", "2011-08-01", "2011-06-30", "0000046129-11-000011", "q1.htm", ""),
        ("10-Q", "2011-11-01", PREV, "0000046129-11-000012", "q3.htm", ""),
        *([(target.form, target.filed, target.end, target.accession, target.primary, "")] if target else []),
        ("10-Q", "2012-05-15", NEXT, "0000046129-12-000013", "q1.htm", ""),
        ("10-Q", "2012-08-15", "2012-06-30", "0000046129-12-000014", "q2.htm", ""),
        *forms,
    ]
    return {
        "cik": str(CIK),
        "filings": {
            "recent": dict(zip(
                (*src.LIST_COLUMNS, "items"),
                map(list, zip(*rows, strict=True)),
                strict=True,
            )),
            "files": list(older),
        },
    }


def fact(tag, start, amount, end=END, accession=F.accession, member="", form=F.form, filed=F.filed):
    return src.Fact(tag, start, end, amount, accession, filed, form, member, 2011, "FY")


def direct():
    return [
        fact("Revenues", QUARTER_START, 12),
        fact("NetIncomeLoss", QUARTER_START, 5),
        fact("EarningsPerShareDiluted", QUARTER_START, 0.25),
    ]


def q4_pair(tag, annual, ytd):
    return [fact(tag, ANNUAL_START, annual), fact(tag, ANNUAL_START, ytd, PREV)]


def original(facts=(), **extra):
    return src.ParsedOriginal(
        list(facts),
        {"DocumentType": F.form, "DocumentPeriodEndDate": F.end,
         "DocumentFiscalYearFocus": "2011", "DocumentFiscalPeriodFocus": "FY",
         "EntityShellCompany": "false", "SecurityExchangeName": "NASDAQ", **extra},
        "am-20111231.xml",
    )


class LegacyPeriods(unittest.TestCase):
    def test_old_quarter_direct_values_and_legacy_filename(self):
        d = sample_doc()
        listed = src.Listing(rows_for_listing(), CIK)
        self.assertEqual(len(qr.holes(d, "legacy")), 1)
        self.assertEqual(qr.holes(d, "recent"), [])
        self.assertFalse(qr.local_complete(d, direct(), CIK, False, "legacy"))
        count, why, absent = qr.recover(d, [], listed, lambda _: original(direct()),
                                        era="legacy", _only={TARGET})
        self.assertEqual((count["quarters"], count["cells"], why, absent), (1, 3, {}, {}))
        self.assertEqual(d["quarterly"]["values"]["revenue"], [15, 12, 20])
        self.assertEqual(d["quarterly"]["values"]["netIncome"], [3, 5, 4])
        self.assertEqual(d["quarterly"]["values"]["epsDiluted"], [None, .25, None])
        self.assertEqual(d["annual"], sample_doc()["annual"])
        receipt = d["quarterly"]["filedQuarter"][1]
        self.assertEqual(receipt["source"], F.document_url("am-20111231.xml"))
        before = deepcopy(d)
        self.assertFalse(qr.recover(d, [], listed, lambda _: self.fail(), era="legacy")[0])
        self.assertEqual(d, before)

    def test_historical_cf_only_values_same_original_identity(self):
        d = sample_doc()
        listed = src.Listing(rows_for_listing(), CIK)
        count, *_ = qr.recover(d, direct(), listed, lambda _: original(), era="legacy")
        self.assertEqual(count["companyfacts"], 1)
        self.assertEqual(d["quarterly"]["values"]["revenue"][1], 12)
        self.assertEqual(d["quarterly"]["filedQuarter"][1]["source"], F.document_url("am-20111231.xml"))

    def test_historical_q4_same_filing_additive_only_including_negative(self):
        facts = q4_pair("Revenues", 47, 35) + q4_pair("NetIncomeLoss", 16, 20)
        facts += q4_pair("NetCashProvidedByUsedInOperatingActivities", 64, 50)
        facts += q4_pair("EarningsPerShareDiluted", 1, .7)
        for xml, cf in ((facts, []), ([], facts)):
            with self.subTest(xml=bool(xml)):
                d = sample_doc()
                listed = src.Listing(rows_for_listing(), CIK)
                count, *_ = qr.recover(d, cf, listed, lambda _, xml=xml: original(xml))
                self.assertEqual(count["same-filing-ytd-difference"], 1)
                q = d["quarterly"]
                self.assertEqual(q["values"]["revenue"], [15, 12, 20])
                self.assertEqual(q["values"]["netIncome"], [3, -4, 4])
                self.assertEqual(q["values"]["operatingCashFlow"], [None, 14, None])
                self.assertNotIn("epsDiluted", q["values"])
                self.assertEqual(set(q["filedQuarter"][1]["fieldMethods"].values()), {"same-filing-ytd-difference"})

    def test_different_accession_entity_start_and_scope_cannot_be_subtracted(self):
        bad = [
            fact("Revenues", ANNUAL_START, 47),
            fact("Revenues", ANNUAL_START, 35, PREV, "0000046129-12-000013"),
            fact("NetIncomeLoss", ANNUAL_START, 16),
            fact("NetIncomeLoss", "2011-01-02", 20, PREV),
            fact("NetCashProvidedByUsedInOperatingActivities", ANNUAL_START, 64),
            fact("NetCashProvidedByUsedInOperatingActivities", ANNUAL_START, 50, PREV, member="other"),
        ]
        # ASC 606 is not necessarily whole-company revenue.
        bad += q4_pair("RevenueFromContractWithCustomerExcludingAssessedTax", 47, 35)
        d = sample_doc()
        counts, why, _ = qr.recover(d, bad, src.Listing(rows_for_listing(), CIK), lambda _: original())
        self.assertFalse(counts)
        self.assertEqual(why[TARGET], "unproven")
        self.assertEqual(d, sample_doc())

    def test_direct_vs_same_filing_difference_conflict_not_filled(self):
        d = sample_doc()
        facts = direct() + q4_pair("Revenues", 47, 34)
        # Force fallback through the missing income rather than permit two versions.
        facts = [r for r in facts if r.tag != "NetIncomeLoss"]
        count, why, _ = qr.recover(d, [], src.Listing(rows_for_listing(), CIK), lambda _: original(facts))
        self.assertFalse(count)
        self.assertEqual(why[TARGET], "conflict")
        self.assertEqual(d, sample_doc())

    def test_incomplete_list_never_absent_and_terminal_not_pending(self):
        later = {
            "name": f"CIK{CIK:010d}-submissions-001.json", "filingCount": 10,
            "filingFrom": PREV, "filingTo": NEXT,
        }
        incomplete = src.Listing(rows_for_listing(older=[later]), CIK)
        d = sample_doc()
        c, why, absent = qr.recover(d, direct(), incomplete, lambda _: self.fail())
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "filing-list-pending")
        self.assertFalse(absent)
        c, why, absent = qr.recover(d, direct(), src.Listing(rows_for_listing(), CIK), lambda _: None)
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "unproven")
        self.assertFalse(absent)

    def test_historical_verified_absence_requires_both_actual_neighbours_and_complete_manifest(self):
        d = sample_doc()
        # The gap is Q2 2011, bounded by Q1 and Q3 actual filings, with no 10-Q
        # in the complete historical submissions window.
        d["quarterly"].update(end=["2011-03-31", PREV], fy=[2011, 2011], fq=[1, 3])
        rows = [
            ("10-Q", "2010-11-01", "2010-09-30", "0000046129-10-000012", "p.htm", ""),
            ("10-Q", "2011-05-01", "2011-03-31", "0000046129-11-000010", "q1.htm", ""),
            ("10-Q", "2011-11-01", PREV, "0000046129-11-000012", "q3.htm", ""),
        ]
        data = {"cik": str(CIK), "filings": {"recent": dict(zip(
            (*src.LIST_COLUMNS, "items"), map(list, zip(*rows, strict=True)), strict=True,
        )), "files": []}}
        key = f"q:2011-03-31/{PREV}"
        count, why, absent = qr.recover(d, [], src.Listing(data, CIK), lambda _: self.fail())
        self.assertFalse(count)
        self.assertEqual(why[key], "no-filed-period")
        self.assertEqual(absent[key]["coverageEvidence"], "complete-submissions-v1")
        # An anchor with a transition filing is not proof of a missing regular quarter.
        data["filings"]["recent"]["form"][1] = "10-QT"
        count, why, absent = qr.recover(d, [], src.Listing(data, CIK), lambda _: self.fail())
        self.assertFalse(count)
        self.assertFalse(absent)
        self.assertEqual(why[key], "calendar-change")

    def test_known_manifest_begins_after_the_gap_not_indefinitely_queued(self):
        d = sample_doc()
        data = rows_for_listing()
        # No older shards are advertised, and the complete earliest filing is after
        # both the left and missing target. No actual source remains to be queued.
        columns = data["filings"]["recent"]
        for values in columns.values():
            del values[:3]
        c, why, absent = qr.recover(d, direct(), src.Listing(data, CIK), lambda _: self.fail())
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "unproven")
        self.assertFalse(absent)

    def test_prelisting_shell_and_reverse_merger_no_mutation(self):
        for focus, forms, reason in (
            ({"SecurityExchangeName": ""}, (), "unproven"),
            ({"EntityShellCompany": "true"}, (), "predecessor"),
            ({"EntityShellCompany": ""}, (), "unproven"),
            ({"SecurityExchangeName": "NONE"}, (), "pre-listing"),
            ({"SecurityExchangeName": ""}, (("8-A12B", "2012-03-10", END, "0000046129-12-000021", "reg.htm", ""),), "unproven"),
            ({}, (("8-A12B", "2012-03-10", END, "0000046129-12-000021", "reg.htm", ""),), "unproven"),
            ({}, (("8-K", "2012-03-10", "2012-03-01", "0000046129-12-000021", "s.htm", "2.01,5.06"),),
             "predecessor"),
        ):
            with self.subTest(focus=focus, forms=forms):
                d = sample_doc()
                count, why, absent = qr.recover(
                    d, direct(), src.Listing(rows_for_listing(forms=forms), CIK),
                    lambda _, focus=focus: original(direct(), **focus))
                self.assertFalse(count)
                self.assertEqual(why[TARGET], reason)
                self.assertFalse(absent)
                self.assertEqual(d, sample_doc())

    def test_older_cover_without_exchange_requires_dated_public_float_or_registration(self):
        d = sample_doc()
        listed = src.Listing(rows_for_listing(), CIK)
        float_fact = fact(src.PUBLIC_FLOAT, "2011-06-30", 110, "2011-06-30")
        count, *_ = qr.recover(d, [*direct(), float_fact], listed,
                               lambda _: original(SecurityExchangeName=""))
        self.assertEqual(count["quarters"], 1)
        self.assertEqual(d["quarterly"]["filedQuarter"][1]["identity"]["floatAccession"], F.accession)
        # An original may report shares before the IPO, but a future public float cannot prove listing then.
        for bad in (
            fact(src.PUBLIC_FLOAT, "2012-06-30", 110, "2012-06-30"),
            fact(src.PUBLIC_FLOAT, "2011-06-30", 0, "2011-06-30"),
            fact(src.PUBLIC_FLOAT, "2011-06-30", 110, "2011-06-30",
                 "0000046129-12-000099"),
        ):
            with self.subTest(bad=bad):
                c, why, _ = qr.recover(sample_doc(), [*direct(), bad], listed,
                                      lambda _: original(SecurityExchangeName=""))
                self.assertFalse(c)
                self.assertEqual(why[TARGET], "unproven")

    def test_no_comparative_only_historical_pre_ipo(self):
        d = sample_doc()
        listing_data = rows_for_listing(target=None)
        comparative = fact("Revenues", QUARTER_START, 12, accession="0000046129-12-000013",
                           form="10-Q", filed="2012-05-15")
        c, why, absent = qr.recover(d, [comparative], src.Listing(listing_data, CIK), lambda _: self.fail())
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "unproven")
        self.assertFalse(absent)

    def test_transition_period_and_wrong_fiscal_year_are_rejected(self):
        d = sample_doc()
        transition = src.Filing(F.cik, F.end, F.accession, "10-KT", F.filed, F.primary)
        c, why, _ = qr.recover(d, direct(), src.Listing(rows_for_listing(target=transition), CIK),
                               lambda _: self.fail())
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "year-recast")
        c, why, _ = qr.recover(d, direct(), src.Listing(rows_for_listing(), CIK),
                               lambda _: original(direct(), DocumentFiscalYearFocus="2012"))
        self.assertFalse(c)
        self.assertEqual(why[TARGET], "calendar-change")

    def test_no_historical_duration_correction_and_2010_bound(self):
        d = sample_doc()
        d["quarterly"].update(end=["2010-03-31", "2010-09-30"], fy=[2010, 2010], fq=[1, 3])
        self.assertEqual(qr.holes(d), [])
        self.assertFalse(qr.potential_duration(d))
        # A gap ending in March 2025 still lacks only the 2024 fourth quarter.
        d["quarterly"].update(end=["2024-09-30", "2025-03-31"], fy=[2024, 2025], fq=[3, 1])
        self.assertEqual(len(qr.holes(d, "legacy")), 1)
        self.assertEqual(qr.holes(d, "recent"), [])
        a, b = qr.holes(d)[0]
        self.assertFalse(qr.mixed(a, b))
        d["quarterly"].update(end=["2024-09-30", "2025-06-30"], fy=[2024, 2025], fq=[3, 2])
        a, b = qr.holes(d)[0]
        self.assertTrue(qr.mixed(a, b))
        self.assertEqual(qr.gap_era(a, b), "legacy")
        d["quarterly"].update(end=["2024-12-31", "2025-06-30"], fy=[2024, 2025], fq=[4, 2])
        a, b = qr.holes(d)[0]
        self.assertFalse(qr.mixed(a, b))
        self.assertEqual(qr.gap_era(a, b), "recent")


if __name__ == "__main__":
    unittest.main()
