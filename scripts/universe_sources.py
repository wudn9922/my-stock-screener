"""
全市場 universe（scripts/build_universe_full.py）的資料來源解析器：純函式，不連網路。

台股名單與公司資料
- 上市：證交所 OpenAPI t187ap03_L（上市公司基本資料）；上櫃：櫃買中心 OpenAPI mopsfin_t187ap03_O（上櫃公司基本資料）。
  只留 4 碼、非 0 開頭的公司代號（公司代號＝普通股代號）；排除臺灣存託憑證（產業別 91、名稱含 -DR、91xx）。
  ETF／ETN（0 開頭）、特別股（2881A 等 5 碼）、權證（6 碼）與興櫃（不在這兩份名單）自然不會進來。
- 產業別：官方產業別代碼 → 中文名稱（TW_INDUSTRY_NAMES，見下方出處）；欄位已是中文時原樣使用。
- 已發行普通股數：t187ap03_L「已發行普通股數或TDR原股發行股數」、mopsfin_t187ap03_O IssueShares 等欄位；
  沒有時以「實收資本額 ÷ 普通股每股面額 − 特別股股數」推算；都取不到時為 None（市值為 null）。

台股每日行情（增量）
- 證交所 OpenAPI exchangeReport/STOCK_DAY_ALL（全部上市證券當日行情，含 Date、Change）
- 櫃買中心 OpenAPI tpex_mainboard_daily_close_quotes（全部上櫃證券當日行情）
  價格是官方原始成交價，與 Yahoo（auto_adjust=False 的 Close：只做分割調整、不含股利還原）在最新一天相同。
  沒有成交（收盤 -- 或空白）的股票給一根「平盤、量 0」的 K，與 Yahoo 對台股無成交日的寫法一致。

美股名單與公司資料
- NasdaqTrader nasdaqlisted.txt / otherlisted.txt：ETF、Test Issue 旗標直接排除；權證、權利、特別股、債券／票據、
  基金、SPAC、when-issued 與非營運股權的單位等依代號後綴與證券名稱排除。此處為日 K 收集名單，不是前端搜尋目錄。
- Nasdaq stock screener API：sector、industry、marketCap（英文分類原樣保留）。

Yahoo Finance
- v8 chart（日 K 歷史，close 為分割調整後收盤，與 data/*.csv 同口徑）、v7 quote（批次當日行情）。
"""
import math
import re
from datetime import date, datetime, timedelta, timezone

if __package__:
    from .yahoo_splits import parse_events
else:
    from yahoo_splits import parse_events

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None


# =========================================================================
# 共用
# =========================================================================
def number(value):
    """'1,255.00' / '+3.00' / '$227.52' / 12 → float；'--'、空白、NaN → None。"""
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        value = float(value)
        return value if math.isfinite(value) else None

    text = str(value).strip().replace(",", "").replace("$", "").replace("＋", "+")

    if text.startswith("X") or text.startswith("x"):
        # 證交所「X」表示除權息等不比價，數值仍是對參考價的漲跌
        text = text[1:]

    if not text or text in {"-", "--", "---", "N/A", "NA", "null", "None"}:
        return None

    try:
        value = float(text)
    except ValueError:
        match = re.search(r"[-+]?\d+(?:\.\d+)?", text)

        if not match:
            return None

        value = float(match.group(0))

    return value if math.isfinite(value) else None


def roc_date(value):
    """'1151007'（民國）/ '20261007' / '2026-10-07' / '115/10/07' → date；無法辨識回傳 None。"""
    text = re.sub(r"[^0-9]", "", str(value or ""))

    try:
        if len(text) == 7:
            return date(int(text[:3]) + 1911, int(text[3:5]), int(text[5:7]))

        if len(text) == 8:
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))

        if len(text) == 6 and "/" in str(value):
            return date(int(text[:2]) + 1911, int(text[2:4]), int(text[4:6]))

    except ValueError:
        return None

    return None


def first_value(record, *keys):
    for key in keys:
        value = record.get(key)

        if value is not None and str(value).strip():
            return str(value).strip()

    return ""


def first_matching(record, pattern):
    """第一個欄位名稱符合 pattern 且有值的欄位值（官方欄位名稱偶有改版時的容錯）。"""
    regex = re.compile(pattern)

    for key, value in record.items():
        if regex.search(str(key)) and value is not None and str(value).strip():
            return str(value).strip()

    return ""


class SourceFormatError(ValueError):
    """來源回應格式不符；訊息會寫進 Actions 日誌，需說清楚哪裡不符。"""


def require_records(payload, source):
    if not isinstance(payload, list):
        raise SourceFormatError(
            f"{source}：預期 JSON 陣列，實際是 {type(payload).__name__}"
            f"（前 120 字：{str(payload)[:120]!r}）"
        )

    records = [row for row in payload if isinstance(row, dict)]

    if payload and not records:
        raise SourceFormatError(f"{source}：陣列內沒有物件（第一筆：{str(payload[0])[:120]!r}）")

    return records


