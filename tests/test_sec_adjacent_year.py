"""Annual comparative tables must not supersede a proved original quarter of another year."""

import json
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
from build_financials import keep_filed_loss_signs, merge_revisions
from filed_review_arbitration import pinned_values
from sec_adjacent_year import KIND, reject_logged_comparatives, review

CIK = 42
NOW = "2027-01-01"
ORIGINAL = "0000000042-20-000001"
PEER = "0000000042-21-000001"
BAD = "0000000042-22-000001"


def add(data, tag, start, end, val, accn, fp, fy, filed, form, unit="USD", **extra):
    raw = data["facts"]["us-gaap"].setdefault(tag, {"units": {unit: []}})["units"][unit]
    raw.append(dict(start=start, end=end, val=val, accn=accn, fp=fp, fy=fy, filed=filed, form=form, **extra))
    return raw[-1]


def fixture(old=200, new=100, tag="Revenues", field="revenue", unit="USD", *, y=2020, month=3):
    end = date(y, month, 30 if month in (6, 9) else 31)
    start = date(y, month - 2, 1)
    peer = end.replace(year=y + 1)
    fq = month // 3
    doc = dict(
        market="US",
        currency="USD",
        symbol="TEST",
        quality={},
        split={"events": []},
        annual={"end": [], "fy": [], "values": {}},
        quarterly={"end": [end.isoformat()], "fy": [y], "fq": [fq], "src": ["sec"], "values": {field: [old]}},
    )
    f = dict(cik=CIK, facts={"us-gaap": {}})
    for acc, b, e, amt in [(ORIGINAL, start, end, new), (PEER, start.replace(year=y + 1), peer, old)]:
        add(
            f,
            tag,
            b.isoformat(),
            e.isoformat(),
            amt,
            acc,
            f"Q{fq}",
            e.year,
            (e + timedelta(days=31)).isoformat(),
            "10-Q",
            unit,
        )
    add(f, tag, start.isoformat(), end.isoformat(), old, BAD, "FY", y + 1, f"{y + 2}-02-10", "10-K", unit)
    return doc, f


def calc(doc, data, **kw):
    return review(doc, data, CIK, NOW, **kw)


