"""Original-vs-comparative cash-flow receipts, including the three reported historical failures."""

import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))

import filed_cashflow_covers as cv
import filed_cashflow_ytd as cf
import refresh_cashflow_ytd as rotate
from sec_client import FactsArchive

OCF, PPE, PROD = cf.TAGS["operatingCashFlow"][0], *cf.TAGS["capex"]
CIK = 1234
TODAY = "2026-12-27"


def accession(n):
    return f"0000001234-21-{n:06}"


def setup_data(
    key="TAP",
    fy=2014,
    field="operatingCashFlow",
    parts=(149700000, 426300000, 482400000),
    full=1272600000,
    later=1287900000,
    nine=None,
):
    ends = [f"{fy}-{s}" for s in ("03-31", "06-30", "09-30", "12-31")]
    b = {
        "end": ends,
        "fy": [fy] * 4,
        "fq": [1, 2, 3, 4],
        "src": ["sec"] * 4,
        "values": {"operatingCashFlow": [1] * 4, "capex": [1] * 4},
    }
    b["values"][field] = [*parts, None]
    doc = {
        "symbol": key,
        "version": 1,
        "market": "US",
        "currency": "USD",
        "quality": {},
        "quarterly": b,
    }
    tag = cf.TAGS[field][0]
    start = f"{fy}-01-01"
    rr = []
    prefix = []
    for n in range(1, 5):
        if n < 4:
            prefix.append(parts[n - 1] or 0)
        v = (
            ((nine if nine is not None else sum(prefix)) if n == 3 else sum(prefix))
            if n < 4
            else full
        )
        rr.append(
            {
                "start": start,
                "end": ends[n - 1],
                "val": v,
                "accn": accession(n),
                "fy": fy,
                "fp": "FY" if n == 4 else f"Q{n}",
                "form": "10-K" if n == 4 else "10-Q",
                "filed": (cf.day(ends[n - 1]) + cf.timedelta(days=40)).isoformat(),
            }
        )
    if later is not None:
        rr.append(
            {
                **rr[-1],
                "val": later,
                "accn": accession(9),
                "filed": f"{fy + 2}-03-04",
                "fy": fy + 1,
            }
        )
    return doc, {"cik": CIK, "facts": {"us-gaap": {tag: {"units": {"USD": rr}}}}}


def known(f):
    return {
        (CIK, r["accn"]): (r["form"], r["end"], r["filed"])
        for tag in f["facts"]["us-gaap"].values()
        for r in tag.get("units", {}).get("USD", [])
    }


def apply(d, f):
    return cf.apply(d, d["symbol"], CIK, f, TODAY, covers=known(f))


def rows(f, tag):
    return f["facts"]["us-gaap"][tag]["units"]["USD"]


