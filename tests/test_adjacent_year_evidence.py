"""Only directly printed, accession-matched facts may unlock the adjacent-year review."""

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))

from sec_adjacent_year import protect, reject_logged_comparatives
from test_sec_adjacent_year import CIK, NOW, ORIGINAL, ROOT, add, calc, fixture


def combine(*tables):
    doc, facts = tables[0]
    for other, raw in tables[1:]:
        doc["quarterly"]["values"].update(other["quarterly"]["values"])
        facts["facts"]["us-gaap"].update(raw["facts"]["us-gaap"])
    return doc, facts


def amazon():
    doc, facts = combine(
        fixture(-274000000, 63000000, "NetIncomeLoss", "netIncome", y=2011, month=9),
        fixture(
            -0.60,
            0.14,
            "EarningsPerShareDiluted",
            "epsDiluted",
            "USD/shares",
            y=2011,
            month=9,
        ),
        fixture(
            -0.60,
            0.14,
            "EarningsPerShareBasic",
            "epsBasic",
            "USD/shares",
            y=2011,
            month=9,
        ),
    )
    doc.update(
        symbol="AMZN",
        split={"adjusted": True, "events": [["1999-09-02", 2], ["2022-06-06", 20]]},
    )
    doc["quarterly"]["values"].update(epsDiluted=[-0.03], epsBasic=[-0.03], dilutedShares=[9040000000])
    return doc, facts


