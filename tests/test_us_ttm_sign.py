"""Evidence arbitration for the snapshot consumed by the charts and the stock lists."""
import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import _test_paths  # noqa: F401
from build_valuation_us import reconcile_retained_ttm, reconcile_ttm_signs
from us_ttm_evidence import prior_window_matches, quarters, sign_evidence

OBSERVED = "2026-12-26"
ENDS = ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


def fixture(symbol="TEST", eps=(-.26, -.61, -.57, -.56), ends=ENDS):
    return {
        "symbol": symbol, "market": "US", "currency": "USD",
        "quarterly": {
            "end": list(ends), "src": ["sec"] * 4, "fy": [2025, 2026, 2026, 2026], "fq": [4, 1, 2, 3],
            "values": {"epsDiluted": list(eps), "dilutedShares": [155647000, 159639000, 161784000, 168371000]},
        },
        "split": {"events": [], "adjusted": False},
        "quality": {"issues": []},
    }


class SignEvidenceTests(unittest.TestCase):
    def test_three_actual_windows_suppress_the_yahoo_positive_pe_without_unproven_loss(self):
        # Minimal receipts from main on Dec 26. FLY's latest EPS is marked Yahoo;
        # HLIT and RDZN each include a Q4 derived by subtraction (grade Y).
        fly = fixture("FLY")
        fly["quarterly"]["src"][-1] = "yahoo"
        hlit = fixture("HLIT", (-.48, .07, -.02, .13),
                       ["2025-12-31", "2026-04-03", "2026-07-03", "2026-10-02"])
        hlit["quarterly"]["values"]["dilutedShares"] = [None, 110617000, 109682000, 110259000]
        hlit["quarterly"]["epsQuality"] = [{"epsDiluted": "Y"}, None, None, None]
        rdzn = fixture("RDZN", (-.12, -.09, -.12, -.05))
        rdzn["quarterly"].update(fy=[2026, 2026, 2027, 2027], fq=[3, 4, 1, 2],
                                 epsQuality=[None, {"epsDiluted": "Y"}, None, None])
        rdzn["quarterly"]["values"]["dilutedShares"] = [78786713, None, 82718614, 84911075]
        for doc, vendor in ((fly, .69), (hlit, .41), (rdzn, .20)):
            with self.subTest(symbol=doc["symbol"]):
                eps, receipt = sign_evidence(doc, vendor, OBSERVED)
                self.assertIsNone(eps)
                self.assertEqual((receipt["status"], receipt["reason"], receipt["yahooEps"]),
                                 ("unavailable", "source-quality", vendor))

    def test_only_verified_reported_signs_can_replace_the_vendor_eps(self):
        eps, receipt = sign_evidence(fixture(), .69, OBSERVED)
        self.assertEqual(eps, -2.0)
        self.assertEqual(receipt, {"status": "verified", "reason": "opposite-sign",
                                   "periodEnd": ENDS[-1], "yahooEps": .69})
        # A genuine positive TTM remains positive. No changes for a size-only difference.
        positive = fixture(eps=(9, 1, 3, 2))
        self.assertIsNone(sign_evidence(positive, 1.3, OBSERVED))
        self.assertEqual(sign_evidence(positive, -.2, OBSERVED)[0], 15)
        self.assertIsNone(sign_evidence(fixture(), -.1, OBSERVED))

    def test_current_and_prior_windows_are_not_mixed_when_vendor_lags(self):
        pd = fixture("PD", (1.69, .15, .13, .06, .03),
                     ["2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31", "2026-10-31"])
        pd["quarterly"].update(src=["sec"] * 5, fy=[2026, 2026, 2027, 2027, 2027], fq=[3, 4, 1, 2, 3],
                               epsQuality=[None, None, None, None, {"epsDilutedFiled": "2026-12-03"}])
        self.assertTrue(prior_window_matches(2.02, quarters(pd, date.fromisoformat(OBSERVED))))
        self.assertIsNone(sign_evidence(pd, 2.02, OBSERVED))  # Both periods profitable: audit only.
        pd["quarterly"]["values"]["epsDiluted"][-1] = -.9
        self.assertIsNone(sign_evidence(pd, 2.02, "2026-12-02"))  # Filing not public yet.
        self.assertEqual(sign_evidence(pd, 2.02, OBSERVED)[1]["reason"], "older-window")

    def test_split_and_unknown_share_basis_do_not_prove_a_loss(self):
        doc = fixture()
        doc["split"] = {"events": [["2026-09-10", .1]], "adjusted": True, "carried": "2026-09-01"}
        self.assertEqual(sign_evidence(doc, .69, OBSERVED)[1]["reason"], "split-basis")
        self.assertIsNone(sign_evidence(doc, .69, OBSERVED)[0])
        doc["split"]["carried"] = "2026-09-10"
        self.assertEqual(sign_evidence(doc, .69, OBSERVED)[0], -2.0)
        # A share denominator that silently switches units is a separate block.
        doc["quarterly"]["values"]["dilutedShares"][-1] //= 1000
        self.assertEqual(sign_evidence(doc, .69, OBSERVED)[1]["reason"], "share-basis")
        self.assertIsNone(sign_evidence(doc, .69, OBSERVED)[0])

    def test_gaps_stale_and_noncomparable_financials_do_not_establish_conflict(self):
        no_eps = fixture(eps=(-.26, -.61, None, -.56))
        skipped = fixture(ends=["2025-09-30", *ENDS[1:]])
        self.assertIsNone(sign_evidence(no_eps, .69, OBSERVED))
        self.assertIsNone(sign_evidence(skipped, .69, OBSERVED))
        self.assertIsNone(sign_evidence(fixture(), .69, "2027-03-01"))
        self.assertIsNone(sign_evidence(dict(fixture(), currency="CAD"), .69, OBSERVED))
        self.assertIsNone(sign_evidence(dict(fixture(), market="TW"), .69, OBSERVED))

    def test_foreign_and_adr_guards_never_substitute_native_currency_eps(self):
        ratio = {"basis": "ADR", "epsFactor": 5, "pairs": 6}
        us_listed = dict(fixture(), foreignReporter=True, adrRatio=ratio)
        self.assertEqual(sign_evidence(us_listed, .69, OBSERVED)[0], -2.0)  # Already USD per ADR.
        eu = dict(us_listed, currency="EUR")
        value, receipt = sign_evidence(eu, .69, OBSERVED, vendor_adr=True)
        self.assertIsNone(value)  # Four real losses allow a negative sign, not EUR EPS / USD price.
        self.assertEqual(receipt["status"], "verified-loss")
        self.assertIsNone(sign_evidence(eu, -.69, OBSERVED, vendor_adr=True))  # No change when both lose.
        eu["quarterly"]["values"]["epsDiluted"][0] = .1
        self.assertEqual(sign_evidence(eu, .69, OBSERVED, vendor_adr=True)[1]["reason"], "currency-basis")
        self.assertIsNone(sign_evidence(dict(eu, adrRatio=None), .69, OBSERVED, vendor_adr=True))
        eu["quarterly"]["src"][-1] = "yahoo"
        self.assertEqual(sign_evidence(eu, .69, OBSERVED)[1]["status"], "unavailable")

    def test_missing_grade_a_reported_release_and_filing_date_rules(self):
        doc = fixture()
        doc["quarterly"]["src"][-1] = "yahoo"
        doc["quarterly"]["epsQuality"] = [None] * 3 + [{
            "epsDilutedSource": "SEC 8-K EX-99.1", "epsDiluted": "A", "epsDilutedFiled": "2026-11-01",
        }]
        self.assertEqual(sign_evidence(doc, .5, OBSERVED)[0], -2.0)
        doc["quarterly"]["epsQuality"][-1]["epsDiluted"] = "C"
        self.assertIsNone(sign_evidence(doc, .5, OBSERVED)[0])

    def test_fresh_and_retained_snapshots_publish_one_decision_without_writing_financials(self):
        row = {"epsTtm": .69, "epsAnnual": 4, "asOf": OBSERVED}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            financials = path / "TEST.json"
            document = fixture()
            document["quarterly"]["src"][-1] = "yahoo"
            reported = json.dumps(document)
            financials.write_text(reported)
            items = {"TEST": row.copy(), "ADR": dict(row, method="net income / ADR count")}
            self.assertEqual(reconcile_ttm_signs(items, directory, OBSERVED), ["TEST"])
            self.assertIsNone(items["TEST"]["epsTtm"])
            self.assertEqual(items["TEST"]["epsAnnual"], row["epsAnnual"])
            self.assertEqual(items["ADR"]["epsTtm"], row["epsTtm"])
            prior = {"version": 1, "market": "US", "generatedAt": "2026-12-26T00:00:00Z",
                     "items": {"TEST": row.copy()}}
            output = path / "us.json"
            output.write_text(json.dumps(prior))
            with patch.dict("os.environ", ATLAS_VALUATION_OUT_DIR=directory, ATLAS_FINANCIALS_DIR=directory), \
                    patch("build_valuation_us.datetime") as clock:
                clock.now.return_value.date.return_value.isoformat.return_value = OBSERVED
                reconcile_retained_ttm()
                first = output.read_bytes()
                reconcile_retained_ttm()
            self.assertEqual(first, output.read_bytes())
            after = json.loads(first)
            self.assertEqual(after["items"]["TEST"], items["TEST"])
            self.assertEqual(after["generatedAt"], prior["generatedAt"])
            self.assertEqual(financials.read_text(), reported)
            expected = copy.deepcopy(items)
            self.assertEqual(reconcile_ttm_signs(items, directory, OBSERVED), [])
            self.assertEqual(items, expected)
