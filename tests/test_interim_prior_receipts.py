"""Preserve every proved #1317 value when additional literal cells are admitted.

The baseline is the 205 projected canonical values (not candidate comparisons)
of the fifteen protected issuers at main 9955107. A newly proved cell may be
added; an existing value or its own original accession/file and share basis
may not be replaced. Synthetic empty histories isolate the receipt integration
from the changing daily report snapshots.
"""

from unittest import TestCase
from unittest.mock import patch

import _test_paths  # noqa: F401
import filed_interim_receipts as receipts
from replay_real_interim import added_values
from test_filed_interim_receipts import issuer

# Each source's period, accession, filename and all its accepted fields.
# EPS values also require the original ordinary-share basis.
EXPECTED = {
    "AEG": (
        (
            "2024-06-30",
            "0001193125-24-204854",
            "d843685dex991.htm",
            {
                "netIncome": -52000000,
                "epsBasic": -0.05,
            },
        ),
        (
            "2025-06-30",
            "0001193125-25-184598",
            "d13937d6k.htm",
            {
                "netIncome": 584000000,
                "epsBasic": 0.36,
            },
        ),
    ),
    "BHP": (
        (
            "2023-12-31",
            "0001193125-24-039317",
            "d722778d6k.htm",
            {
                "revenue": 27232000000,
                "operatingIncome": 4803000000,
                "pretaxIncome": 3982000000,
                "netIncome": 927000000,
                "epsBasic": 0.183,
                "epsDiluted": 0.183,
                "operatingCashFlow": 8884000000,
                "capex": 4545000000,
            },
        ),
        (
            "2024-12-31",
            "0001193125-25-028199",
            "d882581dex991.htm",
            {
                "revenue": 25176000000,
                "operatingIncome": 9126000000,
                "pretaxIncome": 8669000000,
                "netIncome": 4416000000,
                "epsBasic": 0.871,
                "epsDiluted": 0.869,
                "operatingCashFlow": 8317000000,
                "capex": 5006000000,
            },
        ),
        (
            "2025-12-31",
            "0001193125-26-052851",
            "d104139d6k.htm",
            {
                "revenue": 27902000000,
                "operatingIncome": 12260000000,
                "pretaxIncome": 11555000000,
                "netIncome": 5640000000,
                "epsBasic": 1.111,
                "epsDiluted": 1.108,
                "operatingCashFlow": 9372000000,
                "capex": 5070000000,
            },
        ),
    ),
    "BTI": (
        (
            "2025-06-30",
            "0000950157-25-000605",
            "ex99-27.htm",
            {
                "revenue": 12069000000,
                "operatingIncome": 5069000000,
                "pretaxIncome": 5574000000,
                "netIncome": 4512000000,
                "operatingCashFlow": 2309000000,
                "capex": 103000000,
                "cash": 4404000000,
                "totalAssets": 110226000000,
            },
        ),
        (
            "2026-06-30",
            "0000950157-26-000830",
            "ex99-8.htm",
            {
                "revenue": 12235000000,
                "operatingIncome": 4266000000,
                "pretaxIncome": 4052000000,
                "netIncome": 3190000000,
                "operatingCashFlow": 3402000000,
                "capex": 134000000,
                "cash": 2518000000,
                "totalAssets": 108388000000,
            },
        ),
    ),
    "CCEP": (
        (
            "2024-06-28",
            "0001650107-24-000062",
            "cce-20240628.htm",
            {
                "revenue": 9828000000,
                "operatingIncome": 1142000000,
                "pretaxIncome": 1045000000,
                "netIncome": 797000000,
                "operatingCashFlow": 1122000000,
                "capex": 390000000,
            },
        ),
        (
            "2025-06-27",
            "0001650107-25-000111",
            "ccep2025half-yearreportxfu.htm",
            {
                "revenue": 10274000000,
                "operatingIncome": 1364000000,
                "pretaxIncome": 1260000000,
                "netIncome": 913000000,
                "operatingCashFlow": 986000000,
                "capex": 343000000,
            },
        ),
        (
            "2026-07-03",
            "0001650107-26-000094",
            "ccep2026half-yearreportxfu.htm",
            {
                "revenue": 10724000000,
                "operatingIncome": 1458000000,
                "pretaxIncome": 1339000000,
                "netIncome": 967000000,
                "operatingCashFlow": 1035000000,
                "capex": 310000000,
            },
        ),
    ),
    "GFI": (
        (
            "2024-06-30",
            "0001172724-24-000043",
            "mediarelease.htm",
            {
                "netIncome": 389000000,
                "epsBasic": 0.43,
                "epsDiluted": 0.43,
            },
        ),
        (
            "2025-06-30",
            "0001172724-25-000025",
            "unauditedh125results.htm",
            {
                "netIncome": 1026700000,
                "epsBasic": 1.15,
                "epsDiluted": 1.14,
            },
        ),
        (
            "2026-06-30",
            "0001628280-26-058981",
            "h12026unauditedinterimre.htm",
            {
                "netIncome": 1854600000,
                "epsBasic": 2.07,
                "epsDiluted": 2.06,
            },
        ),
    ),
    "HMY": (
        (
            "2024-12-31",
            "0001628280-25-009621",
            "a6k-forfilingxharmonyres.htm",
            {
                "revenue": 37141000000,
                "operatingIncome": 10003000000,
                "pretaxIncome": 10349000000,
                "netIncome": 7857000000,
            },
        ),
        (
            "2025-12-31",
            "0001628280-26-016676",
            "a6kharmony_hy26xq2-inter.htm",
            {
                "revenue": 44400000000,
                "operatingIncome": 16107000000,
                "pretaxIncome": 14170000000,
                "netIncome": 9749000000,
            },
        ),
    ),
    "IHG": (
        (
            "2025-06-30",
            "0001654954-25-009150",
            "a3165u.htm",
            {
                "revenue": 2519000000,
                "operatingIncome": 623000000,
                "pretaxIncome": 633000000,
                "epsBasic": 3.001,
                "epsDiluted": 2.972,
                "operatingCashFlow": 312000000,
                "capex": 11000000,
            },
        ),
        (
            "2026-06-30",
            "0001654954-26-007436",
            "a0528q.htm",
            {
                "revenue": 2659000000,
                "operatingIncome": 671000000,
                "pretaxIncome": 578000000,
                "epsBasic": 2.833,
                "epsDiluted": 2.813,
                "operatingCashFlow": 355000000,
                "capex": 10000000,
            },
        ),
    ),
    "PUK": (
        (
            "2024-06-30",
            "0001654954-24-011160",
            "a9041b.htm",
            {
                "netIncome": 120000000,
            },
        ),
        (
            "2025-06-30",
            "0001104659-25-083706",
            "tm2523773d1_6k.htm",
            {
                "netIncome": 1284000000,
            },
        ),
        (
            "2026-06-30",
            "0001628280-26-059164",
            "hyprelimreport.htm",
            {
                "netIncome": 954000000,
            },
        ),
    ),
    "RELX": (
        (
            "2025-06-30",
            "0000929869-25-000055",
            "relx-20250724xex99d1.htm",
            {
                "revenue": 4741000000,
                "operatingIncome": 1490000000,
                "pretaxIncome": 1283000000,
                "netIncome": 976000000,
                "operatingCashFlow": 1414000000,
                "capex": 12000000,
                "cash": 211000000,
                "totalAssets": 14325000000,
                "totalLiabilities": 12131000000,
            },
        ),
        (
            "2026-06-30",
            "0000929869-26-000054",
            "relx-20260723xex99d1.htm",
            {
                "revenue": 4871000000,
                "operatingIncome": 1585000000,
                "pretaxIncome": 1523000000,
                "netIncome": 1173000000,
                "operatingCashFlow": 1459000000,
                "capex": 12000000,
                "cash": 220000000,
                "totalAssets": 15032000000,
                "totalLiabilities": 13777000000,
            },
        ),
    ),
    "RIO": (
        (
            "2024-06-30",
            "0001628280-24-033611",
            "rio-20240630_d2.htm",
            {
                "operatingIncome": 8259000000,
                "pretaxIncome": 8115000000,
                "operatingCashFlow": 7056000000,
            },
        ),
        (
            "2025-06-30",
            "0001628280-25-036552",
            "rio-20250630_d2.htm",
            {
                "operatingIncome": 6971000000,
                "pretaxIncome": 6737000000,
                "operatingCashFlow": 6924000000,
            },
        ),
        (
            "2026-06-30",
            "0001628280-26-050377",
            "rio-20260630_d2.htm",
            {
                "operatingIncome": 9160000000,
                "pretaxIncome": 9313000000,
                "operatingCashFlow": 9173000000,
            },
        ),
    ),
    "SBSW": (
        (
            "2025-06-30",
            "0001786909-25-000031",
            "form6-kh135.htm",
            {
                "revenue": 54767000000,
                "netIncome": -3591000000,
                "epsBasic": -1.27,
                "epsDiluted": -1.27,
                "operatingCashFlow": 13177000000,
            },
        ),
        (
            "2026-06-30",
            "0001628280-26-059701",
            "form6-kh137.htm",
            {
                "revenue": 89977000000,
                "netIncome": 17745000000,
                "epsBasic": 6.27,
                "epsDiluted": 5.61,
                "operatingCashFlow": 19614000000,
            },
        ),
    ),
    "SNN": (
        (
            "2024-06-29",
            "0001558370-24-010519",
            "tmb-20240801x6k.htm",
            {
                "revenue": 2827000000,
                "operatingIncome": 328000000,
                "pretaxIncome": 253000000,
                "netIncome": 214000000,
                "operatingCashFlow": 238000000,
                "totalAssets": 10542000000,
                "totalLiabilities": 5337000000,
            },
        ),
        (
            "2025-06-28",
            "0001558370-25-010157",
            "snn-20250805x6k.htm",
            {
                "revenue": 2961000000,
                "operatingIncome": 429000000,
                "pretaxIncome": 362000000,
                "netIncome": 293000000,
                "epsBasic": 0.335,
                "epsDiluted": 0.333,
                "operatingCashFlow": 396000000,
                "cash": 676000000,
                "totalAssets": 10692000000,
                "totalLiabilities": 5156000000,
            },
        ),
        (
            "2026-06-27",
            "0001104659-26-089991",
            "snn-20260804x6k.htm",
            {
                "revenue": 3097000000,
                "operatingIncome": 448000000,
                "pretaxIncome": 380000000,
                "netIncome": 303000000,
                "epsBasic": 0.356,
                "epsDiluted": 0.352,
                "operatingCashFlow": 450000000,
                "cash": 754000000,
                "totalAssets": 11013000000,
                "totalLiabilities": 5833000000,
            },
        ),
    ),
    "VOD": (
        (
            "2024-09-30",
            "0001654954-24-014102",
            "a7935l.htm",
            {
                "revenue": 18276000000,
                "operatingIncome": 2382000000,
                "pretaxIncome": 2105000000,
                "capex": 2182000000,
            },
        ),
        (
            "2025-09-30",
            "0001654954-25-012806",
            "a9635g.htm",
            {
                "revenue": 19609000000,
                "operatingIncome": 2162000000,
                "pretaxIncome": 2113000000,
                "capex": 2453000000,
            },
        ),
        (
            "2026-09-30",
            "0001654954-26-009641",
            "a4345c.htm",
            {
                "revenue": 21853000000,
                "operatingIncome": 517000000,
                "capex": 3162000000,
            },
        ),
    ),
    "WDS": (
        (
            "2024-06-30",
            "0001193125-24-207438",
            "d292677dex991.htm",
            {
                "revenue": 5988000000,
                "pretaxIncome": 2310000000,
                "netIncome": 1937000000,
                "epsBasic": 1.022,
                "epsDiluted": 1.014,
                "operatingCashFlow": 2393000000,
            },
        ),
        (
            "2025-06-30",
            "0001193125-25-183049",
            "d18162dex991.htm",
            {
                "revenue": 6590000000,
                "pretaxIncome": 1754000000,
                "netIncome": 1316000000,
                "epsBasic": 0.694,
                "epsDiluted": 0.688,
                "operatingCashFlow": 3339000000,
            },
        ),
        (
            "2026-06-30",
            "0001193125-26-364293",
            "d344470dex991.htm",
            {
                "revenue": 7446000000,
                "pretaxIncome": 2035000000,
                "netIncome": 1672000000,
                "epsBasic": 0.882,
                "epsDiluted": 0.873,
                "operatingCashFlow": 3013000000,
            },
        ),
    ),
    "WPP": (
        (
            "2024-06-30",
            "0001654954-24-010055",
            "wppjune2024interimresults.htm",
            {
                "revenue": 7227000000,
                "operatingIncome": 423000000,
                "pretaxIncome": 338000000,
                "netIncome": 205000000,
                "epsBasic": 0.191,
                "epsDiluted": 0.188,
            },
        ),
        (
            "2025-06-30",
            "0001654954-25-009175",
            "a3913u.htm",
            {
                "revenue": 6663000000,
                "operatingIncome": 221000000,
                "pretaxIncome": 98000000,
                "netIncome": 44000000,
                "epsBasic": 0.041,
                "epsDiluted": 0.04,
            },
        ),
        (
            "2026-06-30",
            "0001654954-26-007317",
            "a4828p.htm",
            {
                "revenue": 6373000000,
                "operatingIncome": 261000000,
                "pretaxIncome": 106000000,
                "netIncome": 19000000,
            },
        ),
    ),
}