class AdjacentYear(unittest.TestCase):
    def test_named_values_and_receipt(self):
        # Reproduce amounts from the examples; these synthetic contexts are NOT issuer filings.
        for s, period, old, new, field, tag, unit in [
            ("T", 9, 45739000000, 39668000000, "revenue", "Revenues", "USD"),
            ("AMZN", 9, 13806000000, 10876000000, "revenue", "Revenues", "USD"),
            ("AMZN", 9, -274000000, 63000000, "netIncome", "NetIncomeLoss", "USD"),
            ("DLTR", 3, 0.98, 0.34, "epsDiluted", "EarningsPerShareDiluted", "USD/shares"),
            ("F", 6, 39485000000, 37263000000, "revenue", "Revenues", "USD"),
        ]:
            with self.subTest(s=s, field=field):
                doc, f = fixture(old, new, tag, field, unit, month=period)
                doc["symbol"] = s
                original = deepcopy(doc)
                result, rows, held = calc(doc, f)
                self.assertEqual((len(rows), held), (1, []))
                r = rows[0]
                self.assertEqual(
                    (r["old"], r["new"], r["accn"], r["neighbourAccn"], r["comparativeAccn"]),
                    (old, new, ORIGINAL, PEER, BAD),
                )
                self.assertEqual(result["quarterly"]["values"][field], [new])
                self.assertEqual(doc, original)
                self.assertEqual(calc(result, f)[0], result)

    def test_prior_year_direction(self):
        doc, f = fixture()
        b = f["facts"]["us-gaap"]["Revenues"]["units"]["USD"][1]
        b.update(fy=2019, start="2019-01-01", end="2019-03-31", filed="2019-05-01")
        self.assertEqual(calc(doc, f)[1][0]["neighbourEnd"], "2019-03-31")

    def test_true_restated_annual_table_or_amendment_is_not_reversed(self):
        for other in ("amendment", "complete"):
            d, f = fixture()
            if other == "amendment":
                add(
                    f,
                    "Revenues",
                    "2020-01-01",
                    "2020-03-31",
                    200,
                    "0000000042-20-000002",
                    "Q1",
                    2020,
                    "2020-06-01",
                    "10-Q/A",
                )
            else:
                for start, end, amt in [
                    ("04-01", "06-30", 104),
                    ("07-01", "09-30", 105),
                    ("10-01", "12-31", 106),
                    ("01-01", "12-31", 515),
                ]:
                    add(
                        f,
                        "Revenues",
                        "2020-" + start,
                        "2020-" + end,
                        amt,
                        BAD,
                        "FY",
                        2021,
                        "2022-02-10",
                        "10-K",
                    )
            with self.subTest(other=other):
                self.assertEqual(calc(d, f)[0], d)

    def test_all_three_gates_plus_issuer_and_period(self):
        for why in [
            "absent-later",
            "different-tag",
            "same-original",
            "not-in-200",
            "also-present",
            "dimensions",
            "wrong-issuer",
            "foreign",
            "not-own-period",
            "wrong-fq",
        ]:
            d, f = fixture()
            rows = f["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
            if why == "absent-later":
                rows.pop()
            if why == "different-tag":
                f["facts"]["us-gaap"]["SalesRevenueNet"] = {"units": {"USD": [rows.pop(1)]}}
            if why == "same-original":
                rows[0]["val"] = 200
            if why == "not-in-200":
                rows[0]["filed"] = "2020-10-19"
            if why == "also-present":
                add(
                    f,
                    "GrossProfit",
                    "2019-01-01",
                    "2019-03-31",
                    200,
                    ORIGINAL,
                    "Q1",
                    2020,
                    "2020-05-01",
                    "10-Q",
                )
            if why == "dimensions":
                rows[0]["dimensions"] = "geography"
            if why == "wrong-issuer":
                f["cik"] = 43
            if why == "foreign":
                d["foreignReporter"] = True
            if why == "not-own-period":
                add(f, "Assets", None, "2020-04-30", 999, ORIGINAL, "Q1", 2020, "2020-05-01", "10-Q")
            if why == "wrong-fq":
                rows[1]["fp"] = "Q2"
            with self.subTest(why=why):
                self.assertEqual(calc(d, f)[0], d)
        d, f = fixture()
        f["facts"]["us-gaap"]["Revenues"]["units"]["USD"][0]["filed"] = "2020-10-17"  # exactly 200 days
        self.assertEqual(len(calc(d, f)[1]), 1)

    def test_split_and_multi_class_do_not_publish_eps(self):
        d, f = fixture(
            old=0.98, new=0.34, tag="EarningsPerShareDiluted", field="epsDiluted", unit="USD/shares"
        )
        self.assertEqual(calc(d, f, shared=True)[0], d)
        d["split"]["events"] = [["2022-06-06", 20]]
        self.assertEqual(calc(d, f)[2][0]["reason"], "share-class-or-split-basis")

    def test_split_needs_ratio_receipt_and_independent_printed_companion(self):
        # AMZN-like figures: both the stored -0.03 and 9.04b shares are on a 20:1 basis.
        # No amount in the SEC payload is produced by multiplying income by, or dividing it by, shares.
        for mode in ("proven", "no-SEC-ratio", "wrong-day", "disputed-ratio", "no-companion", "straddled"):
            with self.subTest(mode=mode):
                doc, facts = fixture(-0.6, 0.14, "EarningsPerShareDiluted", "epsDiluted", "USD/shares")
                doc["split"] = {"adjusted": True, "events": [["2023-06-06", 20]]}
                doc["quarterly"]["values"] = {
                    "epsDiluted": [-0.03],
                    "dilutedShares": [9040000000 if mode != "no-companion" else 9050000000],
                }
                sh, sf = fixture(
                    452000000,
                    450000000,
                    "WeightedAverageNumberOfDilutedSharesOutstanding",
                    "dilutedShares",
                    "shares",
                )
                facts["facts"]["us-gaap"].update(sf["facts"]["us-gaap"])
                if mode != "no-SEC-ratio":
                    add(
                        facts,
                        "StockholdersEquityNoteStockSplitConversionRatio1",
                        None,
                        "2023-06-07" if mode == "wrong-day" else "2023-06-06",
                        20,
                        "0000000042-23-000003",
                        "Q2",
                        2023,
                        "2023-08-01",
                        "10-Q",
                        "pure",
                    )
                if mode == "disputed-ratio":
                    add(
                        facts,
                        "StockholdersEquityNoteStockSplitConversionRatio1",
                        None,
                        "2023-06-06",
                        10,
                        "0000000042-23-000004",
                        "Q2",
                        2023,
                        "2023-08-02",
                        "10-Q",
                        "pure",
                    )
                if mode == "straddled":
                    facts["facts"]["us-gaap"]["EarningsPerShareDiluted"]["units"]["USD/shares"][-1][
                        "filed"
                    ] = "2024-02-01"
                result, saved, _ = calc(doc, facts)
                if mode == "proven":
                    self.assertEqual(
                        result["quarterly"]["values"], {"epsDiluted": [0.007], "dilutedShares": [9000000000]}
                    )
                    r = next(r for r in saved if r["field"] == "epsDiluted")
                    self.assertEqual(
                        (r["rawOld"], r["rawNew"], r["old"], r["new"]), (-0.6, 0.14, -0.03, 0.007)
                    )
                    self.assertEqual(r["splitEvidence"][0]["accn"], "0000000042-23-000003")
                    self.assertEqual(calc(result, facts)[0], result)
                    self.assertEqual(
                        len(
                            reject_logged_comparatives(facts, result)["facts"]["us-gaap"][
                                "EarningsPerShareDiluted"
                            ]["units"]["USD/shares"]
                        ),
                        2,
                    )
                    keep_filed_loss_signs(doc, NOW, previous=result)
                    self.assertEqual(doc, result)
                else:
                    self.assertEqual(result["quarterly"]["values"]["epsDiluted"], [-0.03])

    def test_income_eps_worsening_blocks_income_not_independent_sales(self):
        d, f = fixture()
        inc, ff = fixture(800, 400, "NetIncomeLoss", "netIncome")
        d["quarterly"]["values"].update(inc["quarterly"]["values"], epsDiluted=[8], dilutedShares=[100])
        f["facts"]["us-gaap"].update(ff["facts"]["us-gaap"])
        after, changes, held = calc(d, f)
        self.assertEqual([r["field"] for r in changes], ["revenue"])
        self.assertEqual(after["quarterly"]["values"]["netIncome"], [800])
        self.assertEqual(held[0]["reason"], "worse-income-versus-reported-EPS")

    def test_q4_invalidated_only_proved_residual_and_never_generate_eps(self):
        for case in ["same-annual-nine", "missing-nine", "direct-quarter", "not-derived", "eps"]:
            with self.subTest(case=case):
                eps = case == "eps"
                tag, field, unit = (
                    ("EarningsPerShareDiluted", "epsDiluted", "USD/shares")
                    if eps
                    else ("Revenues", "revenue", "USD")
                )
                d, f = fixture(200, 100, tag, field, unit)
                q = d["quarterly"]
                q.update(
                    end=["2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31"],
                    fy=[2020] * 4,
                    fq=[1, 2, 3, 4],
                    src=["sec"] * 4,
                    derived=[0, 0, 0, int(case != "not-derived")],
                )
                q["values"][field] = [200, 150, 170, 80]
                d["annual"] = {"end": ["2020-12-31"], "fy": [2020], "src": ["sec"], "values": {field: [600]}}
                add(
                    f,
                    tag,
                    "2020-01-01",
                    "2020-12-31",
                    600,
                    "0000000042-21-000900",
                    "FY",
                    2020,
                    "2021-02-15",
                    "10-K",
                    unit,
                )
                if case in ("same-annual-nine", "eps"):
                    add(
                        f,
                        tag,
                        "2020-01-01",
                        "2020-09-30",
                        420,
                        "0000000042-21-000900",
                        "FY",
                        2020,
                        "2021-02-15",
                        "10-K",
                        unit,
                    )
                if case == "direct-quarter":
                    add(
                        f,
                        tag,
                        "2020-10-01",
                        "2020-12-31",
                        80,
                        "0000000042-21-000900",
                        "FY",
                        2020,
                        "2021-02-15",
                        "10-K",
                        unit,
                    )
                result, rows, _ = calc(d, f)
                if case in ("not-derived", "direct-quarter"):
                    self.assertEqual(result, d)
                else:
                    self.assertEqual(
                        result["quarterly"]["values"][field],
                        [100, 150, 170, 180 if case == "same-annual-nine" else None],
                    )
                    self.assertEqual(len(rows), 2)
                    self.assertEqual(calc(result, f)[0], result)

    def test_protection_is_cell_specific_and_does_not_modify_shared_input(self):
        d, f = fixture()
        after, rs, _ = calc(d, f)
        replay = deepcopy(d)
        keep_filed_loss_signs(replay, NOW, previous=after)
        self.assertEqual(replay["quarterly"]["values"]["revenue"], [100])
        self.assertEqual(len(pinned_values(after)), 1)
        self.assertEqual(merge_revisions(rs, rs, [], [{"end": "2020-03-31"}], {}), rs)
        third = deepcopy(d)
        third["quarterly"]["values"]["revenue"] = [300]
        keep_filed_loss_signs(third, NOW, previous=after)
        self.assertEqual(third["quarterly"]["values"]["revenue"], [300])
        clean = reject_logged_comparatives(f, after)
        line = "Revenues"
        self.assertEqual(len(clean["facts"]["us-gaap"][line]["units"]["USD"]), 2)
        self.assertEqual(len(f["facts"]["us-gaap"][line]["units"]["USD"]), 3)
        self.assertIs(reject_logged_comparatives(clean, after), clean)
        self.assertTrue(all(r["kind"] == KIND for r in rs))

    def test_real_entry_point_scans_all_in_one_pass_and_second_run_zero(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "financials"
            out.mkdir()
            tickers = root / "tickers.json"
            archive = root / "companyfacts.zip"
            audit = root / "audit.jsonl"
            with zipfile.ZipFile(archive, "w") as z:
                for test_cik, symbol in [(1, "XXX"), (2, "YYY")]:
                    d, f = fixture()
                    d["symbol"] = symbol
                    f["cik"] = test_cik
                    (out / (symbol + ".json")).write_text(json.dumps(d))
                    z.writestr(f"CIK{test_cik:010d}.json", json.dumps(f))
            tickers.write_text(json.dumps([{"ticker": s, "cik_str": i} for i, s in [(1, "XXX"), (2, "YYY")]]))
            cmd = [
                sys.executable,
                str(ROOT / "atlas/scripts/review_adjacent_years.py"),
                "--dir",
                str(out),
                "--archive",
                str(archive),
                "--tickers",
                str(tickers),
                "--audit",
                str(audit),
            ]

            def run(*extra):
                return json.loads(subprocess.check_output([*cmd, *extra], text=True))

            before = [p.read_bytes() for p in sorted(out.glob("*.json"))]
            self.assertEqual(run()["changedCells"], 2)
            self.assertEqual(before, [p.read_bytes() for p in sorted(out.glob("*.json"))])
            one = run("--apply")
            self.assertEqual((one["changedCompanies"], one["unaccountedChanges"]), (2, 0))
            self.assertEqual(len(audit.read_text().splitlines()), 2)
            self.assertEqual(run("--apply")["changedCells"], 0)
