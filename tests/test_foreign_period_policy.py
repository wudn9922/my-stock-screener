"""Through the scheduled function: proof-bound interim dates, currency isolation and filed Q4."""

from copy import deepcopy
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import foreign_history_fill as fills
import foreign_period_review as policy
import foreign_presentation_periods as money
import refresh_financials_foreign as job
from test_foreign_history_fill import ACC, ENDS, STARTS, add, doc, operands

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


class PeriodTest(unittest.TestCase):
    def test_same_annual_accession_direct_and_nine_month_without_comparative(self):
        for method in ("Q4", "9m", "unrelated9m"):
            d, p = operands()
            for field in fills.AMOUNTS:
                table = fills.sec_ifrs.IFRS_CONCEPTS[field][0][0]
                pts = p["facts"]["ifrs-full"][table]["units"]["USD"]
                pts[:] = pts[:4]
                annual = pts[-1]
                total = sum(r["val"] for r in pts[:3])
                if method == "Q4":
                    start, end, value = STARTS[-1], ENDS[-1], annual["val"] - total
                else:
                    start, end, value = STARTS[0], ENDS[-2], total
                add(
                    p,
                    field,
                    start,
                    end,
                    value,
                    annual["accn"] if method != "unrelated9m" else ACC[7],
                    annual["filed"],
                    "20-F",
                )
            out, _, _ = fills.extend(d, None, p, "0000000777", NOW, adr=False)
            if method == "unrelated9m":
                self.assertIsNone(out)
                continue
            self.assertEqual(out["quarterly"]["values"]["netIncome"][-1], 10)
            self.assertEqual(
                out["quarterly"][fills.PROOF][-1]["fields"]["netIncome"]["method"],
                "filed-single-quarter" if method == "Q4" else "annual-minus-three-proved-quarters",
            )
            self.assertEqual(fills.extend(out, None, p, "0000000777", NOW, adr=False)[0], None)
            self.assertEqual(len(out["quality"]["revisions"]), 2)

    def test_RY_reported_shareholder_income_not_whole_income(self):
        r = policy.Q4["0001000275", "2025-10-31"]
        d = doc(
            "RY",
            "CAD",
            [("2025-10-31", {"netIncome": 20_362_000_000})],
            list(
                zip(
                    r["ends"],
                    [{"netIncome": n * 1_000_000} for n in (5129, 4386, 5415)],
                    strict=True,
                )
            ),
        )
        d["quality"]["revisions"] = []
        etn = deepcopy(d)
        etn["symbol"] = "FNGO"
        self.assertFalse(policy.has_printed_q4(etn["symbol"], "0000927971", "2025-10-31"))
        for scope in (20_362_000_000, 20_369_000_000):
            d["annual"]["values"]["netIncome"][0] = scope
            d["quarterly"]["fq"] = [1, 2, 3]
            out, _, _ = fills.extend(d, None, None, "0001000275", NOW, adr=False)
            if scope == 20_369_000_000:
                self.assertIsNone(out)
                continue
            self.assertEqual(out["quarterly"]["values"]["netIncome"][-1], 5_432_000_000)
            self.assertNotIn("epsDiluted", out["quarterly"]["values"])
            self.assertEqual(out["quality"]["revisions"][0]["accn"], r["accn"])
            self.assertEqual(d["quality"]["revisions"], [])
            out["quarterly"]["values"]["netIncome"][-1] = 5_434_000_000
            policy.protect(out)
            self.assertEqual(out["quarterly"]["values"]["netIncome"][-1], 5_432_000_000)
            out["quality"]["revisions"].append(
                {
                    "kind": "restated",
                    "period": "quarterly",
                    "end": "2025-10-31",
                    "field": "netIncome",
                    "accn": ACC[6],
                    "old": 5_432_000_000,
                    "new": 5_425_000_000,
                    "seen": "2027-03-15",
                }
            )
            out["quarterly"]["values"]["netIncome"][-1] = 5_400_000_000
            policy.protect(out)
            self.assertEqual(out["quarterly"]["values"]["netIncome"][-1], 5_425_000_000)

    def test_printed_DQ_revenue_matches_but_not_last_thousand_of_owner_loss(self):
        ends = ("2025-03-31", "2025-06-30", "2025-09-30")
        d = doc(
            "DQ",
            "USD",
            [("2025-12-31", {"revenue": 665415000, "netIncome": -170514000})],
            [
                (end, {"revenue": v * 1000, "netIncome": n * 1000})
                for end, v, n in zip(ends, (123914, 75189, 244601), (-71837, -76478, -14918), strict=True)
            ],
            basis="foreign-gaap",
        )
        d["quarterly"]["fq"] = [1, 2, 3]
        out, _, why = fills.extend(d, None, None, "0001477641", NOW, adr=False)
        self.assertEqual(out["quarterly"]["values"]["revenue"][-1], 221711000)
        self.assertIsNone(out["quarterly"]["values"]["netIncome"][-1])
        self.assertIn("printed-quarter-does-not-match", why.periods["quarterly:2025-12-31"]["netIncome"])
        self.assertEqual(out["quality"]["revisions"][-1]["accn"], "0001104659-26-021859")

    def test_known_interim_removal_transition_kept_domestic_untouched(self):
        years = [
            ("2025-03-31", {"netIncome": 99}),
            ("2025-06-30", {"cash": 20}),
            ("2025-09-30", {"cash": 30}),
            ("2026-03-31", {"netIncome": 120}),
        ]
        d = doc("TM", "JPY", years)
        out, _ = policy.review_annual(d, "0001094517", None, NOW)
        self.assertEqual(out["annual"]["end"], ["2025-03-31", "2026-03-31"])
        self.assertEqual(out["quality"]["revisions"][0]["old"], 20)
        self.assertEqual(out["quality"]["revisions"][0]["accn"], "0001193125-25-174896")
        self.assertIsNone(policy.review_annual(out, "0001094517", None, NOW)[0])
        out["annual"] = deepcopy(d["annual"])
        policy.protect(out)
        self.assertEqual(out["annual"]["end"], ["2025-03-31", "2026-03-31"])
        d["foreignReporter"] = False
        self.assertIsNone(policy.review_annual(d, "0001094517", None, NOW)[0])
        h = doc(
            "SLI",
            "USD",
            [("2024-06-30", {"netIncome": 1}), ("2024-12-31", {"netIncome": 2})],
        )
        t, _ = policy.review_annual(h, "0001537137", None, NOW)
        self.assertEqual(t["annual"]["values"], h["annual"]["values"])
        self.assertEqual(t["annual"]["fiscalDuration"][1]["start"], "2024-07-01")
        self.assertIsNone(policy.review_annual(t, "0001537137", None, NOW)[0])

    def test_other_foreign_issuer_needs_covering_audited_year_and_matching_interim(
        self,
    ):
        years = [
            ("2024-12-31", {"netIncome": 99}),
            ("2025-03-31", {"cash": 20}),
            ("2025-12-31", {"netIncome": 120}),
        ]
        d = doc("X", "USD", years)
        p = {"cik": 777, "facts": {}}
        add(p, "netIncome", "2025-01-01", "2025-03-31", 3, ACC[1], "2025-05-12", "6-K")
        self.assertIsNone(policy.review_annual(d, "0000000777", p, NOW)[0])
        add(
            p,
            "netIncome",
            "2025-01-01",
            "2025-12-31",
            120,
            ACC[2],
            "2026-02-10",
            "20-F",
        )
        out, _ = policy.review_annual(d, "0000000777", p, NOW)
        self.assertEqual(out["annual"]["end"], ["2024-12-31", "2025-12-31"])
        self.assertEqual(out["quality"]["revisions"][0]["annualAccn"], ACC[2])


