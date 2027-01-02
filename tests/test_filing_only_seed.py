"""Test the SEC-only first-file path; values below are small synthetic filed facts, not issuer overrides."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_fill_us_sec_coverage import FakeSec
import fill_us_sec_coverage as coverage
import filing_only_seed as first
import preview_unfiled_statements as preview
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
        self.gaap = {
            t: {"units": {curr: [dict(self.fact, val=123 if i == 0 else -39)]}}
            for i, t in enumerate(tags)
        }
        self.facts = {"cik": 123456, "facts": {namespace: self.gaap}}
        return tags

    def build(self):
        return first.build(
            "EXAM", self.cik, self.doc, self.facts, self.now, first.bdc(self.doc)
        )

    def test_bdc_reported_pair_only_sec_filing_receipt_no_commercial_sales_or_estimated_eps(
        self,
    ):
        self.sample(bdc=True)
        file = self.build()
        self.assertEqual(file["statementBasis"], "bdc-investment-operations")
        self.assertEqual(
            file["quarterly"]["values"],
            {"bdcInvestmentIncome": [123], "bdcNetAssetsFromOperations": [-39]},
        )
        self.assertEqual(file["quarterly"]["filingAccession"], [self.acc])
        self.assertFalse(refresh_sec_eps_gaps.eligible(file, "EXAM"))
        self.assertEqual(first.preserve_history(file, self.build()), file)
        changed = deepcopy(file)
        changed["quarterly"]["values"]["bdcInvestmentIncome"] = [124]
        self.assertIsNone(first.preserve_history(file, changed))

    def test_gap_replay_includes_unchecked_new_listing_and_skips_existing_documents(
        self,
    ):
        with TemporaryDirectory() as td:
            root = Path(td)
            folder = root / "financials"
            folder.mkdir()
            (folder / "FILE.json").write_text('{"version":1}')
            (root / "universe.json").write_text(
                json.dumps(
                    {
                        "fields": ["symbol"],
                        "markets": {
                            "US": {
                                "scope": "full",
                                "rows": [["FILE"], ["NEW"], ["HELD"]],
                            }
                        },
                    }
                )
            )
            (folder / "index.json").write_text(
                json.dumps(
                    {coverage.STATE: {"files": {"HELD": {"outcome": "no-facts"}}}}
                )
            )
            first = gaps.build(root, self.now.date())
            second = gaps.build(root, self.now.date())
            self.assertEqual(first, second)
            self.assertEqual(
                first["companies"],
                {
                    "NEW": {"missingFile": "file-pending"},
                    "HELD": {"missingFile": "file-no-facts"},
                },
            )

    def test_fdic_and_occ_only_for_verified_ticker_and_issuer_when_no_sec_file(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            (root / "financials").mkdir()
            (root / "universe.json").write_text(
                json.dumps(
                    {
                        "fields": ["symbol", "name"],
                        "markets": {
                            "US": {
                                "rows": [
                                    ["ASBH", "American Savings Bank, N.A."],
                                    ["HIFS", "Hingham Institution for Savings"],
                                    ["FRBA", "Not the original bank"],
                                    ["SSBI", "Summit State Bank"],
                                ]
                            }
                        },
                    }
                )
            )
            (root / "financials/SSBI.json").write_text("{}")
            ledger = {
                key: {"outcome": "no-cik"} for key in ("ASBH", "HIFS", "FRBA", "SSBI")
            }
            self.assertEqual(
                gaps.missing_files(root, {coverage.STATE: {"files": ledger}}),
                {
                    "ASBH": "file-bank-occ-reports",
                    "HIFS": "file-bank-reports",
                    "FRBA": "file-no-cik",
                },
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
        self.assertEqual(
            self.build()["quarterly"]["values"]["bdcInvestmentIncome"], [123]
        )
        recent["filingDate"][-1] = "2026-05-15"
        self.assertIsNone(
            self.build()
        )  # do not label a pre-election or transition quarter.

    def test_one_period_cover_never_lends_bdc_evidence_to_other_accessions_or_debt(
        self,
    ):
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
            first.listed_bdc_cover(
                self.cik,
                "EXAM",
                self.doc,
                {**proof, "title": "Senior Notes"},
                self.now.date(),
            )
        )
        self.assertIsNone(
            first.listed_bdc_cover(
                self.cik,
                "EXAM",
                self.doc,
                {**proof, "filed": "2026-07-28"},
                self.now.date(),
            )
        )
        self.assertIsNone(self.build())
        verified = first.listed_bdc_cover(
            self.cik, "EXAM", self.doc, proof, self.now.date()
        )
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
            rows.append(
                dict(
                    rows[0],
                    start="2026-01-01",
                    end="2026-03-31",
                    filed="2026-04-28",
                    accn=oldacc,
                )
            )
        out = first.build(
            "EXAM", self.cik, self.doc, self.facts, self.now, True, verified
        )
        self.assertEqual(out["quarterly"]["end"], ["2026-06-30"])

    def test_historical_period_not_in_recent_submission_response_survives_next_refresh(
        self,
    ):
        self.sample(bdc=True)
        old = self.build()
        new = deepcopy(old)
        new["quarterly"]["end"] = ["2026-09-30"]
        new["quarterly"]["filingAccession"] = ["0000123456-26-000004"]
        updated = first.preserve_history(old, new)
        self.assertEqual(updated["quarterly"]["end"], ["2026-06-30", "2026-09-30"])
        self.assertEqual(
            updated["quarterly"]["filingAccession"], [self.acc, "0000123456-26-000004"]
        )
        self.assertEqual(updated, first.preserve_history(updated, new))

    def test_us_contract_revenue_cannot_be_a_partial_sales_subtotal(self):
        s, _ = self.sample()
        self.gaap["RevenueFromContractWithCustomerExcludingAssessedTax"] = (
            self.gaap.pop(s)
        )
        self.assertIsNone(self.build())
        self.gaap["CostOfRevenue"] = {"units": {"USD": [dict(self.fact, val=100)]}}
        self.gaap["GrossProfit"] = {"units": {"USD": [dict(self.fact, val=23)]}}
        self.assertEqual(self.build()["quarterly"]["values"]["revenue"], [123])
        self.gaap["CostsAndExpenses"] = {"units": {"USD": [dict(self.fact, val=100)]}}
        self.gaap["OperatingIncomeLoss"] = {"units": {"USD": [dict(self.fact, val=27)]}}
        self.assertIsNone(self.build())  # competing bridge disagrees.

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

    def test_f1_requires_name_and_explicit_non_shell_same_accession_original_currency(
        self,
    ):
        self.sample(form="F-1", namespace="ifrs-full", curr="KRW")
        self.assertIsNone(self.build())
        self.facts["facts"]["dei"] = {
            k: {"units": {"pure": [dict(self.fact, val=v)]}}
            for k, v in {
                "EntityRegistrantName": "Example Corp.",
                "EntityShellCompany": "false",
            }.items()
        }
        result = self.build()
        self.assertEqual(result["currency"], "KRW")
        self.assertTrue(result["foreignReporter"])
        self.assertEqual(
            result["quarterly"]["values"], {"revenue": [123], "netIncome": [-39]}
        )
        self.doc["formerNames"] = [{"name": "Different predecessor"}]
        self.assertIsNone(self.build())

    def test_same_accession_registration_instance_can_prove_non_shell_without_companyfacts_strings(
        self,
    ):
        self.sample(form="F-1", namespace="ifrs-full", curr="KRW")
        rec = self.doc["filings"]["recent"]
        rec.update(primaryDocument=["example.htm"], isInlineXBRL=[1])
        xml = b"""<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:dei="https://xbrl.sec.gov/dei/2026">
        <context id="C"><entity><identifier scheme="http://www.sec.gov/CIK">0000123456</identifier></entity></context>
        <dei:EntityRegistrantName contextRef="C">Example Corp.</dei:EntityRegistrantName>
        <dei:EntityShellCompany contextRef="C">false</dei:EntityShellCompany>
        <dei:EntityCentralIndexKey contextRef="C">123456</dei:EntityCentralIndexKey>
        <dei:DocumentType contextRef="C">F-1</dei:DocumentType></xbrl>"""
        url = f"https://www.sec.gov/Archives/edgar/data/123456/{self.acc.replace('-', '')}/example_htm.xml"
        fake = FakeSec({"EXAM": (self.cik, self.doc, self.facts)})

        def run(body):
            calls = []

            def read(f):
                calls.append(f.url(xml=True))
                return body

            doc, _, _ = coverage.check_listing(
                "EXAM",
                self.cik,
                {"name": "Example Corp.", "bars": 1},
                fake,
                self.now,
                None,
                read,
            )
            return doc, calls

        doc, calls = run(xml)
        self.assertEqual(calls, [url])
        self.assertEqual(doc["currency"], "KRW")
        for old, new in (
            (b"Example Corp.", b"Predecessor"),
            (b"false", b"true"),
            (b"0000123456", b"0000123457"),
            (b"<entity>", b"<entity><segment/>"),
            (b"F-1", b"S-1"),
        ):
            with self.subTest(old=old):
                self.assertIsNone(run(xml.replace(old, new))[0])
        self.doc["formerNames"] = [{"name": "Old shell"}]
        self.assertEqual(run(xml), (None, []))

    def test_offline_reads_sec_named_same_issuer_older_submission_pages_only(self):
        self.sample()
        key = "CIK" + self.cik
        oldpage = key + "-submissions-001.json"
        acc = "0000123456-15-000009"
        self.doc["filings"]["files"] = [
            {"name": oldpage},
            {"name": "CIK0000654321-submissions-001.json"},
        ]
        buf = BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr(key + ".json", json.dumps(self.doc))
            archive.writestr(
                oldpage,
                json.dumps(
                    {
                        "accessionNumber": [acc],
                        "form": ["10-K"],
                        "reportDate": ["2014-12-31"],
                    }
                ),
            )
        with ZipFile(buf) as archive:
            sub = preview.Offline(archive, None).get_json(
                coverage.market.SUBMISSIONS_URL.format(cik=self.cik)
            )
        self.assertEqual(first.recordset(sub)[acc]["reportDate"], "2014-12-31")
        self.assertEqual(first.recordset(sub)[acc]["filingDate"], "")

    def test_post_merger_issuer_cannot_borrow_a_same_cik_shell_quarter_or_yahoo_receipt(
        self,
    ):
        self.sample()
        recent = self.doc["filings"]["recent"]
        recent.update(items=[""])
        for key, val in (
            ("form", "8-K"),
            ("accessionNumber", "0000123456-26-000002"),
            ("filingDate", "2026-07-30"),
            ("reportDate", "2026-07-29"),
            ("items", "2.01,5.06"),
        ):
            recent[key].append(val)
        client = FakeSec({"EXAM": (self.cik, self.doc, self.facts)})

        def run():
            return coverage.check_listing(
                "EXAM",
                self.cik,
                {"name": "Example Corp.", "bars": 252},
                client,
                self.now,
                None,
            )

        self.assertEqual(
            run(), (None, "successor-unverified", None)
        )  # old shell quarter
        recent["filingDate"][1] = "2026-05-01"
        self.assertEqual(
            run(), (None, "successor-unverified", None)
        )  # straddles closing
        recent["filingDate"][1] = "2026-03-15"
        self.assertEqual(run()[0]["quarterly"]["end"], ["2026-06-30"])
        recent["items"][1] = (
            "2.01"  # routine acquisition is not in itself a shell transition
        )
        self.assertFalse(first.identity_boundary(self.doc))

    def test_foreign_successor_without_an_8k_is_bounded_by_the_delisting_at_its_rename(self):
        """Spring Valley → General Fusion: no 8-K, only the old listing removed on the day of the new name."""
        self.sample()
        recent = self.doc["filings"]["recent"]
        for key, val in (("form", "25-NSE"), ("accessionNumber", "0000123456-26-000002"),
                         ("filingDate", "2026-07-10"), ("reportDate", "")):
            recent[key].append(val)
        self.assertEqual(first.identity_boundary(self.doc), "")  # e.g. warrants removed, same issuer
        for name, to, want in [("Spring Valley Acquisition Corp", "2026-07-10T04:00:00.000Z", "2026-07-10"),
                               ("Spring Valley Acquisition Corp", "2026-02-01T05:00:00.000Z", ""),
                               ("EXAMPLE CORP", "2026-07-10T04:00:00.000Z", "")]:
            with self.subTest(name=name, to=to):
                self.doc["formerNames"] = [{"name": name, "to": to}]
                self.assertEqual(first.identity_boundary(self.doc), want)

    def test_existing_bounded_rotation_writes_once_then_retains_identical_file(self):
        self.sample(bdc=True)
        with TemporaryDirectory() as td:
            out = Path(td) / "financials"
            out.mkdir()
            listed = {"EXAM": {"cap": 1, "name": "Example Corp.", "bars": 252}}
            state, index = (
                {
                    "files": {
                        "EXAM": {
                            "checkedOn": self.now.date().isoformat(),
                            "outcome": "investment-company",
                        }
                    }
                },
                {"version": 1, "items": {}},
            )
            index[coverage.STATE] = state
            client = FakeSec({"EXAM": (self.cik, self.doc, self.facts)})

            def run(now):
                return coverage.run_files(
                    out, index, state, listed, now, client, lambda: 0, max_checks=1
                )

            self.assertEqual(run(self.now)["written"], 1)
            saved = (out / "EXAM.json").read_bytes()
            self.assertEqual(run(self.now)["checked"], 0)
            self.assertEqual(run(self.now.replace(month=10))["written"], 0)
            self.assertEqual((out / "EXAM.json").read_bytes(), saved)
            self.assertEqual(client.calls, [(1, self.cik), (2, self.cik)] * 2)
