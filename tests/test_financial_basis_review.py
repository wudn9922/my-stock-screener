"""Reviews compare scope first and never alter as-filed facts."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
from financial_basis_review import comparison_section, diagnostics, update_index
import build_growth

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


def inputs(key, market, earnings, profit, revenue, shares=10):
    return {"symbol": key, "market": market, "annual": {
        "end": ["2024-12-31"], "fy": [2024], "src": ["sec" if market == "US" else "finmind"],
        "values": {"epsDiluted": [earnings], "netIncome": [profit], "revenue": [revenue], "dilutedShares": [shares]},
    }, "quarterly": {"end": [], "values": {}}}


class BasisReviewTests(unittest.TestCase):
    def test_unverified_positive_eps_and_negative_revenue_do_not_drive_comparison(self):
        us = inputs("AZI", "US", 157.92, -11106000, 124737000, 205584)
        tw = inputs("6901.TW", "TW", None, -1200, -1000)
        before = deepcopy([us, tw])
        self.assertEqual(comparison_section(us["annual"])["values"]["epsDiluted"], [None])
        self.assertEqual(comparison_section(tw["annual"])["values"]["revenue"], [None])
        self.assertEqual([us, tw], before)

    def test_as_filed_common_basis_and_twofold_spread_review_do_not_change_eps(self):
        apg = inputs("APG", "US", -.56, 250000000, 7018000000, 401513646)
        counter = inputs("SMALL", "US", .2, 60, 500, 10)  # expected consolidated 6.0, reported 0.2
        proved = inputs("BASIS", "US", 1.0, -30, 300)
        proved["annual"]["epsFiling"] = [{"accession": "0000000001-26-000024", "end": "2024-12-31",
                                          "concept": "EarningsPerShareDiluted",
                                          "basis": "NetIncomeLossAvailableToCommonStockholdersDiluted"}]
        docs = [apg, counter, proved]
        for doc in docs:
            self.assertIs(comparison_section(doc["annual"]), doc["annual"])
        result = diagnostics([(doc["symbol"], doc) for doc in docs], NOW)
        self.assertEqual(result["counts"]["annual"]["signMismatch"], 2)
        self.assertEqual(result["counts"]["annual"]["epsRatioReview"], 1)
        self.assertEqual(result["counts"]["annual"]["heldForComparison"], 0)
        self.assertEqual(next(r[0] for r in result["review"] if r[4] == "epsRatioReview"), "SMALL")

    def test_comparison_does_not_reintroduce_held_positive_eps_through_same_date_frames(self):
        doc = inputs("AZI", "US", 1, -40, 300)
        extra = {"AZI": [(None, None, {"end": "2024-12-31", "eps": [20], "rev": [10], "mask": 0, "src": "frames"})]}
        result = build_growth.build_document([("AZI", doc)], NOW, extra)
        self.assertEqual(result["rows"][0][result["fields"].index("epsY")], [None])
        self.assertEqual(result["rows"][0][result["fields"].index("revY")], [10])

    def test_review_installs_in_existing_index_without_touching_statements(self):
        doc = inputs("6901.TW", "TW", None, -100, -20)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "index.json").write_text('{"version":1,"items":{},"usSecMarketRotation":{"status":"checked"}}')
            stmt = root / "6901.TW.json"
            stmt.write_text(json.dumps(doc))
            before = stmt.read_bytes()
            result = update_index(root, NOW)
            self.assertEqual(result["annual"]["negativeRevenue"], 1)
            index = json.loads((root / "index.json").read_text())
            self.assertEqual(index["financialBasisDiagnostics"]["review"][0][:5],
                             ["6901.TW", "TW", "annual", "2024-12-31", "negativeRevenue"])
            self.assertEqual(index["usSecMarketRotation"], {"status": "checked"})
            self.assertEqual(stmt.read_bytes(), before)
