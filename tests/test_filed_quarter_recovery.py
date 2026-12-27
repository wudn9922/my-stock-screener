"""Offline filing fixtures reduced to the relevant SEC contexts. No network or published data writes."""

import json
import sys
import unittest
from collections import Counter
from copy import deepcopy
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
import build_financials as fin
import filed_quarter_recovery as qr
import filed_quarter_sources as src
import refresh_filed_quarters as job
import sec_client
import sec_history_heal as history

CIK = 751364
F = src.Filing(CIK, "2026-03-31", "0001193125-26-194215", "10-Q", "2026-04-30", "nnn-20260331.htm")
ST, PR, NE = "2026-01-01", "2025-12-31", "2026-06-30"


def listing(f=F):
    forms = (
        src.Filing(f.cik, PR, "0001193125-26-000003", "10-K", "2026-02-15", "a.htm"),
        f,
        src.Filing(f.cik, NE, "0001193125-26-000005", "10-Q", "2026-08-31", "b.htm"),
    )
    # An older filing date proves the recent submission list begins before the gap.
    forms = (
        src.Filing(f.cik, "2025-09-30", "0001193125-25-000003", "10-Q", "2025-11-04", "z.htm"),
        *forms,
    )
    return {
        "cik": str(f.cik),
        "filings": {
            "recent": {
                name: [getattr(row, prop) for row in forms]
                for name, prop in (
                    ("form", "form"),
                    ("filingDate", "filed"),
                    ("reportDate", "end"),
                    ("accessionNumber", "accession"),
                    ("primaryDocument", "primary"),
                )
            },
            "files": [],
        },
    }


def xml(f=F):
    def ctx(ident, start, end, dimension="", cik=CIK):
        dim = f"<segment>{dimension}</segment>" if dimension else ""
        return f'<context id="{ident}"><entity><identifier scheme="http://www.sec.gov/CIK">{cik:010d}</identifier>{dim}</entity><period><startDate>{start}</startDate><endDate>{end}</endDate></period></context>'

    def fact(tag, value, context="q", unit="usd"):
        return f'<gaap:{tag} contextRef="{context}" unitRef="{unit}">{value}</gaap:{tag}>'

    return (
        '<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:dei="http://xbrl.sec.gov/dei/2025" xmlns:gaap="http://fasb.org/us-gaap/2025" xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:d="http://xbrl.org/2006/xbrldi">'
        + ctx("q", ST, f.end)
        + ctx("long", "2025-07-01", f.end)
        + ctx("foreign", ST, f.end, cik=99199)
        + ctx(
            "segment",
            ST,
            f.end,
            '<d:explicitMember dimension="gaap:SegmentAxis">ex:A</d:explicitMember>',
        )
        + '<unit id="usd"><measure>iso4217:USD</measure></unit><unit id="cad"><measure>iso4217:CAD</measure></unit>'
        + '<unit id="per"><divide><unitNumerator><measure>iso4217:USD</measure></unitNumerator><unitDenominator><measure>shares</measure></unitDenominator></divide></unit>'
        + "".join(
            f'<dei:{tag} contextRef="q">{v}</dei:{tag}>'
            for tag, v in (
                ("DocumentType", "10-Q"),
                ("DocumentFiscalPeriodFocus", "Q1"),
                ("DocumentFiscalYearFocus", "2026"),
                ("DocumentPeriodEndDate", f.end),
            )
        )
        + fact("Revenues", 240424000)
        + fact("NetIncomeLoss", 93951000)
        + fact("EarningsPerShareDiluted", 0.50, unit="per")
        + fact("Revenues", 999, context="foreign")
        + fact("Revenues", 888, context="segment")
        + fact("Revenues", 77, unit="cad")
        + fact("Revenues", 665, context="long")
        + "</xbrl>"
    ).encode()


