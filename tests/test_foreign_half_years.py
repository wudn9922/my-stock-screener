"""Read-only archive and nightly job; no HTTP fixture or UI needed."""

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from zipfile import ZipFile

import _test_paths  # noqa: F401
import build_financials as fin
import foreign_half_years as half
import refresh_financials_foreign as job
import sec_client
import sec_ifrs as sec
from test_foreign_history_fill import ACC, add, doc

NOW = datetime(2027, 1, 1, tzinfo=UTC)

CIK = "0000000777"
Y0, H1, FY = "2025-01-01", "2025-06-30", "2025-12-31"
ROOT = Path(__file__).resolve().parents[1]


def packet(basis=sec.IFRS_BASIS):
    d = doc("RIO", years=[(FY, {"revenue": 110, "netIncome": 12})], basis=basis.code)
    p = {"cik": 777, "facts": {}}
    for k, a, h in (
        ("revenue", 110, 55),
        ("netIncome", 12, 3),
        ("operatingIncome", 17, 8),
        ("operatingCashFlow", 21, -10),
        ("capex", 16, 4),
        ("epsDiluted", 3.5, 1.25),
        ("epsBasic", 4, 1.4),
        ("totalAssets", 121, 109),
        ("equity", 40, 31),
    ):
        u = sec._unit(k, "USD")
        s = None if k in sec.INSTANT_FIELDS else Y0
        add(p, k, s, FY, a, ACC[0], "2026-02-10", "20-F", unit=u, basis=basis)
        add(p, k, s, H1, h, ACC[1], "2025-08-09", "6-K", unit=u, basis=basis)
    return d, p


def values(d, end):
    s = d["semiannual"]
    return {k: v[s["end"].index(end)] for k, v in s["values"].items()}


