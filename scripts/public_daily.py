"""Stage a small, separate OGDL feed locally. No git, scheduler or other price paths."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
LIMIT = 4 * 1024 * 1024
SOURCES = {
    "11549": {
        "title": "盤後資訊 > 個股日成交資訊",
        "exchange": "臺灣證券交易所",
        "url": "https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data",
        "symbols": {"2330.TW": "台積電", "0050.TW": "元大台灣50"},
    },
    "11371": {
        "title": "上櫃股票收盤行情",
        "exchange": "證券櫃檯買賣中心",
        "url": "https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/"
               "stk_wn1430_result.php?l=zh-tw&o=data&se=EW",
        "symbols": {"6488.TWO": "環球晶"},
    },
}
HEADERS = {
    "11549": "日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數",
    "11371": "資料日期,代號,名稱,收盤,漲跌,開盤,最高,最低,成交股數,成交金額,成交筆數,最後買價,最後賣價,發行股數,次日漲停價,次日跌停價",
}
META = {
    "version": 1, "basis": "unadjusted-TWD-shares",
    "provider": "金融監督管理委員會證券期貨局", "sources": SOURCES,
    "license": "OGDL-1.0", "terms": "https://data.gov.tw/license",
    "notice": "此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，"
              "使用者於遵守本條款各項規定之前提下，得利用之。",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":")) + "\n").encode()


# Stock sessions only. Weekday closures common to both annual tables, including
# settlement-only days. See public_daily.md for the two official sources per year.
CLOSED_WEEKDAYS = {
    2025: frozenset("0101 0123 0124 0127 0128 0129 0130 0131 0228 0403 0404 "
                    "0501 0530 0929 1006 1010 1024 1225".split()),
    2026: frozenset("0101 0212 0213 0216 0217 0218 0219 0220 0227 0403 0406 "
                    "0501 0619 0925 0928 1009 1026 1225".split()),
    2027: frozenset("0101 0202 0203 0204 0205 0208 0209 0210 0301 0405 0406 "
                    "0430 0609 0915 0928 1011 1025 1224 1231".split()),
}


def trading_day(day):
    require(day.year in CLOSED_WEEKDAYS, "unreviewed TWSE/TPEx calendar year")
    return day.weekday() < 5 and day.strftime("%m%d") not in CLOSED_WEEKDAYS[day.year]


def next_session(previous):
    day = date.fromisoformat(previous) + timedelta(days=1)
    while not trading_day(day):
        day += timedelta(days=1)
    return day.isoformat()


def session(clock):
    require(clock.utcoffset() is not None, "timezone required")
    local = clock.astimezone(TAIPEI)
    day = local.date()
    require(trading_day(day) and local.time() >= time(16), "not a settled TWSE/TPEx session")
    return day.isoformat()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect refused")


def download(dataset):
    url = SOURCES[dataset]["url"]
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=30) as response:
        require(response.status == 200 and response.geturl() == url
                and response.headers.get_content_type() in {"text/csv", "application/csv"},
                "unexpected source")
        raw = response.read(LIMIT + 1)
        require(0 < len(raw) <= LIMIT, "unexpected source size")
        return raw


def number(text, integer=False):
    pattern = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
    require(re.fullmatch(pattern + ("" if integer else r"(?:\.[0-9]{1,4})?"), text),
            "invalid decimal")
    return (int if integer else float)(text.replace(",", ""))


def check_bar(bar):
    require(set(bar) == {"open", "high", "low", "close", "volume", "rowSha256"}
            and re.fullmatch("[0-9a-f]{64}", bar["rowSha256"]), "missing row provenance")
    o, h, low, c = (bar[k] for k in ("open", "high", "low", "close"))
    require(all(type(v) in (int, float) and 0 < v < 1_000_000 for v in (o, h, low, c))
            and low <= min(o, c) <= max(o, c) <= h
            and type(bar["volume"]) is int and 0 < bar["volume"] < 2**53, "invalid OHLCV")


def parse(dataset, raw, day):
    try:
        rows = iter(list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)))
    except csv.Error as exc:
        raise ValueError("invalid CSV") from exc
    fields = HEADERS[dataset].split(",")
    require(next(rows, None) == fields, "unrecognized dataset header")
    expected = SOURCES[dataset]["symbols"]
    codes = {s.split(".")[0]: s for s in expected}
    d = date.fromisoformat(day)
    roc = f"{d.year - 1911:03d}{d.month:02d}{d.day:02d}"
    seen, bars = set(), {}
    for row in rows:
        require(len(row) == len(fields) and row[0].strip() == roc, "stale or mixed session")
        code = row[1].strip()
        require(code and code not in seen, "ambiguous identity")
        seen.add(code)
        if code not in codes:
            continue
        symbol = codes[code]
        require(row[2].strip() == expected[symbol], "unexpected security name")
        indices = (5, 6, 7, 8, 3) if dataset == "11549" else (5, 6, 7, 3, 8)
        bar = {key: number(row[i].strip(), key == "volume")
               for key, i in zip(("open", "high", "low", "close", "volume"), indices, strict=True)}
        bar["rowSha256"] = digest(encode(row))
        check_bar(bar)
        bars[symbol] = bar
    require(len(seen) >= 500 and bars.keys() == expected.keys(), "incomplete market or security")
    return bars


def validate(doc):
    require(set(doc) == set(META) | {"sessions"} and all(doc[k] == v for k, v in META.items()),
            "unknown source or license")
    require(isinstance(doc["sessions"], list) and doc["sessions"], "missing sessions")
    last = None
    for item in doc["sessions"]:
        day = item["date"]
        when = datetime.fromisoformat(item["observedAt"])
        require(set(item) == {"date", "observedAt", "markets"} and day == session(when)
                and item["markets"].keys() == SOURCES.keys(), "incomplete observation")
        if last:
            require(day == next_session(last), "session gap or replay")
        last = day
        for dataset, market in item["markets"].items():
            require(set(market) == {"csvSha256", "bars"}
                    and re.fullmatch("[0-9a-f]{64}", market["csvSha256"])
                    and market["bars"].keys() == SOURCES[dataset]["symbols"].keys(),
                    "missing source evidence or symbol")
            for bar in market["bars"].values():
                check_bar(bar)


def stage(folder, previous, *, clock):
    """Use a reviewed previous file digest, or explicit initialization. Single writer."""
    target = folder / "daily.json"
    require(folder.is_dir() and not folder.is_symlink() and not target.is_symlink(), "unsafe output")
    before = target.read_bytes() if target.exists() else None
    if previous == "initialize":
        require(before is None, "already initialized")
        doc = {**META, "sessions": []}
    else:
        require(before is not None and digest(before) == previous, "missing or changed baseline")
        doc = json.loads(before)
        require(encode(doc) == before, "non-canonical baseline")
        validate(doc)

    day = session(clock())
    markets = {}
    for dataset in SOURCES:
        raw = download(dataset)
        markets[dataset] = {"csvSha256": digest(raw), "bars": parse(dataset, raw, day)}
    when = clock()
    require(session(when) == day, "session changed while fetching")
    history = doc["sessions"]
    if history and history[-1]["date"] == day:
        require(history[-1]["markets"] == markets, "conflicting revision")
        return False
    history.append({"date": day, "observedAt": when.astimezone(timezone.utc).isoformat(),
                    "markets": markets})
    validate(doc)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
        path = Path(temp.name)
    try:
        path.write_bytes(encode(doc))
        require(not target.is_symlink() and (target.read_bytes() if target.exists() else None) == before,
                "baseline changed")
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="dedicated staging folder outside the checkout")
    parser.add_argument("--previous", required=True, help="trusted daily.json SHA-256 or initialize")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    require(not args.folder.resolve().is_relative_to(root), "use a separate staging folder")
    changed = stage(args.folder, args.previous, clock=lambda: datetime.now(timezone.utc))
    print("staged" if changed else "unchanged")
