"""Reviews compare scope first and never alter as-filed facts."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
from financial_basis_review import comparison_section, diagnostics, financial_issuers, update_index
import build_growth

NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


def inputs(key, market, earnings, profit, revenue, shares=10):
    return {"symbol": key, "market": market, "annual": {
        "end": ["2024-12-31"], "fy": [2024], "src": ["sec" if market == "US" else "finmind"],
        "values": {"epsDiluted": [earnings], "netIncome": [profit], "revenue": [revenue], "dilutedShares": [shares]},
    }, "quarterly": {"end": [], "values": {}}}


class BasisReviewTests(unittest.TestCase):
    def test_unverified_consolidated_sign_does_not_block_eps_but_nonfinancial_negative_revenue_does(self):
        us = inputs("AZI", "US", 157.92, -11106000, 124737000, 205584)
        tw = inputs("6901.TW", "TW", None, -1200, -1000)
        before = deepcopy([us, tw])
        self.assertEqual(comparison_section(us["annual"])["values"]["epsDiluted"], [157.92])
        review = diagnostics([("AZI", us)], NOW)["review"]
        self.assertIn(["AZI", "US", "annual", "2024-12-31", "signMismatch", "epsDiluted",
                       157.92, -11106000, False], review)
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
        doc["annual"]["values"]["netIncomeAttributableToParent"] = [-40]
        doc["annual"]["fieldSrc"] = [{"netIncomeAttributableToParent": "sec"}]
        extra = {"AZI": [(None, None, {"end": "2024-12-31", "eps": [20], "rev": [10], "mask": 0, "src": "frames"})]}
        result = build_growth.build_document([("AZI", doc)], NOW, extra)
        self.assertEqual(result["rows"][0][result["fields"].index("epsY")], [None])
        self.assertEqual(result["rows"][0][result["fields"].index("revY")], [10])
        review = diagnostics([("AZI", doc)], NOW)["review"]
        self.assertIn(["AZI", "US", "annual", "2024-12-31", "parentSignMismatch", "epsDiluted",
                       1, -40, True], review)

    def test_akr_consolidated_loss_positive_parent_income_keeps_as_filed_eps_and_annual_yoy(self):
        # Acadia Realty 2018 10-K, consolidated P&L and note 16; amounts in USD.
        # https://www.sec.gov/Archives/edgar/data/899629/000156459019003257/akr-10k_20181231.htm
        doc = inputs("AKR", "US", .38, -15_698_000, 259_681_000)
        block = doc["annual"]
        block.update(end=["2017-12-31", "2018-12-31"], fy=[2017, 2018], src=["sec", "sec"],
                     fieldSrc=[{"netIncomeAttributableToParent": "sec"}] * 2)
        block["values"].update(epsDiluted=[.73, .38], epsBasic=[.73, .38],
                               revenue=[248_552_000, 259_681_000], netIncome=[64_308_000, -15_698_000],
                               netIncomeAttributableToParent=[61_470_000, 31_439_000],
                               dilutedShares=[83_685_471, 82_080_159])
        before = deepcopy(doc)
        self.assertIs(comparison_section(block), block)
        result = build_growth.build_document([("AKR", doc)], datetime(2019, 3, 1, tzinfo=timezone.utc))
        row = dict(zip(result["fields"], result["rows"][0], strict=False))
        self.assertEqual(row["epsY"], [-47.9])
        self.assertEqual(doc, before)

    def test_bsac_flipped_legacy_sign_and_global_concept_label_do_not_hide_eps_or_yoy(self):
        # Atlas snapshot b089f7ad carries negative legacy netIncome, whereas the SEC-filed
        # statement reports +842,467m CLP attributable to shareholders (FY2021).
        # https://www.sec.gov/Archives/edgar/data/1027552/000121390022057661/ea166126ex99-1_bancosan.htm
        doc = inputs("BSAC", "US", 1792.871, -842_467_000_000, 2_263_880_000_000)
        doc.update(foreignReporter=True, currency="CLP",
                   secConcepts={"netIncome": ["ProfitLossAttributableToOwnersOfParent"]})
        block = doc["annual"]
        block.update(end=["2020-12-31", "2021-12-31"], fy=[2020, 2021], src=["sec", "sec"])
        block["values"] = {"epsDiluted": [1165.306, 1792.871], "epsBasic": [1165.306, 1792.871],
                           "netIncome": [-547_614_000_000, -842_467_000_000], "revenue": [None, 2_263_880_000_000]}
        self.assertEqual(comparison_section(block)["values"]["epsDiluted"], [1165.306, 1792.871])
        result = build_growth.build_document([("BSAC", doc)], datetime(2022, 5, 1, tzinfo=timezone.utc))
        row = dict(zip(result["fields"], result["rows"][0], strict=False))
        self.assertEqual(row["epsY"], [53.9])
        audit = diagnostics([("BSAC", doc)], NOW)
        self.assertEqual(audit["counts"]["annual"]["signMismatch"], 2)
        self.assertEqual(audit["counts"]["annual"]["heldForComparison"], 0)

    def test_6020_officially_classified_broker_keeps_negative_revenue_but_not_negative_base(self):
        # TPEx classifies 6020 as a broker. Amounts (TWD) are the two Atlas Q3 input cells,
        # not a live source request or an inferred balance-sheet treatment.
        # https://ic.tpex.org.tw/company_chain.php?stk_code=6020
        key = "6020.TWO"
        doc = {"symbol": key, "market": "TW", "quarterly": {
            "end": ["2025-09-30", "2026-09-30"], "fy": [2025, 2026], "fq": [3, 3],
            "src": ["finmind", "finmind"], "values": {
                "epsBasic": [.39, -.52], "netIncome": [99_337_000, -130_788_000],
                "revenue": [152_923_000, -39_820_000],
            },
        }}
        universe = {
            "fields": ["name", "sector", "symbol", "industry"],
            "markets": {"TW": {"scope": "full", "rows": [["大展證", None, key, "金融保險業"]]}}
        }
        self.assertEqual(financial_issuers(universe), {key})
        before = deepcopy(doc)
        with TemporaryDirectory() as folder:
            report = Path(folder)
            history = report / "financials"
            history.mkdir()
            (history / (key + ".json")).write_text(json.dumps(doc))
            universe_path = report / "universe.json"
            out = report / "growth.json"
            universe_path.write_text(json.dumps(universe, ensure_ascii=False))
            build_growth.run(str(history), str(out), NOW, universe_path=str(universe_path))
            result = json.loads(out.read_text())
        row = dict(zip(result["fields"], result["rows"][0], strict=False))
        self.assertEqual(row["revQ"], [-126.0])
        without = build_growth.build_document([(key, doc)], NOW)
        self.assertEqual(dict(zip(without["fields"], without["rows"][0], strict=False))["revQ"], [])
        self.assertEqual(doc, before)

        audit = diagnostics([(key, doc)], NOW, financial_issuers(universe))
        self.assertNotIn("negativeRevenue", audit["counts"]["quarterly"])
        doc["quarterly"]["values"]["revenue"] = [-152_923_000, 39_820_000]
        result = build_growth.build_document([(key, doc)], NOW, universe=universe)
        self.assertEqual(dict(zip(result["fields"], result["rows"][0], strict=False))["revQ"], [])

    def test_only_unambiguous_official_market_classification_gets_financial_exception(self):
        universe = {
            "fields": ["symbol", "industry", "sector"],
            "markets": {
                "TW": {"scope": "full", "rows": [
                    ["6020.TWO", "金融保險業", None], ["6020.TWO", "其他業", None],
                    ["2330.TW", "半導體業", "Finance"], ["UNKNOWN.TWO", "非金融保險業", None],
                ]},
                "US": {"scope": "full", "rows": [
                    ["BSAC", "Commercial Banks", "Finance"], ["AKR", "REIT", "Real Estate"],
                    ["NAN", "Financial Products", None], ["FAKES", "Banks", "Non-Finance"],
                ]},
            },
        }
        self.assertEqual(financial_issuers(universe), {"BSAC"})
        universe["markets"]["US"]["scope"] = "partial"
        self.assertEqual(financial_issuers(universe), set())

    def test_attributable_evidence_requires_specific_origin_and_common_basis_wins(self):
        doc = inputs("CASE", "US", 1, -40, 300)
        block = doc["annual"]
        block["values"]["netIncomeAttributableToParent"] = [-40]
        # Neither an unsupported field-source guess nor the absence of one counts as proof.
        self.assertIs(comparison_section(block), block)
        block["fieldSrc"] = [{"netIncomeAttributableToParent": "yahoo"}]
        self.assertIs(comparison_section(block), block)
        block["fieldSrc"][0]["netIncomeAttributableToParent"] = "sec"
        self.assertEqual(comparison_section(block)["values"]["epsDiluted"], [None])
        block["values"]["netIncomeAvailableToCommonStockholdersDiluted"] = [10]
        block["fieldSrc"][0]["netIncomeAvailableToCommonStockholdersDiluted"] = "sec"
        self.assertIs(comparison_section(block), block)
        block["values"]["epsDiluted"] = [-1]
        self.assertEqual(comparison_section(block)["values"]["epsDiluted"], [None])

    def test_two_filing_historical_receipt_can_prove_parent_income_for_the_same_issuer_and_period(self):
        # Synthetic schema fixture matching the reviewed historical statement writer's existing receipt.
        doc = inputs("CASE", "US", 1, -40, 300)
        block = doc["annual"]
        receipt = {
            "symbol": "CASE", "scope": "historical-sec-statement", "grade": "A", "method": "10-K",
            "market": "US", "currency": "USD", "reportedEnd": "2024-12-31",
            "accession": "0000000001-25-000001", "filingDate": "2025-02-02",
            "confirmedBy": {"accession": "0000000001-26-000001", "filingDate": "2026-02-02"},
            "reported": {"epsDiluted": -4, "netIncome": -40},
        }
        block["epsFiling"] = [receipt]
        self.assertEqual(comparison_section(block, symbol="CASE")["values"]["epsDiluted"], [None])
        self.assertIs(comparison_section(block, symbol="OTHER"), block)
        for change in ({"reportedEnd": "2024-09-30"}, {"scope": "historical-sec-quarter-note"},
                       {"confirmedBy": {"accession": receipt["accession"], "filingDate": "2026-02-02"}},
                       {"reported": {"epsDiluted": -4, "netIncome": -20}}):
            block["epsFiling"] = [receipt | change]
            self.assertIs(comparison_section(block, symbol="CASE"), block)

    def test_review_installs_in_existing_index_without_touching_statements(self):
        doc = inputs("6901.TW", "TW", None, -100, -20)
        with TemporaryDirectory() as folder:
            root = Path(folder) / "financials"
            root.mkdir()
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
