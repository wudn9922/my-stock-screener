"""Losses per share filed without their minus sign: eps_sign.py and its use in sec_parse.py. Offline; the figures are the
published ones of the named companies."""
import copy
import unittest

import _test_paths  # noqa: F401
import eps_sign
import filed_eps_sign as verified
import seed_financials_sec as sec
from sec_seed_fixtures import SHARES_CONCEPT, by_end, mini, quarters, year

NAMES = ("epsDiluted", "epsBasic", "netIncome", "dilutedShares", "pretaxIncome")


def section(rows, quarterly=False):
    """rows: (end, EPS diluted, EPS basic, net income, diluted shares, pretax income)."""
    result = {"end": [r[0] for r in rows], "values": {name: [r[i + 1] for r in rows] for i, name in enumerate(NAMES)}}
    if quarterly:
        result["derived"] = [1] * len(rows)
    return result


def document(annual, quarterly=(), market="US"):
    return {"symbol": "X", "market": market, "annual": section(annual), "quarterly": section(quarterly, True),
            "quality": {"issues": [], "revisions": []}}


TMC = document([("2025-12-31", 0.83, 0.83, -319_844_000, 384_512_470, -319_700_000)],
               [("2026-03-31", 0.05, 0.05, -20_599_000, 425_770_033, -20_555_000),
                ("2026-06-30", 0.14, 0.14, -60_123_000, 433_243_064, -60_007_000)])


class StoredFileTests(unittest.TestCase):
    def test_a_loss_filed_as_a_positive_number_gets_its_sign_back(self):
        original = copy.deepcopy(TMC)
        fixed = eps_sign.repair_document(TMC, "2026-12-22")
        for kind, expected in (("annual", [-0.83]), ("quarterly", [-0.05, -0.14])):
            self.assertEqual(fixed[kind]["values"]["epsDiluted"], expected)
            self.assertEqual(fixed[kind]["values"]["epsBasic"], expected)
        self.assertEqual(TMC, original)
        self.assertEqual(fixed["quality"]["revisions"][0], {
            "kind": "sign-corrected", "period": "annual", "end": "2025-12-31", "field": "epsDiluted",
            "old": 0.83, "new": -0.83, "seen": "2026-12-22"})
        self.assertEqual(len(fixed["quality"]["revisions"]), 3)
        self.assertIsNone(eps_sign.repair_document(fixed, "2026-12-23"))

    def test_anything_unproven_stays_as_filed(self):
        for reason, row in (
                ("pretax profit (LGND 2016Q4)", ("2016-12-31", 0.15, 0.15, -3_125_000, 20_900_000, 7_229_000)),
                ("another size: preferred or minority interest", ("2025-12-31", 0.50, 0.50, -10e6, 100e6, -10e6)),
                ("no share count", ("2025-12-31", 0.10, 0.10, -10e6, None, -10e6)),
                ("no net income", ("2025-12-31", 0.10, 0.10, None, 100e6, -10e6)),
                ("diluted loss next to a profit (DKNG 2025)", ("2025-12-31", -0.01, 0.01, 3.7e6, 500e6, 5e6)),
                ("a loss with its sign", ("2025-12-31", -0.10, -0.10, -10e6, 100e6, -10e6))):
            with self.subTest(reason):
                self.assertIsNone(eps_sign.repair_document(document([row]), "2026-12-22"))
        self.assertIsNone(eps_sign.repair_document({**TMC, "market": "TW"}, "2026-12-22"))

    # CELZ 2024: Q1 was filed as +0.73, so Q4 = -3.71 - (0.73 - 1.11 - 0.75) came out as -2.58.
    CELZ = document([("2024-12-31", -3.71, -3.71, -5_493_481, 1_480_000, -5_493_481)],
                    [("2024-03-31", 0.73, 0.73, -1_041_544, 1_421_439, -1_041_544),
                     ("2024-06-30", -1.11, -1.11, -1_557_728, 1_405_208, -1_557_728),
                     ("2024-09-30", -0.75, -0.75, -1_040_135, 1_392_284, -1_040_135),
                     ("2024-12-31", -2.58, -2.58, -1_854_074, None, -1_854_074)])

    def test_a_fourth_quarter_derived_from_it_is_computed_again(self):
        fixed = eps_sign.repair_document(self.CELZ, "2026-12-22")
        self.assertEqual(fixed["quarterly"]["values"]["epsDiluted"], [-0.73, -1.11, -0.75, -1.12])

    def test_a_reported_or_still_unproven_year_keeps_its_fourth_quarter(self):
        reported = {**self.CELZ, "quarterly": {**self.CELZ["quarterly"], "epsFiling": [None, None, None, {"form": "8-K"}]}}
        self.assertEqual(eps_sign.repair_document(reported, "x")["quarterly"]["values"]["epsDiluted"][-1], -2.58)
        # YARW 2020: Q1 +3.79 has no share count to prove its sign, so annual - Q1..Q3 would be wrong too.
        yarw = document([("2020-12-31", 7.88, 7.88, -255_568_000, 32_432_000, -255_568_000)],
                        [("2020-03-31", 3.79, 3.79, -40_233_000, None, -40_233_000),
                         ("2020-06-30", -4.83, -4.83, -167_440_000, 34_663_000, -167_440_000),
                         ("2020-09-30", -0.59, -0.59, -24_714_000, 41_934_000, -24_714_000),
                         ("2020-12-31", 0.55, 0.55, -23_181_000, None, -23_181_000)])
        fixed = eps_sign.repair_document(yarw, "x")
        self.assertEqual(fixed["annual"]["values"]["epsDiluted"], [-7.88])
        self.assertEqual(fixed["quarterly"]["values"]["epsDiluted"], [3.79, -4.83, -0.59, 0.55])