# =========================================================================
# 台股：產業別
# =========================================================================
# 證交所／櫃買中心「產業別」代碼（公開資訊觀測站 t187ap03_L / mopsfin_t187ap03_O 的產業別欄位使用同一套代碼）。
# 出處：臺灣證券交易所上市公司產業類別、證券櫃檯買賣中心上櫃公司產業類別（2023-07 新增 35–38 類、
# 16 類更名為「觀光餐旅」）。07「化學生技醫療」、13「電子工業」為已拆分的舊類別，只為容錯保留。
TW_INDUSTRY_NAMES = {
    "01": "水泥工業",
    "02": "食品工業",
    "03": "塑膠工業",
    "04": "紡織纖維",
    "05": "電機機械",
    "06": "電器電纜",
    "07": "化學生技醫療",
    "08": "玻璃陶瓷",
    "09": "造紙工業",
    "10": "鋼鐵工業",
    "11": "橡膠工業",
    "12": "汽車工業",
    "13": "電子工業",
    "14": "建材營造業",
    "15": "航運業",
    "16": "觀光餐旅",
    "17": "金融保險業",
    "18": "貿易百貨業",
    "19": "綜合",
    "20": "其他業",
    "21": "化學工業",
    "22": "生技醫療業",
    "23": "油電燃氣業",
    "24": "半導體業",
    "25": "電腦及週邊設備業",
    "26": "光電業",
    "27": "通信網路業",
    "28": "電子零組件業",
    "29": "電子通路業",
    "30": "資訊服務業",
    "31": "其他電子業",
    "32": "文化創意業",
    "33": "農業科技業",
    "34": "電子商務",
    "35": "綠能環保",
    "36": "數位雲端",
    "37": "運動休閒",
    "38": "居家生活",
    "80": "管理股票",
    "91": "存託憑證",
}
TDR_INDUSTRY_CODE = "91"


def tw_industry_name(value, unknown=None):
    """產業別代碼（'24'、'024'、24）→ 中文名稱；已是中文時原樣回傳；未知代碼記入 unknown（set）並回傳 None。"""
    text = str(value if value is not None else "").strip()

    if not text:
        return None

    if re.fullmatch(r"\d{1,3}", text):
        code = text[-2:].zfill(2)
        name = TW_INDUSTRY_NAMES.get(code)

        if name is None and unknown is not None:
            unknown.add(code)

        return name

    return text[:40]


# =========================================================================
# 台股：上市／上櫃公司基本資料
# =========================================================================
TW_CODE = re.compile(r"^[1-9][0-9]{3}$")


def _paid_in_capital(record):
    return number(
        first_matching(record, r"實收資本額")
        or first_value(record, "Paidin.Capital.NTDollars", "PaidInCapital", "PaidinCapital", "Capital")
    )


def _effective_par(record, shares):
    """實收資本額 ÷ 已發行股數：面額變更不動資本額，現金增資與私募則維持原面額。缺資料回傳 None。"""
    capital = _paid_in_capital(record)
    return round(capital / shares, 4) if capital and capital > 0 and shares else None


SPLIT_SHARE_JUMP = 1.5
SPLIT_SHARE_TOLERANCE = 0.02


def pending_split_multiple(listed, custody, par):
    """
    公司基本資料的股數比集保總股數多出整齊倍數（2、2.5、4…），且資本額除以股數已低於 10 元面額：
    面額變更已登記，新股可能尚未換發。回傳倍數；現金增資、私募（面額不變）與一般差距回傳 None。
    """
    if not listed or not custody or listed / custody < SPLIT_SHARE_JUMP or (par is not None and par >= 9.9):
        return None
    ratio = listed / custody
    multiple = round(ratio * 2) / 2
    return multiple if multiple >= 2 and abs(ratio / multiple - 1) <= SPLIT_SHARE_TOLERANCE else None


def custody_shares(document):
    """tw-chips.json（集保戶股權分散表第 17 級）→ {symbol: (最新資料日, 集保總股數)}。"""
    stocks = document.get("stocks") if isinstance(document, dict) else None
    result = {}
    for symbol, item in (stocks.items() if isinstance(stocks, dict) else ()):
        history = item.get("largeHolders") if isinstance(item, dict) else None
        latest = history[-1] if isinstance(history, list) and history else None
        total = latest.get("totalShares") if isinstance(latest, dict) else None
        if type(total) is int and total > 0 and isinstance(latest.get("date"), str):
            result[symbol] = (latest["date"], total)
    return result


def _shares_from_record(record):
    """已發行普通股數；沒有明確欄位時以實收資本額 ÷ 每股面額 − 特別股推算；都沒有回傳 None。"""
    explicit = number(
        first_matching(record, r"已發行普通股數")
        or first_value(
            record,
            "IssueShares", "IssuedShares", "IssuedCommonShares", "NumberOfSharesIssued",
            "CommonStockSharesIssued", "SharesIssued",
        )
    )

    if explicit is not None and explicit > 0:
        return int(round(explicit))

    capital = _paid_in_capital(record)
    par = number(
        first_matching(record, r"普通股每股面額")
        or first_value(record, "ParValueOfCommonStock", "ParValue")
    )

    if capital is None or capital <= 0 or par is None or par <= 0:
        return None

    preferred = number(
        first_matching(record, r"^特別股")
        or first_value(record, "PreferredStock.shares", "PreferredStock", "PreferredShares")
    ) or 0
    shares = capital / par - max(preferred, 0)

    return int(round(shares)) if shares > 0 else None


def parse_tw_companies(payload, exchange, unknown_industries=None):
    """
    t187ap03_L（exchange='TWSE'）或 mopsfin_t187ap03_O（'TPEx'）→ {symbol: {name, exchange, industry, shares, par}}。
    TDR、非 4 碼代號一律排除。
    """
    source = "t187ap03_L" if exchange == "TWSE" else "mopsfin_t187ap03_O"
    records = require_records(payload, source)
    suffix = "TW" if exchange == "TWSE" else "TWO"
    items = {}

    if records and not any(
        first_value(record, "公司代號", "SecuritiesCompanyCode", "CompanyCode", "Code") for record in records
    ):
        raise SourceFormatError(
            f"{source}：找不到公司代號欄位（公司代號／SecuritiesCompanyCode），第一筆欄位：{sorted(records[0])[:12]}"
        )

    for record in records:
        code = first_value(record, "公司代號", "SecuritiesCompanyCode", "CompanyCode", "Code")
        name = first_value(record, "公司簡稱", "CompanyAbbreviation", "公司名稱", "CompanyName", "Name")
        industry_raw = first_value(record, "產業別", "SecuritiesIndustryCode", "IndustryCode", "Industry")

        if not TW_CODE.match(code) or not name:
            continue

        if (
            str(industry_raw).strip().lstrip("0") == TDR_INDUSTRY_CODE
            or "存託憑證" in industry_raw
            or re.search(r"-DR$", name.upper())
            or code.startswith("91")
        ):
            continue

        shares = _shares_from_record(record)
        items[f"{code}.{suffix}"] = {
            "name": name,
            "exchange": exchange,
            "industry": tw_industry_name(industry_raw, unknown_industries),
            "shares": shares,
            "par": _effective_par(record, shares),
        }

    return items