class CurrencyTest(unittest.TestCase):
    def setUp(self):
        self.d = doc(
            "DEO",
            "GBP",
            [(f"{y}-06-30", {"revenue": 70, "netIncome": 10, "epsBasic": 0.5}) for y in range(2019, 2024)],
        )
        self.p = {"cik": 835403, "facts": {}}
        for y in range(2022, 2027):
            fields = {"revenue": 100 + y, "netIncome": 10 + y, "operatingCashFlow": 5}
            # Most recent document presents three comparable audited years in USD.
            for n in range(max(2024, y), min(y + 2, 2026) + 1):
                for k, v in fields.items():
                    add(
                        self.p,
                        k,
                        f"{y - 1}-07-01",
                        f"{y}-06-30",
                        v,
                        ACC[n - 2023],
                        f"{n}-08-20",
                        "20-F",
                    )
        for n in (2023, 2024, 2025):
            for field, val in (("revenue", 95), ("netIncome", 12)):
                add(
                    self.p,
                    field,
                    f"{n}-07-01",
                    f"{n}-12-31",
                    val,
                    ACC[7],
                    f"{n + 1}-02-09",
                    "6-K",
                )

    def test_deo_migration_uses_filed_dollars_without_vendor_half_not_Q2(self):
        fetch = Mock(side_effect=AssertionError("no Yahoo"))
        result, _, why = job.check("DEO", self.d, "0000835403", self.p, "USD", fetch, NOW)
        self.assertIsNone(why)
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["annual"]["end"][-1], "2026-06-30")
        self.assertEqual(result["semiannual"]["end"][-1], "2025-12-31")
        self.assertEqual(result["quarterly"]["end"], [])
        self.assertNotIn("epsBasic", result["annual"]["values"])
        self.assertEqual(result.get("adrRatio"), self.d.get("adrRatio"))
        self.assertEqual(result["earlier"][0]["currency"], "GBP")
        self.assertEqual(
            result["currencyHistory"][-1]["previousSections"]["annual"],
            self.d["annual"],
        )
        self.assertTrue(all(r["accn"] and r["oldCurrency"] == "GBP" for r in result["quality"]["revisions"]))
        self.assertIsNone(money.update_halves(result, "0000835403", self.p, NOW))
        self.assertIsNone(money.rebuild(result, "0000835403", self.p, "USD", NOW)[0])
        fetch.assert_not_called()

    def test_ordinary_income_is_not_parent_income_without_complete_filed_bridge(self):
        p = deepcopy(self.p)
        fields = p["facts"]["ifrs-full"]
        parent = fields.pop("ProfitLossAttributableToOwnersOfParent")
        fields["ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity"] = deepcopy(parent)
        self.assertFalse(money.observations(p, "USD", NOW.date())[0])
        fields["ProfitLoss"] = deepcopy(parent)
        fields["ProfitLossAttributableToNoncontrollingInterests"] = deepcopy(parent)
        for row in fields["ProfitLoss"]["units"]["USD"]:
            row["val"] += 7
        for row in fields["ProfitLossAttributableToNoncontrollingInterests"]["units"]["USD"]:
            row["val"] = 7
        migrated, why = money.rebuild(self.d, "0000835403", p, "USD", NOW)
        self.assertIsNone(why)
        self.assertEqual(
            migrated["secConcepts"]["netIncome"], ["ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity"]
        )
        self.assertTrue(all("attributionCheck" in r for r in migrated["annual"]["secPeriodReceipt"]))
        self.assertEqual(len(money.observations(p, "USD", NOW.date())[0]), 5)
        for row in fields["ProfitLoss"]["units"]["USD"]:
            row["val"] += 1
        self.assertFalse(money.observations(p, "USD", NOW.date())[0])

    def test_wrong_identity_ambiguous_currency_or_no_halfyear_not_migrated(self):
        self.assertIsNone(money.rebuild(self.d, "0000123456", self.p, "USD", NOW)[0])
        for shape in ("no-half", "dual-currency"):
            p = deepcopy(self.p)
            for entry in p["facts"]["ifrs-full"].values():
                rows = entry["units"]["USD"]
                if shape == "no-half":
                    entry["units"]["USD"] = [r for r in rows if r["form"] == "20-F"]
                else:
                    entry["units"]["GBP"] = deepcopy(rows)
            self.assertIsNone(money.rebuild(self.d, "0000835403", p, "USD", NOW)[0])

    def test_older_convenience_year_excluded_not_a_blocker_stale_year_fails(self):
        for k in ("revenue", "netIncome"):
            add(self.p, k, "2018-07-01", "2019-06-30", 333, ACC[4], "2019-08-10", "20-F")
        migrated, why = money.rebuild(self.d, "0000835403", self.p, "USD", NOW)
        self.assertIsNone(why)
        self.assertNotIn("2019-06-30", migrated["annual"]["end"])
        self.assertTrue(money.rebuild(self.d, "0000835403", self.p, "USD", NOW.replace(year=2029))[1])
        self.assertIsNone(money.preserve_archived_currency(migrated, {**migrated, "earlier": []}))
        older = deepcopy(migrated["earlier"][0])
        older["annual"]["end"][0] = "2018-06-30"
        keep = money.preserve_archived_currency(migrated, {**migrated, "earlier": [older]})
        self.assertEqual(keep["earlier"][0]["annual"]["end"], ["2018-06-30", "2019-06-30", "2020-06-30", "2021-06-30"])
