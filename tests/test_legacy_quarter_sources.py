"""Focused legacy SEC filing discovery/identity tests; never network or published data."""
from copy import deepcopy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
import filed_quarter_sources as src
from tests.test_filed_quarter_recovery import xml

CIK = 751364
PRE = "2015-09-30"
MISSING = "2015-12-31"
FOLLOW = "2016-03-31"
PAGE = f"CIK{CIK:010d}-submissions-001.json"
F = src.Filing(CIK, MISSING, "0001193125-16-000003", "10-K", "2016-02-20", "report.htm")


def block(rows):
    return dict(zip((*src.LIST_COLUMNS, "items"), list(map(list, zip(*rows, strict=True))), strict=True))


def fixture():
    # The quarterly report dates straddle a gap several years before the recent list.
    old = block([
        ("10-Q", "2015-11-01", PRE, "0001193125-15-000002", "q.htm", ""),
        ("8-K", "2016-01-05", "2016-01-05", "0001193125-16-000001", "k.htm", "5.06"),
        ("10-Q", "2016-04-28", FOLLOW, "0001193125-16-000004", "n.htm", ""),
        ("8-A12B", "2015-01-20", "", "0001193125-15-000001", "a.htm", ""),
    ])
    main = {
        "cik": str(CIK),
        "filings": {
            "recent": block([
                ("10-K", "2025-02-15", "2024-12-31", "0001193125-25-123456", "new.htm", ""),
            ]),
            "files": [
                {"name": PAGE, "filingFrom": "2015-01-20", "filingTo": "2016-04-28", "filingCount": 4},
            ],
        },
    }
    return main, old


def index(path=None, kind="EX-101.INS"):
    target = path or f"/Archives/edgar/data/{CIK}/{F.accession.replace('-', '')}/legacy-report.xml"
    return f"""<html><table><tr><td>5</td><td>XBRL instance</td>
<td><a href="{target}">legacy-report.xml</a></td><td>{kind}</td><td>1234</td></tr></table></html>""".encode()


