"""Read comparable day-session positions from TAIFEX's two public CSV reports."""

from __future__ import annotations

import calendar
import csv
import io
import re
import time
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = "https://www.taifex.com.tw/cht/3"
INCEPTION = date(2024, 7, 29)
PRODUCTS = {"TMF": ("TMF", "微型臺指期貨"), "MTX": ("MXF", "小型臺指期貨")}
ACTORS = frozenset({"自營商", "投信", "外資及陸資"})
MARKET_COLUMNS = tuple(
    "交易日期,契約,到期月份(週別),開盤價,最高價,最低價,收盤價,漲跌價,漲跌%,成交量,結算價,"
    "未沖銷契約數,最後最佳買價,最後最佳賣價,歷史最高價,歷史最低價,是否因訊息面暫停交易,"
    "交易時段,價差對單式委託成交量".split(",")
)
INSTITUTION_COLUMNS = tuple(
    "日期,商品名稱,身份別,多方交易口數,多方交易契約金額(千元),空方交易口數,空方交易契約金額(千元),"
    "多空交易口數淨額,多空交易契約金額淨額(千元),多方未平倉口數,多方未平倉契約金額(千元),"
    "空方未平倉口數,空方未平倉契約金額(千元),多空未平倉口數淨額,多空未平倉契約金額淨額(千元)".split(",")
)
EXPIRY = re.compile(r"20[0-9]{2}(?:0[1-9]|1[0-2])(?:W[1245])?")
MAX_WIRE_BYTES = 24 * 1024 * 1024
MAX_CSV_BYTES = 220 * 1024 * 1024

PositionData = dict[date, dict[str, dict[str, int]]]
# Each (date, product) -> expiry -> (daily settlement price, open interest).
MarketRows = dict[tuple[date, str], dict[str, tuple[int, int]]]
InstitutionRows = dict[tuple[date, str], tuple[int, int]]


class SourceError(RuntimeError):
    """Missing, malformed, incomplete or out-of-scope TAIFEX data."""


def _fetch(endpoint: str, parameters: dict[str, str | int]) -> bytes:
    request = Request(
        f"{BASE}/{endpoint}?{urlencode(parameters)}",
        headers={"User-Agent": "Atlas/TAIFEX-public-daily-statistics"},
    )
    for attempt in range(2):
        try:
            with urlopen(request, timeout=30) as response:
                if response.geturl().split("?", 1)[0] != request.full_url.split("?", 1)[0]:
                    raise SourceError("TAIFEX redirected away from the public data endpoint")
                body = response.read(MAX_WIRE_BYTES + 1)
        except HTTPError as exc:
            # Never retry denial/rate limits or an explicit Retry-After; the next
            # normal schedule is the opportunity to check again.
            if attempt or exc.code not in {500, 502, 503, 504} or exc.headers.get("Retry-After"):
                raise SourceError(f"TAIFEX {endpoint} {parameters}: HTTP {exc.code}") from exc
        except (URLError, OSError, HTTPException) as exc:
            if attempt:
                raise SourceError(f"TAIFEX {endpoint} {parameters}: {exc}") from exc
        else:
            if not body or len(body) > MAX_WIRE_BYTES:
                raise SourceError(f"TAIFEX {endpoint}: empty or oversized response")
            return body
        time.sleep(2)
    raise AssertionError("unreachable TAIFEX retry state")



def _rows(
    body: bytes, columns: tuple[str, ...], *, allow_no_data_html: bool = False
) -> Iterator[tuple[str, ...]]:
    if allow_no_data_html and body.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        # The range download emits this exact JS alert on a genuine no-data response.
        if b'alert("' + "查無資料".encode() + b'")' in body:
            return
    if columns is MARKET_COLUMNS and body.endswith(b"\r\n\x1a"):
        # The annual exchange ZIPs append a standalone DOS EOF byte.
        body = body[:-1]
    try:
        rows = csv.reader(io.StringIO(body.decode("cp950"), newline=""), strict=True)
        if tuple(next(rows, ())) != columns:
            raise SourceError("Unexpected TAIFEX CSV schema")
        for row in rows:
            if not row:
                continue
            # The market file uses a trailing comma in data rows only.
            if columns is MARKET_COLUMNS and len(row) == len(columns) + 1 and row[-1] == "":
                row.pop()
            if len(row) != len(columns):
                raise SourceError("Unexpected TAIFEX CSV row width")
            yield tuple(field.strip() for field in row)
    except (UnicodeError, csv.Error) as exc:
        raise SourceError("Cannot decode TAIFEX CSV") from exc


def _day(raw: str) -> date:
    if not re.fullmatch(r"20[0-9]{2}/[0-9]{2}/[0-9]{2}", raw):
        raise SourceError(f"Unexpected TAIFEX date: {raw!r}")
    try:
        return date.fromisoformat(raw.replace("/", "-"))
    except ValueError as exc:
        raise SourceError(f"Invalid TAIFEX trading date: {raw!r}") from exc