def tw_companies_from_quotes(snapshot, exchange):
    """
    退路：公司基本資料取不到時，由當日行情推出普通股名單（4 碼、非 0 開頭、名稱不含 -DR），沒有產業與股數。
    """
    suffix = ".TW" if exchange == "TWSE" else ".TWO"
    items = {}

    for symbol, bar in (snapshot or {}).get("bars", {}).items():
        if not symbol.endswith(suffix):
            continue

        code = symbol.split(".")[0]
        name = bar.get("name") or ""

        if not TW_CODE.match(code) or code.startswith("91") or re.search(r"-DR$", name.upper()):
            continue

        items[symbol] = {"name": name, "exchange": exchange, "industry": None, "shares": None}

    return items


# =========================================================================
# 台股：每日全市場行情
# =========================================================================
def _tw_bar(code, name, day, open_, high, low, close, volume, change, suffix):
    return {
        "symbol": f"{code}.{suffix}",
        "name": name,
        "date": day.isoformat() if day else None,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        # 參考價（＝收盤 − 漲跌）：除權息、減資、分割時與前一日收盤不同
        "reference": (close - change) if close is not None and change is not None else None,
    }


def _tw_snapshot(bars, source):
    dates = sorted({bar["date"] for bar in bars.values() if bar["date"]})

    if not dates:
        raise SourceFormatError(f"{source}：沒有可辨識的資料日期（Date 欄位）")

    # 同一份行情只有一個資料日；混雜時以最多的為準
    counts = {}

    for bar in bars.values():
        if bar["date"]:
            counts[bar["date"]] = counts.get(bar["date"], 0) + 1

    as_of = max(counts, key=lambda day: (counts[day], day))

    return {
        "source": source,
        "date": as_of,
        "bars": {symbol: bar for symbol, bar in bars.items() if bar["date"] == as_of},
    }


def parse_twse_day_all(payload, fallback_date=None):
    """
    證交所 STOCK_DAY_ALL：OpenAPI（物件陣列：Date, Code, Name, TradeVolume, OpeningPrice, HighestPrice,
    LowestPrice, ClosingPrice, Change …）或 www.twse.com.tw 的 rwd JSON（date + fields + data）。
    → {"source", "date": 'YYYY-MM-DD', "bars": {symbol: bar}}（只留 4 碼代號）。
    """
    source = "TWSE STOCK_DAY_ALL"
    rows = []

    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        fields = [str(field).strip() for field in payload.get("fields") or []]
        day = roc_date(payload.get("date")) or fallback_date

        if not fields:
            raise SourceFormatError(f"{source}：rwd JSON 缺少 fields")

        for values in payload["data"]:
            if isinstance(values, list):
                # Official rows may omit unused trailing fields or have additional cells.
                record = dict(zip(fields, values, strict=False))
                record.setdefault("日期", day.isoformat() if day else "")
                rows.append(record)
    else:
        rows = require_records(payload, source)

    bars = {}

    for record in rows:
        code = first_value(record, "Code", "證券代號")

        if not TW_CODE.match(code):
            continue

        day = roc_date(first_value(record, "Date", "日期")) or fallback_date
        close = number(first_value(record, "ClosingPrice", "收盤價"))
        bars[f"{code}.TW"] = _tw_bar(
            code,
            first_value(record, "Name", "證券名稱"),
            day,
            number(first_value(record, "OpeningPrice", "開盤價")),
            number(first_value(record, "HighestPrice", "最高價")),
            number(first_value(record, "LowestPrice", "最低價")),
            close if close and close > 0 else None,
            number(first_value(record, "TradeVolume", "成交股數")),
            number(first_value(record, "Change", "漲跌價差")),
            "TW",
        )

    if rows and not bars:
        raise SourceFormatError(
            f"{source}：{len(rows)} 筆資料中沒有 4 碼證券代號（Code／證券代號），第一筆欄位：{sorted(rows[0])[:12]}"
        )

    return _tw_snapshot(bars, source)


def parse_tpex_daily_quotes(payload, fallback_date=None):
    """櫃買 tpex_mainboard_daily_close_quotes（Date, SecuritiesCompanyCode, CompanyName, Close, Change, Open, High, Low, TradingShares …）。"""
    source = "TPEx tpex_mainboard_daily_close_quotes"
    rows = require_records(payload, source)
    bars = {}

    for record in rows:
        code = first_value(record, "SecuritiesCompanyCode", "Code", "代號")

        if not TW_CODE.match(code):
            continue

        close = number(first_value(record, "Close", "ClosingPrice", "收盤"))
        bars[f"{code}.TWO"] = _tw_bar(
            code,
            first_value(record, "CompanyName", "SecuritiesCompanyName", "Name", "名稱"),
            roc_date(first_value(record, "Date", "日期")) or fallback_date,
            number(first_value(record, "Open", "OpeningPrice", "開盤")),
            number(first_value(record, "High", "HighestPrice", "最高")),
            number(first_value(record, "Low", "LowestPrice", "最低")),
            close if close and close > 0 else None,
            number(first_value(record, "TradingShares", "TradeVolume", "TradingVolume", "成交股數")),
            number(first_value(record, "Change", "漲跌")),
            "TWO",
        )

    if rows and not bars:
        raise SourceFormatError(
            f"{source}：{len(rows)} 筆資料中沒有 4 碼代號（SecuritiesCompanyCode），第一筆欄位：{sorted(rows[0])[:12]}"
        )

    return _tw_snapshot(bars, source)


