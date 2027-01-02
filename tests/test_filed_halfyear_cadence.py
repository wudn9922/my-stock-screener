import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import _test_paths  # noqa: F401
import build_financials as fin
import refresh_financials_foreign as job
from sec_client import FactsArchive
import filed_cadence_release as release
import foreign_half_years as halves
from test_foreign_history_fill import ACC, add, doc

NOW = datetime(2027, 1, 2, tzinfo=UTC)
A, H, Y = "2025-01-01", "2025-06-30", "2025-12-31"
CIK = "0000000777"


def fixture(quarters=()):
    d = doc("RIO", years=[(Y, {"revenue": 110, "netIncome": 12})], quarters=quarters)
    p = {"cik": 777, "facts": {}}
    for k, a, h in (
        ("revenue", 110, 50),
        ("netIncome", 12, 8),
        ("operatingIncome", 17, 9),
        ("operatingCashFlow", 21, -10),
        ("epsDiluted", 1.1, 0.55),
        ("epsBasic", 1.3, 0.6),
    ):
        unit = "USD/shares" if k.startswith("eps") else "USD"
        add(p, k, A, H, h, ACC[0], "2025-07-31", "6-K", unit=unit)
        add(p, k, A, Y, a, ACC[1], "2026-02-20", "20-F", unit=unit)
        add(p, k, A, H, h, ACC[1], "2026-02-20", "20-F", unit=unit)
    for end, val, acc, day, form in (
        (Y, 250, ACC[1], "2026-02-20", "20-F"),
        (H, 190, ACC[0], "2025-07-31", "6-K"),
    ):
        add(p, "totalAssets", None, end, val, acc, day, form)
    return d, p


