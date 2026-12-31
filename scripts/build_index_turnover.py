"""Official, separately licensed TWD turnover. Never write to the K-line archive."""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
from http.client import HTTPException
import io
import json
from pathlib import Path
import re
import tempfile
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import index_turnover_schema as schema
from .market_sessions import exchange_sessions, latest_completed_session, verified_closures

ROOT = Path(__file__).resolve().parents[1]
START = date(2021, 1, 1)
# At most one request per distinct recent venue/month (normally two in total).
RECENT_SESSIONS = 7
MIN_INTERVAL = 6
MAX_BYTES = 128 * 1024
HEADERS = {
    "twse": ("日期", "成交股數", "成交金額", "成交筆數", "發行量加權股價指數", "漲跌點數"),
    "tpex": ("交易日期", "成交股數", "成交金額", "筆數", "櫃買指數", "漲跌"),
}


def month_url(venue, month):
    part = date.fromisoformat(month + "-01")
    if venue == "twse":
        return f"https://www.twse.com.tw/exchangeReport/FMTQIK?response=open_data&date={part:%Y%m}01"
    if venue == "tpex":
        return ("https://www.tpex.org.tw/web/stock/aftertrading/daily_trading_index/"
                f"st41_result.php?l=zh-tw&o=data&d={part.year-1911}/{part:%m}")
    raise ValueError("unsupported source")


class MonthlyReader:
    """Serial GETs only. No retries, alternative host, or API key."""
    def __init__(self):
        self.last = None
        self.stopped = set()

    def __call__(self, venue, month):
        if venue in self.stopped:
            raise OSError("official venue temporarily unavailable")
        if self.last is not None:
            sleep(max(0, MIN_INTERVAL - (monotonic() - self.last)))
        self.last = monotonic()
        try:
            url = month_url(venue, month)
            with urlopen(Request(url, headers={"Accept": "text/csv", "User-Agent": "Atlas-index-turnover/1.0"}),
                         timeout=15) as response:
                if response.geturl().split("?", 1)[0] != url.split("?", 1)[0]:
                    raise ValueError("unexpected resource")
                body = response.read(MAX_BYTES + 1)
                length = response.headers.get("Content-Length")
                if length is not None and int(length) != len(body):
                    raise OSError("incomplete monthly response")
                if len(body) > MAX_BYTES:
                    raise ValueError("oversized monthly response")
                return body
        except HTTPError as exc:
            if exc.code in (403, 429) or exc.headers.get("Retry-After"):
                self.stopped.add(venue)
            raise


def positive_int(raw):
    if not re.fullmatch(r"[1-9][0-9]{0,15}", raw) or int(raw) > schema.MAX_INT:
        raise ValueError("invalid integer or unit")
    return int(raw)


def parse_month(venue, month, body):
    if len(body) > MAX_BYTES:
        raise ValueError("oversized monthly response")
    rows = csv.reader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
    fields = HEADERS[venue]
    header = next(rows, [])
    if sorted(header) != sorted(fields):
        raise ValueError("invalid monthly open-data header")
    result = {}
    for values in rows:
        if not values:
            continue
        if len(values) != len(fields):
            raise ValueError("invalid column count")
        raw, shares, cash, trades, close, change = (values[header.index(k)] for k in fields)
        if (not re.fullmatch(r"[0-9]{7}", raw) or not re.fullmatch(r"[1-9][0-9]*\.[0-9]{2}", close)
                or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]{1,2})?", change)):
            raise ValueError("invalid exchange date or price")
        day = date(int(raw[:3]) + 1911, int(raw[3:5]), int(raw[5:])).isoformat()
        if day[:7] != month or day in result:
            raise ValueError("wrong month or duplicate date")
        positive_int(trades)
        result[day] = {"shares": positive_int(shares), "turnoverTwd": positive_int(cash), "officialClose": close}
    return result


def archive_year(root, symbol, year):
    """Verify the exact year bytes referenced by the read-only archive manifest."""
    manifest = json.loads((root / "index/tw" / (symbol.replace("^", "%5E") + ".json")).read_bytes())
    if (manifest["version"] != 1 or manifest["symbol"] != symbol or manifest["market"] != "tw"
            or manifest["path"] != "tw/" + symbol.replace("^", "%5E")):
        raise ValueError("wrong archive identity")
    proof = manifest["years"][year]
    raw = (root / "tw" / symbol / (year + ".csv")).read_bytes()
    if len(raw) != proof["csvBytes"] or hashlib.sha256(raw).hexdigest() != proof["sha256"]:
        raise ValueError("archive hash mismatch")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    if reader.fieldnames != ["Date", "Open", "High", "Low", "Close", "Volume"]:
        raise ValueError("archive header")
    closes = {}
    for row in reader:
        day = schema.iso_day(row["Date"])
        if day[:4] != year or day in closes or not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", row["Close"]):
            raise ValueError("invalid archived session or close")
        closes[day] = Decimal(row["Close"]).quantize(Decimal("0.01"))
    if not closes or (len(closes), min(closes), max(closes)) != (proof["rows"], proof["firstDate"], proof["lastDate"]):
        raise ValueError("incomplete archive year")
    return closes


