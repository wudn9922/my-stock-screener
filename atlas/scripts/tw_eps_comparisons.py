"""Reviewed columns from consolidated issuer PDFs. No HTTP or inferred EPS.

Page numbers count PDF sheets from one (including covers and blank pages).
For a local recheck, mount each unmodified PDF as SYMBOL-report_end.pdf
and pass --comparison-reports DIR to apply_tw_historical_eps.py.
"""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import re
from urllib.parse import quote

OBSERVED = datetime(2026, 12, 15, 17, 57, tzinfo=timezone.utc)  # UTC retrieval, not the board meeting or the filing date
DYNA = "https://www.dynaholding.com/file/"
ITH = "https://www.ilitekholding.com/files/TES-123/financial-Statements/"
CJ = "https://www.chungjye.com/assets/investors/financial-reports/"
ISSUERS = {
    "3715.TW": ("定穎投資控股股份有限公司", DYNA),
    "6962.TW": ("ITH Corporation", ITH),
    "6965.TW": ("中傑投資控股股份有限公司", CJ),
}


@dataclass(frozen=True)
class Column:
    code: str
    report_end: str
    approved: str
    page: int
    column: int
    share_note: str
    url: str
    sha256: str
    start: str
    end: str
    assets_thousands: int
    # In statement order: basic, diluted. The note may adjust BOTH
    # numerator and denominator for conversion of convertible debt.
    values: tuple[float, float]
    profit_thousands: tuple[int, int]
    shares_thousands: tuple[int, int]
    ytd: tuple[float, float] | None
    uploaded: str | None = None  # 6962 upload dates from the prior filing review

    def record(self):
        return {**{k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()},
                "url": quote(self.url, safe=":/()")}