class ProtectedPriorReceipts(TestCase):
    def test_all_fifteen_keep_every_proved_cell(self):
        book = receipts.book()["companies"]
        self.assertEqual(len(EXPECTED), 15)
        self.assertEqual(
            sum(
                len(fields)
                for groups in EXPECTED.values()
                for _, _, _, fields in groups
            ),
            205,
        )
        original_standard_of = receipts.standard_of
        with patch.object(
            receipts,
            "standard_of",
            lambda d: d.get("secBasis") or original_standard_of(d),
        ):
            for symbol, groups in EXPECTED.items():
                with self.subTest(symbol=symbol):
                    entry = book[symbol]
                    initial = issuer(entry)
                    updated = receipts.filled(initial, entry, "2027-01-03")
                    self.assertIsNotNone(updated, symbol)
                    actual = {
                        (c["end"], c["field"]): c
                        for c in added_values(initial, updated)
                        if c["section"] == "halfYear"
                    }
                    for end, accession, file, fields in groups:
                        for field, value in fields.items():
                            with self.subTest(end=end, field=field):
                                cell = actual[(end, field)]
                                proof = cell["evidence"]
                                self.assertEqual(cell["value"], value)
                                self.assertEqual(proof["value"], value)
                                self.assertEqual(proof["accession"], accession)
                                self.assertEqual(proof["file"], file)
                                self.assertNotEqual(
                                    proof["comparison"]["accession"], accession
                                )
                                if field.startswith("eps"):
                                    self.assertEqual(proof["epsBasis"], "ordinary")
                    self.assertIsNone(receipts.filled(updated, entry, "2027-01-03"))
