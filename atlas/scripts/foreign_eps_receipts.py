"""Reviewed SEC deposit agreements and explicitly printed columns. No inferred EPS or Yahoo factors.

These small receipts complement machine-readable companyfacts; a comparative column is bound
to its own reporting end and accounting currency. Per-share basis is that used *in this filing*,
not the share count as of the period end. Reproduction: append the accession with hyphens
removed and the exhibit name below to https://www.sec.gov/Archives/edgar/data/{CIK}/.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Contract:
    cik: int
    currency: str
    standard: str
    current: float
    accession: str
    exhibit: str
    underlying: str = "ordinary"
    action: str = ""


CONTRACTS = {
    "BABA": Contract(1577552, "CNY", "us-gaap", 8, "0001193125-26-231755", "baba-20260331.htm"),
    "ARGX": Contract(1697862, "USD", "ifrs-full", 1, "0001697862-26-000032", "R1.htm"),
    "NOAH": Contract(1499543, "CNY", "us-gaap", 5, "0001104659-26-050892", "R1.htm"),
    "GMAB": Contract(1434265, "USD", "ifrs-full", .1, "0001434265-26-000014", "R1.htm"),
    "YPF": Contract(904851, "USD", "ifrs-full", 1, "0001193125-26-126363", "R1.htm"),
    "TSM": Contract(1046179, "TWD", "ifrs-full", 5, "0001628280-26-025362", "exhibit21.htm"),
    "ASML": Contract(937966, "EUR", "us-gaap", 1, "0001628280-26-011378", "exhibit21.htm", "direct"),
    "SMFG": Contract(1022837, "JPY", "ifrs-full", 1.2, "0001193125-26-283871", "R1.htm",
                     action="0001193125-26-459157/d120588d6k.htm"),
    "MUFG": Contract(67088, "JPY", "us-gaap", 1, "0001628280-26-047095", "R1.htm"),
    # 2026 R1 still repeats the pre-Oct-2020 2:1. The filed, effective deposit agreement
    # and the issuer's current holder information both establish 5 ADSs per common share.
    "MFG": Contract(1335730, "JPY", "us-gaap", .2, "0001193125-21-206987", "d130684dex21.htm"),
    "GFL": Contract(1780232, "CAD", "ifrs-full", 1, "0001104659-25-017743", "R1.htm", "direct"),
    "TIGO": Contract(912958, "USD", "ifrs-full", 1, "0001628280-24-010449", "R1.htm", "direct"),
    "CNI": Contract(16868, "CAD", "us-gaap", 1, "0001104659-26-010352", "tm261145d1_40f.htm", "direct"),
    # One GDS represents FIVE CPOs. Each CPO has FOUR share series totalling 117 shares.
    # The two-decimal XBRL per-share facts are not precise enough to multiply by 585.
    "TV": Contract(912892, "MXN", "ifrs-full", 585, "0001104659-26-052976", "tv-20251231x20f.htm", "cpo"),
    "HDB": Contract(1144967, "INR", "us-gaap", 3, "0001193125-26-322004", "d88195d20f.htm"),
}


@dataclass(frozen=True)
class Column:
    accession: str
    exhibit: str
    end: str
    income: int
    basic: float | None
    diluted: float | None
    factor: float  # reported share unit -> current listed-trading unit, inclusive of any later split
    kind: str = "annual"
    # Half the last displayed income unit (not a relative tolerance).
    rounding: int = 0
    # Common-EPS numerator if it differs from the owners' net income.
    common: int | None = None


MFG = ("0001193125-26-283791", "d119090d20f.htm")
MUFG = ("0001628280-26-047095", "R5.htm")
SMFG = ("0001193125-26-283871", "R3.htm")
CNI = ("0000016868-26-000011", "cni-20251231.htm")
TV = ("0001104659-26-052976", "tv-20251231x20f.htm")
HDB = ("0001193125-26-322004", "d88195d20f.htm")
COLUMNS = {
    # Corroborate the current-year originals, not an instruction to rebase old splits.
    "TSM": [Column("0001628280-26-025362", "tsm-20251231.htm", "2025-12-31", 1697604000000, 65.47, 65.47, 5)],
    "ASML": [Column("0001628280-26-011378", "asml-20251231.htm", "2025-12-31", 9609400000, 24.73, 24.71, 1)],
    "BABA": [Column("0001193125-26-231755", "baba-20260331.htm", "2026-03-31", 103592000000, 5.70, 5.50, 8)],
    "ARGX": [Column("0001697862-26-000032", "argx-20251231.htm", f"{y}-12-31", n*1000, b, d, 1)
             for y, n, b, d in ((2023, -295053, -5.16, -5.16), (2024, 833040, 13.92, 12.78),
                                (2025, 1292035, 21.08, 19.57))],
    "NOAH": [Column("0001104659-26-050892", "noah-20251231x20f.htm", f"{y}-12-31", n*1000, b, d, 5)
             for y, n, b, d in ((2023, 1009494, 2.91, 2.91), (2024, 475445, 1.36, 1.35),
                                (2025, 558857, 1.60, 1.59))],
    "GMAB": [Column("0001434265-26-000014", "R39.htm", f"{y}-12-31", n*10**6, b, d, .1)
             for y, n, b, d in ((2023, 631, 9.67, 9.58), (2024, 1133, 17.66, 17.53), (2025, 963, 15.50, 15.37))],
    "YPF": [Column("0001193125-26-126363", "R41.htm", f"{y}-12-31", n*10**6, d, d, 1)
            for y, n, d in ((2023, -1312, -3.35), (2024, 2348, 5.99), (2025, -826, -2.11))],
    "MFG": [Column(*MFG, f"{y}-03-31", n * 10**6, b, d, .2) for y, n, b, d in (
        (2022, -104722, -41.28, -41.28), (2023, -14009, -5.52, -5.52), (2024, 912473, 359.70, 359.65),
        (2025, 593393, 234.55, 234.52), (2026, 1158031, 466.16, 466.09))],
    "MUFG": [Column(*MUFG, f"{y}-03-31", n * 10**6, b, d, 1) for y, n, b, d in (
        (2024, 1325869, 110.69, 110.39), (2025, 1266933, 108.71, 108.18), (2026, 1729359, 151.74, 151.09))],
    # 2024 common split is already in the comparative EPS. 2026 common split 2:1 AND
    # ADS ratio .6 -> 1.2 left these per-ADS amounts unchanged. Do not divide again.
    "SMFG": [Column("0001193125-25-149706", "R3.htm", "2023-03-31", 911831000000, 222.71, 222.63, .6),
             *[Column(*SMFG, f"{y}-03-31", n * 10**6, b, d, .6) for y, n, b, d in (
                 (2024, 873346, 219.04, 218.98), (2025, 478132, 122.40, 122.36), (2026, 1137557, 296.05, 295.99))]],
    "CNI": [Column(*CNI, f"{y}-12-31", n * 10**6, b, d, 1) for y, n, b, d in (
        (2023, 5625, 8.55, 8.53), (2024, 4448, 7.02, 7.01), (2025, 4720, 7.58, 7.57))],
    "GFL": [Column("0001104659-25-017743", "R77.htm", "2023-12-31", 45400000, -.13, -.13, 1,
                   common=-46800000)],
    "TIGO": [Column("0001628280-24-010449", "tigo-20231231.htm", "2023-12-31", -82000000, -.48, -.48, 1)],
    "TV": [*[Column(*TV, f"{y}-12-31", n * 1000, d, d, 5) for y, n, d in (
                (2023, -8422730, -3.01), (2024, -8265520, -3.04), (2025, -9168271, -3.42))],
           Column("0000895345-26-000171", "ff6257385_6kshort-grupo.htm", "2026-03-31", 1031900000, .39,
                  None, 5, "quarterly", 50000),
           Column("0000895345-26-000336", "ff6257385_6kshort-grupo.htm", "2026-06-30", -497400000, -.19,
                  None, 5, "quarterly", 50000),
           Column("0000895345-26-000475", "ff7010096_6k.htm", "2026-09-30", 882700000, .30,
                  None, 5, "quarterly", 50000)],
    # Existing 2022–24 diluted figures use the post-bonus basis already. They are not
    # replaced by differently rounded equivalents. The old 20-F EPS used 3 / 2, not 3.
    "HDB": [Column("0001193125-23-177990", "R4.htm", "2022-03-31", 386000400000, 69.76, None, 1.5),
            Column("0001193125-23-177990", "R4.htm", "2023-03-31", 495446900000, 89.02, None, 1.5),
            Column(*HDB, "2024-03-31", 622656600000, 44.33, None, 3),
            Column(*HDB, "2025-03-31", 673508300000, 45.01, 44.82, 3),
            Column(*HDB, "2026-03-31", 704793400000, 45.89, 45.75, 3)],
}