@dataclass(frozen=True)
class Pair:
    symbol: str
    end: str
    original: Column
    comparative: Column
    annual_revenue: int | None = None

    @property
    def label(self):
        suffix = "FY" if self.period == "annual" else "Q" + str(int(self.end[5:7]) // 3)
        return self.symbol + "/" + self.end[:4] + suffix

    @property
    def period(self):
        return "annual" if self.end.endswith("-12-31") else "quarterly"

    @property
    def start(self):
        return self.original.start

    @property
    def issuer(self):
        return ISSUERS[self.symbol][0]

    @property
    def asset_anchor(self):
        return self.original.assets_thousands * 1000

    @property
    def concepts(self):
        # 6965's statements label these simply 基本 / 稀釋. Both EPS notes
        # explicitly use total profit attributable to owners (8610).
        return ("9710", "9810") if self.symbol == "6965.TW" else ("9750", "9850")

    def validate(self, reports=None):
        end = date.fromisoformat(self.end)
        month = {"03-31": 1, "06-30": 4, "09-30": 7, "12-31": 1}[self.end[5:]]
        start = date(end.year, month, 1).isoformat()
        a, b = self.original, self.comparative
        if (self.period == "annual") != (self.annual_revenue is not None):
            raise ValueError("wrong annual scope")
        if (len(a.values) != 2 or len(a.shares_thousands) != 2 or len(a.profit_thousands) != 2
                or a.url == b.url or a.sha256 == b.sha256 or a.approved >= b.approved
                or a.assets_thousands <= 0 or a.assets_thousands != b.assets_thousands
                or a.values != b.values or a.profit_thousands != b.profit_thousands
                or a.shares_thousands != b.shares_thousands or a.ytd != b.ytd):
            raise ValueError("filings or share basis disagree")
        for offset, item in enumerate((a, b)):
            report_end = end.replace(year=end.year + offset)
            code = self.symbol.split(".")[0]
            if self.symbol == "3715.TW" and offset == 0:
                code = "6251"
            if (item.code != code or not item.url.startswith(ISSUERS[self.symbol][1])
                    or not re.fullmatch("[0-9a-f]{64}", item.sha256) or not item.share_note
                    or item.page < 1 or item.column != offset + 1 or item.report_end != report_end.isoformat()
                    or item.start != start or item.end != self.end
                    or (item.ytd is not None) != (month in (4, 7))):
                raise ValueError("wrong issuer, report or comparison column")
            if not report_end < date.fromisoformat(item.approved) <= date.fromisoformat(item.uploaded or item.approved) <= OBSERVED.date():
                raise ValueError("unavailable filing")
            if reports is not None:
                path = reports / f"{self.symbol}-{item.report_end}.pdf"
                if hashlib.sha256(path.read_bytes()).hexdigest() != item.sha256:
                    raise ValueError(f"unreviewed PDF: {path.name}")
        # A cross-check only. Never write a calculated EPS or difference.
        for value, profit, shares in zip(a.values, a.profit_thousands, a.shares_thousands, strict=True):
            if shares <= 0 or (Decimal(profit) / shares).quantize(Decimal(".01"), ROUND_HALF_UP) != Decimal(str(value)):
                raise ValueError("EPS note does not corroborate the printed value")


# 3715 comparatives explicitly continue 6251 under common control, 1:1
# ordinary shares (quarterly pp.10,15 and FY pp.13,19). No rescaling.
PAIRS = (
    Pair("6962.TW", "2024-09-30",
        Column("6962", "2024-09-30", "2024-11-07", 8, 1, "37",
               ITH + "202403_6962_AI1_20251126_144614.pdf",
               "87068c75609634871c2f99cb55903a596fa638ba54a1f3795dc7bbb2809eba3b",
               "2024-07-01", "2024-09-30", 25_279_403, (0.59, 0.55), (233334, 233334), (393463, 424841), (4.48, 4.24), uploaded="2024-11-13"),
        Column("6962", "2025-09-30", "2025-11-05", 8, 2, "38",
               ITH + "202503_6962_AI1_20251114_155835.pdf",
               "7eea9a62334c1d28748b7536cf61adad2074272f721a9dc924f526e03089c3ab",
               "2024-07-01", "2024-09-30", 25_279_403, (0.59, 0.55), (233334, 233334), (393463, 424841), (4.48, 4.24), uploaded="2025-11-05")),
    Pair("6965.TW", "2024-03-31",
        Column("6965", "2024-03-31", "2024-05-31", 10, 1, "32",
               CJ + "2024-Q1.pdf",
               "c452507da257a2262cdc9907e389df94815bb2b2f5cded181ce77ab74a54174a",
               "2024-01-01", "2024-03-31", 18_638_843, (2.45, 2.44), (343058, 343058), (140000, 140658), None),
        Column("6965", "2025-03-31", "2025-05-12", 6, 2, "28–29",
               CJ + "2025-Q1.pdf",
               "05842c6aa5626bf1da2a66a6ebcf9c6806c021abaf5d2ccbd9c67d15352649d9",
               "2024-01-01", "2024-03-31", 18_638_843, (2.45, 2.44), (343058, 343058), (140000, 140658), None)),
    Pair("6965.TW", "2024-06-30",
        Column("6965", "2024-06-30", "2024-08-30", 8, 1, "29",
               CJ + "2024-Q2.pdf",
               "3af0f0a0f9aa79f46f502a84635f7ad54578f4f4e950b44546bc5515e81440b9",
               "2024-04-01", "2024-06-30", 19_643_826, (4.24, 4.22), (593454, 593454), (140000, 140479), (6.69, 6.66)),
        Column("6965", "2025-06-30", "2025-08-27", 8, 2, "31",
               CJ + "2025-Q2.pdf",
               "6727682e5ca2c738b6fc3750b3ff8c28d502f00433ede4a3c5a1f11aa6061b09",
               "2024-04-01", "2024-06-30", 19_643_826, (4.24, 4.22), (593454, 593454), (140000, 140479), (6.69, 6.66))),
    Pair("3715.TW", "2021-09-30",
        Column("6251", "2021-09-30", "2021-11-02", 7, 1, "40",
               DYNA + "定穎110第三季季報T_IFRS合併.pdf",
               "a7323a5aa94814a2daf1c43801a5e64b7781fce8f204c18da60ff117c2aa10c9",
               "2021-07-01", "2021-09-30", 16_265_173, (0.56, 0.52), (154714, 156701), (277514, 300546), (1.17, 1.08)),
        Column("3715", "2022-09-30", "2022-11-03", 7, 2, "45",
               DYNA + "中文財報2022Q3.pdf",
               "3eff83cf829749b71b9f47db564e69e70a48a6140fa81ad770e50ddf89f5a3dc",
               "2021-07-01", "2021-09-30", 16_265_173, (0.56, 0.52), (154714, 156701), (277514, 300546), (1.17, 1.08))),
    Pair("3715.TW", "2022-03-31",
        Column("6251", "2022-03-31", "2022-05-06", 7, 1, "37",
               DYNA + "定穎111第一季季報T_IFRS(合併)(中).pdf",
               "9b1507c39e56718853c231d338da78252815d44f55d78a939a8cace43d12af36",
               "2022-01-01", "2022-03-31", 19_629_505, (0.6, 0.55), (165265, 166673), (277518, 300925), None),
        Column("3715", "2023-03-31", "2023-05-05", 7, 2, "43–44",
               DYNA + "定穎112第一季季報T_IFRS(合併)(中).pdf",
               "00b14373444cbc9bf2bd159041046df9d16f52f3725bf4bf74b8e0f34b6bc03a",
               "2022-01-01", "2022-03-31", 19_629_505, (0.6, 0.55), (165265, 166673), (277518, 300925), None)),
    Pair("3715.TW", "2022-06-30",
        Column("6251", "2022-06-30", "2022-08-04", 7, 1, "43",
               DYNA + "定穎111第二季季報TIFRS合併.pdf",
               "ed4a6544ffac2063574f0c1ef6a7fb0b8b61802dbdc70603276bff67273b3700",
               "2022-04-01", "2022-06-30", 19_260_048, (0.63, 0.58), (173704, 173218), (277518, 301241), (1.22, 1.13)),
        Column("3715", "2023-06-30", "2023-08-04", 7, 2, "45",
               DYNA + "2024/6-1.定穎投控-112年第二季合併財報.pdf",
               "9e51a204d851ae8ca431ee4c6de675ac3ee189e6f19e04554d35c9817bdbeeb5",
               "2022-04-01", "2022-06-30", 19_260_048, (0.63, 0.58), (173704, 173218), (277518, 301241), (1.22, 1.13))),
    Pair("3715.TW", "2021-12-31",
        Column("6251", "2021-12-31", "2022-02-23", 10, 1, "60–61",
               DYNA + "2021定穎合併財報.pdf",
               "26a87130bb0ac9f599332c5c37314219c331612eb80afbc0c7b8045bd78061e9",
               "2021-01-01", "2021-12-31", 17_638_595, (1.7, 1.61), (470454, 473724), (277515, 294036), None),
        Column("3715", "2022-12-31", "2023-03-15", 10, 2, "66",
               DYNA + "定穎投控111年報T-IFRS(合併).pdf",
               "efe245bdceaa7e7c4bbaf551ef8ec7638acac1b00af303388ab0abdb39840ca6",
               "2021-01-01", "2021-12-31", 17_638_595, (1.7, 1.61), (470454, 473724), (277515, 294036), None),
        annual_revenue=15_753_057_000),
)