class FiledHalfYearTests(TestCase):
    def test_half_year_isolated_and_different_edition_rejected(self):
        d, p = fixture()
        n, _ = halves.apply(d, CIK, p, NOW)
        h = n["halfYear"]
        self.assertEqual(h["values"]["netIncome"], [8, 4])
        self.assertEqual(h["half"], [1, 2])
        self.assertEqual(h["values"]["epsDiluted"], [0.55, None])
        self.assertEqual(h["values"]["totalAssets"], [190, 250])
        self.assertEqual(
            h["secPeriodReceipt"][1]["fields"]["netIncome"]["method"], "annual-minus-H1"
        )
        self.assertEqual(n["quarterly"], d["quarterly"])
        self.assertIsNone(halves.apply(n, CIK, p, NOW)[0])
        for pts in p["facts"]["ifrs-full"]["Revenue"]["units"].values():
            pts[:] = [r for r in pts if not (r["end"] == H and r["accn"] == ACC[1])]
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertIsNone(n["halfYear"]["values"]["revenue"][1])

    def test_ry_missing_fourth_quarter_or_historical_regime_change(self):
        d, p = fixture()
        add(
            p,
            "epsDiluted",
            "2025-01-01",
            "2025-03-31",
            0.2,
            ACC[4],
            "2025-04-30",
            "6-K",
            unit="USD/shares",
        )
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertNotIn("halfYear", n)
        self.assertEqual(n["reportingCadence"], "quarterly")
        for k in ("netIncome", "revenue"):
            add(p, k, "2024-01-01", "2024-06-30", 4, ACC[2], "2024-08-01", "6-K")
            add(p, k, "2024-07-01", "2024-12-31", 6, ACC[3], "2025-02-01", "20-F")
            add(p, k, "2024-01-01", "2024-12-31", 10, ACC[3], "2025-02-01", "20-F")
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertEqual(
            n["reportingCadenceByYear"], {"2024": "half-year", "2025": "quarterly"}
        )
        self.assertEqual(n["halfYear"]["end"], ["2024-06-30", "2024-12-31"])

    def test_no_current_cadence_from_an_older_filed_year(self):
        d, p = fixture()
        d["annual"]["end"].append("2026-12-31")
        d["annual"]["fy"].append(2026)
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertEqual(n["reportingCadenceByYear"], {"2025": "half-year"})
        self.assertNotIn("reportingCadence", n)
        self.assertIsNone(halves.apply(n, CIK, p, NOW)[0])

    def test_balance_relocation_and_conflict_with_real_quarter(self):
        d, p = fixture(
            [
                (H, {"totalAssets": 190, "totalDebt": 7}),
                (Y, {"totalAssets": 250, "netIncome": 1}),
            ]
        )
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertEqual(n["quarterly"]["end"], [Y])
        self.assertEqual(n["halfYear"]["values"]["totalDebt"], [7, None])
        self.assertIn("balanceSource", n["halfYear"])
        self.assertIsNone(halves.apply(n, CIK, p, NOW)[0])
        d["quarterly"]["values"]["totalAssets"][0] = 191
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertEqual(n["quarterly"], d["quarterly"])

    def test_deo_legacy_migrates_no_duplicate_or_loss(self):
        d, p = fixture()
        n, _ = halves.apply(d, CIK, p, NOW)
        legacy = n.pop("halfYear")
        legacy.pop("half")
        n["semiannual"] = legacy
        migrated, _ = halves.apply(n, CIK, p, NOW)
        self.assertNotIn("semiannual", migrated)
        self.assertEqual(
            migrated["halfYear"]["secPeriodReceipt"], legacy["secPeriodReceipt"]
        )
        self.assertIsNone(halves.apply(migrated, CIK, p, NOW)[0])

    def test_deo_existing_migration_receipt_even_for_late_h1_comparative(self):
        import foreign_presentation_periods as presentation
        from test_foreign_period_policy import CurrencyTest

        covered = CurrencyTest()
        covered.setUp()
        # Early year's half was only tagged as a comparative in a later original.
        for field in ("revenue", "netIncome"):
            add(
                covered.p,
                field,
                "2022-07-01",
                "2022-12-31",
                9,
                ACC[7],
                "2024-02-09",
                "6-K",
            )
        prior, why = presentation.rebuild(
            covered.d, "0000835403", covered.p, "USD", NOW
        )
        self.assertIsNone(why)
        new, _ = halves.apply(prior, "0000835403", covered.p, NOW)
        self.assertNotIn("semiannual", new)
        for j, end in enumerate(prior["semiannual"]["end"]):
            i = new["halfYear"]["end"].index(end)
            self.assertEqual(new["halfYear"]["half"][i], 1)
            self.assertEqual(
                new["halfYear"]["secPeriodReceipt"][i],
                prior["semiannual"]["secPeriodReceipt"][j],
            )
        self.assertIsNone(halves.apply(new, "0000835403", covered.p, NOW)[0])

    def test_late_comparative_is_not_half_report_but_quarter_sales_only_not_full_q(
        self,
    ):
        d, p = fixture()
        add(p, "revenue", "2025-04-01", H, 36, ACC[0], "2025-07-31", "6-K")
        self.assertEqual(
            halves.apply(d, CIK, p, NOW)[0]["reportingCadence"], "half-year"
        )
        for tags in p["facts"]["ifrs-full"].values():
            for pts in tags["units"].values():
                for r in pts:
                    if r["form"] == "6-K":
                        r["filed"] = "2025-10-18"
        self.assertIsNone(halves.apply(d, CIK, p, NOW)[0])

    def test_quarter_income_conflict_is_a_veto_but_not_filing_evidence(self):
        d, p = fixture([("2025-03-31", {"netIncome": 3}), (H, {"netIncome": 2})])
        result, why = halves.apply(d, CIK, p, NOW)
        self.assertIsNone(result)
        self.assertEqual(why, "stored-quarterly-profits-conflict")
        d, p = fixture(
            [("2026-03-31", {"netIncome": 3}), ("2026-06-30", {"netIncome": 2})]
        )
        result, why = halves.apply(d, CIK, p, NOW)
        self.assertIsNone(
            result
        )  # Earlier H1 YTD does not establish a switch from quarterly reporting.

    def test_filed_year_end_balance_survives_without_h1_comparison_in_annual(self):
        d, p = fixture()
        for entry in p["facts"]["ifrs-full"].values():
            for unit, ps in entry["units"].items():
                entry["units"][unit] = [
                    f for f in ps if not (f["end"] == H and f["accn"] == ACC[1])
                ]
        h = halves.apply(d, CIK, p, NOW)[0]["halfYear"]
        self.assertEqual(h["half"], [1, 2])
        self.assertEqual(h["values"]["totalAssets"], [190, 250])
        self.assertIsNone(h["values"]["netIncome"][1])
        self.assertIsNone(h["values"]["epsDiluted"][1])

    def test_annual_is_not_inferred_from_missing_values(self):
        d, _ = fixture()
        d["annual"]["fy"].insert(0, 2024)
        d["annual"]["end"].insert(0, "2024-12-31")
        self.assertIs(d, release.annual_only(d, None, {Y: ACC[0]}, [], NOW))
        self.assertIs(
            d, release.annual_only(d, ("2024-01-01", Y), {Y: ACC[0]}, [H], NOW)
        )
        self.assertEqual(
            release.annual_only(d, ("2024-01-01", Y), {Y: ACC[0]}, [], NOW)[
                "reportingCadence"
            ],
            "annual",
        )

    def test_original_6k_ixbrl_no_new_network(self):
        body = f"""<xbrli:context id="a"><xbrli:identifier scheme="http://www.sec.gov/CIK">777</xbrli:identifier>
          <xbrli:startdate>{A}</xbrli:startdate><xbrli:enddate>{H}</xbrli:enddate></xbrli:context>
          <xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
          <table><tr><td>Profit attributable to owners</td><td><ix:nonfraction name="ifrs-full:ProfitLossAttributableToOwnersOfParent"
          contextref="a" unitref="u" scale="6">8</ix:nonfraction></td></tr></table>"""
        d, p = fixture()
        # The archive did not carry H1 at all. The only interim fact comes from the exhibit.
        for tag in p["facts"]["ifrs-full"].values():
            for unit, pts in tag["units"].items():
                tag["units"][unit] = [r for r in pts if r["end"] != H]
        packet = release.packet(body, CIK, ACC[0], "2025-08-01")
        self.assertFalse(release.packet(body, "0000000999", ACC[0], "2025-08-01"))
        new, _ = halves.apply(d, CIK, release.combined(d, CIK, p, [packet]), NOW)
        self.assertEqual(new["halfYear"]["values"]["netIncome"], [8_000_000, None])
        self.assertEqual(new["halfYear"]["values"]["totalAssets"], [None, 250])
        only = release.combined(
            d, CIK, None, [packet], {"2024-12-31": ACC[2], Y: ACC[1]}
        )
        n, _ = halves.apply(d, CIK, only, NOW)
        self.assertEqual(n["halfYear"]["values"]["netIncome"], [8_000_000])

    def test_reporting_write_cannot_lose_half_history_or_duplicate_relocated_balance(
        self,
    ):
        d, p = fixture([(H, {"totalAssets": 190})])
        n, _ = halves.apply(d, CIK, p, NOW)
        self.assertFalse(n["quarterly"]["end"])
        halves.preserve(d, n)
        self.assertEqual(d["halfYear"], n["halfYear"])
        self.assertFalse(d["quarterly"]["end"])

    def test_6k_uses_only_remaining_budget_and_time(self):
        for seconds, used in ((239, 0), (300, 5998)):
            sec = Mock(budget=6000, requests=used)
            sec.left.return_value = seconds
            release.review_spare(
                sec, None, None, {}, Mock(side_effect=AssertionError), NOW
            )
            sec.get_json.assert_not_called()

    def test_public_cli_read_only_and_repeat(self):
        d, p = fixture()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fundamentals").mkdir()
            (root / "fundamentals/us-market-progress.json").write_text(
                json.dumps({"tickerMap": {"RIO": CIK}})
            )
            (root / "financials").mkdir()
            path = root / "financials/RIO.json"
            path.write_text(json.dumps(d))
            with ZipFile(root / "c.zip", "w") as z:
                z.writestr("CIK" + CIK + ".json", json.dumps(p))
            cli = (
                Path(__file__).resolve().parents[1]
                / "atlas/scripts/audit_foreign_half_years.py"
            )
            output = subprocess.check_output(
                [
                    sys.executable,
                    str(cli),
                    "--report",
                    tmp,
                    "--archive",
                    str(root / "c.zip"),
                    "--as-of",
                    "2027-01-02",
                ]
            )
            self.assertEqual(
                json.loads(output.splitlines()[-1])["secondPassChanges"], 0
            )
            self.assertEqual(json.loads(path.read_text()), d)
            (root / "universe.json").write_text(
                json.dumps(
                    {
                        "fields": ["symbol", "marketCap"],
                        "markets": {
                            "US": {
                                "scope": "full",
                                "asOf": "2026-12-31",
                                "rows": [["RIO", 10000]],
                            }
                        },
                    }
                )
            )
            out = root / "financials"
            (out / "index.json").write_text(
                json.dumps({"version": 1, "items": {"RIO": fin.index_item(d)}})
            )
            arc = FactsArchive(root / "c.zip")
            self.addCleanup(arc.members.close)
            client = Mock(archive=arc)
            client.ticker_map.return_value = {}  # Existing quarterly planner, not the archive lane.
            client.company_facts.side_effect = AssertionError("no HTTP")
            job.run(
                root,
                out,
                NOW,
                client,
                Mock(side_effect=AssertionError),
                clock=lambda: 0,
            )
            actual = json.loads(path.read_text())
            self.assertEqual(
                actual["halfYear"]["secPeriodReceipt"],
                json.loads(output.splitlines()[0])["evidence"],
            )
            self.assertEqual(actual["quarterly"], d["quarterly"])
            arc.company_facts = Mock(side_effect=AssertionError("unchanged CRC"))
            job.run(
                root,
                out,
                NOW,
                client,
                Mock(side_effect=AssertionError),
                clock=lambda: 0,
            )
            self.assertEqual(json.loads(path.read_text()), actual)
            client.company_facts.assert_not_called()
