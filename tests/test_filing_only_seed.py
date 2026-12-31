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
        self.assertEqual(first.preserve_history(file, self.build()), file)
        changed = deepcopy(file)
        changed["quarterly"]["values"]["bdcInvestmentIncome"] = [124]
        self.assertIsNone(first.preserve_history(file, changed))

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

    def test_elected_by_n54a_even_when_10q_uses_regular_exchange_file_number(self):
        self.sample(bdc=True)
        recent = self.doc["filings"]["recent"]
        recent["fileNumber"][0] = "001-33901"
        recent["accessionNumber"].append("0000123456-25-000002")
        recent["form"].append("N-54A")
        recent["filingDate"].append("2025-11-15")
        self.assertTrue(first.bdc(self.doc))
        self.assertEqual(self.build()["quarterly"]["values"]["bdcInvestmentIncome"], [123])
        recent["filingDate"][-1] = "2026-05-15"
        self.assertIsNone(self.build())  # do not label a pre-election or transition quarter.

    def test_one_period_cover_never_lends_bdc_evidence_to_other_accessions_or_debt(self):
        self.sample(bdc=True)
        doc = self.doc["filings"]["recent"]
        doc["fileNumber"][0] = "001-33901"
        proof = dict(
            kind="bdc",
            cik=self.cik,
            accession=self.acc,
            form="10-Q",
            filed="2026-07-29",
            checked="2026-08-01",
            fileNumber="001-33901",
            title="Common Stock",
            exchange="NASDAQ",
        )
        self.assertIsNone(
            first.listed_bdc_cover(self.cik, "EXAM", self.doc, {**proof, "title": "Senior Notes"}, self.now.date())
        )
        self.assertIsNone(
            first.listed_bdc_cover(self.cik, "EXAM", self.doc, {**proof, "filed": "2026-07-28"}, self.now.date())
        )
        self.assertIsNone(self.build())
        verified = first.listed_bdc_cover(self.cik, "EXAM", self.doc, proof, self.now.date())
        self.assertEqual(verified, self.acc)
        oldacc = "0000123456-26-000002"
        for k, v in (
            ("accessionNumber", oldacc),
            ("form", "10-Q"),
            ("filingDate", "2026-04-28"),
            ("reportDate", "2026-03-31"),
            ("fileNumber", "001-33901"),
        ):
            doc[k].append(v)
        for tag in self.gaap.values():
            rows = tag["units"]["USD"]
            rows.append(dict(rows[0], start="2026-01-01", end="2026-03-31", filed="2026-04-28", accn=oldacc))
        out = first.build("EXAM", self.cik, self.doc, self.facts, self.now, True, verified)
        self.assertEqual(out["quarterly"]["end"], ["2026-06-30"])

    def test_historical_period_not_in_recent_submission_response_survives_next_refresh(self):
        self.sample(bdc=True)
        old = self.build()
        new = deepcopy(old)
        new["quarterly"]["end"] = ["2026-09-30"]
        new["quarterly"]["filingAccession"] = ["0000123456-26-000004"]
        updated = first.preserve_history(old, new)
        self.assertEqual(updated["quarterly"]["end"], ["2026-06-30", "2026-09-30"])
        self.assertEqual(updated["quarterly"]["filingAccession"], [self.acc, "0000123456-26-000004"])
        self.assertEqual(updated, first.preserve_history(updated, new))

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
            state, index = (
                {"files": {"EXAM": {"checkedOn": self.now.date().isoformat(), "outcome": "investment-company"}}},
                {"version": 1, "items": {}},
            )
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
