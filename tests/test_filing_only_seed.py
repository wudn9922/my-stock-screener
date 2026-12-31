"""Test the SEC-only first-file path; values below are small synthetic filed facts, not issuer overrides."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_fill_us_sec_coverage import FakeSec
import fill_us_sec_coverage as coverage
import filing_only_seed as first
import refresh_sec_eps_gaps
from scripts import build_statement_gaps as gaps


class SeedTests(unittest.TestCase):
    now = datetime(2026, 8, 31, tzinfo=timezone.utc)
    acc = "0000123456-26-000001"
    cik = "0000123456"

    def sample(self, *, form="10-Q", namespace="us-gaap", curr="USD", bdc=False):
        self.doc = {
            "cik": 123456,
            "sic": "7372",
            "name": "Example Corp.",
            "tickers": ["EXAM"],
            "fiscalYearEnd": "1231",
            "filings": {
                "recent": {
                    "accessionNumber": [self.acc],
                    "form": [form],
                    "filingDate": ["2026-07-29"],
                    "reportDate": ["2026-06-30"],
                    "fileNumber": ["814-00731" if bdc else "001-04999"],
                }
            },
        }
        self.fact = {
            "accn": self.acc,
            "form": form,
            "filed": "2026-07-29",
            "start": "2026-04-01",
            "end": "2026-06-30",
            "val": 123,
        }
        tags = (
            ("GrossInvestmentIncomeOperating", "NetIncomeLoss")
            if bdc
            else (
                ("Revenues", "NetIncomeLoss")
                if namespace == "us-gaap"
                else ("Revenue", "ProfitLossAttributableToOwnersOfParent")
            )
        )
        self.gaap = {t: {"units": {curr: [dict(self.fact, val=123 if i == 0 else -39)]}} for i, t in enumerate(tags)}
        self.facts = {"cik": 123456, "facts": {namespace: self.gaap}}
        return tags

    def build(self):
        return first.build("EXAM", self.cik, self.doc, self.facts, self.now, first.bdc(self.doc))

    def test_bdc_reported_pair_only_sec_filing_receipt_no_commercial_sales_or_estimated_eps(self):
        self.sample(bdc=True)
        file = self.build()
        self.assertEqual(file["statementBasis"], "bdc-investment-operations")
        self.assertEqual(
            file["quarterly"]["values"], {"bdcInvestmentIncome": [123], "bdcNetAssetsFromOperations": [-39]}
        )
        self.assertEqual(file["quarterly"]["filingAccession"], [self.acc])
        self.assertFalse(refresh_sec_eps_gaps.eligible(file, "EXAM"))
        self.assertTrue(first.extends(file, self.build()))
        changed = deepcopy(file)
        changed["quarterly"]["values"]["bdcInvestmentIncome"] = [124]
        self.assertFalse(first.extends(file, changed))

    def test_gap_replay_includes_unchecked_new_listing_and_skips_existing_documents(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "financials"
            folder.mkdir()
            (folder / "FILE.json").write_text('{"version":1}')
            (root / "universe.json").write_text(
                json.dumps(
                    {"fields": ["symbol"], "markets": {"US": {"scope": "full", "rows": [["FILE"], ["NEW"], ["HELD"]]}}}
                )
            )
            (folder / "index.json").write_text(
                json.dumps({coverage.STATE: {"files": {"HELD": {"outcome": "no-facts"}}}})
            )
            first = gaps.build(root, self.now.date())
            second = gaps.build(root, self.now.date())
            self.assertEqual(first, second)
            self.assertEqual(
                first["companies"], {"NEW": {"missingFile": "file-pending"}, "HELD": {"missingFile": "file-no-facts"}}
            )

    def test_closed_fund_and_withdrawn_election_not_bdc(self):
        self.sample(bdc=True)
        self.doc["filings"]["recent"]["form"] = ["N-2"]
        self.assertFalse(first.bdc(self.doc))
        self.sample(bdc=True)
        self.doc["filings"]["recent"]["accessionNumber"].append("0000123456-26-000002")
        self.doc["filings"]["recent"]["form"].append("N-54C")
        self.doc["filings"]["recent"]["filingDate"].append("2026-08-15")
        self.assertFalse(first.bdc(self.doc))

    def test_missing_partner_ytd_wrong_issuer_currency_and_conflicts_never_filled(self):
        for scenario in (
            "cik",
            "ticker",
            "different-period",
            "different-currency",
            "partial",
            "conflicting",
            "ytd",
            "dimension",
            "wrong accession",
        ):
            with self.subTest(scenario=scenario):
                _, ni = self.sample(bdc=True)
                target = self.gaap[ni]["units"]["USD"][0]
                if scenario == "cik":
                    self.facts["cik"] = 776
                if scenario == "ticker":
                    self.doc["tickers"] = ["EXM2"]
                if scenario == "different-period":
                    target["start"] = "2026-04-02"
                if scenario == "different-currency":
                    self.gaap[ni]["units"] = {"EUR": [target]}
                if scenario == "partial":
                    del self.gaap[ni]
                if scenario == "conflicting":
                    self.gaap[ni]["units"]["USD"].append(dict(target, val=-12))
                if scenario == "ytd":
                    target["start"] = "2026-01-01"
                if scenario == "dimension":
                    target["segment"] = "subsidiary"
                if scenario == "wrong accession":
                    target["accn"] = "0000123456-26-000002"
                self.assertIsNone(self.build())

    def test_f1_requires_name_and_explicit_non_shell_same_accession_original_currency(self):
        self.sample(form="F-1", namespace="ifrs-full", curr="KRW")
        self.assertIsNone(self.build())
        self.facts["facts"]["dei"] = {
            k: {"units": {"pure": [dict(self.fact, val=v)]}}
            for k, v in {"EntityRegistrantName": "Example Corp.", "EntityShellCompany": "false"}.items()
        }
        result = self.build()
        self.assertEqual(result["currency"], "KRW")
        self.assertTrue(result["foreignReporter"])
        self.assertEqual(result["quarterly"]["values"], {"revenue": [123], "netIncome": [-39]})
        self.doc["formerNames"] = [{"name": "Different predecessor"}]
        self.assertIsNone(self.build())

    def test_existing_bounded_rotation_writes_once_then_retains_identical_file(self):
        self.sample(bdc=True)
        with TemporaryDirectory() as td:
            out = Path(td) / "financials"
            out.mkdir()
            listed = {"EXAM": {"cap": 1, "name": "Example Corp.", "bars": 252}}
            state, index = {}, {"version": 1, "items": {}}
            index[coverage.STATE] = state
            client = FakeSec({"EXAM": (self.cik, self.doc, self.facts)})

            def run(now):
                return coverage.run_files(out, index, state, listed, now, client, lambda: 0, max_checks=1)

            self.assertEqual(run(self.now)["written"], 1)
            saved = (out / "EXAM.json").read_bytes()
            self.assertEqual(run(self.now)["checked"], 0)
            self.assertEqual(run(self.now.replace(month=10))["written"], 0)
            self.assertEqual((out / "EXAM.json").read_bytes(), saved)
            self.assertEqual(client.calls, [(1, self.cik), (2, self.cik)] * 2)