class Ledger(unittest.TestCase):
    def test_originals_and_idempotence(self):
        for d, f, field, value in [
            (*setup_data(), "operatingCashFlow", 214200000),
            (
                *setup_data(
                    "ELAN",
                    2021,
                    "capex",
                    (18000000, 17000000, 25000000),
                    126000000,
                    159000000,
                ),
                "capex",
                66000000,
            ),
        ]:
            with self.subTest(d["symbol"]):
                before = deepcopy(d["quarterly"]["values"])
                self.assertEqual(apply(d, f)[field, "filled"], 1)
                before[field][-1] = value
                self.assertEqual(d["quarterly"]["values"], before)
                proof = d["quarterly"][cf.PROOF][-1][field]
                self.assertEqual(
                    (
                        proof["value"],
                        proof["accn"],
                        proof["priorAccn"],
                        proof["laterVersionDiffers"],
                    ),
                    (value, accession(4), accession(3), True),
                )
                after = deepcopy(d)
                apply(d, f)
                self.assertEqual(after, d)

    def test_independent_cover_catches_mislabeled_amendments_suppressed_dates_and_absence(
        self,
    ):
        for mode in (
            "annual-amended",
            "quarter-amended",
            "wrong-date",
            "wrong-filing-date",
            "missing",
        ):
            with self.subTest(mode):
                d, f = setup_data()
                covers = known(f)
                key = (CIK, accession(3 if mode == "quarter-amended" else 4))
                form, end, filed = covers[key]
                covers[key] = (
                    (form + "/A", end, filed)
                    if mode.endswith("amended")
                    else (
                        form,
                        "2014-12-30" if mode == "wrong-date" else end,
                        "2015-02-08" if mode == "wrong-filing-date" else filed,
                    )
                )
                if mode == "missing":
                    del covers[key]
                stats = cf.apply(d, d["symbol"], CIK, f, TODAY, covers=covers)
                self.assertEqual(
                    stats["operatingCashFlow", "original-filing-cover-unverified"], 1
                )
                self.assertIsNone(d["quarterly"]["values"]["operatingCashFlow"][-1])

    def test_new_headers_use_existing_fsds_bytes_and_conflicts_are_not_receipts(self):
        d, f = setup_data()
        target = rows(f, OCF)[3]
        with TemporaryDirectory() as raw:
            folder = Path(raw)
            zpath = folder / "quarter.zip"
            with ZipFile(zpath, "w") as z:
                z.writestr(
                    "sub.txt",
                    "adsh\tcik\tform\tperiod\tfiled\n"
                    + f"{accession(4)}\t{CIK}\t10-K\t20141231\t{target['filed'].replace('-', '')}\n",
                )
            with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
                batch = cv.from_quarter(zpath, {CIK})
            self.assertEqual(
                batch, [[str(CIK), accession(4), "10-K", "2014-12-31", target["filed"]]]
            )
            seed, store = folder / "seed.csv", folder / "store.json"
            seed.write_text("cik,accession,form,reportDate,filingDate\n")
            store.write_text(json.dumps({cv.CACHE: {"2015q1": batch}}))
            self.assertEqual(
                cv.load(store, seed)[CIK, accession(4)],
                ("10-K", target["end"], target["filed"]),
            )
            seed.write_text(
                seed.read_text()
                + ",".join([*batch[0][:2], "10-K/A", *batch[0][3:]])
                + "\n"
            )
            self.assertIsNone(cv.load(store, seed)[CIK, accession(4)])
            self.assertEqual(cv.from_quarter(zpath, {999}), [])

    def test_akam_without_stored_first_two_quarters_is_not_fillable(self):
        d, f = setup_data(
            "AKAM",
            2011,
            parts=(None, None, 116289000),
            full=452555000,
            later=446278000,
            nine=316648000,
        )
        for k in ("end", "fy", "fq", "src"):
            d["quarterly"][k] = d["quarterly"][k][2:]
        for k in cf.TAGS:
            d["quarterly"]["values"][k] = d["quarterly"]["values"][k][2:]
        self.assertEqual(
            apply(d, f)["operatingCashFlow", "stored-prior-quarters-incomplete"], 1
        )
        self.assertIsNone(d["quarterly"]["values"]["operatingCashFlow"][-1])

    def test_mislabeled_pieces_with_matching_sum_cannot_prove_a_fiscal_year(self):
        d, f = setup_data()
        d["quarterly"]["end"][0] = "2013-12-31"
        stats = apply(d, f)
        self.assertEqual(
            stats["operatingCashFlow", "nonconsecutive-stored-quarters"], 1
        )
        self.assertIsNone(d["quarterly"]["values"]["operatingCashFlow"][-1])

    def test_strict_stored_tie_and_protected_blank(self):
        d, f = setup_data()
        d["quarterly"]["values"]["operatingCashFlow"][1] += 1
        self.assertEqual(
            apply(d, f)["operatingCashFlow", "stored-quarters-do-not-tie"], 1
        )
        d, f = setup_data()
        d["quality"]["revisions"] = [
            {
                "kind": "q4-filing-basis",
                "period": "quarterly",
                "end": "2014-12-31",
                "field": "operatingCashFlow",
                "old": 214200000,
                "new": None,
            }
        ]
        self.assertEqual(apply(d, f)["operatingCashFlow", "protected-or-refuted"], 1)

    def test_original_required_not_later_comparatives_or_ambiguous_cofiling(self):
        for mode in (
            "no-original",
            "amended",
            "later-period",
            "two-values",
            "two-accessions",
        ):
            with self.subTest(mode):
                d, f = setup_data()
                rr = rows(f, OCF)
                if mode == "no-original":
                    del rr[3]
                elif mode == "amended":
                    rr[3]["form"] = "10-K/A"
                elif mode == "later-period":
                    f["facts"]["us-gaap"]["Assets"] = {
                        "units": {
                            "USD": [
                                {
                                    "end": "2015-01-31",
                                    "filed": "2015-02-09",
                                    "val": 1,
                                    "form": "10-K",
                                    "accn": accession(4),
                                }
                            ]
                        }
                    }
                else:
                    rr.append(
                        {
                            **rr[3],
                            **(
                                {"val": 999}
                                if mode == "two-values"
                                else {"accn": accession(7)}
                            ),
                        }
                    )
                apply(d, f)
                self.assertIsNone(d["quarterly"]["values"]["operatingCashFlow"][-1])

    def test_no_mixed_currency_start_scope_or_alias(self):
        for mode in (
            "currency",
            "different-start",
            "continuing",
            "other-capex",
            "cross-tag",
            "dimension",
            "divergent-total",
            "not-current-format",
            "inverted-payment",
        ):
            with self.subTest(mode):
                d, f = setup_data("ELAN", 2021, "capex", (18, 17, 25), 126, 159)
                tags = f["facts"]["us-gaap"]
                rr = rows(f, PPE)
                if mode == "currency":
                    tags[PPE]["units"]["EUR"] = [rr.pop(2)]
                elif mode == "different-start":
                    rr[2]["start"] = "2020-12-31"
                elif mode == "dimension":
                    rr[2]["segment"] = {"BusinessAxis": "Retail"}
                elif mode == "divergent-total":
                    tags[PROD] = {"units": {"USD": [{**rr[3], "val": 125}]}}
                elif mode == "not-current-format":
                    rr[2]["form"] = "10-QT"
                elif mode == "inverted-payment":
                    rr[3]["val"] = -126
                elif mode == "continuing":
                    d["quarterly"]["values"]["operatingCashFlow"][-1] = None
                    tags[
                        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"
                    ] = tags.pop(PPE)
                else:
                    other = (
                        PROD
                        if mode == "cross-tag"
                        else "PaymentsToAcquireOtherProductiveAssets"
                    )
                    tags[other] = {"units": {"USD": [rr.pop(2)]}}
                apply(d, f)
                self.assertIsNone(d["quarterly"]["values"]["capex"][-1])
                if mode == "continuing":
                    self.assertIsNone(d["quarterly"]["values"]["operatingCashFlow"][-1])

    def test_q2_q3_original_only_negative_cfo_and_direct_disagreement(self):
        d, f = setup_data(parts=(10, -15, 20), full=30, later=None)
        d["quarterly"]["values"]["operatingCashFlow"] = [10, None, None, 15]
        self.assertEqual(apply(d, f)["operatingCashFlow", "filled"], 2)
        self.assertEqual(
            d["quarterly"]["values"]["operatingCashFlow"], [10, -15, 20, 15]
        )
        d, f = setup_data()
        rr = rows(f, OCF)
        rr.append({**rr[3], "start": "2014-10-01", "val": 999})
        self.assertEqual(
            apply(d, f)["operatingCashFlow", "conflicting-direct-quarter"], 1
        )

    def test_preceding_ytd_recast_in_same_filing_and_wrong_cik(self):
        d, f = setup_data()
        rr = rows(f, OCF)
        rr.append({**rr[3], "end": rr[2]["end"], "val": 1})
        self.assertEqual(
            apply(d, f)["operatingCashFlow", "prior-recast-in-current-original"], 1
        )
        untouched, f = setup_data()
        before = deepcopy(untouched)
        f["cik"] = 44
        apply(untouched, f)
        self.assertEqual(before, untouched)

    def test_scheduled_entry_uses_only_local_inputs_retains_unrelated_state(self):
        d, f = setup_data()
        with TemporaryDirectory() as raw:
            path = Path(raw)
            (path / "index.json").write_text('{"usQuarterRecovery":{"units":"OLD"}}')
            (path / "TAP.json").write_text(json.dumps(d))
            with ZipFile(path / "bulk.zip", "w") as z:
                z.writestr("CIK0000001234.json", json.dumps(f))
            archive = FactsArchive(path / "bulk.zip")
            try:
                with patch(
                    "urllib.request.urlopen", side_effect=AssertionError("network")
                ):
                    result = rotate.run(
                        path,
                        archive,
                        {"TAP": "0000001234"},
                        TODAY,
                        covers=known(f),
                        clock=lambda: 10,
                        stop=20,
                    )
                    self.assertEqual(
                        (result["changedFiles"], result["filledIssuers"]), (1, 1)
                    )
                    first = {p.name: p.read_bytes() for p in path.glob("*.json")}
                    self.assertEqual(
                        rotate.run(
                            path,
                            archive,
                            {"TAP": "0000001234"},
                            TODAY,
                            covers=known(f),
                            clock=lambda: 10,
                            stop=20,
                        )["changedFiles"],
                        0,
                    )
                    self.assertEqual(
                        first, {p.name: p.read_bytes() for p in path.glob("*.json")}
                    )
                    self.assertEqual(
                        json.loads(first["index.json"])["usQuarterRecovery"]["units"],
                        "OLD",
                    )
            finally:
                archive.members.close()