class HalfTests(unittest.TestCase):
    def test_member_and_one_repeat(self):
        for symbol, b in (
            ("RIO", sec.IFRS_BASIS),
            ("BTI", sec.IFRS_BASIS),
            ("BHP", sec.US_GAAP_FOREIGN_BASIS),
        ):
            d, p = packet(b)
            d["symbol"] = symbol
            before = deepcopy(d)
            got, why = half.apply(d, CIK, p, NOW)
            self.assertEqual(why, "filed-half-years")
            self.assertEqual(d, before)
            self.assertEqual(got["semiannual"]["end"], [H1, FY])
            self.assertEqual(values(got, FY)["totalAssets"], 121)
            self.assertEqual(values(got, FY)["operatingCashFlow"], 31)
            self.assertEqual(values(got, FY)["operatingIncome"], 9)
            self.assertIsNone(values(got, FY)["epsDiluted"])
            self.assertIsNone(values(got, FY)["epsBasic"])
            self.assertEqual(values(got, H1)["epsDiluted"], 1.25)
            evidence = got["semiannual"]["secPeriodReceipt"][1]["fields"]
            self.assertEqual(evidence["netIncome"]["annual"]["accn"], ACC[0])
            self.assertEqual(evidence["netIncome"]["h1"]["accn"], ACC[1])
            self.assertEqual(evidence["totalAssets"]["method"], "filed")
            self.assertEqual(fin.read_sections(got)["quarterly"], [])
            self.assertEqual(got["annual"], before["annual"])
            self.assertIsNone(half.apply(got, CIK, p, NOW)[0])

    def test_direct_second_half_eps_and_balance_sheet_require_filed_values(self):
        d, p = packet()
        add(
            p,
            "epsDiluted",
            "2025-07-01",
            FY,
            2.75,
            ACC[0],
            "2026-02-10",
            "20-F",
            unit="USD/shares",
        )
        got, _ = half.apply(d, CIK, p, NOW)
        self.assertEqual(values(got, FY)["epsDiluted"], 2.75)
        self.assertEqual(
            got["semiannual"]["secPeriodReceipt"][1]["fields"]["epsDiluted"]["method"],
            "filed",
        )
        old = deepcopy(got)
        del p["facts"]["ifrs-full"]["Assets"]
        self.assertIsNone(half.apply(got, CIK, p, NOW)[0])
        self.assertEqual(old, got)

    def test_before_annual_and_165_200_inclusive(self):
        for days in (164, 165, 200, 201):
            d, p = packet()
            end = (date(2026, 1, 1) + timedelta(days=days - 1)).isoformat()
            add(p, "revenue", "2026-01-01", end, 57, ACC[2], "2026-09-01", "6-K")
            out, _ = half.apply(d, CIK, p, NOW)
            self.assertEqual(end in out["semiannual"]["end"], 165 <= days <= 200)
            self.assertNotIn("2026-12-31", out["semiannual"]["end"])

    def test_no_quarterly_issuer_or_wrong_identity(self):
        d, p = packet()
        self.assertIsNone(half.apply(d, "88", p, NOW)[0])
        self.assertIsNone(half.apply({**d, "foreignReporter": False}, CIK, p, NOW)[0])
        add(p, "revenue", "2025-07-01", "2025-09-30", 12, ACC[3], "2025-11-21", "6-K")
        self.assertEqual(half.apply(d, CIK, p, NOW), (None, "filed-single-quarter"))

    def test_real_quarter_in_another_currency_or_standard_blocks(self):
        d, p = packet()
        add(
            p,
            "netIncome",
            "2025-07-01",
            "2025-09-30",
            70,
            ACC[4],
            "2025-10-25",
            "6-K",
            unit="EUR",
            basis=sec.US_GAAP_FOREIGN_BASIS,
        )
        self.assertEqual(half.apply(d, CIK, p, NOW), (None, "filed-single-quarter"))

    def test_h2_only_without_h1_no_eps_inference(self):
        d, p = packet()
        for entry in p["facts"]["ifrs-full"].values():
            for points in entry["units"].values():
                points[:] = [r for r in points if r["end"] != H1]
        add(p, "netIncome", "2025-07-01", FY, 2, ACC[0], "2026-02-10", "20-F")
        out, _ = half.apply(d, CIK, p, NOW)
        self.assertEqual(out["semiannual"]["end"], [FY])
        self.assertNotIn("epsDiluted", out["semiannual"]["values"])
        self.assertEqual(out["semiannual"]["secPeriodReceipt"][0]["half"], "H2")

    def test_preserves_existing_deo_receipt_without_duplicate_period_or_currency_switch(self):
        d, p = packet()
        d["symbol"] = "DEO"
        d["currencyHistory"] = [{"from": "GBP", "to": "USD", "effective": "2023-07-01"}]
        reference, _ = half.apply(d, CIK, p, NOW)
        # #1297 wrote the same column layout without field-level receipts; do
        # not replace its evidence for the same H1 just to align metadata.
        prior = {k: [v[0]] for k, v in reference["semiannual"].items() if k != "values"}
        prior["values"] = {k: [v[0]] for k, v in reference["semiannual"]["values"].items()}
        receipt = {
            k: v for k, v in prior["secPeriodReceipt"][0].items() if k not in ("half", "epsBasis", "fields")
        }
        prior["secPeriodReceipt"] = [receipt]
        d["semiannual"] = prior
        out, _ = half.apply(d, CIK, p, NOW)
        self.assertEqual(out["semiannual"]["end"], [H1, FY])
        self.assertEqual(out["semiannual"]["secPeriodReceipt"][0], receipt)
        self.assertIsNone(half.apply(out, CIK, p, NOW)[0])

    def test_no_cross_currency_taxonomy_concept_or_changed_annual_subtraction(self):
        for mode in (
            "currency",
            "taxonomy",
            "concept",
            "restated",
            "dimension",
            "future",
        ):
            d, p = packet()
            facts = p["facts"]["ifrs-full"]
            pts = facts["Revenue"]["units"]["USD"]
            if mode == "currency":
                facts["Revenue"]["units"]["CAD"] = [pts.pop(0)]
            if mode == "taxonomy":
                p["facts"]["us-gaap"] = {"Revenues": {"units": {"USD": [pts.pop(0)]}}}
            if mode == "concept":
                facts["RevenueFromContractsWithCustomers"] = {"units": {"USD": [pts.pop(0)]}}
            if mode == "restated":
                pts.append({**pts[0], "val": 120, "accn": ACC[3], "filed": "2026-11-01"})
            if mode == "dimension":
                pts[0]["dimensions"] = {"segment": "Europe"}
            if mode == "future":
                pts[0]["filed"] = "2028-01-01"
            out, _ = half.apply(d, CIK, p, NOW)
            self.assertIsNone(values(out, FY)["revenue"], mode)
            self.assertEqual(values(out, H1)["revenue"], 55, mode)

    def test_nightly_archive_and_cli_same_result_without_http_or_report_writes_in_audit(
        self,
    ):
        d, p = packet()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "financials"
            out.mkdir()
            ref = out / "RIO.json"
            ref.write_text(json.dumps(d))
            (root / "fundamentals").mkdir()
            (root / "fundamentals/us-market-progress.json").write_text(
                json.dumps({"tickerMap": {"RIO": CIK}})
            )
            (root / "universe.json").write_text(
                json.dumps(
                    {
                        "fields": ["symbol", "marketCap"],
                        "markets": {
                            "US": {
                                "scope": "full",
                                "asOf": "2026-12-31",
                                "rows": [["RIO", 30_000_000_000]],
                            }
                        },
                    }
                )
            )
            (out / "index.json").write_text(json.dumps({"version": 1, "items": {"RIO": fin.index_item(d)}}))
            archive = root / "companyfacts.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("CIK" + CIK + ".json", json.dumps(p))
            old = ref.read_bytes()
            rows = subprocess.check_output(
                [
                    sys.executable,
                    str(ROOT / "atlas/scripts/audit_foreign_half_years.py"),
                    "--archive",
                    str(archive),
                    "--report",
                    str(root),
                    "--as-of",
                    "2027-01-01",
                ],
                text=True,
            )
            results = [json.loads(r) for r in rows.splitlines()]
            self.assertEqual(ref.read_bytes(), old)
            self.assertEqual(results[0]["halfEnds"], [H1, FY])
            self.assertEqual(results[-1]["summary"]["changedIssuers"], 1)
            arc = sec_client.FactsArchive(archive)
            self.addCleanup(arc.members.close)
            client = Mock(archive=arc)
            client.ticker_map.return_value = {}  # existing regular planner, not needed by this lane
            client.company_facts.side_effect = AssertionError("archive-only, never HTTP")
            job.run(
                root,
                out,
                NOW,
                client,
                Mock(side_effect=AssertionError),
                clock=lambda: 0,
            )
            actual = json.loads(ref.read_text())
            self.assertEqual(actual["semiannual"]["secPeriodReceipt"], results[0]["evidence"])
            self.assertEqual(actual["quarterly"], d["quarterly"])
            arc.company_facts = Mock(side_effect=AssertionError("unchanged ZIP member should be skipped"))
            job.run(
                root,
                out,
                NOW,
                client,
                Mock(side_effect=AssertionError),
                clock=lambda: 0,
            )
            self.assertEqual(actual, json.loads(ref.read_text()))
            client.company_facts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
