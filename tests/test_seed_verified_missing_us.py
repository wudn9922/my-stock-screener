"""Reviewed new-file seed: pure SEC facts, no live HTTP or generated-file writes."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas" / "scripts"))
from seed_financials_sec import main as seed_main
from seed_verified_missing_us import (
    APPROVED, cached_leads, direct_match, install_new, preview, roster,
)

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
A = "0001193125-26-445323"
B = "0001193125-26-303175"
ANNUAL = ("2025-08-31", "2026-08-31")
QUARTER = ("2026-05-31", "2026-08-31")
V = {"netIncome": [10, 12], "cash": [6, 7], "buybacks": [0, 0], "epsBasic": [1, 2], "totalDebt": [5, 5]}


def fact(end, value, start, *, receipt=A, form="10-K", filed="2026-11-03"):
    return {"val": value, "end": end, "start": start, "accn": receipt, "form": form, "filed": filed}


def sample_doc(symbol="PXED"):
    return {**{"currency": "USD", "market": "US", "symbol": symbol},
            **{kind: {"end": list(ends), "fq": fq, "src": ["sec", "sec"],
                      "values": {k: v.copy() for k, v in V.items()}}
               for kind, ends, fq in (("annual", ANNUAL, [None, None]), ("quarterly", QUARTER, [3, 4]))}}


class VerifiedSeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.cache = self.base / "cache"
        self.cache.mkdir()
        self.report = self.base / "report"
        (self.report / "fundamentals").mkdir(parents=True)
        (self.report / "financials").mkdir()
        self.directory = self.base / "directory.json"
        self.put(self.directory, {"generatedAt": NOW.isoformat(), "items": [
            [s, spec[2], spec[1]] for s, spec in APPROVED.items()]})
        self.filings = {"accessionNumber": [A, B], "form": ["10-K", "10-Q"],
                        "filingDate": ["2026-11-03", "2026-07-14"]}
        self.facts = {
            "NetIncomeLoss": {"units": {"USD": [
                fact(ANNUAL[0], 10, "2024-09-01"), fact(ANNUAL[1], 12, "2025-09-01"),
                fact(QUARTER[0], 10, "2026-03-01", receipt=B, form="10-Q", filed="2026-07-14"),
                fact(QUARTER[1], 12, "2026-06-01"),
            ]}},
            "EarningsPerShareBasic": {"units": {"USD/shares": [
                fact(ANNUAL[0], 1, "2024-09-01"), fact(ANNUAL[1], 2, "2025-09-01"),
                fact(QUARTER[0], 1, "2026-03-01", receipt=B, form="10-Q", filed="2026-07-14"),
                fact(QUARTER[1], 2, "2026-06-01"),
            ]}},
            "PaymentsForRepurchaseOfCommonStock": {"units": {"USD": [
                fact(ANNUAL[1], 0, "2025-09-01"),
                fact(ANNUAL[0], False, "2024-09-01"),  # boolean is not a reported zero
            ]}},
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {"units": {"USD": [fact(ANNUAL[1], 7, None)]}},
            "LongTermDebtAndCapitalLeaseObligations": {"units": {"USD": [fact(ANNUAL[1], 5, None)]}},
        }
        self.put_packet("PXED", APPROVED["PXED"][0], self.facts)
        self.put(self.report / "fundamentals/us-market-snapshot.json", {"eligibleSymbols": [{"symbol": "PXED"}]})

    @staticmethod
    def put(path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def put_packet(self, ticker, cik, gaap):
        _, exchange, official_name, sic, _, _ = APPROVED.get(ticker, (None, "NYSE", ticker, "1320", None, None))
        md = {"cik": cik, "name": official_name, "tickers": [ticker], "exchanges": [exchange],
              "sic": sic, "filings": {"recent": self.filings}}
        path = self.cache / f"submissions-{cik}.json"
        self.put(path, md)
        self.put(self.cache / f"facts-{cik}.json", {"cik": int(cik), "entityName": official_name, "facts": {"us-gaap": gaap}})
        return path, md

    @staticmethod
    def fake_seed(key, cmap, client, staging, force, now):
        assert not force and client.company_facts(cmap[key]) and client.company_facts("0000000000") is None
        return {"result": "written", "document": sample_doc(key)}

    def cli(self, *extra):
        return seed_main([
            "--verified-missing-us-cache", str(self.cache), "--verified-missing-us-directory", str(self.directory),
            "--report-dir", str(self.report), *extra,
        ], now=NOW)

    def test_exact_usd_and_accession_guard_rejects_subtracted_eps_and_mismatched_filing(self):
        filings = {A: ("10-K", "2026-11-03"), B: ("10-Q", "2026-07-14")}
        self.assertIsNotNone(direct_match(self.facts, filings, "epsBasic", 1, "quarterly", QUARTER[0], NOW.date()))
        self.assertIsNone(direct_match(self.facts, filings, "epsBasic", 1, "quarterly", ANNUAL[0], NOW.date()))
        self.assertIsNone(direct_match(self.facts, {B: ("10-Q", "2026-07-15")}, "epsBasic", 1, "quarterly", QUARTER[0], NOW.date()))
        self.assertIsNone(direct_match(self.facts, filings, "totalDebt", 5, "annual", ANNUAL[1], NOW.date()))

    def test_missing_not_zero_leases_held_and_only_exact_period_eps_with_filed_date(self):
        _, exc, name, _, _, _ = APPROVED["PXED"]
        doc = preview(self.fake_seed, "PXED", self.cache, {"PXED": (name, exc)}, NOW)
        self.assertEqual(doc["annual"]["values"]["buybacks"], [None, 0])
        self.assertEqual(doc["annual"]["values"]["cash"], [None, None])
        self.assertEqual(doc["annual"]["values"]["totalDebt"], [None, None])
        self.assertEqual(doc["quarterly"]["values"]["epsBasic"], [1, None])
        self.assertEqual(doc["quarterly"]["epsQuality"][0], {"epsBasicFiled": "2026-07-14", "epsBasic": "B"})
        self.assertEqual(doc["annual"]["epsQuality"][0], {"epsBasicFiled": "2026-11-03", "epsBasic": "B"})

    def test_directory_and_submission_mismatch_fail_closed(self):
        with self.assertRaises(ValueError):
            roster({"generatedAt": "2026-10-01T00:00:00Z", "items": []}, NOW.date())
        name, exchange = APPROVED["PXED"][2], APPROVED["PXED"][1]
        for change in ({"tickers": ["PXED", "OTHER"]}, {"exchanges": ["OTC"]}, {"cik": "0"}, {"sic": "6770"}):
            with self.subTest(change=change):
                path, md = self.put_packet("PXED", APPROVED["PXED"][0], self.facts)
                self.put(path, {**md, **change})
                with self.assertRaises(ValueError):
                    preview(self.fake_seed, "PXED", self.cache, {"PXED": (name, exchange)}, NOW)

    def test_cli_default_is_offline_preview_and_never_overwrites(self):
        existing = self.report / "financials/CBC.json"
        existing.write_text("keep bytes", encoding="utf-8")
        output = self.base / "unrelated-stage"
        with patch("seed_financials_sec.seed_ticker", self.fake_seed), redirect_stdout(io.StringIO()) as log:
            self.assertEqual(self.cli(), 0)
            self.assertIn("preview only", log.getvalue())
            self.assertEqual(list((self.report / "financials").iterdir()), [existing])
            self.assertFalse(output.exists())
            self.assertEqual(self.cli("--out", str(self.report / "financials")), 2)
            self.assertEqual(self.cli("--out", str(output)), 0)
            self.assertEqual(self.cli("--out", str(output)), 1)
            self.assertEqual(existing.read_text(), "keep bytes")
            self.assertEqual(json.loads((output / "PXED.json").read_bytes())["symbol"], "PXED")
            with self.assertRaises(FileExistsError):
                install_new(output / "PXED.json", {"corrupt": True})
            self.assertNotIn("corrupt", (output / "PXED.json").read_text())

    def test_leads_need_current_identity_and_new_filing_after_previous_check(self):
        self.put(self.directory, {"generatedAt": NOW.isoformat(), "items": [
            ["PXED", APPROVED["PXED"][2], "NYSE"], ["NEW", "NEW", "NYSE"],
            ["HELD", "HELD", "NYSE"],
        ]})
        self.put_packet("NEW", "0000000007", {})
        self.put_packet("HELD", "0000000008", {})
        progress = self.report / "fundamentals/us-market-progress.json"
        row = {"PXED": {"cik": APPROVED["PXED"][0], "status": "short-history"},
               "HELD": {"cik": "0000000008", "status": "excluded_sic_6770"}}
        self.put(progress, {"symbols": row, "issuers": {APPROVED["PXED"][0]: {"lastAttemptAt": "2026-10-15T05:50:57Z"}}})
        self.assertEqual(list(cached_leads(self.cache, self.directory, self.report, NOW)),
                         [("NEW", "new-roster"), ("PXED", "fresh-10-K-recheck")])
        self.put(progress, {"symbols": row, "issuers": {APPROVED["PXED"][0]: {"lastAttemptAt": "2026-11-04T05:50:57Z"}}})
        self.assertEqual(list(cached_leads(self.cache, self.directory, self.report, NOW)), [("NEW", "new-roster")])
