"""Only printed filing contexts; no HTTP or daily report fixture dependencies."""

import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "atlas/scripts"))
import duplicate_filed_periods as p  # noqa: E402
import review_duplicate_periods as job  # noqa: E402
from sec_client import FactsArchive  # noqa: E402

BOOK = json.loads((ROOT / "atlas/scripts/duplicate_release_tables.json").read_bytes())
TODAY = "2026-12-27"


def sec(ends, fy, fq, fields):
    return {"end": ends, "fy": fy, **({"fq": fq} if fq else {}), "src": ["sec"] * len(ends), "values": fields}


def table_doc(symbol, cik):
    x = next(i for i in BOOK if i["cik"] == cik)
    ends = [*x["periodEnds"], x["peerEnd"]]
    fy = int(x["fyEnd"][:4])
    target = ends.index(x["end"])
    rows = [list(a) for a in x["quarterPairs"]] + [x["peerPair"]]
    rows[target] = x["peerPair"]
    q = sec(
        ends,
        [fy] * 4 + [int(ends[-1][:4])],
        [1, 2, 3, 4, int(ends[-1][5:7]) // 3],
        {f: [row[j] for row in rows] for j, f in enumerate(p.PAIR)},
    )
    for field in {*x["reported"], *x.get("alsoReported", {}).get("values", {})} - set(p.PAIR):
        q["values"][field] = [None] * len(ends)
    d = {
        "symbol": symbol,
        "market": "US",
        "currency": "USD",
        "split": {"adjusted": False, "events": []},
        "quarterly": q,
        "annual": sec([x["fyEnd"]], [fy], None, {f: [x["fy"][j]] for j, f in enumerate(p.PAIR)}),
    }
    for f in q["values"].keys() - set(p.PAIR):
        q["values"][f][target] = q["values"][f][-1] = x["peerReported"].get(f, 1)
    return d


def from_rows(cik, rows):
    result = {"cik": cik, "facts": {"us-gaap": {}}}
    for date, form, acc, start, end, values in rows:
        for field, v in values.items():
            concept = p.TAGS[field][0]
            unit = "USD/shares" if field in p.EPS else "shares" if field == "dilutedShares" else "USD"
            result["facts"]["us-gaap"].setdefault(concept, {"units": {}})["units"].setdefault(unit, []).append(
                {"start": start, "end": end, "val": v, "form": form, "filed": date, "accn": acc}
            )
    return result


def issuer(symbol, cik, ends, starts, amounts, old, quarter_filings, nine, annual=None):
    y = int(ends[0][:4])
    rows = []
    stored = [dict(r) for r in amounts]
    for i, (filed, acc) in enumerate(quarter_filings):
        rows.append((filed, "10-Q", acc, starts[i], ends[i], amounts[i]))
        if i == 2:
            rows.append((filed, "10-Q", acc, starts[0], ends[2], nine))
    for i, replacement in old.items():
        stored[i].update(replacement)
    fields = {f: [v.get(f) for v in stored] for f in set().union(*stored)}
    obj = {
        "symbol": symbol,
        "currency": "USD",
        "market": "US",
        "quarterly": sec(ends, [y] * len(ends), list(range(1, len(ends) + 1)), fields),
        "annual": sec([], [], None, {}),
        "split": {"events": [], "adjusted": False},
    }
    if annual:
        b, filed, acc, year = annual
        obj["annual"] = sec([b], [y], None, {f: [v] for f, v in year.items()})
        rows.append((filed, "10-K", acc, starts[0], b, year))
    return obj, rows


def lscc():
    q1 = {"revenue": 115716000, "netIncome": 18813000, "epsDiluted": 0.13, "grossProfit": 70586000}
    q2 = {"revenue": 125905000, "netIncome": 21838000, "epsDiluted": 0.15, "grossProfit": 77184000}
    q3 = {"revenue": 131911000, "netIncome": 26739000, "epsDiluted": 0.19, "grossProfit": 82825000}
    nine = {f: sum(r[f] for r in [q1, q2, q3]) for f in p.PAIR + ("grossProfit",)}
    obj, rows = issuer(
        "LSCC",
        855658,
        ["2021-04-03", "2021-07-03", "2021-10-02"],
        ["2021-01-03", "2021-04-04", "2021-07-04"],
        [q1, q2, q3],
        {1: q3},
        [
            ("2021-05-06", "0001437749-21-011112"),
            ("2021-08-04", "0001437749-21-018525"),
            ("2021-11-03", "0001437749-21-025092"),
        ],
        nine,
    )
    rows.extend(
        [
            ("2022-11-01", "10-Q", "0001437749-22-025369", "2021-04-04", "2021-07-03", q3),
            (
                "2022-11-01",
                "10-Q",
                "0001437749-22-025369",
                "2022-07-03",
                "2022-10-01",
                {"revenue": 172512000, "netIncome": 46471000},
            ),
        ]
    )
    return obj, rows


def go(d, cik, rows=None, book=BOOK, shared=False):
    return p.review(d, str(cik), from_rows(cik, rows or []), book, TODAY, shared_cik=shared)


class DuplicatePeriodTests(unittest.TestCase):
    def test_same_filing_period_type_threshold_and_issuer_scope(self):
        d, rows = lscc()
        q = d["quarterly"]
        self.assertEqual(list(p.groups(d)), [("quarterly", [1, 2])])
        q["end"][2] = q["end"][1]
        self.assertEqual(list(p.groups(d)), [])
        q["end"][2] = "2021-10-02"
        q["values"]["revenue"] = [0, 100000, 100000]
        self.assertEqual(list(p.groups(d)), [])
        q["values"]["revenue"] = [0, -100001, -100001]
        self.assertEqual(list(p.groups(d)), [("quarterly", [1, 2])])
        d["market"] = "TW"
        self.assertEqual(list(p.groups(d)), [])
        d["market"] = "US"
        q["values"]["netIncome"][2] = None
        self.assertEqual(list(p.groups(d)), [])

    def test_tsem_parent_nine_month_bridge_not_consolidated_or_derived_eps(self):
        d = table_doc("TSEM", 928876)
        d["foreignReporter"] = True
        d["adrRatio"] = {"epsFactor": 1, "basis": "ADR"}
        q = d["quarterly"]["values"]
        q["epsDiluted"][2] = q["epsDiluted"][-1] = 0.79
        q["operatingCashFlow"][2] = 139423000
        q["capex"][2] = 103490000
        ev, c = go(d, 928876)
        self.assertTrue(c)
        self.assertEqual((q["revenue"][2], q["netIncome"][2], q["epsDiluted"][2]), (395667000, 53645000, 0.47))
        self.assertNotEqual(q["netIncome"][2], 53446000)
        self.assertEqual((q["operatingCashFlow"][2], q["capex"][2]), (139423000, 103490000))
        old = copy.deepcopy(d)
        go(d, 928876)
        self.assertEqual(d, old)
        r = next(r for r in d["quality"]["revisions"] if r["field"] == "netIncome")
        self.assertEqual(r["accn"], "0001178913-25-003706")
        self.assertIn("annualUrl", r["proof"])

    def test_glng_only_original_peer_reconciles_with_nine_and_fy(self):
        d = table_doc("GLNG", 1207179)
        q = d["quarterly"]["values"]
        q["revenue"][2] = q["netIncome"][2] = None  # Q3 exists in the 6-K; never add this unrelated missing row.
        q["operatingCashFlow"][0] = 100577000
        q["operatingCashFlow"][1] = q["operatingCashFlow"][-1] = 73079000
        q["epsDiluted"] = [0.08, 0.817, None, 0.1022, 0.77]  # H1 EPS .23 is not June quarter EPS
        go(d, 1207179)
        self.assertEqual(
            (q["revenue"][1], q["netIncome"][1], q["operatingCashFlow"][1]), (75673000, 15639000, 91322000)
        )
        self.assertEqual((q["revenue"][-1], q["netIncome"][-1]), (137554000, 83578000))
        self.assertEqual((q["revenue"][2], q["epsDiluted"][1]), (None, 0.817))

    def test_pre_incompatible_revenue_bases_preserved_agreeing_parent_and_eps_only(self):
        d = table_doc("PRE", 1876431)
        q = d["quarterly"]["values"]
        q["revenue"][1] = 11964000
        q["epsDiluted"][2] = q["epsDiluted"][-1] = -0.52
        ev, changed = go(d, 1876431, shared=True)
        self.assertTrue(changed)
        self.assertEqual((q["revenue"][2], q["netIncome"][2], q["epsDiluted"][2]), (46488000, -7408000, -0.53))
        self.assertIn("19,567,000", ev[0]["fields"]["revenue"]["reason"])
        job.unresolved(d, ev)
        self.assertTrue(any(r["field"] == "revenue" for r in d["quality"]["duplicatePeriodReview"]))

    def test_nvt_first_own_annual_quarter_table_predecessor_not_next_fy(self):
        d = table_doc("NVT", 1720635)
        q = d["quarterly"]["values"]
        q["epsBasic"][3] = q["epsBasic"][-1] = 0.38
        q["operatingIncome"][3] = 59400000
        d["secQ4EpsFacts"] = {"2017-12-31": {"epsBasic": {"value": 0.38, "accession": "0001720635-20-000009"}}}
        go(d, 1720635)
        self.assertEqual((q["revenue"][3], q["netIncome"][3], q["epsBasic"][3]), (541900000, 156000000, 0.87))
        self.assertEqual(q["grossProfit"][3], 213400000)
        self.assertEqual(q["operatingIncome"][3], 59400000)
        self.assertNotIn("2017-12-31", d["secQ4EpsFacts"])
        self.assertTrue(
            any(
                r.get("supersededSecQ4Fact", {}).get("accession") == "0001720635-20-000009"
                for r in d["quality"]["revisions"]
            )
        )

    def test_lscc_current_q2_10q_beats_later_mislabeled_q3_with_nine_month_sum(self):
        d, rows = lscc()
        ev, changed = go(d, 855658, rows)
        self.assertTrue(changed)
        vals = d["quarterly"]["values"]
        self.assertEqual(
            (vals["revenue"][1], vals["netIncome"][1], vals["epsDiluted"][1]), (125905000, 21838000, 0.15)
        )
        self.assertEqual(vals["grossProfit"][1], 77184000)
        self.assertEqual(vals["revenue"][2], 131911000)
        self.assertEqual(ev[0]["fields"]["revenue"]["proof"]["nineMonths"], 373532000)
        self.assertEqual(ev[0]["fields"]["netIncome"]["proof"]["accn"], "0001437749-21-018525")
        self.assertFalse(go(d, 855658, rows)[1])

    def test_aur_ingr_both_originals_print_same_pair_not_an_error(self):
        for name, cik, year, which, r, n in [
            ("AUR", 1828108, 2025, 1, 1000000, -201000000),
            ("INGR", 1046257, 2026, 0, 1792000000, 142000000),
        ]:
            ends = [f"{year}-03-31", f"{year}-06-30", f"{year}-09-30"]
            starts = [f"{year}-01-01", f"{year}-04-01", f"{year}-07-01"]
            # Only the two named values and the SEC reporting periods matter; the untested other quarter is missing.
            x = {"revenue": r, "netIncome": n}
            vals = [{}, {}, {}]
            vals[which] = x
            vals[2] = x
            d, rows = issuer(
                name,
                cik,
                ends,
                starts,
                vals,
                {},
                [
                    (f"{year}-05-10", "0000000001-25-000001"),
                    (f"{year}-08-10", "0000000001-25-000002"),
                    (f"{year}-11-10", "0000000001-25-000003"),
                ],
                {},
            )
            old = copy.deepcopy(d)
            ev, c = go(d, cik, rows)
            self.assertFalse(c)
            self.assertEqual(d, old)
            self.assertEqual([e["status"] for e in ev], ["original-supports-stored-pair"] * 2)

    def test_blnd_uses_restated_nine_months_in_own_10k_and_preserves_eps(self):
        cif = 1855747
        k = "0001855747-26-000016"
        kday = "2026-03-16"
        q1 = {"revenue": 26845000, "netIncome": -9517000}
        q2 = {"revenue": 31629000, "netIncome": -6847000}
        q3 = {"revenue": 32695000, "netIncome": 12096000}
        nine = {"revenue": 91169000, "netIncome": -4268000}
        full = {"revenue": 123585000, "netIncome": -6801000}
        starts = ["2025-01-01", "2025-04-01", "2025-07-01"]
        ends = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]
        d = {
            "symbol": "BLND",
            "market": "US",
            "currency": "USD",
            "quarterly": sec(
                ends,
                [2025] * 4,
                [1, 2, 3, 4],
                {
                    **{f: [r[f] for r in [q1, q2, q3, q2]] for f in p.PAIR},
                    "epsDiluted": [-0.06, -0.04, 0.02, -0.02],
                },
            ),
            "annual": sec([ends[-1]], [2025], None, {f: [v] for f, v in full.items()}),
        }
        rows = [(kday, "10-K", k, s, b, v) for s, b, v in zip(starts, ends[:3], [q1, q2, q3], strict=True)]
        rows += [
            (kday, "10-K", k, starts[0], ends[2], nine),
            (kday, "10-K", k, starts[0], ends[3], full),
            (
                "2025-11-06",
                "10-Q",
                "0001855747-25-000092",
                starts[0],
                ends[2],
                {"revenue": 91153000, "netIncome": -3343000},
            ),
            ("2026-08-06", "10-Q", "0001855747-26-000057", "2025-10-01", ends[3], q2),
            (
                "2026-08-06",
                "10-Q",
                "0001855747-26-000057",
                "2026-04-01",
                "2026-06-30",
                {"revenue": 33837000, "netIncome": -1483000},
            ),
        ]
        original = copy.deepcopy(d)
        ev, c = go(d, cif, rows)
        self.assertTrue(c)
        vals = d["quarterly"]["values"]
        self.assertEqual([vals[f][-1] for f in p.PAIR + ("epsDiluted",)], [32416000, -2533000, -0.02])
        self.assertEqual(ev[-1]["fields"]["revenue"]["proof"]["anchorAccn"], k)
        # Without the same-version nine months, NEVER subtract the original Q3 from this annual.
        no9 = [r for r in rows if r[-1] != nine]
        go(original, cif, no9)
        self.assertEqual(original["quarterly"]["values"]["revenue"][-1], 31629000)

    def test_gaps_ambiguity_later_comparative_currency_and_splits_fail_closed(self):
        d, rows = lscc()
        val = d["quarterly"]["values"]
        original = copy.deepcopy(val)
        data = from_rows(855658, rows)
        p.review(d, "999", data, [], TODAY)
        self.assertEqual(val, original)
        d["currency"] = "CAD"
        go(d, 855658, rows)
        self.assertEqual(val, original)
        d["currency"] = "USD"
        no9 = [r for r in rows if not (r[3] == "2021-01-03" and r[4] == "2021-10-02")]
        go(d, 855658, no9)
        self.assertEqual(val, original)
        rows2 = rows + [(rows[1][0], "10-Q/A", "0001437749-21-019999", *rows[1][3:])]
        go(d, 855658, rows2)
        self.assertEqual(val, original)
        # Paper ownership of the old pair must be proved independently.
        nop = [r for r in rows if not (r[4] == "2021-10-02" and r[3] == "2021-07-04")]
        go(d, 855658, nop)
        self.assertEqual(val, original)
        d["split"] = {"adjusted": True, "events": [{"date": "2022-05-01"}]}
        go(d, 855658, rows)
        self.assertEqual(val["epsDiluted"][1], 0.19)
        self.assertEqual(val["netIncome"][1], 21838000)

    def test_unproven_peer_field_and_instant_and_unverified_share_class_untouched(self):
        d, rows = lscc()
        # Two equal stored gross margins do not prove the donor filing printed this number.
        s = d["quarterly"]["values"]
        s["grossProfit"][1] = s["grossProfit"][2] = 80000000
        s["totalAssets"] = [100000000, 200000000, 200000000]
        ev, changed = go(d, 855658, rows, shared=True)
        self.assertTrue(changed)
        self.assertEqual(s["epsDiluted"][1], 0.19)
        self.assertEqual(s["grossProfit"][1], 80000000)
        self.assertEqual(s["totalAssets"], [100000000, 200000000, 200000000])
        self.assertEqual(ev[0]["fields"]["grossProfit"]["reason"], "peer-field-source-not-proven")
        self.assertEqual(ev[0]["fields"]["epsDiluted"]["reason"], "share-basis-not-proven")

    def test_an_income_comparative_is_not_the_current_filing_when_balance_date_is_later(self):
        d, rows = lscc()
        data = from_rows(855658, rows)
        data["facts"]["us-gaap"]["Assets"] = {
            "units": {
                "USD": [
                    {
                        "end": "2021-07-17",
                        "val": 100000000,
                        "accn": "0001437749-21-018525",
                        "filed": "2021-08-04",
                        "form": "10-Q",
                    }
                ]
            }
        }
        before = copy.deepcopy(d["quarterly"]["values"])
        p.review(d, "855658", data, [], TODAY)
        self.assertEqual(d["quarterly"]["values"], before)

    def test_qlys_annual_eps_only_from_printed_year_on_matching_share_basis(self):
        # Printed FY2015/2016 columns in the two original Qualys 10-Ks.
        cik = 1107843
        ends = ["2015-03-31", "2015-06-30", "2015-09-30", "2015-12-31"]
        starts = ["2015-01-01", "2015-04-01", "2015-07-01", "2015-10-01"]
        accs = ["0001107843-15-000009", "0001107843-15-000012", "0001107843-15-000017", "0001107843-16-000022"]
        releases = ["2015-05-08", "2015-08-07", "2015-11-06", "2016-02-26"]
        values = {
            "revenue": [37493000, 39877000, 42469000, 44445000],
            "netIncome": [3002000, 3316000, 4123000, 5424000],
        }
        target = {
            "revenue": 164284000,
            "netIncome": 15865000,
            "epsBasic": 0.47,
            "epsDiluted": 0.42,
            "dilutedShares": 38184000,
        }
        donor = {
            "revenue": 197925000,
            "netIncome": 19224000,
            "epsBasic": 0.55,
            "epsDiluted": 0.50,
            "dilutedShares": 38369000,
        }
        filings = [
            (
                releases[i],
                "10-K" if i == 3 else "10-Q",
                accs[i],
                starts[i],
                ends[i],
                {f: v[i] for f, v in values.items()},
            )
            for i in range(4)
        ]
        filings += [
            (releases[-1], "10-K", accs[-1], starts[0], ends[-1], target),
            ("2017-02-24", "10-K", "0001107843-17-000003", "2016-01-01", "2016-12-31", donor),
        ]
        d = {
            "symbol": "QLYS",
            "market": "US",
            "currency": "USD",
            "split": {"adjusted": False, "events": []},
            "annual": sec([ends[-1], "2016-12-31"], [2015, 2016], None, {f: [v, v] for f, v in donor.items()}),
            "quarterly": sec(ends, [2015] * 4, [1, 2, 3, 4], values),
        }
        old = copy.deepcopy(d)
        go(d, cik, filings)
        self.assertEqual({f: v[0] for f, v in d["annual"]["values"].items()}, target)
        self.assertEqual(
            [x["proof"]["method"] for x in d["quality"]["revisions"] if x["field"] == "epsDiluted"],
            ["printed-full-year"],
        )
        self.assertFalse(go(d, cik, filings)[1])
        noeps = copy.deepcopy(old)
        without = [
            (*r[:-1], {k: v for k, v in r[-1].items() if k != "epsDiluted"}) if r[2] == accs[-1] else r
            for r in filings
        ]
        go(noeps, cik, without)
        self.assertEqual(noeps["annual"]["values"]["epsDiluted"], [0.50, 0.50])
        old["split"]["events"] = [{"date": "2017-07-10"}]
        go(old, cik, filings)
        self.assertEqual(old["annual"]["values"]["epsBasic"], [0.55, 0.55])
        self.assertEqual(old["annual"]["values"]["dilutedShares"], [38369000, 38369000])

    def test_fourth_quarter_of_a_corrected_year_follows_only_its_own_printed_figure(self):
        # Central Garden & Pet, fiscal 2016: Q1-Q3 held the next year's figures, Q4 was the year less those.
        quarters = [
            {"revenue": 359812000, "netIncome": -8602000},
            {"revenue": 541249000, "netIncome": 32697000},
            {"revenue": 514544000, "netIncome": 26030000},
            {"revenue": 413412000, "netIncome": -5611000, "epsDiluted": -0.12},
        ]
        ends = ["2015-12-26", "2016-03-26", "2016-06-25", "2016-09-24"]
        starts = ["2015-09-27", "2015-12-27", "2016-03-27", "2016-06-26"]
        nine = {f: sum(r[f] for r in quarters[:3]) for f in p.PAIR}
        year = {"revenue": 1829017000, "netIncome": 44514000}
        filings = [
            ("2016-02-04", "0000887733-16-000001"),
            ("2016-05-05", "0000887733-16-000002"),
            ("2016-08-03", "0000887733-16-000003"),
        ]

        def case(**last):
            d, rows = issuer(
                "CENT", 887733, ends, starts, quarters, {3: {"revenue": 265003000, "epsDiluted": -0.4}}, filings, nine,
                (ends[3], "2016-12-02", "0000887733-16-000004", year),
            )
            printed = {**quarters[3], **last}
            rows.append(("2016-12-02", "10-K", "0000887733-16-000004", starts[3], ends[3], printed))
            d["quality"] = {
                "revisions": [
                    {"kind": p.KIND, "period": "quarterly", "end": ends[0], "field": f, "old": 1, "new": quarters[0][f],
                     "currency": "USD"}
                    for f in p.PAIR
                ]
            }
            return d, p.Facts(d, "887733", from_rows(887733, rows))

        d, facts = case()
        untouched = copy.deepcopy(d)
        events = p.closing_quarters(d, facts, "887733", False, TODAY)
        self.assertEqual({f: v["new"] for f, v in events[0]["fields"].items()}, {"revenue": 413412000, "epsDiluted": -0.12})
        self.assertEqual(d["quarterly"]["values"]["revenue"][3], 413412000)
        self.assertEqual(sum(d["quarterly"]["values"]["revenue"]), year["revenue"])
        self.assertEqual(p.closing_quarters(d, facts, "887733", False, TODAY), [])
        # A later import that brings the refuted figure back is undone without the archive.
        d["quarterly"]["values"]["revenue"][3] = 265003000
        self.assertTrue(p.restore(d))
        self.assertEqual(d["quarterly"]["values"]["revenue"][3], 413412000)

        # The printed quarter is not the year less nine months: neither the amount nor the EPS on its basis moves.
        d, facts = case(revenue=413000000)
        self.assertEqual(p.closing_quarters(d, facts, "887733", False, TODAY), [])
        # Nothing of this year was corrected, or the first quarters changed again since.
        for change in ("none", "later"):
            d, facts = case()
            if change == "none":
                d["quality"]["revisions"] = []
            else:
                d["quarterly"]["values"]["revenue"][0] += 1000
                d["quarterly"]["values"]["netIncome"][0] += 1000
            self.assertEqual(p.closing_quarters(d, facts, "887733", False, TODAY), [], change)
        # Another share class: amounts only. A figure an earlier review refuted never comes back.
        d, facts = case()
        self.assertEqual(set(p.closing_quarters(d, facts, "887733", True, TODAY)[0]["fields"]), {"revenue"})
        d = untouched
        d["quality"]["revisions"].append(
            {"kind": "sec-quarter", "period": "quarterly", "end": ends[3], "field": "revenue", "old": 413412000,
             "new": 265003000}
        )
        self.assertEqual(p.closing_quarters(d, facts, "887733", False, TODAY), [])

    def test_missing_archive_cli_preserves_prior_and_does_not_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            with patch.object(
                sys,
                "argv",
                ["review_duplicate_periods", "--dir", str(base), "--archive", str(base / "absent"), "--apply"],
            ):
                job.main()

    def test_post_refresh_only_exact_proven_old_restored_even_without_bulk(self):
        d, rows = lscc()
        go(d, 855658, rows)
        published = copy.deepcopy(d)
        v = d["quarterly"]["values"]
        d["quality"] = {}
        v["revenue"][1] = 131911000
        v["netIncome"][1] = 22000000
        p.restore(d, published)
        self.assertEqual((v["revenue"][1], v["netIncome"][1]), (125905000, 22000000))
        self.assertTrue(d["quality"]["revisions"])
        self.assertFalse(p.restore(d, published))
        y = copy.deepcopy(published)
        y["currency"] = "TWD"
        y["quality"] = {}
        y["quarterly"]["values"]["revenue"][1] = 131911000
        self.assertFalse(p.restore(y, published))

    def test_entrypoint_local_archive_idempotent_unknowns_untouched(self):
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            source = base / "input"
            source.mkdir()
            zpath = base / "companyfacts.zip"
            d, rows = lscc()
            path = source / "LSCC.json"
            path.write_text(json.dumps(d))
            other = copy.deepcopy(d)
            other["symbol"] = "TW"
            other["market"] = "TW"
            tw = source / "TW.json"
            tw.write_text(json.dumps(other))
            before = tw.read_bytes()
            with ZipFile(zpath, "w") as z:
                z.writestr("CIK0000855658.json", json.dumps(from_rows(855658, rows)))
            z = FactsArchive(zpath)
            try:
                audit = io.StringIO()
                mapping = {"LSCC": "0000855658"}
                out = job.run(source, z, mapping, audit, True)
                self.assertEqual(out["groups"], {"quarterly": 1})
                self.assertGreater(out["correctedCells"], 0)
                p1 = path.read_bytes()
                self.assertIn('"peerSource"', audit.getvalue())
                self.assertEqual(tw.read_bytes(), before)
                self.assertEqual(job.run(source, z, mapping, None, True)["correctedCells"], 0)
                self.assertEqual(path.read_bytes(), p1)
                prev = job.snapshot(source)
                path.write_text(json.dumps(d))
                job.run(source, None, {}, None, True, previous=prev)
                self.assertEqual(json.loads(path.read_bytes())["quarterly"]["values"]["netIncome"][1], 21838000)
            finally:
                z.members.close()


if __name__ == "__main__":
    unittest.main()