class ParsedPayloadTests(unittest.TestCase):
    def test_a_new_download_does_not_bring_the_wrong_sign_back(self):
        payload = mini({
            "Revenues": [year(2020, 9e6), year(2021, 9e6)],
            "NetIncomeLoss": [year(2020, -8e6), year(2021, -12e6), *quarters(2021, [-3e6, -3e6, -3e6])],
            "EarningsPerShareDiluted": [year(2020, 0.8), year(2021, 1.2), *quarters(2021, [0.3, 0.3, -0.3])],
            SHARES_CONCEPT: [year(2020, 10e6), year(2021, 10e6), *quarters(2021, [10e6, 10e6, 10e6])]})
        payload["facts"]["us-gaap"][SHARES_CONCEPT]["units"] = {
            "shares": payload["facts"]["us-gaap"][SHARES_CONCEPT]["units"]["USD"]}
        # The ingester preserves raw filing signs. Exercise the publisher's same-accession
        # proof gate (including the recorded revision), not the old arithmetic-only heuristic.
        from copy import deepcopy
        gaap = payload["facts"]["us-gaap"]
        gaap[verified.COMMON[0]] = deepcopy(gaap["NetIncomeLoss"])
        for tag in gaap.values():
            for entries in tag["units"].values():
                for r in entries:
                    r["accn"] = "0000000001-22-" + r["end"].replace("-", "")[-6:]
        parsed = sec.extract_periods(payload)
        self.assertEqual(by_end(parsed.annual, "epsDiluted")["2020-12-31"], 0.8)
        stored = {"market":"US","currency":"USD"}
        for name in ("annual","quarterly"):
            rows = getattr(parsed, name)
            stored[name] = {"end":[p["end"] for p in rows],
                            "values":{col:[p["values"].get(col) for p in rows] for col in NAMES}}
        output, _ = verified.inspect(stored, 1, payload, "2026-12-26")
        self.assertTrue(all(r["kind"] == verified.KIND for r in output["quality"]["revisions"]))
        for name in ("annual","quarterly"):
            for i, p in enumerate(getattr(parsed,name)):
                p["values"]["epsDiluted"] = output[name]["values"]["epsDiluted"][i]
        self.assertEqual(by_end(parsed.annual, "epsDiluted"), {"2020-12-31": -0.8, "2021-12-31": -1.2})
        eps = by_end(parsed.quarterly, "epsDiluted")
        self.assertEqual([eps[f"2021-{end}"] for end in ("03-31", "06-30", "09-30")], [-0.3, -0.3, -0.3])
        self.assertIn(eps.get("2021-12-31"), (None, -0.3))


if __name__ == "__main__":
    unittest.main()
