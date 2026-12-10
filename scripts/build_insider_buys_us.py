#!/usr/bin/env python3
"""Publish a complete rolling 90-calendar-day report using official Form 4 only.

An Actions-local SQLite cache retains immutable parsed accessions and per-day
indexes. Partial collection may resume, but never publishes a partial report.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from insider_form4 import FormError, aggregate, parse_filing, parse_form_index
from research_io import ROOT, read, stamp, write


ARCHIVES = "https://www.sec.gov/Archives/"
DAILY_INDEX = ARCHIVES + "edgar/daily-index/"
CACHE_PATH = ROOT / ".cache/sec-insiders-v1.sqlite3"
REPORT_PATH = ROOT / "docs/report/insider-buys-us.json"
REQUEST_GAP_SECONDS = 0.30  # serial, <= 3.34/sec to leave room for other EDGAR jobs
REQUEST_MAX_BYTES = 32 * 1024 * 1024
REQUEST_BUDGET = 6500
TIME_BUDGET_SECONDS = 36 * 60
NEW_YORK = ZoneInfo("America/New_York")
_INDEX_NAME = re.compile(r"form\.(\d{8})\.idx$")


class SourceError(RuntimeError):
    pass


class CollectionPending(SourceError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Redirects would hide a second request from this collector's pacing.
        return None


class Client:
    def __init__(self, user_agent, opener=None, clock=time.monotonic, sleep=time.sleep):
        if not user_agent.strip():
            raise SourceError("SEC_USER_AGENT must be configured")
        self.user_agent = user_agent
        self.opener = opener or urllib.request.build_opener(NoRedirect()).open
        self.clock, self.sleep = clock, sleep
        self.deadline = self.clock() + TIME_BUDGET_SECONDS
        self.last = float("-inf")
        self.requests = 0

    def get(self, url):
        if not url.startswith(ARCHIVES):
            raise SourceError("unexpected EDGAR archive host")
        delay = max(0.0, REQUEST_GAP_SECONDS - (self.clock() - self.last))
        if self.requests >= REQUEST_BUDGET or self.clock() + delay >= self.deadline:
            raise CollectionPending("Form 4 collection paused at the local request/time budget")
        self.sleep(delay)
        self.last = self.clock()
        self.requests += 1
        request = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        try:
            with self.opener(request, timeout=min(20.0, max(0.1, self.deadline - self.last))) as response:
                raw = response.read(REQUEST_MAX_BYTES + 1)
                length = response.headers.get("Content-Length")
                if len(raw) > REQUEST_MAX_BYTES or (length and len(raw) != int(length)):
                    raise SourceError("truncated or oversized EDGAR response")
                return raw
        except urllib.error.HTTPError as exc:
            raise SourceError(f"EDGAR returned HTTP {exc.code}; previous report retained") from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise SourceError("EDGAR transport error; previous report retained") from exc


def previous_edgar_date(now):
    from pandas.tseries.holiday import USFederalHolidayCalendar

    # The schedule is 08:13 UTC (03:13/04:13 ET). Before 03:00 ET the nightly
    # EDGAR index may still be building, even if a maintenance dispatch runs.
    local = now.astimezone(NEW_YORK)
    last = local.date() - timedelta(days=1 if local.hour >= 3 else 2)
    holidays = set(USFederalHolidayCalendar().holidays(start=last - timedelta(days=14), end=last).date)
    while last.weekday() > 4 or last in holidays:
        last -= timedelta(days=1)
    return last


def quarter_path(day):
    return f"{day.year}/QTR{((day.month - 1) // 3) + 1}/"


def published_index_days(client, start, end):
    quarter_names = {quarter_path(start + timedelta(days=i)) for i in range((end - start).days + 1)}
    dates = set()
    for quarter in sorted(quarter_names):
        try:
            directory = json.loads(client.get(DAILY_INDEX + quarter + "index.json"))["directory"]["item"]
            if not isinstance(directory, list):
                raise TypeError
            count_before = len(dates)
            for item in directory:
                match = _INDEX_NAME.fullmatch(item["name"])
                if match:
                    d = date.fromisoformat(match[1])
                    if quarter_path(d) != quarter:
                        raise ValueError
                    dates.add(d)
            if len(dates) == count_before:
                raise ValueError("unexpected empty EDGAR quarter")
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise SourceError("invalid EDGAR daily-index inventory") from exc
    if end not in dates:
        raise SourceError("expected EDGAR business-day index not yet in the official inventory")
    return sorted(d for d in dates if start <= d <= end)


def _store(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS day_index (day TEXT PRIMARY KEY, records TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS filing (accession TEXT PRIMARY KEY, indexed_day TEXT NOT NULL, payload TEXT);
    """)


