"""Contract for official broad-market turnover. No bar or Yahoo volume is part of this format."""
from datetime import date, datetime
import re

LICENSE = "https://data.gov.tw/license"
SOURCES = {
    "twse": ("^TWII", "臺灣證券交易所", "每日市場成交資訊", "https://data.gov.tw/dataset/11672"),
    "tpex": ("^TWOII", "證券櫃檯買賣中心", "上櫃日成交量值指數", "https://data.gov.tw/dataset/17248"),
}
MAX_INT = 2**53 - 1  # also exact in the browser
PENDING = {"source-unavailable", "invalid-month", "missing-official-day", "archive-unavailable", "close-mismatch"}


def iso_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid session date")
    date.fromisoformat(value)
    return value


def stamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise ValueError("expected UTC fetch time")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def attribution(venue):
    _, agency, title, dataset = SOURCES[venue]
    return {"provider": agency, "publisher": "金融監督管理委員會證券期貨局", "dataset": title, "datasetUrl": dataset,
            "license": "政府資料開放授權條款第1版", "licenseUrl": LICENSE,
            "notice": f"金融監督管理委員會證券期貨局／{agency}：{title}（資料年份見各筆日期）。依政府資料開放授權條款第1版釋出。"}


def empty(venue, day):
    return {"version": 1, "symbol": SOURCES[venue][0], "unit": "TWD", "shareUnit": "shares",
            "source": attribution(venue), "firstCheckedSession": day, "generatedAt": None, "asOf": None,
            "rows": [], "pending": {}}


def validate(doc, venue):
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1
            or doc.get("symbol") != SOURCES[venue][0] or doc.get("unit") != "TWD" or doc.get("shareUnit") != "shares"
            or doc.get("source") != attribution(venue) or not isinstance(doc.get("rows"), list)
            or not isinstance(doc.get("pending"), dict)):
        raise ValueError("invalid official turnover document or provenance")
    first = iso_day(doc["firstCheckedSession"])
    latest = stamp(doc["generatedAt"])
    previous = ""
    for row in doc["rows"]:
        if not isinstance(row, dict):
            raise ValueError("invalid turnover record")
        day = iso_day(row.get("date"))
        fetched = stamp(row.get("fetchedAt"))
        if (day <= previous or fetched > latest or day > fetched.date().isoformat() or row.get("source") != venue
                or any(type(row.get(k)) is not int or not 0 < row[k] <= MAX_INT for k in ("turnoverTwd", "shares"))
                or not isinstance(row.get("officialClose"), str)
                or not re.fullmatch(r"[1-9][0-9]*\.[0-9]{2}", row["officialClose"])):
            raise ValueError("invalid turnover record, units, date order or provenance")
        previous = day
    seen = {r["date"] for r in doc["rows"]}
    if (doc.get("asOf") != (previous or None) or first > latest.date().isoformat()
            or any(iso_day(k) in seen or k > latest.date().isoformat() or v not in PENDING for k, v in doc["pending"].items())):
        raise ValueError("invalid coverage or pending dates")
    return doc


def require_extension(venue, before, after):
    """The publisher must reject a subset even if its last date is newer."""
    validate(after, venue)
    if before is None:
        return
    validate(before, venue)
    newer = {r["date"]: r for r in after["rows"]}
    if (after["generatedAt"] < before["generatedAt"] or after["firstCheckedSession"] != before["firstCheckedSession"]
            or any(r != newer.get(r["date"]) for r in before["rows"])
            or set(before["pending"]) - set(after["pending"]) - newer.keys()):
        raise ValueError("refusing to replace or lose an earlier verified turnover record / pending session")