# =========================================================================
# 美股：NasdaqTrader 名單（規則同 atlas/scripts/symbol-directory.ts）
# =========================================================================
def parse_pipe_table(text):
    lines = [line for line in str(text or "").lstrip("﻿").splitlines() if line.strip()]

    if not lines:
        return []

    header = [cell.strip() for cell in lines[0].split("|")]
    rows = []

    for line in lines[1:]:
        if line.startswith("File Creation Time"):
            continue

        cells = line.split("|")

        if len(cells) < len(header):
            continue

        rows.append({name: (cells[index] or "").strip() for index, name in enumerate(header)})

    return rows


US_SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,6}(?:-[A-Z0-9]{1,2})?$")
_US_DERIVATIVE_SUFFIX = re.compile(r"^(U|UN|WS|W|WI|WD|R|RT|CL|CV|PR|P[A-Z])$")


def normalize_us_symbol(raw):
    """BRK.B / BRK/B / BRK B → BRK-B；特別股、單位、權證、權利、when-issued 後綴 → None。"""
    symbol = str(raw or "").strip().upper()

    if not symbol or re.search(r"[$=+^#*!%~]", symbol):
        return None

    match = re.fullmatch(r"([A-Z][A-Z0-9]{0,6})(?:[./ ]([A-Z0-9]{1,3}))?", symbol)

    if not match:
        return None

    root, suffix = match.group(1), match.group(2)

    if suffix is None:
        return root

    if _US_DERIVATIVE_SUFFIX.match(suffix) or len(suffix) > 2:
        return None

    yahoo = f"{root}-{suffix}"

    return yahoo if US_SYMBOL.match(yahoo) else None


_EXCLUDE_NAME_PATTERNS = [
    (re.compile(r"\bwarrants?\b", re.I), "warrant"),
    (re.compile(r"\b(?:etfs?|etns?|exchange[- ]traded)\b", re.I), "etf"),
    (re.compile(r"\bfunds?\b", re.I), "fund"),
    (re.compile(r"\bpreferred\b|\bpref(?:erence)?\b|\bpfd\b|\bperpetual\b|\bcumulative\b|\bredeemable\b", re.I), "preferred"),
    (re.compile(r"%"), "fixed-income"),
    (re.compile(r"\bnotes?\b|\bdebentures?\b|\bbonds?\b|\bdue \d{4}\b|\bsenior secured\b|\bsubordinated\b", re.I), "debt"),
    # Trust certificates and exchangeable notes that carry the obligor's name; the marks are upper case.
    (re.compile(r"\b(?:ZONES|STRATS)\b|(?i:\btr(?:ust)? (?:ctfs?|certificates?)\b)"), "debt"),
    # A federal corporation without any stock: every listed TVA security is a power bond.
    (re.compile(r"\btennessee valley authority\b", re.I), "debt"),
    (re.compile(r"\bmunicipals?\b|\bclosed[- ]end\b|\btax[- ](?:free|advantaged?)\b", re.I), "fund"),
    # Registered closed-end funds (SEC assigns them no operating SIC) whose exact issuer name has no fund word.
    (re.compile(r"^(?:asa\s+gold and precious metals|barings participation investors|central securities corp|"
                r"destiny tech100|general american investors|pearl diver credit|pershing square usa|"
                r"sound point meridian capital|source capital, inc|tortoise energy infrastructure|"
                r"tri[- ]continental corp)", re.I), "fund"),
    (re.compile(r"\bgabelli\b[^|]*\b(?:trust|utility)\b|\broyce\b[^|]*\btrust\b", re.I), "fund"),
    (re.compile(r"\b(?:income|credit|dividend|yield|treasury|opportunit(?:y|ies)|municipal|bond)\b[^|]*\btrust\b", re.I), "fund"),
    (re.compile(r"acquisitions?(?: (?:[ivx]+|\d+))? (?:corp(?:oration)?|co|company|ltd|limited|inc)\b"
                r"|\bblank check\b|\bspac\b", re.I), "spac"),
    (re.compile(r"\bwhen[- ]issued\b|\bwhen issued\b", re.I), "when-issued"),
    (re.compile(r"\bcontingent value\b|\bescrow\b|\btest (?:stock|issue)\b", re.I), "other"),
]
_BENEFICIAL_INTEREST = re.compile(r"\bbeneficial interest\b", re.I)
_REAL_ASSET_TRUST = re.compile(r"realty|reit|royalty|propert|real estate|residential|apartment|hotel|lodging|mortgage", re.I)
# Exact exchange issue titles corroborated by the issuers' filings. Neither
# DHC's operating REIT nor CODI's operating holding company is a closed-end
# fund. Do not waive the fund gate for other shares of beneficial interest.
_OPERATING_TRUST_EQUITY = {
    "diversified healthcare trust - common shares of beneficial interest",
    "d/b/a compass diversified holdings shares of beneficial interest",
}
_UNITS = re.compile(r"\bunits?\b", re.I)
_OPERATING_UNITS = re.compile(r"\bcommon units?\b|\bpartnership units?\b", re.I)
# Verify the legal form before treating the underlying LP interest as equity.
# A standalone subscription unit may mention these receipts as components.
_LP_EQUITY_RECEIPTS = re.compile(
    r"\b(?:l\.p\.?|limited partnership)\s*(?:-\s*)?(?:class [a-z0-9]+\s+)?"
    r"(?:depositary units? representing limited partner interests|"
    r"depositary receipts? evidencing units? of limited partnership)$", re.I,
)
# A US-listed ADS whose units explicitly consist only of equity share
# classes (KOF), not a unit made up of shares plus subscription rights.
_ADS_EQUITY_UNITS = re.compile(
    r"\bamerican depositary shares?, each representing \d+ units? "
    r"\(each unit consists of \d+ (?:series|class) [a-z0-9]+ shares? and "
    r"\d+ (?:series|class) [a-z0-9]+ shares?\)$", re.I,
)
_RIGHTS = re.compile(r"\brights?\b", re.I)
_COMMON = re.compile(r"\bcommon (?:stock|shares)\b|\bordinary shares\b", re.I)
# An ADS can describe the right inherent in *each share*, not a separately
# traded subscription right. Require the complete receipt clause, through
# the underlying equity class. Never waive any preferred/unit/warrant test.
_ADS_EQUITY_RIGHT = re.compile(
    r"\bamerican depositary shares?\s*[, (]+each representing the right to receive "
    r"(?:[a-z]+\s+)?(?:\(\d+\)|\d+) (?:series|class) [a-z0-9]+ (?:ordinary )?shares?\s*\)?$",
    re.I,
)


