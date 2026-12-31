"""Regression tests for the USD annual and quarterly edition review."""

from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import fiscal_editions as editions
import fiscal_reconcile as fiscal
from review_fiscal_years import run
from test_fiscal_reconcile import setup as fixture, fact, M, TODAY, FY, LATER
from test_sec_quarter_append import CIK, stored, year, quarter


def setup(field, amounts):
    d, f = fixture(field, amounts)
    # Independent counterparts ensure repeated amounts are not duplicate statements.
    other = "revenue" if field == "netIncome" else "netIncome"
    total = d["annual"]["values"][other][0]
    d["quarterly"]["values"][other] = [total // 4 + x for x in (-3, -1, 1, 3)]
    return d, f


def table(f, values, tag="Revenues", accn=FY):
    for q, amount in enumerate(values):
        fact(
            f,
            tag,
            amount,
            q,
            accn=accn,
            form="10-K",
            fp="FY",
            fy=2022 if accn == FY else 2023,
            filed="2023-02-10" if accn == FY else "2024-02-10",
        )


def witnesses(d, f, positions, target=FY, rival=None):
    """Two independent, co-filed dollar lines distinguish the intended edition."""
    for pos in positions:
        values = d["quarterly" if pos else "annual"]["values"]
        for name, tag, value in (
            ("operatingIncome", "OperatingIncomeLoss", 7),
            ("operatingCashFlow", "NetCashProvidedByUsedInOperatingActivities", 8),
        ):
            values.setdefault(name, [value * M] * (4 if pos else 1))
            fact(
                f, tag, value, pos, target, form="10-K", filed="2023-02-10" if target == FY else "2024-02-10"
            )
            if rival:
                fact(
                    f,
                    tag,
                    value + 1,
                    pos,
                    rival,
                    form="10-K",
                    filed="2023-02-10" if rival == FY else "2024-02-10",
                )


class Editions(unittest.TestCase):
    def replay(self, d, f):
        before = deepcopy(d)
        result, rows = editions.review(d, f, TODAY)
        self.assertEqual(before, d)
        self.assertEqual(editions.review(result, f, "2026-12-30")[0], result)
        for kind in ("annual", "quarterly"):
            for field, col in d[kind]["values"].items():
                after = result[kind]["values"][field]
                if field not in fiscal.TAGS:
                    self.assertEqual(col, after)
                self.assertEqual([v is None for v in col], [v is None for v in after])
        return result, rows[0]

    def test_strict_usd_boundaries_and_eps_is_not_additive(self):
        for values in ([-5, -1, -1, -1, -1.9], [100, 25, 25, 25, 23], [4, 1, 1, 1, 1]):
            d, _ = setup("netIncome", values)
            d["annual"]["values"]["epsDiluted"] = [-99]
            self.assertFalse(list(fiscal.gaps(d, screen=True)))
        d, _ = setup("netIncome", [-5, -1, -1, -1, -1.899999])
        self.assertTrue(list(fiscal.gaps(d, screen=True)))
        for field, value in (("market", "TW"), ("currency", "EUR")):
            self.assertFalse(list(fiscal.gaps({**d, field: value}, screen=True)))
        d["annual"]["fy"] = [2011]
        d["quarterly"]["fy"] = [2011] * 4
        self.assertFalse(list(fiscal.gaps(d, screen=True)))

    def test_aal_incomplete_recast_keeps_complete_original_and_protects_only_rejected_value(self):
        d, f = setup("netIncome", [2584, 700, 950, 737, 289])
        table(f, [2676, 700, 950, 737, 289], "NetIncomeLoss")
        table(f, [2584, 608], "NetIncomeLoss", LATER)
        witnesses(d, f, [0], rival=LATER)
        d["annual"]["values"]["epsDiluted"] = [26.76]
        result, row = self.replay(d, f)
        self.assertEqual(row["category"], "A")
        self.assertEqual(result["annual"]["values"]["netIncome"], [2676 * M])
        version = result["annual"]["fiscalEdition"][0]["netIncome"]
        self.assertEqual((version["annual"], version["latest"], version["different"]), (FY, LATER, True))
        self.assertTrue(all(v["netIncome"] == version for v in result["quarterly"]["fiscalEdition"]))
        self.assertEqual(result["quality"]["revisions"][-1]["old"], 2584 * M)
        for new, expected in [(2584, 2676), (2710, 2710)]:
            again = deepcopy(d)
            again["annual"]["values"]["netIncome"] = [new * M]
            fin.keep_filed_loss_signs(again, TODAY, result)
            self.assertEqual(again["annual"]["values"]["netIncome"], [expected * M])

    def test_newer_complete_quarter_table_beats_original(self):
        d, f = setup("revenue", [100, 25, 25, 25, 15])
        table(f, [90, 25, 25, 25, 15])
        table(f, [100, 30, 25, 25, 20], accn=LATER)
        witnesses(d, f, [1, 4], LATER, FY)
        result, row = self.replay(d, f)
        self.assertEqual(row["reason"], "comparative")
        self.assertEqual(result["quarterly"]["values"]["revenue"], [30 * M, 25 * M, 25 * M, 20 * M])
        self.assertEqual({r["accn"] for r in result["quality"]["revisions"]}, {LATER})

    def test_cal_direct_fourth_quarter_not_residual(self):
        d, f = setup("revenue", [2579.388, 584.733, 622.937, 732.230, 25.029])
        table(f, [2579.388, 584.733, 622.937, 732.230, 639.488], "SalesRevenueGoodsNet")
        witnesses(d, f, [4])
        result, row = self.replay(d, f)
        self.assertEqual(row["category"], "C")
        self.assertEqual(result["quarterly"]["values"]["revenue"][-1], 639488000)
        self.assertEqual(result["quality"]["revisions"][-1]["accn"], FY)
        for extra in (dict(segment="division"), dict(start="2022-09-30"), dict(accn=LATER), dict(val=1)):
            other = deepcopy(f)
            other["facts"]["us-gaap"]["SalesRevenueGoodsNet"]["units"]["USD"][-1].update(extra)
            self.assertEqual(self.replay(d, other)[0]["quarterly"]["values"], d["quarterly"]["values"])

    def test_same_cycle_ten_q_requires_ytd_and_does_not_generate_q4(self):
        d, f = setup("revenue", [90, 25, 25, 25, 25])
        table(f, [100])
        table(f, [90], accn=LATER)
        witnesses(d, f, [0], rival=LATER)
        for q in (1, 2, 3):
            fact(f, "Revenues", 25, q, fy=2022, fp=f"Q{q}")
            if q > 1:
                fact(f, "Revenues", 25 * q, q, start="2022-01-01", fy=2022, fp=f"Q{q}")
        self.assertEqual(self.replay(d, f)[1]["reason"], "original")
        for i, extra in ((1, dict(fy=2023)), (2, dict(val=0)), (4, dict(accn=LATER))):
            other = deepcopy(f)
            other["facts"]["us-gaap"]["Revenues"]["units"]["USD"][2 + i].update(extra)
            self.assertEqual(self.replay(d, other)[0]["annual"]["values"], d["annual"]["values"])
        d["quarterly"]["values"]["revenue"][-1] = 20 * M
        self.assertEqual(self.replay(d, f)[0]["quarterly"]["values"], d["quarterly"]["values"])

    def test_preserve_gross_identity_filed_basis_foreign_and_other_profit_definition(self):
        d, f = setup("revenue", [90, 25, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25])
        table(f, [90], accn=LATER)
        for extra, reason in (
            ({"secFilingBasis": [{"accn": LATER}]}, "filed-basis"),
            (
                {"values": {**d["annual"]["values"], "grossProfit": [60 * M], "costOfRevenue": [30 * M]}},
                "gross-identity",
            ),
        ):
            before = {**d, "annual": {**d["annual"], **extra}}
            result, row = self.replay(before, f)
            self.assertEqual(row["reason"], reason)
            self.assertEqual(result["annual"]["values"], before["annual"]["values"])
            self.assertEqual(result["annual"]["fiscalEdition"][0]["revenue"]["edition"], "held")
        self.assertEqual(self.replay({**d, "adrRatio": 2}, f)[0], {**d, "adrRatio": 2})
        d, f = setup("netIncome", [100, 20, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25], "NetIncomeLoss")
        fact(f, "ProfitLoss", 20, 1, accn=FY, form="10-K", filed="2023-02-10")
        self.assertEqual(self.replay(d, f)[1]["reason"], "parent-vs-consolidated")

    def test_transition_reuses_sec_ownership_and_never_moves_values(self):
        _, f = setup("revenue", [100, 10, 20, 30, 40])
        table(f, [100, 10, 20, 30, 40])
        d = stored(
            [
                quarter(end, revenue=n * M)
                for end, n in zip(
                    ("2022-03-31", "2022-06-30", "2022-09-30", "2022-12-31", "2023-03-31"),
                    (10, 20, 30, 40, 70),
                    strict=True,
                )
            ],
            [{**year(2022), "revenue": 100 * M}],
        )
        q = d["quarterly"]
        q["fy"] = [2021, 2022, 2022, 2022, 2022]
        q["fq"] = [4, 1, 2, 3, 4]
        fact(
            f,
            "Revenues",
            70,
            1,
            accn="0000000042-23-000023",
            start="2023-01-01",
            end="2023-03-31",
            filed="2023-05-08",
            fp="Q1",
            fy=2023,
        )
        result, row = self.replay(d, f)
        self.assertEqual(row["reason"], "D-relabelled")
        self.assertEqual(result["quarterly"]["fy"], [2022] * 4 + [2023])
        self.assertEqual(result["quarterly"]["fq"], [1, 2, 3, 4, 1])
        self.assertEqual(result["quarterly"]["values"], q["values"])
        again = deepcopy(d)
        fiscal.protect(again, result)
        self.assertEqual(again["quarterly"]["fq"], result["quarterly"]["fq"])
        f["facts"]["us-gaap"]["Revenues"]["units"]["USD"][1]["start"] = "2022-01-03"
        self.assertEqual(self.replay(d, f)[0]["quarterly"]["fy"], q["fy"])

    def test_do_not_steal_quarters_from_an_already_matching_annual(self):
        _, f = setup("revenue", [100, 10, 20, 30, 40])
        rows = [
            quarter(day, revenue=n * M)
            for day, n in zip(
                ("2021-12-31", "2022-03-31", "2022-06-30", "2022-09-30", "2022-12-31"),
                (5, 10, 20, 30, 40),
                strict=True,
            )
        ]
        d = stored(
            rows, [{**year(2022), "end": "2022-09-30", "revenue": 65 * M}, {**year(2022), "revenue": 100 * M}]
        )
        fact(f, "Revenues", 65, 0, start="2021-10-01", end="2022-09-30", fy=2022, fp="FY")
        for n, (p, start) in enumerate(
            zip(rows[:4], ["2021-10-01", "2022-01-01", "2022-04-01", "2022-07-01"], strict=True), 1
        ):
            fact(
                f,
                "Revenues",
                p["revenue"] / M,
                n,
                start=start,
                end=p["end"],
                fy=2022,
                fp=f"Q{n}" if n < 4 else "FY",
            )
        result, row = self.replay(d, f)
        self.assertEqual(row["reason"], "D-calendar")
        self.assertEqual(result["quarterly"], d["quarterly"])
        self.assertEqual(result["annual"]["values"], d["annual"]["values"])

    def test_mixed_periods_ambiguous_duplicates_and_units_are_not_evidence(self):
        d, f = setup("revenue", [100, 20, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25])
        alt = deepcopy(f)
        units = alt["facts"]["us-gaap"]["Revenues"]["units"]
        units["CAD"] = units.pop("USD")
        self.assertEqual(self.replay(d, alt)[0], d)
        for bad in (
            dict(fieldSrc=[{"revenue": "yahoo"}, None, None, None]),
            dict(yearBasis=[{"revenueScope": "unknown"}, None, None, None]),
        ):
            blocked = {**d, "quarterly": {**d["quarterly"], **bad}}
            self.assertEqual(self.replay(blocked, f)[0]["quarterly"]["values"], d["quarterly"]["values"])
        fact(f, "Revenues", 20, 1, form="10-K", accn=FY, filed="2023-02-10", fy=2022, fp="FY")
        self.assertEqual(self.replay(d, f)[0]["quarterly"]["values"], d["quarterly"]["values"])

    def test_mixed_quarters_have_to_match_one_complete_edition(self):
        d, f = setup("revenue", [100, 19, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25])
        table(f, [100, 19, 31, 25, 25], accn=LATER)
        witnesses(d, f, [2], LATER, FY)
        fact(f, "Revenues", 25, 1, fy=2022, fp="Q1")
        result, row = self.replay(d, f)
        self.assertEqual(row["category"], "B")
        self.assertEqual(result["quarterly"]["values"]["revenue"], [19 * M, 31 * M, 25 * M, 25 * M])
        self.assertEqual(result["quality"]["revisions"][-1]["accn"], LATER)
        self.assertTrue(all(r["accn"] == LATER for r in row["primary"]))

    def test_cli_wrong_issuer_dry_run_nightly_and_second_pass(self):
        d, f = setup("revenue", [100, 25, 25, 25, 20])
        table(f, [100, 25, 25, 25, 25])
        witnesses(d, f, [4])
        with TemporaryDirectory() as path:
            file = Path(path) / "TEST.json"
            file.write_text(json.dumps(d))
            archive = Mock()
            archive.company_facts.return_value = f

            def check(**kwargs):
                return run(file.parent, archive, {"TEST": CIK}, TODAY, **kwargs)

            run(file.parent, archive, {"TEST": "999"}, TODAY, apply=True)
            self.assertEqual(d, json.loads(file.read_bytes()))
            out = StringIO()
            stats = check(editions_only=True, edition_audit=out)
            self.assertEqual((stats["before"], stats["after"], stats["changedCells"]), (1, 0, 1))
            self.assertEqual(json.loads(out.getvalue())["cik"], CIK)
            self.assertEqual(d, json.loads(file.read_bytes()))
            self.assertEqual(check(apply=True)["changedCells"], 1)
            self.assertEqual(check(apply=True)["files"], 0)