class AdjacentEvidence(unittest.TestCase):
    def test_amazon_saved_postfiling_split_and_matched_both_eps_and_income(self):
        d, f = amazon()
        result, changes, held = calc(d, f)
        self.assertEqual(
            result["quarterly"]["values"],
            {
                "netIncome": [63000000],
                "epsBasic": [0.007],
                "epsDiluted": [0.007],
                "dilutedShares": [9040000000],
            },
        )
        self.assertFalse(held)
        eps = next(r for r in changes if r["field"] == "epsDiluted")
        self.assertEqual((eps["rawOld"], eps["rawNew"], eps["new"]), (-0.60, 0.14, 0.007))
        self.assertEqual(
            eps["splitEvidence"],
            [{"end": "2022-06-06", "ratio": 20, "source": "split.events"}],
        )
        self.assertEqual(calc(result, f)[0], result)
        protect(d, result)
        self.assertEqual(d, result)

    def test_split_only_cannot_publish_without_original_matching_income_or_across_event(
        self,
    ):
        for issue in (
            "income-from-other-filing",
            "disputed-ratio",
            "split-between-filings",
            "future",
            "shared",
        ):
            d, f = amazon()
            if issue == "income-from-other-filing":
                f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"][0]["accn"] = "0000000042-12-000056"
            elif issue == "disputed-ratio":
                add(
                    f,
                    "StockholdersEquityNoteStockSplitConversionRatio1",
                    None,
                    "2022-06-06",
                    10,
                    "0000000042-22-000543",
                    "Q2",
                    2022,
                    "2022-08-01",
                    "10-Q",
                    "pure",
                )
            elif issue == "split-between-filings":
                d["split"]["events"][-1][0] = "2012-06-06"
            elif issue == "future":
                d["split"]["events"][-1][0] = "2028-06-06"
            result, _, _ = calc(d, f, shared=issue == "shared")
            with self.subTest(issue=issue):
                self.assertEqual(result["quarterly"]["values"], d["quarterly"]["values"])

    def test_amrc_like_rounded_cofiled_income_eps_not_vetoed_by_previous_eps(self):
        # Synthetic: the sign/scale sanity check is not an EPS source. Reported cents carry rounding.
        for month in (3, 6, 9):
            d, f = combine(
                fixture(8000000, 4990000, "NetIncomeLoss", "netIncome", month=month, y=2014),
                fixture(
                    0.8,
                    0.50,
                    "EarningsPerShareDiluted",
                    "epsDiluted",
                    "USD/shares",
                    month=month,
                    y=2014,
                ),
            )
            d["quarterly"]["values"]["dilutedShares"] = [10000000]
            with self.subTest(month=month):
                self.assertEqual([r["new"] for r in calc(d, f)[1]], [4990000, 0.5])

    def test_dltr_uses_start_end_and_independent_original_confirmations(self):
        for confirmations in (0, 4):
            d, f = combine(
                fixture(232700000, 69500000, "NetIncomeLoss", "netIncome"),
                fixture(0.98, 0.34, "EarningsPerShareDiluted", "epsDiluted", "USD/shares"),
            )
            d["quarterly"].update(end=["2015-05-02"], fy=[2016], fq=[1])
            for entries in f["facts"]["us-gaap"].values():
                rows = next(iter(entries["units"].values()))
                rows[0].update(start="2015-02-01", end="2015-05-02", filed="2015-06-04", fy=2015)
                rows[1].update(start="2016-01-31", end="2016-04-30", filed="2016-06-04", fy=2017)
                rows[2].update(start=rows[0]["start"], end=rows[0]["end"], filed="2018-03-01")
                rows.append(dict(rows[2], accn="0000000042-18-000099", filed="2018-03-03"))
                for j in range(confirmations):
                    rows.append(
                        dict(
                            rows[0],
                            accn=f"0000000042-16-00000{j}",
                            filed=f"2016-0{j + 3}-10",
                        )
                    )
            result, _, held = calc(d, f)
            if confirmations:
                self.assertEqual(
                    result["quarterly"]["values"],
                    {"netIncome": [69500000], "epsDiluted": [0.34]},
                )
            else:
                self.assertTrue(all(r["reason"] == "consistent-later-filings" for r in held))
                self.assertEqual(result, d)

    def test_ford_only_uses_saved_revenue_concept(self):
        d, f = fixture(39485000000, 37263000000, y=2015, month=6)
        add(
            f,
            "SalesRevenueNet",
            "2015-04-01",
            "2015-06-30",
            35105000000,
            ORIGINAL,
            "Q2",
            2015,
            "2015-07-31",
            "10-Q",
        )
        self.assertEqual(calc(d, f)[2][0]["reason"], "ambiguous-filing-scope")
        d["secConcepts"] = {
            "revenue": ["Revenues", "SalesRevenueNet"],
            "arbiter": {"revenue": ["Revenues", "SalesRevenueNet"]},
        }
        self.assertEqual(calc(d, f)[1][0]["new"], 37263000000)
        d["quarterly"]["lineTotals"] = [{"revenue": "SalesRevenueNet"}]
        self.assertEqual(calc(d, f)[0], d)

    def test_annual_duration_instant_assets_equity_and_capex_record_distinct_periods(
        self,
    ):
        d, f = combine(
            fixture(200, 100, "Assets", "totalAssets", month=12),
            fixture(80, 30, "StockholdersEquity", "equity", month=12),
            fixture(15, 8, "PaymentsToAcquirePropertyPlantAndEquipment", "capex", month=12),
        )
        d["annual"] = deepcopy(d["quarterly"])
        for tag, data in f["facts"]["us-gaap"].items():
            for p in data["units"]["USD"]:
                p.update(fp="FY", form="10-K")
                if tag in ("Assets", "StockholdersEquity"):
                    p.pop("start")
                else:
                    p["start"] = p["end"][:4] + "-01-01"
        r, changes, _ = calc(d, f)
        self.assertEqual(r["annual"]["values"], {"totalAssets": [100], "equity": [30], "capex": [8]})
        self.assertEqual(
            r["quarterly"]["values"],
            {"totalAssets": [100], "equity": [30], "capex": [15]},
        )
        self.assertEqual(len(changes), 5)
        self.assertEqual(calc(r, f)[1], [])
        fresh = deepcopy(d)
        protect(fresh, r)
        self.assertEqual(fresh, r)
        filtered = reject_logged_comparatives(f, r)
        self.assertTrue(all(len(data["units"]["USD"]) == 2 for data in filtered["facts"]["us-gaap"].values()))

    def test_annual_replacement_cannot_break_a_proven_four_quarter_tie(self):
        d, f = fixture(1000, 800, month=12)
        for p in f["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
            p.update(start=p["end"][:4] + "-01-01", fp="FY", form="10-K")
        d["annual"] = deepcopy(d["quarterly"])
        d["quarterly"] = {
            "end": ["2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31"],
            "fq": [1, 2, 3, 4],
            "fy": [2020] * 4,
            "src": ["sec"] * 4,
            "values": {"revenue": [250] * 4},
        }
        _, changes, held = calc(d, f)
        self.assertFalse(changes)
        self.assertEqual(
            [(r["period"], r["reason"]) for r in held], [("annual", "worse-year-to-four-quarter-tie")]
        )
        d["quarterly"]["values"]["revenue"] = [200] * 4
        self.assertEqual(calc(d, f)[1][0]["new"], 800)

    def test_a_quarter_tie_cannot_publish_only_one_leg_of_a_direct_pair(self):
        d, f = combine(
            fixture(200000, 100000, "NetIncomeLoss", "netIncome"),
            fixture(2.0, 1.0, "EarningsPerShareDiluted", "epsDiluted", "USD/shares"),
        )
        d["quarterly"].update(
            end=["2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31"],
            fq=[1, 2, 3, 4],
            fy=[2020] * 4,
            src=["sec"] * 4,
            derived=[0, 0, 0, 1],
            values={"netIncome": [200000, 150000, 170000, 80000], "epsDiluted": [2.0, 1.5, 1.7, 0.8]},
        )
        d["annual"] = {
            "end": ["2020-12-31"],
            "fy": [2020],
            "src": ["sec"],
            "values": {"netIncome": [600000], "epsDiluted": [6.0]},
        }
        add(
            f,
            "NetIncomeLoss",
            "2020-10-01",
            "2020-12-31",
            80000,
            "0000000042-21-000900",
            "FY",
            2020,
            "2021-02-15",
            "10-K",
        )
        result, changes, held = calc(d, f)
        self.assertEqual(result, d)
        self.assertFalse(changes)
        self.assertIn("paired-field-or-residual-dependency-held", {r["reason"] for r in held})

    def test_different_accessions_cannot_publish_half_a_pair_when_shares_absent(self):
        d, f = combine(
            fixture(200000, 100000, "NetIncomeLoss", "netIncome"),
            fixture(2.0, 1.0, "EarningsPerShareDiluted", "epsDiluted", "USD/shares"),
        )
        f["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"][0]["accn"] = "0000000042-20-000012"
        result, changes, _ = calc(d, f)
        self.assertEqual(result, d)
        self.assertFalse(changes)

    def test_dry_run_entry_point_reasons_for_each_audited_cell_and_repeat(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            folder = td / "financials"
            folder.mkdir()
            d, f = amazon()
            data = folder / "AMZN.json"
            data.write_text(json.dumps(d))
            archive, tickers, audit = (td / name for name in ("facts.zip", "tickers.json", "audit.jsonl"))
            with ZipFile(archive, "w") as z:
                z.writestr(f"CIK{CIK:010d}.json", json.dumps(f))
            tickers.write_text(json.dumps([{"ticker": "AMZN", "cik_str": CIK}]))
            cmd = [
                sys.executable,
                str(ROOT / "atlas/scripts/review_adjacent_years.py"),
                "--dir",
                str(folder),
                "--archive",
                str(archive),
                "--tickers",
                str(tickers),
                "--audit",
                str(audit),
                "--as-of",
                NOW,
            ]
            first = json.loads(subprocess.check_output(cmd, text=True))
            self.assertEqual(first["changedCells"], 3)
            rows = [json.loads(s) for s in audit.read_text().splitlines()]
            self.assertEqual(len(rows), 4)
            self.assertEqual({r["period"] for r in rows}, {"quarterly"})
            self.assertEqual(
                next(r for r in rows if r["field"] == "dilutedShares")["reason"],
                "no-unique-original-for-period",
            )
            self.assertEqual(json.loads(data.read_text()), d)
            for expected in (3, 0):
                self.assertEqual(
                    json.loads(subprocess.check_output(cmd + ["--apply"], text=True))["changedCells"],
                    expected,
                )