def _number(raw: str, *, signed: bool = False) -> int:
    if not re.fullmatch(r"-?[0-9]{1,9}" if signed else r"[0-9]{1,9}", raw):
        raise SourceError(f"Invalid TAIFEX contract count or price: {raw!r}")
    return int(raw)


def parse_market_csv(
    body: bytes, start: date, end: date, *, product: str | None = None, archive_year: int | None = None
) -> MarketRows:
    """Read single-leg, regular-session market rows; don't infer a phase from volume."""
    results: MarketRows = defaultdict(dict)
    references: dict[tuple[date, str], set[str]] = defaultdict(set)
    observed_rows = set()
    for raw_day, symbol, expiry, *values in _rows(body, MARKET_COLUMNS):
        if product is not None and product != symbol:
            raise SourceError(f"Unexpected product in {product} market download")
        if symbol not in PRODUCTS:
            if archive_year is not None:
                continue
            raise SourceError(f"Unexpected market product: {symbol!r}")
        day = _day(raw_day)
        if archive_year is not None and day.year == archive_year and not start <= day <= end:
            continue
        if (archive_year is not None and day.year != archive_year) or not start <= day <= end:
            raise SourceError(f"Market date {day} outside its download scope")
        settlement, oi, session = values[7], values[8], values[14]
        if session not in {"一般", "盤後"}:
            raise SourceError(f"Unknown TAIFEX trading phase on {day}: {session!r}")
        legs = expiry.split("/")
        if len(legs) not in {1, 2} or any(not EXPIRY.fullmatch(leg) for leg in legs):
            raise SourceError(f"Unexpected {symbol} expiry on {day}: {expiry!r}")
        if symbol == "TMF" and any("W" in leg for leg in legs):
            raise SourceError(f"Unexpected weekly TMF contract on {day}")
        key = day, symbol
        occurrence = key, expiry, session
        if occurrence in observed_rows:
            raise SourceError(f"Duplicate {symbol} {expiry} {session} on {day}")
        observed_rows.add(occurrence)
        if len(legs) == 2 or session == "盤後":
            if oi != "-":
                raise SourceError(f"Unexpected night/spread open interest for {symbol} {expiry} on {day}")
            references[key].update(legs)
            continue
        results[key][expiry] = _number(settlement), _number(oi)
    for key, expected in references.items():
        if not expected <= results.get(key, {}).keys():
            raise SourceError(f"Regular-session expiries referenced but missing at {key}")
    return dict(results)


def parse_institution_csv(body: bytes, start: date, end: date, product: str) -> InstitutionRows:
    """Require the same exact three distinct institutional groups every day."""
    actors: dict[tuple[date, str], dict[str, tuple[int, int]]] = defaultdict(dict)
    for row in _rows(body, INSTITUTION_COLUMNS, allow_no_data_html=True):
        day = _day(row[0])
        if not start <= day <= end or row[1] != PRODUCTS[product][1]:
            raise SourceError(f"Unexpected institution date or product: {day}, {row[1]!r}")
        if row[2] not in ACTORS or row[2] in actors[day, product]:
            raise SourceError(f"Unknown or duplicate institutional group for {product} on {day}")
        long, short = _number(row[9]), _number(row[11])
        if long - short != _number(row[13], signed=True):
            raise SourceError(f"Inconsistent institutional net for {product} on {day}")
        actors[day, product][row[2]] = long, short
    results = {}
    for key, values in actors.items():
        if values.keys() != ACTORS:
            raise SourceError(f"Incomplete institutional groups at {key}")
        results[key] = sum(long for long, _ in values.values()), sum(short for _, short in values.values())
    return results


def _month_number(day: date) -> int:
    return day.year * 12 + day.month - 1


def _month_code(index: int) -> str:
    year, offset = divmod(index, 12)
    return f"{year:04d}{offset + 1:02d}"


def _nominal_expiry(expiry: str) -> date | None:
    year, month = int(expiry[:4]), int(expiry[4:6])
    nth_wed = int(expiry[-1]) if "W" in expiry else 3
    first_wed = 1 + (calendar.WEDNESDAY - date(year, month, 1).weekday()) % 7
    day = first_wed + (nth_wed - 1) * 7
    return date(year, month, day) if day <= calendar.monthrange(year, month)[1] else None


def _monthly_strip(day: date, previous_session: date) -> set[str]:
    # Three near months and the subsequent three quarters. A newly listed
    # month replaces the expiring month on the NEXT open session.
    start = _month_number(day)
    nominal = _nominal_expiry(_month_code(start))
    if previous_session >= nominal:
        start += 1
    first_quarter = start + 3 + (2 - (start + 3) % 3) % 3
    return {_month_code(m) for m in range(start, start + 3)} | {
        _month_code(m) for m in range(first_quarter, first_quarter + 9, 3)
    }


def _weekly_strip(day: date, previous_session: date) -> set[str]:
    # TAIFEX contractName1: W1/W2/W4/W5 list 14 days before nominal
    # expiry, and both listing and expiry advance to the next open
    # session if their scheduled Wednesday is a holiday.
    last = day + timedelta(days=14)
    codes = set()
    for m in range(_month_number(previous_session), _month_number(last) + 1):
        for week in (1, 2, 4, 5):
            code = f"{_month_code(m)}W{week}"
            nominal = _nominal_expiry(code)
            if nominal is not None and previous_session < nominal <= last:
                codes.add(code)
    return codes


