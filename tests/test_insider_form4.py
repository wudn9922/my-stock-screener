from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from insider_form4 import FormError, aggregate, parse_filing, parse_form_index

FIXTURE = (Path(__file__).parent / "fixtures/sec_ownership/form4.xml").read_bytes()
RECORD = {"accession": "0001090001-26-000001", "form": "4", "filed": "2026-11-27"}
TODAY = date(2026, 12, 1)


class Form4Test(unittest.TestCase):
    def test_wrapped_form_index_before_company_cutover(self):
        # SEC daily-index/2026/QTR4/form.20261204.idx, trailing spaces removed.
        index = (
            b"Form Type   Company Name                                                  CIK\n"
            b"      Date Filed  File Name\n"
            + b"-" * 141 + b"\n"
            b"4                AFLAC INC                                                     4977        20261204    "
            b"edgar/data/4977/0001104659-26-134601.txt\n"
        )
        day = date(2026, 12, 4)
        self.assertEqual(list(parse_form_index(index, day)), ["0001104659-26-134601"])
        with self.assertRaises(FormError):
            parse_form_index(index.replace(b"CIK\n", b"\n"), day)

    def test_daily_form_index_is_structural_and_deduplicates_joint_filers(self):
        raw = b"""Description: Daily Form Index of EDGAR Dissemination Feed
Form Type   Company Name                               CIK       Date Filed  Filename
--------------------------------------------------------------------------------
4           EXAMPLE ISSUER INC                         1090001   20261127    edgar/data/1090001/0001090001-26-000001.txt
4           EXAMPLE OWNER                              1970001   2026-11-27  edgar/data/1970001/0001090001-26-000001.txt
4/A         OTHER AMENDED ISSUER                       1090002   2026-11-27  edgar/data/1090002/0001090002-26-000002.txt
40-F        OTHER                                      2034444   20261127    edgar/data/2034444/0001090001-26-000003.txt
"""
        rows = parse_form_index(raw, date(2026, 11, 27))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[RECORD["accession"]]["filed"], "2026-11-27")
        self.assertEqual(rows["0001090002-26-000002"]["form"], "4/A")
        with self.assertRaises(FormError):
            parse_form_index(raw.replace(b".txt", b".json"), date(2026, 11, 27))
        with self.assertRaises(FormError):
            parse_form_index(b"<html>Proxy error</html>", date(2026, 11, 27))

    def test_ownership_xml_purchase_rows_only_and_no_late_or_zero_price(self):
        raw = b"<SEC-DOCUMENT><DOCUMENT><TEXT><XML>" + FIXTURE + b"</XML></TEXT></DOCUMENT>"
        filing = parse_filing(raw, RECORD)
        row = aggregate([filing], {"EXMP"}, TODAY)["EXMP"]
        self.assertEqual(row["totalAmount"], 1785)
        self.assertEqual(row["insiders"], [{"name": "EXAMPLE OWNER", "title": "CFO", "amount": 1785, "lastDate": "2026-11-24"}])
        self.assertFalse(row["clusterBuy"])
        self.assertEqual(aggregate([filing], {"VALID"}, TODAY), {})

    def test_amendment_replaces_corrected_rows_without_duplicating_standalone_purchases(self):
        doc = parse_filing(FIXTURE, RECORD)
        first = FIXTURE.split(b"        </nonDerivativeTransaction>")[0]
        amend = ((first + b"        </nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>")
                 .replace(b"<documentType>4</documentType>", b"<documentType>4/A</documentType><dateOfOriginalSubmission>2026-11-27</dateOfOriginalSubmission>")
                 .replace(b"<value>100</value>", b"<value>150</value>"))
        record = {**RECORD, "accession": "0001090001-26-000027", "form": "4/A", "filed": "2026-11-30"}
        fixed = parse_filing(amend, record)
        self.assertEqual(aggregate([doc, fixed], {"EXMP"}, TODAY)["EXMP"]["totalAmount"], 2310)
        # An amendment changing the filing-wide checkbox suppresses original as well as amended rows.
        flagged = parse_filing(amend.replace(b"<aff10b5One>0", b"<aff10b5One>true"), record)
        self.assertEqual(aggregate([doc, flagged], {"EXMP"}, TODAY), {})
        # No known original is not evidence of an independent purchase.
        self.assertEqual(aggregate([fixed], {"EXMP"}, TODAY), {})

    def test_cluster_counts_distinct_recent_ciks_not_lines_or_joint_accounts(self):
        records = [parse_filing(FIXTURE.replace(b"0001970001", f"000197000{i}".encode()), {**RECORD, "accession": f"0001090001-26-00000{i}"}) for i in range(1, 4)]
        self.assertTrue(aggregate(records, {"EXMP"}, TODAY)["EXMP"]["clusterBuy"])
        self.assertFalse(aggregate(records[:2], {"EXMP"}, TODAY)["EXMP"]["clusterBuy"])
        self.assertFalse(aggregate(records, {"EXMP"}, date(2026, 12, 24))["EXMP"]["clusterBuy"])
        records[0]["owners"].update(records[1]["owners"])
        self.assertFalse(aggregate(records, {"EXMP"}, TODAY)["EXMP"]["clusterBuy"])
