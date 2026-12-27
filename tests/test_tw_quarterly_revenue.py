"""Reconciliation tests: never treat monthly announcements as a financial statement."""
from copy import deepcopy
import unittest

import build_financials as fin
import tw_annual_reconciliation as comparative
import tw_quarterly_revenue as rev

SYM = "2392.TW"
END = "2026-09-30"
DAY = "2026-12-28"
REPORT = rev.xbrl_url(SYM, 2026, 3)


def fixture(trio, ni, eps, *, year="2026", symbol=SYM):
    return {"version": 1, "symbol": symbol, "market": "TW", "currency": "TWD", "quality": {},
            "quarterly": {"end": [f"{year}-{end}" for end in ("03-31", "06-30", "09-30", "12-31")[:len(ni)]],
                          "src": ["finmind"] * len(ni),
                          "values": dict(zip(rev.TRIO, map(list, zip(*trio, strict=True)), strict=True))
                          | {"netIncome": ni, "epsBasic": eps}}}


def monthly(values, *, year="2026", start=7, symbol=SYM):
    return {"version": 1, "unit": "TWD", "items": {symbol: {
        "rows": [{"month": f"{year}-{m:02}", "revenue": v, "reported": True}
                 for m, v in enumerate(values, start)]}}}


class TwRevenueTests(unittest.TestCase):
    def test_strict_materiality(self):
        self.assertFalse(rev.material(400_000_000, [300_000_000, 100_000_000, 100_000_000]))
        self.assertFalse(rev.material(150_000_000, [100_000_000, 50_000_000, 50_000_000]))
        self.assertTrue(rev.material(399_999_999, [300_000_000, 100_000_000, 100_000_000]))

    def test_reported_months_once_and_valid_currency(self):
        doc = fixture([(1, 1, 0)] * 3, [1, 1, 1], [1, 1, 1])
        for issue in ("unreported", "duplicate", "wrong-market", "wrong-currency"):
            with self.subTest(issue=issue):
                d, m = deepcopy(doc), monthly([100_000_000] * 3)
                rows = m["items"][SYM]["rows"]
                if issue == "unreported":
                    rows[1]["reported"] = False
                elif issue == "duplicate":
                    rows.append(deepcopy(rows[1]))
                elif issue == "wrong-market":
                    d["market"] = "US"
                else:
                    d["currency"] = "USD"
                changed, counts, _ = rev.review({"2392": (SYM, d)}, m, {}, DAY)
                self.assertFalse(changed)
                self.assertFalse(counts["compared"])

    def test_missing_official_evidence_keeps_values_and_is_idempotent(self):
        d = fixture([(10, 9, 1)] * 3, [20, 20, 20], [1, 1, 1])
        old = deepcopy(d["quarterly"])
        m = monthly([100_000_000] * 3)
        def unavailable(*_args, **_kw):
            raise ValueError("MOPS unavailable")
        changed, _, _ = rev.review({"2392": (SYM, d)}, m, {}, DAY, read=unavailable)
        self.assertEqual(changed, {"2392"})
        self.assertEqual(d["quality"][rev.REVIEW][END]["reason"], "unconfirmed")
        self.assertEqual(d["quarterly"], old)
        self.assertFalse(rev.review({"2392": (SYM, d)}, m, {}, "2026-12-30", read=unavailable)[0])

    def test_finmind_cross_basis_replayed_against_four_official_columns(self):
        cases = [
            ("2392.TW", (20_284_345, 16_366_180, 3_918_165), (17_640_836, 16_894_989, 745_847),
             (11_672_094, 10_593_935, 1_078_159), 17_798_465, (-210_762, 6_024_454, -438_762), -0.95),
            ("2915.TW", (418_613, 231_509, 187_104), (567_278, 287_643, 279_635),
             (24_767, 17_390, 7_377), 276_037, (2_708_283, 6_640_836, 3_374_885), 3.24),
            ("3226.TWO", (339_879, 315_271, 24_608), (295_245, 285_379, 9_866),
             (1_029_615, 876_687, 152_928), 532_219, (1_333, -24_723, -21_022), -0.72),
            ("4535.TWO", (591_586, 487_159, 104_427), (667_375, 552_873, 114_502),
             (494_074, 409_076, 84_998), 576_152, (22_113, 21_746, 15_294), 0.2),
        ]
        receipts = rev.load_receipts()
        for symbol, q1, q2, saved, expected, ni, eps in cases:
            with self.subTest(symbol=symbol):
                proof = receipts[symbol][END]
                doc = fixture([tuple(x*1000 for x in row) for row in [q1, q2, saved]],
                              [n*1000 for n in ni], [0, 0, eps], symbol=symbol)
                ds = {symbol: (symbol, doc)}
                m = monthly(proof["reportedMonths"], symbol=symbol)
                changed, counts, _ = rev.review(ds, m, receipts, DAY)
                self.assertEqual(changed, {symbol})
                self.assertEqual(counts["quartersFixed"], 1)
                self.assertEqual(doc["quarterly"]["values"]["revenue"][2], expected*1000)
                self.assertEqual(doc["quarterly"]["values"]["epsBasic"][2], eps)
                self.assertEqual(doc["quality"]["revisions"][0]["old"], saved[0]*1000)
                self.assertEqual(doc["quality"]["revisions"][0]["source"], proof["filing"])
                self.assertEqual(doc["quarterly"]["fieldSrc"][2]["revenue"], "mops")
                snapshot = deepcopy(doc)
                self.assertFalse(rev.review(ds, m, receipts, "2026-12-30")[0])
                self.assertEqual(doc, snapshot)

    def test_restatement_bundle_requires_amended_quarters_and_audited_year(self):
        symbol = "8374.TW"
        doc = fixture([(r*1000,c*1000,(r-c)*1000) for r,c in
                       [(1113103,817330),(1195423,894127),(1210348,931168),(922894,689046)]],
                      [1, 2, 3, 4], [0.1, 0.2, 0.3, 0.4], year="2025", symbol=symbol)
        doc["annual"] = {"end": ["2025-12-31"], "values": {"revenue":[4_441_768_000], "costOfRevenue":[3_331_671_000]}}
        proofs = rev.load_receipts()
        m = monthly(proofs[symbol]["2025-12-31"]["reportedMonths"], year="2025", start=10, symbol=symbol)
        invalid = deepcopy(doc)
        invalid["annual"]["values"]["revenue"][0] += 1000
        self.assertEqual(rev.review({symbol: (symbol, invalid)}, m, proofs, DAY)[1]["quartersFixed"], 0)
        ds = {symbol: (symbol, doc)}
        _, counts, _ = rev.review(ds, m, proofs, DAY)
        self.assertEqual(counts["cellsFixed"], 8)
        self.assertEqual(doc["quarterly"]["values"]["revenue"],
                         [1_070_908_000, 1_101_067_000, 1_089_114_000, 1_180_679_000])
        self.assertEqual(sum(doc["quarterly"]["values"]["revenue"]), doc["annual"]["values"]["revenue"][0])
        self.assertFalse(rev.review(ds, m, proofs, DAY)[0])

    def test_discontinued_operations_are_not_errors_in_both_reviewed_statements(self):
        receipts = rev.load_receipts()
        cases = [
            ("3049.TW", "2026", "2026-03-31", [(99_550_000, 60_133_000, 39_417_000)], 1),
            ("3708.TW", "2025", "2025-06-30", [(1_961_330_000, 1_549_717_000, 411_613_000),
                                               (1_980_747_000, 1_617_144_000, 363_603_000)], 4),
        ]
        for symbol, year, end, rows, start in cases:
            with self.subTest(symbol=symbol):
                proof = receipts[symbol][end]
                doc = fixture(rows, [1] * len(rows), [0.1] * len(rows), year=year, symbol=symbol)
                previous = deepcopy(doc["quarterly"])
                m = monthly(proof["reportedMonths"], year=year, start=start, symbol=symbol)
                rev.review({symbol: (symbol, doc)}, m, receipts, DAY)
                self.assertEqual(doc["quarterly"], previous)
                self.assertIn("discontinued-operations", doc["quality"][rev.REVIEW][end]["reason"])
                self.assertNotIn("revisions", doc["quality"])

    def test_same_scope_anchors_and_current_column_are_required(self):
        doc = fixture([(105_000_000, 65_000_000, 40_000_000),
                       (600_000_000, 480_000_000, 120_000_000)],
                      [10_000_000, -12_900_000], [0.15, -0.12])
        good = {"single": {"revenue": 640_000_000, "costOfRevenue": 500_000_000, "grossProfit": 140_000_000,
                           "netIncome": -12_900_000, "epsBasic": -0.12},
                "ytd": {"revenue": 705_000_000, "costOfRevenue": 545_000_000, "grossProfit": 160_000_000},
                "filing": REPORT}
        self.assertEqual(rev.correction(doc, 1, 2026, 2, good)["revenue"], 640_000_000)
        for mode in ("wrong-eps", "wrong-currency", "no-quarter", "broken-replay", "wrong-period", "net-out-of-scope"):
            with self.subTest(mode=mode):
                d, p = deepcopy(doc), deepcopy(good)
                if mode == "wrong-eps":
                    p["single"]["epsBasic"] = -0.82
                elif mode == "wrong-currency":
                    d["currency"] = "USD"
                    self.assertFalse(list(rev.candidates(d, {})))
                    continue
                elif mode == "no-quarter":
                    p.pop("single")
                elif mode == "broken-replay":
                    p["ytd"]["revenue"] += 1000
                elif mode == "wrong-period":
                    d["quarterly"]["end"][0] = "2025-03-31"
                else:
                    p["single"]["netIncome"] += 5000
                self.assertFalse(rev.correction(d, 1, 2026, 2, p))

    def test_mops_reader_individual_only_when_identity_and_layout_match(self):
        html = (
            '<html><h2>個別綜合損益表</h2> 單位：新台幣仟元 '
            '<a href="?CO_ID=3226&SYEAR=2026&SSEASON=3&REPORT_ID=A">XBRL</a>'
            '<table><tr><th>會計項目</th><th>115年第3季</th><th>115年01月01日至115年09月30日</th></tr>'
            '<tr><th></th><th>金額</th><th>%</th><th>金額</th><th>%</th></tr>'
        )
        for name, a, b in [("營業收入合計", "532,219", "1,664,739"), ("本期淨利（淨損）", "-46,480", "-44,412"),
                           ("基本每股盈餘", "-0.72", "-1.08")]:
            html += f"<tr><td>{name}</td><td>{a}</td><td>1</td><td>{b}</td><td>1</td></tr>"
        html += "</table></html>"
        self.assertEqual(comparative.filing(html, "3226", 2026, 3, detailed=True)["115年第3季"]["revenue"], 532_219_000)
        for code, year, quarter, detailed in [("3226", 2026, 3, False), ("1234", 2026, 3, True), ("3226", 2026, 2, True)]:
            with self.assertRaises(ValueError):
                comparative.filing(html, code, year, quarter, detailed=detailed)

    def test_preserve_metadata_in_normal_refresh(self):
        grade = {}
        fin.preserve_backfill_quality({"quality": {rev.REVIEW: {END: {"reason": "unconfirmed"}}}}, grade, [])
        self.assertTrue(grade[rev.REVIEW])
        self.assertIn(rev.KIND, fin.PROVEN_KINDS)