def combine_positions(
    market: MarketRows, institutions: InstitutionRows, *, previous_session: date
) -> PositionData:
    """Match sources and sum every outstanding expiry once.

    TAIFEX 7_12_help.htm §9 excludes contracts expiring today from institutional OI;
    §14 includes weekly MTX. Its daily market CSV still prints pre-expiration OI on
    that contract but records a zero daily settlement price. Require that marker
    to agree exactly with the expected expiry date adjusted for the session calendar.
    The marker was cross-checked against TAIFEX's expiry delivery history.
    """
    market_keys, institutional_keys = market.keys(), institutions.keys()
    if market_keys != institutional_keys:
        difference = sorted(market_keys ^ institutional_keys)
        raise SourceError(f"Market and institutional dates/products disagree: {difference[:6]}")
    output: PositionData = {}
    for day in sorted({day for day, _ in market}):
        if previous_session >= day:
            raise SourceError(f"Previous session must precede market date {day}")
        if any((day, symbol) not in market for symbol in PRODUCTS):
            raise SourceError(f"Missing futures product on {day}")
        monthly = _monthly_strip(day, previous_session)
        weekly = _weekly_strip(day, previous_session)
        same_day = {}
        for sym in PRODUCTS:
            vols = market[day, sym]
            expected = monthly | (weekly if sym == "MTX" else set())
            if vols.keys() != expected:
                raise SourceError(
                    f"Incomplete or unexpected {sym} strip on {day}: "
                    f"missing {sorted(expected - vols.keys())}, unexpected {sorted(vols.keys() - expected)}"
                )
            total = 0
            for expiry, (settlement, oi) in vols.items():
                nominal_expiry = _nominal_expiry(expiry)
                if nominal_expiry is None:
                    raise SourceError(f"Invalid expiry {sym} {expiry}")
                expires_today = previous_session < nominal_expiry <= day
                if (settlement == 0) != expires_today:
                    raise SourceError(f"Settlement marker disagrees for {sym} {expiry} on {day}")
                if not expires_today:
                    total += oi
            long, short = institutions[day, sym]
            if not total or not (0 <= long <= total and 0 <= short <= total):
                raise SourceError(f"Open interest is impossible for {sym} on {day}")
            same_day[sym] = {"totalOi": total, "institutionalLong": long, "institutionalShort": short}
        output[day] = same_day
        previous_session = day
    return output

def _archive_csv(data: bytes, year: int) -> bytes:
    name = f"{year}_fut.csv"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.namelist() != [name] or archive.getinfo(name).file_size > MAX_CSV_BYTES:
                raise SourceError(f"Unexpected TAIFEX annual archive {year}")
            return archive.read(name)
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        if isinstance(exc, SourceError):
            raise
        raise SourceError(f"Malformed TAIFEX annual archive {year}") from exc


def _form_date(day: date) -> str:
    return day.isoformat().replace("-", "/")


def fetch_range(
    start: date, end: date, *, previous_session: date, today: date | None = None
) -> PositionData:
    """Combine first-party sources without stale-day fallback or partial publication.

    The caller validates dates against the relevant official session calendar. An absent
    day across both sources is not claimed to be a closure by this function.
    """
    if start < INCEPTION or end < start or not previous_session < start:
        raise ValueError("Invalid TAIFEX date range")
    today = today or datetime.now(ZoneInfo("Asia/Taipei")).date()
    if end > today:
        raise ValueError("TAIFEX range reaches into the future")
    market: MarketRows = {}
    institutions: InstitutionRows = {}
    current_year = today.year
    # Previous years use TAIFEX's official annual ZIP; current year exports are
    # restricted by the publisher to at most one calendar month per form submission.
    for year in range(start.year, end.year + 1):
        first, last = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
        if year < current_year and (last - first).days >= 28:
            data = _fetch("futDataDown", {"down_type": 2, "his_year": year})
            market.update(parse_market_csv(_archive_csv(data, year), first, last, archive_year=year))
            continue
        for month in range(first.month, last.month + 1):
            month_first = max(first, date(year, month, 1))
            month_last = min(last, date(year, month, calendar.monthrange(year, month)[1]))
            for sym in PRODUCTS:
                data = _fetch(
                    "futDataDown",
                    {
                        "down_type": 1,
                        "queryStartDate": _form_date(month_first),
                        "queryEndDate": _form_date(month_last),
                        "commodity_id": sym,
                        "commodity_id2": "",
                    },
                )
                market.update(parse_market_csv(data, month_first, month_last, product=sym))
    for sym, (code, _) in PRODUCTS.items():
        raw = _fetch(
            "futContractsDateDown",
            {"queryStartDate": _form_date(start), "queryEndDate": _form_date(end), "commodityId": code},
        )
        institutions.update(parse_institution_csv(raw, start, end, sym))
    return combine_positions(market, institutions, previous_session=previous_session)