def us_exclusion_reason(name):
    """不列入的原因（warrant / etf / fund / preferred / debt / spac / unit / right …），營運公司股權回傳 None。"""
    name = str(name or "")

    for pattern, reason in _EXCLUDE_NAME_PATTERNS:
        if pattern.search(name):
            return reason

    if (_BENEFICIAL_INTEREST.search(name) and not _REAL_ASSET_TRUST.search(name)
            and " ".join(name.casefold().split()) not in _OPERATING_TRUST_EQUITY):
        return "fund"

    units_name = _LP_EQUITY_RECEIPTS.sub("", _ADS_EQUITY_UNITS.sub("", name))
    if _UNITS.search(units_name) and not _OPERATING_UNITS.search(units_name):
        return "unit"

    # Remove only the descriptive suffix; a genuine rights issue named in
    # the preceding part must still be rejected.
    rights_name = _ADS_EQUITY_RIGHT.sub("", name)
    if _RIGHTS.search(rights_name) and not _COMMON.search(rights_name):
        return "right"

    return None


_NAME_SUFFIX = re.compile(
    r"\s*[,-]?\s*(?:new\s+)?(?:(?:class|series)\s+[a-z0-9]+\s+)?(?:common\s+(?=shares of beneficial interest|units?\b))?"
    r"(?:common stock|common shares?|ordinary shares?|common units?(?:\s+representing.*)?|limited partnership units?.*|"
    r"subordinate voting shares?|voting shares?|shares of beneficial interest|american depositary shares?.*|"
    r"american depository shares?.*|american depositary receipts?.*|sponsored adr.*|depositary shares?.*|ads|adr|shares|stock)\s*$",
    re.I,
)


def clean_us_name(raw):
    name = str(raw or "").strip()
    dash = name.find(" - ")

    if dash > 0:
        name = name[:dash]

    for _ in range(2):
        name = _NAME_SUFFIX.sub("", name).strip()

    return name.rstrip(" ,") or str(raw or "").strip()


US_OTHER_EXCHANGES = {
    "A": "NYSE American",
    "F": "TXSE",  # UTP 2026-13: Texas Stock Exchange, not NYSE Texas (M).
    "N": "NYSE",
    "P": "NYSE Arca",
    "Z": "Cboe BZX",
    "V": "IEX",
}


DIRECTORY_MAX_DAYS = 5  # the longest run of closed days around a long weekend


def _current_directory(text, today):
    """Require the New York directory footer from this UTC run day or the previous day.

    Nasdaq writes no new file while the exchange is closed: after 1 January 2027 the 31 December
    file was still the current one, and calling it old dropped CEG, SNDK, ITUB and five others.
    An older footer therefore stands as long as no trading day has passed since.
    """
    footer = re.search(r"(?m)^File Creation Time:\s*(\d{10}:\d{2})\|", text)
    if not today or not footer:
        return False
    try:
        written, run = datetime.strptime(footer[1], "%m%d%Y%H:%M").date(), date.fromisoformat(today)
        behind = (run - written).days
        if behind in (0, 1):
            return True
        if not 1 < behind <= DIRECTORY_MAX_DAYS:
            return False
        if __package__:  # pandas and the exchange calendar, only for this rare check
            from .market_sessions import exchange_sessions
        else:
            from market_sessions import exchange_sessions
        between = {(written + timedelta(days=i)).isoformat() for i in range(1, behind)}
        return not between & exchange_sessions("us", written.isoformat(), today)
    except ValueError:
        return False


_BLANK_CHECK = re.compile(r"^(?:blank[ -]checks?(?: (?:companies|corporations))?|"
                          r"special purpose acquisition (?:companies|company|corporations|corporation))$", re.I)
_UNCLASSIFIED = {"", "miscellaneous", "other", "unknown", "n/a"}
# Nasdaq screener label of SIC 6726/6733 investment trusts; BDCs, REITs and royalty trusts have their own labels.
_FUND_INDUSTRY = "trusts except educational religious and charitable"
# A blank-check share redeems at its trust value, so it trades here until the merger closes.
SPAC_TRUST_PRICE = (9.5, 11.5)
_SEC_NAME_TAIL = re.compile(r"(?:\s*/\s*[a-z]{2,8}/?|\s*\([^)]*\))+\s*$", re.I)
SEC_BLANK_CHECK_SIC = 6770


_LEGAL_FORMS = {"corporation": "corp", "company": "co", "limited": "ltd", "incorporated": "inc"}


def _issuer_key(value):
    # SEC writes "Apex Treasury Corp" where the exchange writes "Apex Treasury Corporation".
    words = re.findall(r"[a-z0-9]+", clean_us_name(value).casefold())
    return "".join(_LEGAL_FORMS.get(word, word) for word in words)