def doc():
    return {
        "version": 1,
        "symbol": "NNN",
        "market": "US",
        "currency": "USD",
        "foreignReporter": False,
        "quality": {"issues": []},
        "split": {"adjusted": False, "events": []},
        "quarterly": {
            "end": [PR, NE],
            "fy": [2025, 2026],
            "fq": [4, 2],
            "values": {"revenue": [15, 20], "netIncome": [3, 4]},
        },
        "annual": {"end": [], "fy": [], "values": {}},
    }


def original(
    tag,
    v,
    st=ST,
    end=F.end,
    acc=F.accession,
    form="10-Q",
    fp="Q1",
    fy=2026,
    filed=F.filed,
):
    return src.Fact(tag, st, end, v, acc, filed, form, fy=fy, fp=fp)


class OriginalQuarters(unittest.TestCase):
    def test_nnn_missing_companyfacts_original_and_cik_period_unit_dimension(self):
        d = doc()
        original_list = src.Listing(listing(), CIK)
        counts, why, _ = qr.recover(d, [], original_list, lambda f: xml(f))
        self.assertEqual((counts["filed-xbrl"], counts["cells"], why), (1, 3, {}))
        q = d["quarterly"]
        self.assertEqual(q["end"], [PR, F.end, NE])
        self.assertEqual(q["values"]["revenue"], [15, 240424000, 20])
        self.assertEqual(q["values"]["netIncome"][1], 93951000)
        self.assertEqual(q["values"]["epsDiluted"], [None, 0.5, None])
        self.assertEqual(q["filedQuarter"][1]["source"], F.url(True))
        self.assertEqual(q["fy"], [2025, 2026, 2026])
        before = deepcopy(d)
        self.assertEqual(sum(qr.recover(d, [], original_list, lambda f: self.fail())[0].values()), 0)
        self.assertEqual(before, d)
        with self.assertRaises(ValueError):
            src.parse_xml(
                xml(),
                src.Filing(999999, F.end, F.accession, F.form, F.filed, F.primary),
            )
        with self.assertRaises(ValueError):
            src.parse_xml(xml().replace(b"2026-03-31", b"2025-03-31"), F)
        with self.assertRaises(ValueError):
            src.parse_xml(b"<!DOCTYPE xbrl>" + xml(), F)

    def test_exact_companyfacts_first_without_network_and_never_from_ytd_eps(self):
        facts = [
            original("NetIncomeLoss", -2),
            original("Revenues", 0),
            original("EarningsPerShareDiluted", 1, "2025-09-01"),
        ]
        d = doc()
        self.assertTrue(qr.local_complete(d, facts, CIK, False))
        counts, *_ = qr.recover(d, facts, src.Listing(None, CIK), lambda f: self.fail(), False, CIK)
        self.assertEqual(counts["companyfacts"], 1)
        self.assertEqual(d["quarterly"]["values"]["revenue"], [15, 0, 20])
        self.assertNotIn("epsDiluted", d["quarterly"]["values"])
        self.assertFalse(
            qr.local_complete(
                doc(),
                [
                    original("Revenues", 1, fy=2027),
                    original("NetIncomeLoss", 2, fy=2027),
                ],
                CIK,
                False,
            )
        )

    def test_verified_later_10q_can_supply_a_direct_pre_ipo_comparative_without_an_original(
        self,
    ):
        l = listing()
        for rows in l["filings"]["recent"].values():
            del rows[2]
        later = original(
            "NetIncomeLoss",
            -15,
            acc="0001193125-26-000005",
            fp="Q2",
            filed="2026-08-31",
        )
        d = doc()
        listed = src.Listing(l, CIK)
        c, _, absent = qr.recover(d, [later], listed, lambda _: self.fail())
        self.assertEqual((c["companyfacts-comparative"], c["cells"], absent), (1, 1, {}))
        self.assertEqual(d["quarterly"]["values"]["netIncome"], [3, -15, 4])
        self.assertIsNone(d["quarterly"]["values"]["revenue"][1])
        self.assertEqual(d["quarterly"]["filedQuarter"][1]["filedReportEnd"], NE)
        for wrong in [
            original("NetIncomeLoss", 1),
            original(
                "NetIncomeLoss",
                5,
                st="2026-01-04",
                acc=later.accession,
                filed=later.filed,
            ),
        ]:
            self.assertFalse(qr.recover(doc(), [wrong], listed, lambda _: self.fail())[0])
        self.assertFalse(qr.recover(doc(), [later], src.Listing(None, CIK), lambda _: self.fail(), cik=CIK)[0])

    def test_no_10q_only_with_complete_submissions_and_no_transition(self):
        l = listing()
        for rows in l["filings"]["recent"].values():
            del rows[2]
        good = src.Listing(l, CIK)
        d = doc()
        key = f"q:{PR}/{NE}"
        self.assertTrue(good.no_quarter(PR, NE))
        counts, why, absence = qr.recover(d, [], good, lambda _: self.fail())
        self.assertEqual((counts, why[key], absence[key]["cik"]), (Counter(), "no-filed-period", CIK))
        for bad in [
            None,
            {"cik": "999", "filings": l["filings"]},
            {
                **l,
                "filings": {
                    **l["filings"],
                    "files": [{"filingFrom": "2025-01-01", "filingTo": NE}],
                },
            },
        ]:
            self.assertEqual(
                qr.recover(doc(), [], src.Listing(bad, CIK), lambda f: self.fail(), False, CIK)[1][key],
                "filing-list-pending",
            )
        legacy = {"gaps": {"no-filed-period": [key]}}
        self.assertIn("filing-list-pending", history.verified_gap_groups(legacy, d))
        self.assertIn(
            "no-filed-period",
            history.verified_gap_groups(legacy, {**d, "secAbsentPeriods": absence}),
        )
        d["quarterly"]["fq"] = [1, 1]
        self.assertEqual(qr.recover(d, [], good, lambda f: self.fail())[1][key], "calendar-change")

    def test_partial_multi_quarter_gap_reindexes_residual_in_first_replay(self):
        d = doc()
        d["quarterly"]["end"] = [PR, "2026-09-30"]
        d["quarterly"]["fq"] = [4, 3]
        # Only Q1 has filed single-quarter numbers. The Q2 target now starts AFTER Q1.
        li = src.Listing(listing(), CIK)
        count, why, _ = qr.recover(d, [original("NetIncomeLoss", 10)], li, lambda _: None)
        self.assertEqual(count["quarters"], 1)
        self.assertEqual(why, {f"q:{F.end}/2026-09-30": "filing-list-pending"})
        self.assertEqual(qr.recover(d, [original("NetIncomeLoss", 10)], li, lambda _: None)[1], why)

    def test_same_filing_same_basis_difference_only_three_additive_fields(self):
        prev = "2026-03-31"
        end = NE
        acc = F.accession

        def pair(tag, val):
            return [original(tag, 50, ST, prev, acc), original(tag, val, ST, end, acc)]

        facts = (
            pair("Revenues", 120)
            + pair("NetIncomeLoss", 45)
            + pair("NetCashProvidedByUsedInOperatingActivities", 64)
            + pair("EarningsPerShareDiluted", 55)
        )
        self.assertEqual(
            qr.cumulative(facts, prev, end, 2, acc)[0],
            {"revenue": 70, "netIncome": -5, "operatingCashFlow": 14},
        )
        for mismatch in [
            [
                original("Revenues", 50, ST, prev, acc),
                original("Revenues", 120, ST, end, "0000000000-26-000011"),
            ],
            [
                original("Revenues", 50, "2025-12-31", prev, acc),
                original("Revenues", 120, ST, end, acc),
            ],
        ]:
            self.assertEqual(qr.cumulative(mismatch, prev, end, 2, acc), ({}, {}))
        d = doc()
        d["quarterly"].update(end=[prev, "2026-09-30"], fy=[2026, 2026], fq=[1, 3])
        f = src.Filing(CIK, end, acc, "10-Q", "2026-08-01", "q.htm")
        listed = src.Listing(listing(f), CIK)
        listed.rows = [f]
        c = qr.recover(d, facts, listed, lambda _: None)[0]
        self.assertEqual(c["same-filing-ytd-difference"], 1)
        self.assertNotIn("epsDiluted", d["quarterly"]["values"])

    def test_mixed_q4_repair_and_recovery_respect_each_others_filing_receipts(self):
        import sec_q4_repair
        from tests.test_sec_q4_repair import M, TODAY, sample

        plain, facts = sample()
        q = plain["quarterly"]
        # Control: the old mixed-version subtraction IS still repaired by #1150.
        fixed = sec_q4_repair.repair_document(plain, facts, TODAY)
        self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], 20_367 * M)
        self.assertTrue(qr.proven_quarter_revenue(fixed["quarterly"], 3))
        # A numeric coincidence does not disprove an original-instance cell missing from companyfacts.
        q[qr.RECEIPT] = [None] * 3 + [{"method": "filed-xbrl", "fields": {"revenue": "Revenues"}}]
        self.assertIsNone(sec_q4_repair.repair_document(plain, facts, TODAY))
        q[qr.RECEIPT][-1]["fields"] = {"operatingCashFlow": "NetCashProvidedByUsedInOperatingActivities"}
        self.assertTrue(sec_q4_repair.repair_document(plain, facts, TODAY))

    def test_proved_negative_q4_is_not_invalidated_by_another_filings_arithmetic(self):
        d = doc()
        q = d["quarterly"]
        q.update(end=["2025-09-30", PR], fy=[2025, 2025], fq=[3, 4], values={"revenue": [15, -10]})
        d["annual"].update(end=[PR], fy=[2025], values={"revenue": [50]})
        self.assertTrue(qr.wrong_scope_candidates(d))
        for key, mark in [
            (qr.RECEIPT, {"fields": {"revenue": "Revenues"}}),
            ("secFilingBasis", {"nineMonthAccn": F.accession, "q4Evidence": {"revenue": {}}}),
            ("secFilingBasis", {"nineMonthAccn": F.accession, "reportedFields": ["revenue"]}),
        ]:
            with self.subTest(key=key, mark=mark):
                q[key] = [None, mark]
                self.assertFalse(qr.wrong_scope_candidates(d))
                self.assertFalse(qr.potential_duration(d))
                del q[key]

    def test_partnership_all_three_tags_null_only_split_pairs_conflicts(self):
        lp = src.LP

        def proven(_):
            return {"symbol": "MPLX", "securityClass": "common-partnership-units"}

        for field, tags in lp.items():
            for tag in tags:
                d = doc()
                d["quarterly"].update(
                    end=[F.end],
                    fy=[2026],
                    fq=[1],
                    values={"netIncome": [3], "revenue": [15]},
                )
                facts = [original(tag, 1.2)]
                n = qr.supplement_units(d, facts, proven)
                self.assertEqual(n, 2 if tag == src.JOINT else 1)
                self.assertEqual(d["quarterly"]["values"][field], [1.2])
                self.assertEqual(qr.supplement_units(d, [original(tag, 99)]), 0)
        d = doc()
        d["quarterly"].update(end=[F.end], fy=[2026], fq=[1], values={"epsBasic": [3]})
        d["split"] = {"adjusted": True, "events": [["2026-05-01", 2]]}
        f1 = original(lp["epsDiluted"][0], 2.4)
        later = original(lp["epsDiluted"][0], 1.2, acc="0001193125-26-000099", filed="2026-08-02")
        self.assertEqual(qr.supplement_units(d, [f1], proven), 0)
        self.assertEqual(qr.supplement_units(d, [f1, later]), 0)
        self.assertEqual(qr.supplement_units(d, [f1, later], proven), 1)
        self.assertEqual(d["quarterly"]["values"], {"epsBasic": [3], "epsDiluted": [1.2]})

    def test_vylor_scope_exact_and_real_loss_retained_ant_not_deleted(self):
        d = doc()
        d["quarterly"].update(
            end=["2025-09-30", PR],
            fy=[2025, 2025],
            fq=[3, 4],
            values={"revenue": [2618000000, -3424000000]},
        )
        d["annual"].update(end=[PR], fy=[2025], values={"revenue": [10067000000]})
        f = src.Filing(
            2128626,
            "2026-09-30",
            "0002128626-26-000012",
            "10-Q",
            "2026-11-12",
            "vylr-20260930.htm",
        )
        f0 = src.Fact(
            "Revenues",
            "2025-01-01",
            "2025-09-30",
            13491000000,
            f.accession,
            f.filed,
            f.form,
            "vylr:CortevaInc.Member",
        )
        f1 = src.Fact(
            "Revenues",
            "2025-01-01",
            "2025-09-30",
            8161000000,
            f.accession,
            f.filed,
            f.form,
        )
        self.assertEqual(qr.protect_scope(d, [f0], f), 0)
        self.assertEqual(qr.protect_scope(d, [f1], f), 0)
        self.assertEqual(qr.protect_scope(d, [f0, f1], f), 1)
        self.assertIsNone(d["quarterly"]["values"]["revenue"][-1])
        self.assertTrue(fin.refuted(d, "quarterly", PR, "revenue", -3424000000))
        self.assertEqual(qr.protect_scope(d, [f0, f1], f), 0)
        d["quarterly"]["values"]["revenue"][-1] = -3424000000
        self.assertIsNone(fin.keep_filed_loss_signs(d, None)["quarterly"]["values"]["revenue"][-1])
        # ANT's prospectus explicitly says three months; magnitude jump alone never triggers quarantine.
        ant = doc()
        ant["quarterly"]["values"]["revenue"] = [2040000000, 16956000000]
        self.assertEqual(qr.wrong_scope_candidates(ant), [])
        d["quarterly"]["values"]["revenue"][-1] = -51
        self.assertEqual(qr.protect_scope(d, [f0, f1], f), 0)

    def test_http_budget_and_hard_stops_no_paid_or_live_network(self):
        for status, headers in [(429, {}), (403, {}), (503, {"Retry-After": "77"})]:
            calls = []

            def failed(req, timeout, calls=calls, status=status, headers=headers):
                calls.append(req)
                raise HTTPError(req.full_url, status, "hold", headers, BytesIO(b""))

            s = job.Source(
                fetch=failed,
                user_agent="Project test example@example.org",
                sleep=lambda _: None,
            )
            with self.assertRaisesRegex(job.Stop, "source-hold"):
                s.original(F)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].get_header("User-agent"))
        s = job.Source(fetch=lambda *_: self.fail(), user_agent="test contact@example.org")
        s.n = job.NET
        with self.assertRaisesRegex(job.Stop, "budget"):
            s.listing(CIK)

    def test_direct_comparative_companyfacts_and_conflicting_versions(self):
        d = doc()
        later = src.Filing(CIK, "2027-03-31", "0001193125-27-000083", "10-Q", "2027-04-30", "n.htm")
        others = [
            original("Revenues", 240424000, acc=later.accession, fy=2027, filed=later.filed),
            original(
                "NetIncomeLoss",
                93951000,
                acc=later.accession,
                fy=2027,
                filed=later.filed,
            ),
        ]
        l = src.Listing(listing(), CIK)
        l.rows.append(later)
        result = qr.recover(d, others, l, lambda f: self.fail("original not required"))
        self.assertEqual(result[0]["companyfacts"], 1)
        self.assertEqual(
            d["quarterly"]["filedQuarter"][1]["comparativeFilings"]["revenue"]["source"],
            later.url(),
        )
        self.assertNotIn(
            "revenue",
            qr.comparatives(
                doc(),
                [
                    *others,
                    original("Revenues", 1, acc=later.accession, fy=2027, filed=later.filed),
                ],
                l,
                ST,
                F,
                False,
            )[0],
        )

    def test_actual_3_months_not_ytd_and_repeated_writes_preserve_verified_basis(self):
        d = doc()
        q = d["quarterly"]
        q.update(
            end=["2026-06-30", "2026-09-30"],
            fy=[2026, 2026],
            fq=[2, 3],
            values={"revenue": [11555000000, 16956000000]},
        )

        def fact(value, start):
            return original("Revenues", value, start, "2026-09-30", fp="Q3", filed="2026-11-04")

        facts = [fact(33242000000, ST), fact(16956000000, "2026-07-01")]
        self.assertEqual(qr.correct_duration(d, facts, CIK), 0)  # real ANT amounts: 3M growth is genuine
        q["values"]["revenue"][1] = 33242000000
        self.assertEqual(qr.correct_duration(d, facts, CIK), 1)
        self.assertEqual(q["values"]["revenue"][1], 16956000000)
        self.assertEqual(d["quality"]["revisions"][-1]["ytdStart"], ST)
        self.assertEqual(qr.correct_duration(d, facts, CIK), 0)
        q["values"]["revenue"][1] = 33242000000
        self.assertEqual(
            fin.keep_filed_loss_signs(d, None)["quarterly"]["values"]["revenue"][1],
            16956000000,
        )
        q["values"]["revenue"][1] = 33242000000
        self.assertEqual(qr.correct_duration(d, facts + [fact(33650000000, "2026-07-01")], CIK), 0)

    def test_common_unit_must_match_same_context_security_title(self):
        fields = b'<dei:Security12bTitle contextRef="q">Common units representing limited partner interests</dei:Security12bTitle><dei:TradingSymbol contextRef="q">NGL</dei:TradingSymbol><dei:Security12bTitle contextRef="long">Preferred units</dei:Security12bTitle><dei:TradingSymbol contextRef="long">NGL-PB</dei:TradingSymbol>'
        body = xml().replace(b"</xbrl>", fields + b"</xbrl>")
        self.assertTrue(src.common_lp_symbol(body, F, "NGL"))
        self.assertFalse(src.common_lp_symbol(body, F, "NGL-PB"))
        self.assertFalse(src.common_lp_symbol(body.replace(b"Preferred units", b"Other common units"), F, "NGL"))
        self.assertFalse(src.common_lp_symbol(b"", F, "NGL"))

    def test_single_ticker_is_not_proof_of_ordinary_units_and_both_filing_dates_must_match(self):
        later = src.Filing(CIK, "2027-03-31", "0001193125-27-000083", "10-Q", "2027-04-30", "a.htm")
        fact = original(src.LP["epsBasic"][0], 0.86, acc=later.accession, filed=later.filed, fy=2027)
        filed = src.Listing(listing(), CIK)
        filed.rows.append(later)

        def cover(f, name):
            fields = f'<dei:Security12bTitle contextRef="q">{name}</dei:Security12bTitle><dei:TradingSymbol contextRef="q">TEST</dei:TradingSymbol>'
            return xml(f).replace(b"</xbrl>", fields.encode() + b"</xbrl>")

        source = job.Source(Path("unused"))
        for latest, past, ok in [
            ("Common units", "Common stock", False),
            ("Common stock", "Common units", False),
            ("Common units", "Preferred units", False),
            ("Common units", "Common units", True),
        ]:
            memory = {}
            with (
                patch.object(source, "listing", return_value=filed),
                patch.object(
                    source,
                    "original",
                    side_effect=lambda f, latest=latest, past=past: cover(f, latest if f is later else past),
                ),
            ):
                proof = job.ClassCheck(source, CIK, "TEST", memory)(fact)
                self.assertEqual(bool(proof), ok)
                if ok:
                    self.assertEqual(proof["periodClassSource"], F.url())
                    self.assertEqual(proof["classSource"], later.url())
                    self.assertTrue(job.ClassCheck(source, CIK, "TEST", memory)(fact))
        self.assertFalse(qr.supplement_units(doc(), [fact]))
        with patch.object(source, "listing", return_value=filed), patch.object(source, "original", return_value=None):
            memory = {}
            self.assertIsNone(job.ClassCheck(source, CIK, "TEST", memory)(fact))
            self.assertEqual(memory, {})
        only_basic = src.LP["epsBasic"][0]
        d = doc()
        d["quarterly"].update(end=[F.end], fy=[2026], fq=[1], values={})
        qr.supplement_units(d, [original(only_basic, 0.86)], lambda _: {"symbol": "TEST"})
        self.assertEqual(d["quarterly"]["values"], {"epsBasic": [0.86]})

    def test_unavailable_class_file_retries_later_without_starving_other_periods(self):
        source = job.Source(user_agent="test contact@example.org")
        certs = {}
        key = f"{CIK}/TEST/{F.accession}"
        with patch.object(source, "original", return_value=None) as missing:
            self.assertFalse(job.ClassCheck(source, CIK, "TEST", certs).issuer_class(F))
            self.assertGreater(src.day(certs[key]), date.today())
            self.assertFalse(job.ClassCheck(source, CIK, "TEST", certs).issuer_class(F))
            self.assertEqual(missing.call_count, 1)
            certs[key] = "2000-01-01"
            self.assertFalse(job.ClassCheck(source, CIK, "TEST", certs).issuer_class(F))
            self.assertEqual(missing.call_count, 2)

    def test_contact_hold_and_retry_after_survive_new_runners(self):
        with patch.dict("os.environ", {"SEC_USER_AGENT": ""}):
            s = job.Source(fetch=lambda *_: self.fail())
            with self.assertRaisesRegex(job.Stop, "source-hold"):
                s.listing(CIK)
        s = job.Source(user_agent="test contact@example.org")
        with self.assertRaisesRegex(job.Stop, "source-hold"):
            s.hold({"Retry-After": "3600"})
        self.assertGreater(s.not_before, job.time.time() + 3500)
        self.assertEqual(s.n, 0)
        with self.assertRaisesRegex(job.Stop, "source-hold"):
            s.original(F)
        self.assertEqual(s.n, 0)

    # NNN's real quarter has a receipt by now; this is about reading the original.
    @patch.object(job.receipts, "ledger", lambda: {"checkedOn": "2026-12-27", "rows": [], "checked": {}})
    def test_real_scheduled_entrypoint_resume_and_idempotent_offline_replay(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            directory = p / "financials"
            directory.mkdir()
            (directory / "index.json").write_text(
                json.dumps({"usSecGaps": {"items": {"NNN": {"gaps": {"no-filed-period": [f"q:{PR}/{NE}"]}}}}})
            )
            (directory / "NNN.json").write_text(json.dumps(doc()))
            (p / f"sub-{CIK}").write_text(json.dumps(listing()))
            (p / (F.accession + ".xml")).write_bytes(xml())
            with ZipFile(p / "facts.zip", "w") as z:
                z.writestr(f"CIK{CIK:010d}.json", json.dumps({"cik": CIK, "facts": {}}))
            archive = sec_client.FactsArchive(p / "facts.zip")
            self.addCleanup(archive.members.close)
            actual = job.run(directory, archive, {"NNN": str(CIK)}, job.Source(p), date(2026, 12, 26))
            self.assertEqual(actual["quarters"], 1)
            self.assertEqual(
                json.loads((directory / "index.json").read_bytes())[job.KEY]["periods"],
                "NNN",
            )
            saved = {x: x.read_bytes() for x in directory.iterdir()}
            second = job.run(directory, archive, {"NNN": str(CIK)}, job.Source(p), date(2026, 12, 26))
            self.assertEqual(second["changedSymbols"], 0)
            self.assertEqual(saved, {x: x.read_bytes() for x in directory.iterdir()})
            # A truncated submissions response or absence of cached XML never calls a live network.
            with patch.object(job, "urlopen", side_effect=AssertionError("no HTTP")):
                self.assertIsNone(job.Source(p).get("nonexistent", "unused", "application/xml"))


if __name__ == "__main__":
    unittest.main()