class LegacySources(unittest.TestCase):
    def test_old_page_discovered_and_complete_proof(self):
        main, old = fixture()
        incomplete = src.Listing(main, CIK)
        self.assertEqual(incomplete.missing_pages(PRE, FOLLOW), [PAGE])
        self.assertFalse(incomplete.no_quarter(PRE, FOLLOW))
        listed = src.Listing(main, CIK, {PAGE: old})
        self.assertTrue(listed.valid)
        self.assertEqual(listed.missing_pages(PRE, FOLLOW), [])
        self.assertTrue(listed.covered(PRE, FOLLOW))
        self.assertTrue(listed.no_quarter(PRE, FOLLOW))
        self.assertFalse(listed.covered("2014-01-01", FOLLOW))
        self.assertIn(("8-K", "2016-01-05", "2016-01-05", "0001193125-16-000001", "5.06"), listed.other_forms)
        self.assertEqual(listed.first, "2015-01-20")
        self.assertEqual(listed.last, "2025-02-15")
        # An actual 10-K in the missing interval cannot be interpreted as "no filing".
        for col, v in zip((*src.LIST_COLUMNS, "items"), (F.form, F.filed, F.end, F.accession, F.primary, ""), strict=True):
            old[col].append(v)
        main["filings"]["files"][0]["filingCount"] = 5
        listed = src.Listing(main, CIK, {PAGE: old})
        self.assertIn(F, listed.rows)
        self.assertFalse(listed.no_quarter(PRE, FOLLOW))

    def test_truncation_bad_bounds_wrong_issuer_and_conflicting_accession(self):
        main, page = fixture()
        for modifier in ("truncated", "range", "wrong-cik", "unsafe-path", "count"):
            copy, old = deepcopy(main), deepcopy(page)
            d = copy["filings"]["files"][0]
            if modifier == "truncated":
                for values in old.values():
                    values.pop(0)
            elif modifier == "range":
                d["filingFrom"] = "2014-01-01"
            elif modifier == "wrong-cik":
                d["name"] = "CIK0000000001-submissions-001.json"
            elif modifier == "unsafe-path":
                d["name"] = f"../{PAGE}"
            else:
                d["filingCount"] = True
            listed = src.Listing(copy, CIK, {d["name"]: old})
            self.assertFalse(listed.no_quarter(PRE, FOLLOW), modifier)
        older = deepcopy(page)
        older["accessionNumber"][0] = main["filings"]["recent"]["accessionNumber"][0]
        self.assertFalse(src.Listing(main, CIK, {PAGE: older}).valid)

    def test_unread_historical_shard_between_neighbor_filing_dates_blocks_absence(self):
        main, page = fixture()
        # Another shard which has filings after the next fiscal end, but before that end's 10-Q.
        # A report in this shard might also report the missing prior period (late filing).
        other = f"CIK{CIK:010d}-submissions-002.json"
        main["filings"]["files"].append(
            {"name": other, "filingFrom": "2016-04-10", "filingTo": "2016-04-15", "filingCount": 2}
        )
        listed = src.Listing(main, CIK, {PAGE: page})
        self.assertIn(other, listed.missing_pages(PRE, FOLLOW))
        self.assertFalse(listed.no_quarter(PRE, FOLLOW))
        # Older page outside the possible filing window is not requested.
        main["filings"]["files"][1].update(filingFrom="2000-01-01", filingTo="2010-12-31")
        self.assertEqual(src.Listing(main, CIK, {PAGE: page}).missing_pages(PRE, FOLLOW), [])

    def test_projected_submissions_preserves_proof_and_items(self):
        main, page = fixture()
        main["irrelevant"] = "body not needed"
        page["filmNumber"] = ["unused"] * len(page["form"])
        main, old = src.project_submissions(main), src.project_submissions(page, historical=True)
        self.assertNotIn("irrelevant", main)
        self.assertNotIn("filmNumber", old)
        self.assertTrue(src.Listing(main, CIK, {PAGE: old}).no_quarter(PRE, FOLLOW))

    def test_public_float_is_positive_dated_issuer_evidence_not_quarter_value(self):
        def row(**changes):
            return {"end": "2015-06-30", "filed": "2016-02-20", "accn": F.accession,
                    "form": "10-K", "val": 190000000, **changes}
        item = {"cik": CIK, "facts": {"dei": {"EntityPublicFloat": {"units": {"USD": [
            row(), row(val=0), row(form="10-Q"), row(start="2015-01-01"), row(filed="2015-02-01")
        ]}}}}}
        facts = src.company_facts(item, CIK)
        self.assertEqual(len(facts), 1)
        self.assertEqual((facts[0].tag, facts[0].start, facts[0].end, facts[0].value),
                         ("EntityPublicFloat", "2015-06-30", "2015-06-30", 190000000))
        self.assertFalse(src.company_facts(item, 99))
        self.assertNotIn("EntityPublicFloat", src.TAGS)

    def test_official_exhibit_not_guessed_filename(self):
        self.assertEqual(src.legacy_index_name(F), F.accession + "-index.htm")
        self.assertEqual(src.legacy_instance(index(), F), "legacy-report.xml")
        # Real ALNT 2011Q4 index has EX-101.INS both in Description and Type.
        alnt = src.Filing(46129, "2011-12-31", "0001047469-12-002529", "10-K", "2012-03-15", "a.htm")
        attachment = "/Archives/edgar/data/46129/000104746912002529/amot-20111231.xml"
        repeated = index(attachment).replace(b"XBRL instance", b"EX-101.INS")
        self.assertEqual(src.legacy_instance(repeated, alnt), "amot-20111231.xml")
        self.assertIsNone(src.legacy_instance(repeated.replace(b'<td>EX-101.INS</td><td>1234', b'<td>EX-101.CAL</td><td>1234'), alnt))
        self.assertNotEqual(F.url(True), F.document_url(src.legacy_instance(index(), F)))
        for wrong in (
            b"bad",
            index(kind="EX-101.CAL"),
            index(path=f"/Archives/edgar/data/999/{F.accession.replace('-', '')}/legacy-report.xml"),
            index(path=f"/Archives/edgar/data/{CIK}/999/legacy-report.xml"),
            index(path=f"/Archives/edgar/data/{CIK}/{F.accession.replace('-', '')}/../legacy-report.xml"),
            index(path=f"/Archives/edgar/data/{CIK}/{F.accession.replace('-', '')}/legacy-report.xml?foo=bar"),
            index(path=f"https://evil.example/Archives/edgar/data/{CIK}/{F.accession.replace('-', '')}/legacy-report.xml"),
            index() + index(path=f"/Archives/edgar/data/{CIK}/{F.accession.replace('-', '')}/another.xml"),
        ):
            self.assertIsNone(src.legacy_instance(wrong, F))

    def test_legacy_xbrl_contexts_units_and_old_taxonomy_namespaces(self):
        f = src.Filing(CIK, "2015-03-31", "0001193125-15-000004", "10-Q", "2015-05-12", "quarter.htm")
        blob = (xml(f).replace(b"2026-01-01", b"2015-01-01")
                .replace(b"2025-07-01", b"2014-07-01")
                .replace(b">2026<", b">2015<")
                .replace(b"us-gaap/2025", b"us-gaap/2015-01-31")
                .replace(b"dei/2025", b"dei/2015-01-31")
                .replace(b"</xbrl>", b'<dei:EntityShellCompany contextRef="q">false</dei:EntityShellCompany></xbrl>'))
        # CPRT 2012-04-30 native XBRL instance has newline-wrapped period,
        # identity and metadata lexical values; formatting cannot change proof.
        import re
        spaced = re.sub(rb">(2015-0[13]-[03]1|2015-01-01|2015|10-Q|Q1|false|iso4217:USD|shares|0000751364)<",
                        rb">\n \1 \t\n<", blob)
        self.assertEqual(src.parse_xml(spaced, f), src.parse_xml(blob, f))
        for wrong in (spaced.replace(b"0000751364", b"0000751 364"),
                      spaced.replace(b"2015-03-31", b"2015- 03-31")):
            with self.assertRaises(ValueError):
                src.parse_xml(wrong, f)
        facts, focus = src.parse_xml(blob, f)
        self.assertFalse(any(r.value in (999, 888, 77) and not r.member for r in facts))
        values = {r.tag: r.value for r in facts if r.start == "2015-01-01" and not r.member}
        self.assertEqual(values, {"Revenues": 240424000, "NetIncomeLoss": 93951000, "EarningsPerShareDiluted": 0.5})
        self.assertEqual(focus["EntityShellCompany"], "false")
        self.assertEqual(focus["DocumentFiscalYearFocus"], "2015")
        without_shell = blob.replace(b'<dei:EntityShellCompany contextRef="q">false</dei:EntityShellCompany>', b"")
        cover = b'<context id="cover"><entity><identifier scheme="http://www.sec.gov/CIK">0000751364</identifier></entity><period><instant>2015-05-11</instant></period></context>'
        at_filing = without_shell.replace(b"</xbrl>", cover + b'<dei:EntityShellCompany contextRef="cover">0</dei:EntityShellCompany></xbrl>')
        self.assertEqual(src.parse_xml(at_filing, f)[1]["EntityShellCompany"], "false")
        future = at_filing.replace(b"2015-05-11", b"2015-05-13")
        self.assertNotIn("EntityShellCompany", src.parse_xml(future, f)[1])
        conflicting = at_filing.replace(b"</xbrl>", b'<dei:EntityShellCompany contextRef="q">true</dei:EntityShellCompany></xbrl>')
        self.assertNotIn("EntityShellCompany", src.parse_xml(conflicting, f)[1])
        with self.assertRaises(ValueError):
            src.parse_xml(blob.replace(b"0000751364", b"0000000001"), f)


if __name__ == "__main__":
    unittest.main()