def _sec_receipts(progress):
    """Yields (Yahoo symbol, cik, sic, entity name) from the stored SEC submissions receipts."""
    issuers = progress.get("issuers") if isinstance(progress, dict) else None
    for cik, issuer in (issuers.items() if isinstance(issuers, dict) else ()):
        evidence = issuer.get("screeningEvidence") if isinstance(issuer, dict) else None
        if not isinstance(evidence, dict) or evidence.get("cik") != cik:
            continue
        sic, name, tickers = evidence.get("sic"), evidence.get("entityName"), evidence.get("submissionsTickers")
        if type(sic) is not int or not isinstance(tickers, list):
            continue
        for ticker in tickers:
            symbol = normalize_us_symbol(ticker) if isinstance(ticker, str) else None
            if symbol:
                yield symbol, cik, sic, name


def sec_operating_symbols(progress):
    """Tickers whose SEC receipt shows an operating SIC; a stale Nasdaq "Blank Checks" label never drops them."""
    return {symbol for symbol, _, sic, _ in _sec_receipts(progress) if sic not in (0, SEC_BLANK_CHECK_SIC)}


def sec_blank_check_issuers(progress):
    """
    SEC issuer screen (docs/report/fundamentals/us-market-progress.json) →
    {ticker: {"cik", "name"}} only where SEC submissions.sic == 6770.

    The screen stores the SEC submissions receipt per CIK. A ticker listed by
    several CIKs with different SIC codes is ambiguous and never returned.
    """
    seen = {}
    for symbol, cik, sic, name in _sec_receipts(progress):
        receipt = ({"cik": cik, "name": _SEC_NAME_TAIL.sub("", name).strip()}
                   if sic == SEC_BLANK_CHECK_SIC and isinstance(name, str) and name.strip() else None)
        seen.setdefault(symbol, []).append(receipt)
    return {symbol: rows[0] for symbol, rows in seen.items() if len(rows) == 1 and rows[0]}


def _directory_exclusion(name, peer, sec_receipt=None, sec_operating=None):
    """
    peer: this run's screener row ({} when the screener lacks the symbol), None without a same-day directory
    and screener. sec_operating: whether SEC shows an operating SIC, None when the SEC screen is unavailable.
    """
    original = us_exclusion_reason(name)
    identity = _issuer_key(name)
    if peer is None or not identity:
        return original
    industry = peer.get("industry")
    value = industry.strip() if isinstance(industry, str) else ""
    listed_blank_check = bool(_BLANK_CHECK.fullmatch(value))
    unclassified = value.casefold() in _UNCLASSIFIED
    at_trust_value = SPAC_TRUST_PRICE[0] <= (number(peer.get("lastSale")) or 0) <= SPAC_TRUST_PRICE[1]
    # A new exclusion needs SEC's own SIC 6770 for the same issuer name. The
    # cached SEC receipt can predate a merger, so this run's screener must not
    # show an operating industry for it, unless the share still trades at trust value.
    if (sec_receipt and _issuer_key(sec_receipt.get("name")) == identity
            and (listed_blank_check or unclassified or at_trust_value)):
        return "spac-classification" if original in (None, "spac") else original
    # The remaining rules use the peer's own fields, so its name must be the same
    # issue. An old SPAC ticker can already belong to a different operating company.
    peer_name = _issuer_key(peer.get("name"))
    if peer_name and (peer_name.startswith(identity) or identity.startswith(peer_name)) and original is None:
        if value.casefold() == _FUND_INDUSTRY and not _REAL_ASSET_TRUST.search(name):
            return "fund"
        # Too new for the SEC screen: the label alone can outlive a merger, the trust price does not.
        if listed_blank_check and sec_operating is False and at_trust_value:
            return "spac-classification"
    if peer_name != identity or listed_blank_check or sec_receipt:
        return original
    if original == "spac" and peer.get("sector") and peer.get("marketCap") and peer.get("lastSale"):
        if not unclassified and not at_trust_value:
            return None  # corroborated operating issuer; a legacy name is not a listing type
    return original


def _confirmed_common(row, screener):
    # A few seasoned Nasdaq issuers carry a legacy When-Issued description.
    # Never admit a WI instrument just because its base ticker is active. Match
    # the exact unsuffixed security and issuer against this run's second feed.
    symbol = row.get("Symbol", "")
    match = re.fullmatch(r"(.+) - Common Stock When-Issued", row.get("Security Name", ""), re.I)
    if (not match or not re.fullmatch(r"[A-Z]{1,4}", symbol)
            or row.get("Financial Status") != "N" or row.get("ETF") != "N"
            or row.get("Test Issue") != "N" or row.get("NextShares") != "N"):
        return False
    peer = screener.get(symbol) or {}
    expected = match[1] + " Common Stock"
    return (str(peer.get("name")).strip().casefold() == expected.casefold()
            and us_exclusion_reason(expected) is None
            and (number(peer.get("lastSale")) or 0) > 0
            and (number(peer.get("marketCap")) or 0) > 0)


def listed_class_candidates(nasdaq_text, other_text, today):
    """Ambiguous, current primary-list issues only; never review derivative/ETF/test instruments."""
    from scripts.us_listed_equity import candidate
    out = {}
    for text, nasdaq in ((nasdaq_text, True), (other_text, False)):
        if not _current_directory(text, today):
            continue
        for row in parse_pipe_table(text):
            if row.get("Test Issue") != "N" or row.get("ETF") != "N":
                continue
            # D (deficient) and E (delinquent) are not delistings. Keep the
            # usual last-trade, volume and history gates on all these stocks.
            if nasdaq and (row.get("NextShares") != "N" or row.get("Financial Status") not in ("N", "D", "E")):
                continue
            symbol = normalize_us_symbol(row.get("Symbol") if nasdaq else (row.get("ACT Symbol") or row.get("CQS Symbol")))
            exchange = "NASDAQ" if nasdaq else US_OTHER_EXCHANGES.get(row.get("Exchange"))
            name = row.get("Security Name", "")
            kind = candidate(name, us_exclusion_reason(name))
            if symbol and exchange in ("NASDAQ", "NYSE", "NYSE American") and kind:
                out[symbol] = (name, exchange, kind)
    return out