def sessions(start, end):
    if start > end:
        return []
    days = exchange_sessions("tw", start.isoformat(), end.isoformat()) - verified_closures("tw", strict=True).keys()
    return sorted(day for day in days if start.isoformat() <= day <= end.isoformat())


def checkpoint(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            json.dump(doc, handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            handle.write("\n")
            handle.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def collect(archive, output_dir, *, backfill=False, start=START, through=None, now=None, read=None, venues=tuple(HEADERS)):
    if output_dir.resolve().is_relative_to(archive.resolve()):
        raise ValueError("output must be outside the read-only archive")
    fixed_now = now
    now = now or datetime.now(timezone.utc)
    latest = date.fromisoformat(latest_completed_session("tw", now))
    end = min(through or latest, latest)
    if start < START or start > end:
        raise ValueError("invalid coverage range")
    wanted = sessions(start if backfill else max(start, end - timedelta(days=36)), end)
    if not backfill:
        wanted = wanted[-RECENT_SESSIONS:]
    if not wanted:
        return
    # Monitoring begins when this collector is operating, not at the end of a
    # historical CLI chunk. A January 2021 replay is not a 2021 deployment.
    observed_session = sessions(latest - timedelta(days=36), latest)[-1]
    reader = read if read is not None else MonthlyReader()
    for venue in venues:
        path = output_dir / (venue + ".json")
        before = schema.validate(json.loads(path.read_bytes()), venue) if path.exists() else None
        doc = json.loads(json.dumps(before)) if before is not None else schema.empty(venue, observed_session)
        records = {row["date"]: row for row in doc["rows"]}
        todo = defaultdict(list)
        targets = set(wanted)
        if not backfill:
            # Do not strand holes after an extended outage (including days on which
            # the job itself did not run). No historical preload: bound catch-up to
            # a single missing month since deployment, plus the recent window.
            first = date.fromisoformat(doc["firstCheckedSession"])
            past = sessions(first, date.fromisoformat(wanted[0]) - timedelta(days=1))
            older_days = {d for d in past if d not in records}
            older = sorted({d[:7] for d in older_days})
            if older:
                catch_up = older[date.fromisoformat(wanted[-1]).toordinal() % len(older)]
                targets.update(d for d in older_days if d.startswith(catch_up))
        for day in sorted(targets):
            if day not in records:
                todo[day[:7]].append(day)
        closes_by_year = {}
        for month, days in sorted(todo.items()):
            year = month[:4]
            if year not in closes_by_year:
                try:
                    closes_by_year[year] = archive_year(archive, schema.SOURCES[venue][0], year)
                except (OSError, ValueError, csv.Error, KeyError, TypeError, InvalidOperation):
                    closes_by_year[year] = {}
            closes = closes_by_year[year]
            monthly, failed = {}, None
            if any(day in closes for day in days):
                try:
                    monthly = parse_month(venue, month, reader(venue, month))
                except (OSError, HTTPException):
                    failed = "source-unavailable"
                except (ValueError, csv.Error):
                    failed = "invalid-month"
            fetched = (fixed_now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            changed = False
            for day in days:
                row = monthly.get(day)
                reason = ("archive-unavailable" if day not in closes else failed or
                          ("missing-official-day" if row is None else
                           "close-mismatch" if closes[day] != Decimal(row["officialClose"]) else None))
                if reason:
                    changed |= doc["pending"].get(day) != reason
                    doc["pending"][day] = reason
                else:
                    records[day] = dict(date=day, **row, source=venue, fetchedAt=fetched)
                    doc["pending"].pop(day, None)
                    changed = True
            if changed:
                doc.update(rows=[records[d] for d in sorted(records)], asOf=max(records, default=None), generatedAt=fetched)
                schema.require_extension(venue, before, doc)
                checkpoint(path, doc)
            print(f"{venue} {month}: {sum(d in records for d in days)}/{len(days)} verified; "
                  f"{dict((d, doc['pending'][d]) for d in days if d in doc['pending'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path, default=ROOT / "docs/report/index-turnover")
    ap.add_argument("--backfill", action="store_true", help="All missing sessions, not the latest seven only.")
    ap.add_argument("--from-date", type=date.fromisoformat, default=START)
    ap.add_argument("--through", type=date.fromisoformat)
    args = ap.parse_args()
    collect(args.archive, args.output_dir, backfill=args.backfill, start=args.from_date, through=args.through)


if __name__ == "__main__":
    main()