def _roster(path):
    universe = read(path, {})
    try:
        fields = universe["fields"]
        rows = universe["markets"]["US"]["rows"]
        pos = fields.index("symbol")
        symbols = {row[pos] for row in rows}
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise SourceError("missing or malformed US universe; previous report retained") from exc
    if not symbols or not all(isinstance(s, str) and s for s in symbols):
        raise SourceError("empty or malformed US universe; previous report retained")
    return symbols


def build(*, client, cache, universe, report, as_of):
    symbols = _roster(universe)
    previous = read(report)
    if previous and previous.get("asOf", "") > as_of.isoformat():
        raise SourceError("EDGAR report cannot move backwards")
    # Retain enough index dates to match an eligible original to a late amendment.
    start = as_of - timedelta(days=93)
    cache.parent.mkdir(parents=True, exist_ok=True)
    filings = {}
    with closing(sqlite3.connect(cache)) as db:
        _store(db)
        for day in published_index_days(client, start, as_of):
            day_text = day.isoformat()
            cached = db.execute("SELECT records FROM day_index WHERE day = ?", (day_text,)).fetchone()
            if cached:
                index = json.loads(cached[0])
            else:
                url = DAILY_INDEX + quarter_path(day) + f"form.{day:%Y%m%d}.idx"
                index = parse_form_index(client.get(url), day)
                with db:
                    db.execute("INSERT INTO day_index VALUES (?, ?)", (day_text, json.dumps(index)))
            for accession, record in index.items():
                if accession in filings:
                    continue
                cached = db.execute("SELECT payload FROM filing WHERE accession = ?", (accession,)).fetchone()
                if cached:
                    payload = json.loads(cached[0]) if cached[0] is not None else None
                else:
                    payload = parse_filing(client.get(ARCHIVES + record["path"]), record)
                    # 4/A matters even if it corrects a P to a non-purchase. An
                    # original without a purchase must also remain matchable.
                    with db:
                        db.execute("INSERT INTO filing VALUES (?, ?, ?)", (accession, day_text, json.dumps(payload)))
                filings[accession] = payload
        with db:
            db.execute("DELETE FROM day_index WHERE day < ?", (start.isoformat(),))
            db.execute("DELETE FROM filing WHERE indexed_day < ?", ((start - timedelta(days=7)).isoformat(),))
    stocks = aggregate(list(filter(None, filings.values())), symbols, as_of)
    result = {"version": 1, "source": "SEC Form 4", "sourceUrl": DAILY_INDEX,
              "asOf": as_of.isoformat(), "generatedAt": stamp(), "stocks": stocks}
    write(report, result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE_PATH)
    parser.add_argument("--universe", type=Path, default=ROOT / "docs/report/universe.json")
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)
    complete = False
    try:
        client = Client(os.environ.get("SEC_USER_AGENT", ""))
        result = build(client=client, cache=args.cache, universe=args.universe, report=args.report,
                       as_of=previous_edgar_date(datetime.now(NEW_YORK)))
        print(f"SEC Form 4 through {result['asOf']}: {len(result['stocks'])} equities with purchases, {client.requests} EDGAR requests")
        complete = True
    except CollectionPending as exc:
        print(f"::warning::{exc}; prior published report unchanged")
    except (SourceError, FormError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as stream:
            print(f"complete={str(complete).lower()}", file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