def parse_us_listed(nasdaq_text, other_text, excluded=None, *, current_screener=None, today=None,
                    sec_blank_checks=None, sec_operating=None, proved_classes=None):
    """
    nasdaqlisted.txt + otherlisted.txt → {symbol: {name, exchange}}。
    excluded（dict）累計排除原因：test / etf / symbol / 名稱規則的原因。
    sec_blank_checks：sec_blank_check_issuers() 的 SEC SIC 6770 收據，只在同次目錄新鮮時使用。
    sec_operating：SEC 顯示為營運公司（非 6770）的代號；沒有 SEC 篩選資料時為空。
    """
    sec_blank_checks = sec_blank_checks or {}
    items = {}
    excluded = excluded if excluded is not None else {}

    def drop(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    nasdaq_rows = parse_pipe_table(nasdaq_text)
    other_rows = parse_pipe_table(other_text)

    if nasdaq_text and nasdaq_rows and "Symbol" not in nasdaq_rows[0]:
        raise SourceFormatError(f"nasdaqlisted.txt：缺少 Symbol 欄，表頭為 {list(nasdaq_rows[0])[:8]}")

    if other_text and other_rows and "ACT Symbol" not in other_rows[0] and "CQS Symbol" not in other_rows[0]:
        raise SourceFormatError(f"otherlisted.txt：缺少 ACT Symbol 欄，表頭為 {list(other_rows[0])[:8]}")

    corroborate = current_screener and _current_directory(nasdaq_text, today)
    corroborate_other = current_screener and _current_directory(other_text, today)

    class_candidates = listed_class_candidates(nasdaq_text, other_text, today) if proved_classes else {}

    def exclusion(name, symbol, corroborated, exchange):
        evidence = (proved_classes or {}).get(symbol) or {}
        candidate = class_candidates.get(symbol)
        if (candidate and candidate[:2] == (name, exchange) and evidence.get("name") == name
                and evidence.get("exchange") == exchange and evidence.get("title")
                and not sec_blank_checks.get(symbol)):
            return None
        return _directory_exclusion(name, current_screener.get(symbol) or {} if corroborated else None,
                                    sec_blank_checks.get(symbol), symbol in sec_operating if sec_operating else None)

    for row in nasdaq_rows:
        if row.get("Test Issue") == "Y":
            drop("test")
            continue

        if row.get("ETF") == "Y" or row.get("NextShares") == "Y":
            drop("etf")
            continue

        name = row.get("Security Name", "")
        symbol = normalize_us_symbol(row.get("Symbol", ""))
        reason = exclusion(name, symbol, corroborate, "NASDAQ")

        if reason and not (reason == "when-issued" and corroborate and _confirmed_common(row, current_screener)):
            drop(reason)
            continue

        if not symbol:
            drop("symbol")
            continue

        items.setdefault(symbol, {"name": clean_us_name(name), "exchange": "NASDAQ"})

    for row in other_rows:
        if row.get("Test Issue") == "Y":
            drop("test")
            continue

        if row.get("ETF") == "Y":
            drop("etf")
            continue

        exchange = US_OTHER_EXCHANGES.get(row.get("Exchange", ""))

        if not exchange:
            drop("exchange")
            continue

        name = row.get("Security Name", "")
        symbol = normalize_us_symbol(row.get("ACT Symbol") or row.get("CQS Symbol") or "")
        reason = exclusion(name, symbol, corroborate_other, exchange)

        if reason:
            drop(reason)
            continue

        # Only explicit equity descriptions on this new venue. The same file
        # lists unqualified capital-trust debt (e.g. DDT), too.
        if exchange == "TXSE" and not (_COMMON.search(name) or _OPERATING_UNITS.search(name)
                                        or re.search(r"\bAmerican depositary shares?\b", name, re.I)):
            drop("unclassified")
            continue

        if not symbol:
            drop("symbol")
            continue

        items.setdefault(symbol, {"name": clean_us_name(name), "exchange": exchange})

    return items


# =========================================================================
# 美股：Nasdaq stock screener（sector / industry / marketCap）
# =========================================================================
def parse_nasdaq_screener(payload):
    """
    api.nasdaq.com/api/screener/stocks?tableonly=true&download=true →
    {symbol: {name, sector, industry, marketCap, lastSale, country}}（symbol 已轉成 Yahoo 寫法）。
    """
    source = "Nasdaq screener"

    if not isinstance(payload, dict):
        raise SourceFormatError(f"{source}：預期 JSON 物件，實際是 {type(payload).__name__}")

    data = payload.get("data")

    if not isinstance(data, dict):
        status = payload.get("status")
        raise SourceFormatError(f"{source}：缺少 data（status={str(status)[:160]}）")

    rows = data.get("rows")

    if rows is None and isinstance(data.get("table"), dict):
        rows = data["table"].get("rows")

    if not isinstance(rows, list):
        raise SourceFormatError(f"{source}：data.rows 不是陣列（data 欄位：{sorted(data)[:8]}）")

    items = {}

    for row in rows:
        if not isinstance(row, dict):
            continue

        symbol = normalize_us_symbol(row.get("symbol"))

        if not symbol:
            continue

        def text(key, *, row=row):
            value = str(row.get(key) or "").strip()
            return value[:60] if value and value.lower() not in {"n/a", "na", "-"} else None

        market_cap = number(row.get("marketCap"))
        last_sale = number(row.get("lastsale"))
        items[symbol] = {
            "name": text("name"),
            "sector": text("sector"),
            "industry": text("industry"),
            "marketCap": market_cap if market_cap and market_cap > 0 else None,
            "lastSale": last_sale if last_sale and last_sale > 0 else None,
            "country": text("country"),
        }

    return items


def implied_shares(market_cap, last_sale):
    """Nasdaq 的市值 ÷ 其最後成交價 → 流通股數（用我們的收盤價重算市值，與 asOf 一致）。"""
    if not market_cap or not last_sale or market_cap <= 0 or last_sale <= 0:
        return None

    return int(round(market_cap / last_sale))


# =========================================================================
# Yahoo Finance
# =========================================================================
MARKET_TIMEZONES = {"TW": "Asia/Taipei", "US": "America/New_York"}


def _zone(name):
    if ZoneInfo is None:
        return None

    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - unknown zone names fall back to the gmtoffset
        return None


def local_day(timestamp, timezone_name=None, gmtoffset=None):
    """Unix 秒 → 交易所當地日期。"""
    zone = _zone(timezone_name) if timezone_name else None

    if zone is not None:
        return datetime.fromtimestamp(int(timestamp), zone).date()

    offset = int(gmtoffset or 0)
    return (datetime.fromtimestamp(int(timestamp), timezone.utc) + timedelta(seconds=offset)).date()


def parse_yahoo_chart(payload, symbol="", *, require_unique_daily=False):
    """
    v8 chart 日 K → (rows, splits, meta)。
    rows：[(YYYY-MM-DD, open, high, low, close, volume)] 依日期排序、同日取最後一筆；
    未知成交量保留 None，由快取區分缺值與真實 0 量。close 是 Yahoo 分割調整後、未含股利還原的收盤（同 data/*.csv）。
    splits：[(YYYY-MM-DD, numerator, denominator)]。無資料時 rows 為空串列。
    The Sydney archive opts into an explicit 1d packet and excludes all same-session siblings.
    """
    chart = (payload or {}).get("chart") if isinstance(payload, dict) else None

    if not isinstance(chart, dict):
        raise SourceFormatError(f"Yahoo chart {symbol}：缺少 chart 物件")

    if chart.get("error"):
        error = chart["error"]
        description = error.get("description") if isinstance(error, dict) else error
        raise SourceFormatError(f"Yahoo chart {symbol}：{str(description)[:160]}")

    results = chart.get("result")

    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return [], [], {}

    result = results[0]
    meta = result.get("meta") or {}
    zone_name = meta.get("exchangeTimezoneName")
    gmtoffset = meta.get("gmtoffset")
    timestamps = result.get("timestamp") or []
    if require_unique_daily and meta.get("dataGranularity") != "1d":
        raise SourceFormatError(f"Yahoo chart {symbol}: expected explicitly daily bars")
    quotes = ((result.get("indicators") or {}).get("quote") or [{}])[0] or {}
    columns = [quotes.get(key) or [] for key in ("open", "high", "low", "close", "volume")]
    rows = {}
    ambiguous = set()
    if require_unique_daily:
        seen = set()
        for stamp in timestamps:
            day = local_day(stamp, zone_name, gmtoffset)
            if day in seen:
                ambiguous.add(day)
            seen.add(day)

    for index, stamp in enumerate(timestamps):
        try:
            values = [column[index] if index < len(column) else None for column in columns]
        except TypeError:
            continue

        open_, high, low, close, volume = (number(value) for value in values)

        session = local_day(stamp, zone_name, gmtoffset)
        if session in ambiguous:
            continue
        day = session.isoformat()
        rows[day] = (day, open_, high, low, close, volume)

    events = result.get("events")
    splits = parse_events(events.get("splits") if isinstance(events, dict) else None,
                          lambda stamp: local_day(stamp, zone_name, gmtoffset).isoformat())

    return [rows[day] for day in sorted(rows)], sorted(splits), meta


def parse_yahoo_quotes(payload, market_of):
    """
    v7 quote → {symbol: bar}；bar：{date, open, high, low, close, volume, previousClose, marketState,
    shares, marketCap, quoteType}。開高低收不完整的報價略過（沒有成交或資料未齊）。
    market_of(symbol) → 'TW' / 'US'，用來決定日期的時區。
    """
    response = (payload or {}).get("quoteResponse") if isinstance(payload, dict) else None

    if not isinstance(response, dict):
        raise SourceFormatError("Yahoo quote：缺少 quoteResponse")

    if response.get("error"):
        raise SourceFormatError(f"Yahoo quote：{str(response['error'])[:160]}")

    bars = {}

    for quote in response.get("result") or []:
        if not isinstance(quote, dict):
            continue

        symbol = str(quote.get("symbol") or "").upper()
        stamp = quote.get("regularMarketTime")

        if not symbol or stamp is None:
            continue

        if isinstance(stamp, dict):
            stamp = stamp.get("raw")

        def value(key, *, quote=quote):
            raw = quote.get(key)
            return number(raw.get("raw") if isinstance(raw, dict) else raw)

        open_, high, low, close = (
            value("regularMarketOpen"), value("regularMarketDayHigh"),
            value("regularMarketDayLow"), value("regularMarketPrice"),
        )

        zone_name = quote.get("exchangeTimezoneName") or MARKET_TIMEZONES.get(market_of(symbol))

        offset = quote.get("gmtOffSetMilliseconds")

        try:
            day = local_day(number(stamp), zone_name, offset / 1000 if isinstance(offset, (int, float)) else None)
        except (TypeError, ValueError, OverflowError):
            continue

        bars[symbol] = {
            "symbol": symbol,
            "date": day.isoformat(),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": value("regularMarketVolume"),
            "previousClose": value("regularMarketPreviousClose"),
            "regularMarketTime": number(stamp),
            "marketState": quote.get("marketState"),
            "shares": value("sharesOutstanding"),
            "marketCap": value("marketCap"),
            "quoteType": quote.get("quoteType"),
        }

    return bars

