#!/usr/bin/env python3
"""Publish rolling SEC Form 4 purchases; bootstrap from explicitly covered filing days.

An Actions-local SQLite cache retains immutable parsed accessions and per-day
indexes. Partial collection may resume. Isolated transient filing failures are
queued for the next run, never represented as verified zero purchases. Confirmed
persistent 404s are listed separately.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
import errno
import gzip
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from zoneinfo import ZoneInfo

from insider_collection import (
    PROGRESS, expected_index_days, publish_verified_window, resume_point, snapshot_progress, working_order,
)
from insider_form4 import (
    DateAudit, FormError, aggregate, amendment_issuer, filing_issuer, normalize_symbol, parse_filing, parse_form_index,
)
from research_io import ROOT, read, stamp, write
from sec_daily_index import company_rows

sys.path.insert(0, str(ROOT / "atlas/scripts"))
from sec_client import MIN_INTERVAL, UserAgentError, resolve_user_agent, sec_request
from sec_edgar_throttle import ArchivesThrottle, REQUEST_GAP_SECONDS as SHARED_SEC_GAP, identified_agent


ARCHIVES = "https://www.sec.gov/Archives/"
DAILY_INDEX = ARCHIVES + "edgar/daily-index/"
CACHE_PATH = ROOT / ".cache/sec-insiders-v1.sqlite3"
REPORT_PATH = ROOT / "docs/report/insider-buys-us.json"
REQUEST_GAP_SECONDS = max(SHARED_SEC_GAP, MIN_INTERVAL)  # serial, ~1.43/sec
REQUEST_MAX_BYTES = 32 * 1024 * 1024
REQUEST_BUDGET = 6500
TIME_BUDGET_SECONDS = 36 * 60
RETRY_WAIT_SECONDS = 1.0
MAX_RETRY_WAIT_SECONDS = 10.0
RETRYABLE_HTTP = {408, 500, 502, 503, 504}
NEW_YORK = ZoneInfo("America/New_York")
_INDEX_NAME = re.compile(r"(form|company)\.(\d{8})\.idx$")
EMPTY_INVENTORY_LIMIT = 3
MAX_FROZEN_SESSIONS = 3
MISSING_RETRY_DAYS = 7
MAX_BAD_FILINGS = 5
MAX_BAD_FILING_RATE = 0.01
# The screen tolerates only a few unattributed original filing defects, and
# never more than the existing 1% rate. Issuer-attributed files are quarantined
# per ticker instead. Neither rule changes the hard ingestion limits below.
MAX_UNATTRIBUTED_SCREEN_FILINGS = 5
CLOSED_AFTER_INDEXES = 5  # one week of later indexes without the missing date
MAX_PENDING_FILINGS = 5  # Sixth unresolved transport failure signals a wider outage.


class SourceError(RuntimeError):
    pass


class InventoryUnavailable(SourceError):
    """The directory alone failed; daily files remain eligible for normal paced reads."""


class FilingNotFound(SourceError):
    """An exact, indexed EDGAR filing returned 404 (not an index failure)."""


class FilingDeferred(SourceError):
    """Only an exact filing exhausted a bounded retry without a server stop signal."""


class CollectionPending(SourceError):
    pass


class LocalBudget(CollectionPending):
    """Our local quota, never a remote denial, outage, or shared cooldown."""


class SavedProgress(CollectionPending):
    """Current progress was written for publication independently of the report."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Redirects would hide a second request from this collector's pacing.
        return None


class RequestFault(Exception):
    """Safe diagnostic label plus a bounded delay only for known transient faults."""

    def __init__(self, reason, wait=None, *, server_wait=False):
        self.reason, self.wait, self.server_wait = reason, wait, server_wait


def endpoint_category(url):
    if url.startswith(DAILY_INDEX):
        if url.endswith("/index.json"):
            return "quarter-index"
        return "daily-company-index" if "/company." in url else "daily-form-index"
    return "filing" if url.startswith(ARCHIVES + "edgar/data/") else "archive"


def retry_wait(headers, wall_clock):
    value = headers.get("Retry-After") if headers else None
    if value is None:
        return RETRY_WAIT_SECONDS
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        if re.fullmatch(r"[0-9]{1,10}", value):
            wait = int(value)
        else:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                return None
            wait = when.timestamp() - wall_clock()
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    # Never retry sooner than requested. Leave a long wait to a future run.
    return max(RETRY_WAIT_SECONDS, wait) if wait <= MAX_RETRY_WAIT_SECONDS else None


def transport_fault(error):
    cause = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(cause, ssl.SSLEOFError):
        return RequestFault("tls-eof", RETRY_WAIT_SECONDS)
    if isinstance(cause, ssl.SSLError):
        return RequestFault("certificate" if isinstance(cause, ssl.SSLCertVerificationError) else "tls")
    if isinstance(cause, socket.gaierror):
        return RequestFault("dns-temporary", RETRY_WAIT_SECONDS) if cause.errno == socket.EAI_AGAIN else RequestFault("dns")
    if isinstance(cause, TimeoutError) or getattr(cause, "errno", None) == errno.ETIMEDOUT:
        return RequestFault("timeout", RETRY_WAIT_SECONDS)
    if isinstance(cause, http.client.IncompleteRead):
        return RequestFault("incomplete-read", RETRY_WAIT_SECONDS)
    if isinstance(cause, (ConnectionResetError, ConnectionAbortedError, ConnectionRefusedError, BrokenPipeError)):
        return RequestFault("connection-interrupted", RETRY_WAIT_SECONDS)
    if isinstance(cause, OSError) and cause.errno == errno.ENETRESET:
        return RequestFault("connection-interrupted", RETRY_WAIT_SECONDS)
    # An unterminated HTTP/1 status line cut off before its three-digit code
    # is a short read. Do not retry other protocol errors or log response text.
    if (isinstance(cause, http.client.BadStatusLine) and isinstance(cause.line, str)
            and re.fullmatch(r"HTTP/1\.[01] [0-9]{0,2}", cause.line)):
        return RequestFault("incomplete-status", RETRY_WAIT_SECONDS)
    if isinstance(cause, http.client.HTTPException):
        return RequestFault("http-protocol")
    if isinstance(cause, ValueError):
        return RequestFault("invalid-request-or-response")
    return RequestFault("transport-other")


class Client:
    def __init__(self, user_agent, opener=None, clock=time.monotonic, sleep=time.sleep, wall_clock=time.time):
        try:
            self.user_agent = resolve_user_agent({"SEC_USER_AGENT": user_agent})
        except UserAgentError as exc:
            raise SourceError(str(exc)) from None
        self.opener = opener or urllib.request.build_opener(NoRedirect()).open
        self.clock, self.sleep, self.wall_clock = clock, sleep, wall_clock
        self.deadline = self.clock() + TIME_BUDGET_SECONDS
        self.last = float("-inf")
        self.requests = 0
        self.throttle = ArchivesThrottle(clock=wall_clock)

    def _attempt(self, url, wait):
        if self.throttle.active():
            raise CollectionPending("SEC shared EDGAR cooldown active")
        delay = max(wait, REQUEST_GAP_SECONDS - (self.clock() - self.last))
        pause = "Form 4 collection paused at the local request/time budget"
        if self.requests >= REQUEST_BUDGET or self.clock() + delay >= self.deadline:
            raise LocalBudget(pause)
        self.sleep(delay)
        self.last = self.clock()
        if self.last >= self.deadline:  # Sleep can overshoot the deadline.
            raise LocalBudget(pause)
        self.requests += 1
        try:
            request = sec_request(url, self.user_agent, "application/json,text/plain,application/octet-stream")
            with self.opener(request, timeout=min(20.0, self.deadline - self.last)) as response:
                length = response.headers.get("Content-Length")
                expected = None
                if length is not None:
                    length = length.strip()
                    if not re.fullmatch(r"[0-9]{1,10}", length):
                        raise RequestFault("invalid-content-length")
                    expected = int(length)
                    if expected > REQUEST_MAX_BYTES:
                        raise RequestFault("oversized-response")
                raw = response.read(REQUEST_MAX_BYTES + 1)
                if len(raw) > REQUEST_MAX_BYTES:
                    raise RequestFault("oversized-response")
                if expected is not None and len(raw) < expected:
                    raise RequestFault("incomplete-read", RETRY_WAIT_SECONDS)
                if expected is not None and len(raw) > expected:
                    raise RequestFault("invalid-content-length")
                if response.headers.get("Content-Encoding", "").lower() == "gzip" or raw.startswith(b"\x1f\x8b"):
                    try:
                        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as body:
                            raw = body.read(REQUEST_MAX_BYTES + 1)
                    except (OSError, EOFError, zlib.error):
                        raise RequestFault("incomplete-gzip", RETRY_WAIT_SECONDS) from None
                    if len(raw) > REQUEST_MAX_BYTES:
                        raise RequestFault("oversized-response")
                return raw
        except urllib.error.HTTPError as exc:
            server_wait = exc.headers is not None and "Retry-After" in exc.headers
            filing_wait = server_wait and endpoint_category(url) == "filing"
            if exc.code in (403, 429) or filing_wait:
                self.throttle.record(exc.headers)
            # For an exact filing, a server wait stops the whole collection.
            # The directory lookup retains its existing bounded wait behavior.
            wait = retry_wait(exc.headers, self.wall_clock) if exc.code in RETRYABLE_HTTP and not filing_wait else None
            exc.close()
            raise RequestFault(f"HTTP {exc.code}", wait, server_wait=server_wait) from None
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise transport_fault(exc) from None

    def get(self, url):
        if not url.startswith(ARCHIVES):
            raise SourceError("unexpected EDGAR archive host")
        category = endpoint_category(url)
        wait = 0.0
        for attempt in range(2):
            try:
                return self._attempt(url, wait)
            except RequestFault as failure:
                diagnostic = f"EDGAR {category}: {failure.reason}"
                if attempt or failure.wait is None:
                    suffix = " after retry" if attempt else ""
                    # Never switch endpoints on denial, throttling, permanent
                    # connection errors or a server-directed wait.
                    recoverable = not failure.server_wait and (
                        failure.reason in {"HTTP 404", "invalid-request-or-response"} or failure.wait is not None)
                    error = InventoryUnavailable if category == "quarter-index" and recoverable else SourceError
                    if category == "filing" and not failure.server_wait:
                        if failure.reason == "HTTP 404":
                            error = FilingNotFound
                        elif attempt and failure.wait is not None:
                            raise FilingDeferred(f"{diagnostic}{suffix}") from None
                    raise error(f"{diagnostic}{suffix}; previous report retained") from None
                wait = failure.wait
                print(f"{diagnostic}; one bounded retry allowed", file=sys.stderr)


def previous_edgar_date(now):
    # The schedule is 08:13 UTC (03:13/04:13 ET). Before 03:00 ET the nightly
    # EDGAR index may still be building, even if a maintenance dispatch runs.
    local = now.astimezone(NEW_YORK)
    last = local.date() - timedelta(days=1 if local.hour >= 3 else 2)
    return max(expected_index_days(last - timedelta(days=14), last))


def frozen_sessions(report, expected):
    """Use the published baseline, so reruns and cache eviction cannot reset the alert."""
    from exchange_calendars import get_calendar

    previous = read(report)
    if not previous:
        return 0
    first = date.fromisoformat(previous["asOf"]) + timedelta(days=1)
    if first > expected:
        return 0
    calendar = get_calendar("XNYS", start=first - timedelta(days=7), end=expected + timedelta(days=7))
    return len(set(calendar.sessions_in_range(first, expected).date) & expected_index_days(first, expected))


def quarter_path(day):
    return f"{day.year}/QTR{((day.month - 1) // 3) + 1}/"


def published_index_days(client, start, end, *, formats=None):
    quarter_names = {quarter_path(start + timedelta(days=i)) for i in range((end - start).days + 1)}
    dates = {} if formats is None else formats
    empty = set()
    for quarter in sorted(quarter_names):
        try:
            raw = client.get(DAILY_INDEX + quarter + "index.json")
            if not raw.lstrip().startswith(b"{") or b'"directory"' not in raw:
                # A challenge or denial is not permission to request more files.
                raise SourceError("unrecognized EDGAR daily-index response")
            directory = json.loads(raw)["directory"]["item"]
            if not isinstance(directory, list):
                raise TypeError
            listed = {}
            for item in directory:
                match = _INDEX_NAME.fullmatch(item["name"])
                if match:
                    d = date.fromisoformat(match[2])
                    if quarter_path(d) != quarter:
                        raise ValueError
                    if d not in listed or match[1] == "form":
                        listed[d] = match[1]
            if not listed:
                empty.add(quarter)
            dates.update(listed)
        except (InventoryUnavailable, ValueError, KeyError, TypeError):
            # The 94-day window is unchanged. The calendar identifies files
            # to *require*, never evidence of publication or an empty day.
            dates.update((d, "form") for d in expected_index_days(start, end) if quarter_path(d) == quarter)
            print(f"::warning::EDGAR {quarter} inventory unavailable; requiring daily form indexes")
    # An absent completed quarter inside a non-empty window is not evidence
    # that there were no filings. Never silently publish that partial window.
    if any(q < quarter_path(d) for q in empty for d in dates if start <= d <= end):
        raise SourceError("missing preceding quarter of EDGAR indexes")
    return sorted(d for d in dates if start <= d <= end)


def _collection_window(client, db, expected, previous):
    formats = {}
    start = expected - timedelta(days=93)
    days = published_index_days(client, start, expected, formats=formats)
    # Count only valid inventory observations; transport and filing failures
    # keep their own fail-closed semantics. The existing Actions cache is local.
    with db:
        if days:
            db.execute("DELETE FROM empty_inventory")
        else:
            db.execute("INSERT INTO empty_inventory VALUES (1, 1) ON CONFLICT(id) DO UPDATE SET count=count+1")
            count, = db.execute("SELECT count FROM empty_inventory").fetchone()
    if not days:
        error = SourceError if count >= EMPTY_INVENTORY_LIMIT else CollectionPending
        raise error(f"EDGAR no index dates in inventory ({count}/{EMPTY_INVENTORY_LIMIT})")
    actual = days[-1]
    if actual < expected:
        print(f"::warning::EDGAR expected {expected}; latest listed index {actual}")
        first = actual - timedelta(days=93)
        if previous:
            pending = previous.get("pendingFilings") or db.execute(
                "SELECT 1 FROM pending_filing WHERE indexed_day BETWEEN ? AND ? LIMIT 1",
                (first.isoformat(), actual.isoformat()),
            ).fetchone()
            # A newly listed old date must be retried even when asOf did not
            # advance. Absent inventory dates remain unverified, not zero.
            previous_gaps = set((previous.get("filterCoverage") or {}).get("missingIndexDates", []))
            recoverable_gap = previous_gaps & {day.isoformat() for day in days}
            if previous.get("asOf", "") > actual.isoformat() or (
                    previous.get("asOf") == actual.isoformat() and not pending and not recoverable_gap
                    and not (previous.get("coverage") or {}).get("partialWindow")):
                raise CollectionPending("no newer published EDGAR index")
        # Preserve the full window even if the fallback crosses a quarter.
        if quarter_path(first) != quarter_path(start):
            if not published_index_days(client, first, start - timedelta(days=1), formats=formats):
                raise SourceError("cannot establish complete EDGAR lookback")
        start = first
    return start, actual, [(d, formats[d]) for d in sorted(formats) if start <= d <= actual]


def _parse_company(raw, day, *, audit=None):
    try:
        # Reuse all accession, amendment and issuer checks of the existing parser.
        rows = ["Form Type  Company Name  CIK  Date Filed  File Name", "-----"]
        for cik, name, form, filed, path in company_rows(raw, day, raw_ownership_dates=True):
            if form in {"4", "4/A"}:
                rows.append(f"{form}  {name}  {cik}  {filed}  {path}")
    except ValueError as exc:
        raise FormError(str(exc)) from exc
    return parse_form_index("\n".join(rows).encode("latin-1"), day, audit=audit)


def _store(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS empty_inventory (id INTEGER PRIMARY KEY, count INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS day_index (day TEXT PRIMARY KEY, records TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS missing_filing (
            accession TEXT PRIMARY KEY, indexed_day TEXT NOT NULL, first_seen TEXT NOT NULL,
            permanent INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS filing (accession TEXT PRIMARY KEY, indexed_day TEXT NOT NULL, payload TEXT);
        CREATE TABLE IF NOT EXISTS pending_filing (accession TEXT PRIMARY KEY, indexed_day TEXT NOT NULL);
    """)


def _restore_pending(db, previous, start, as_of):
    """A published queue survives cache eviction; only validated indexes authorize URLs."""
    low, high = start.isoformat(), as_of.isoformat()
    with db:
        db.execute("DELETE FROM pending_filing WHERE indexed_day < ?", (low,))
        rows = (previous or {}).get("pendingFilings")
        if isinstance(rows, list):
            if len(rows) > MAX_PENDING_FILINGS:
                raise SourceError("invalid published EDGAR filing backlog; previous report retained")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                accession, day = row.get("accession"), row.get("indexDate")
                if not isinstance(accession, str) or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
                    continue
                if not isinstance(day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                    continue
                try:
                    date.fromisoformat(day)
                except ValueError:
                    continue
                if low <= day <= high:
                    db.execute("""INSERT OR IGNORE INTO pending_filing
                                  SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM filing WHERE accession = ?)""",
                               (accession, day, accession))
    return dict(db.execute("SELECT accession, indexed_day FROM pending_filing WHERE indexed_day <= ?", (high,)))


def _pending_rows(pending):
    return [{"accession": a, "indexDate": d} for a, d in sorted(pending.items(), key=lambda row: (row[1], row[0]))]


def _check_pending_limit(pending):
    if len(pending) > MAX_PENDING_FILINGS:
        raise SourceError(f"EDGAR transient filing backlog exceeds {MAX_PENDING_FILINGS}; previous report retained")


def _persistent_404(db, accession, indexed_day, observed_on):
    """Only called after another exact filing 404, never on a timeout or index failure."""
    with db:
        db.execute("INSERT OR IGNORE INTO missing_filing (accession, indexed_day, first_seen) VALUES (?, ?, ?)",
                   (accession, indexed_day, observed_on.isoformat()))
        first, = db.execute("SELECT first_seen FROM missing_filing WHERE accession = ?", (accession,)).fetchone()
        return (observed_on - date.fromisoformat(first)).days > MISSING_RETRY_DAYS


def _index_ciks(raw, accession):
    """Every filer EDGAR lists for the accession: the issuer and its reporting owners."""
    found = {cik.zfill(10) for cik in re.findall(
        rf"edgar/data/([0-9]{{1,10}})/{re.escape(accession)}\.txt", raw.decode("latin-1"))}
    return found if len(found) > 1 else set()  # One filer alone may be an owner, not the issuer.


def _indexed_filers(client, url, record, raw_index):
    if record["form"] == "4" and "filers" in record:
        filers = set(record["filers"])
        return (filers if len(filers) > 1 else set()), raw_index
    # Legacy receipts lack joint filers. For 4/A the existing safety rule
    # always checks the current index, since a stale filer list might miss an
    # affected issuer. Reuse the fetched bytes for all defects on a day.
    if raw_index is None:
        raw_index = client.get(url)
    return _index_ciks(raw_index, record["accession"]), raw_index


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



def _issuer_symbols(universe, symbols, valid):
    """Use the already published SEC roster and local confirmed filings; no new SEC endpoint."""
    source = read(universe.parent / "fundamentals/us-sec.json", {})
    by_symbol = {normalize_symbol(symbol): symbol for symbol in sorted(symbols)}
    result = defaultdict(set)
    for doc in valid:
        if name := by_symbol.get(doc["symbol"]):
            result[doc["issuer"]].add(name)
    if not isinstance(source, dict):
        return result, by_symbol
    fields = source.get("fields", [])
    for row in source.get("rows") or ():
        try:
            name, cik = (row["symbol"], row["cik"]) if isinstance(row, dict) else (
                row[fields.index("symbol")], row[fields.index("cik")])
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            continue
        if isinstance(name, str) and re.fullmatch(r"[0-9]{1,10}", str(cik)) and int(cik) > 0:
            if ticker := by_symbol.get(normalize_symbol(name)):
                result[str(cik).zfill(10)].add(ticker)
    return result, by_symbol


def required_index_days(start, as_of, listed):
    """Business dates whose index has to be read before the screen may be used.

    A newest index that is simply late leaves an older `asOf`, which the page shows; it
    is not a hole. EDGAR also closes at short notice (a day of mourning, a storm): such a
    date never gets an index, so once this many later ones are listed it was not a filing
    day. An unreadable inventory lists every business date, so it can never excuse one.
    """
    required = expected_index_days(start, as_of)
    closed = {day for day in required - listed if sum(later > day for later in listed) >= CLOSED_AFTER_INDEXES}
    for day in sorted(closed):
        print(f"EDGAR published no index for {day}; {CLOSED_AFTER_INDEXES} later ones exist, treated as closed")
    return required - closed


def classify_filter_coverage(*, expected_days, read_days, indexed_count, defect_symbols,
                             other_unconfirmed=(), unresolved=False):
    """Classification is an independent, fail-closed certificate for the screen."""
    missing = expected_days - read_days
    symbols = set(other_unconfirmed)
    unknown = 0
    for affected in defect_symbols:
        if affected:
            symbols.update(affected)
        else:
            unknown += 1
    defects = len(defect_symbols)
    max_unknown = min(MAX_UNATTRIBUTED_SCREEN_FILINGS, int(MAX_BAD_FILING_RATE * indexed_count))
    if missing or not expected_days:
        reason = "index-gap"
    elif unknown > max_unknown:
        reason = "filing-limit"
    elif unresolved:
        reason = "pending-verification"
    else:
        reason = None
    return {
        "status": "blocked" if reason else "limited" if defects or symbols else "complete",
        "reason": reason,
        "expectedIndexDays": len(expected_days), "readIndexDays": len(expected_days & read_days),
        "missingIndexDates": sorted(day.isoformat() for day in missing),
        "indexedFilings": indexed_count, "unattributedFilings": unknown,
        "unavailableFilings": defects,
        "unconfirmedSymbols": sorted(symbols),
    }


def build(*, client, cache, universe, report, as_of, observed_on=None):
    observed_on = observed_on or datetime.now(NEW_YORK).date()
    symbols = _roster(universe)
    previous = read(report)
    if previous and previous.get("asOf", "") > as_of.isoformat():
        raise SourceError("EDGAR report cannot move backwards")
    # Retain enough index dates to match an eligible original to a late amendment.
    cache.parent.mkdir(parents=True, exist_ok=True)
    filings, defects = {}, {}
    read_days = set()
    bad_count = new_bad = 0
    failures = Counter()
    deferred_error = None
    # Carry permanent exclusions in the published report even if Actions evicts the cache.
    excluded = set((previous or {}).get("permanentlySkipped404", []))
    skipped = set()
    audit = DateAudit(lambda warning: print(f"EDGAR {warning}", file=sys.stderr))
    with closing(sqlite3.connect(cache)) as db:
        _store(db)
        expected = as_of
        start, as_of, indices = _collection_window(client, db, as_of, previous)
        with db:
            # Sliding-window state remains bounded even if no 90-day publication has finished.
            db.execute("DELETE FROM missing_filing WHERE indexed_day < ?", (start.isoformat(),))
            db.execute("DELETE FROM day_index WHERE day < ?", (start.isoformat(),))
            db.execute("DELETE FROM filing WHERE indexed_day < ?", ((start - timedelta(days=7)).isoformat(),))
        missing = dict(db.execute("SELECT accession, permanent FROM missing_filing"))
        index_days = {d for d, _ in indices}
        cursor = resume_point(report, index_days)
        pending = _restore_pending(db, previous, start, as_of)
        retry_dates = set(pending.values())
        priority = [(d, k, True) for d, k in indices if d.isoformat() in retry_dates]
        work = priority + [(d, k, False) for d, k in working_order(indices, previous, cursor)]
        priority_indices = {}
        try:
            for day, kind, retry_only in work:
                day_text, accession = day.isoformat(), None
                # An overflowed queue still gets its next-run recovery chance,
                # but don't spend more requests on new work unless it shrinks.
                if not retry_only:
                    _check_pending_limit(pending)
                url = DAILY_INDEX + quarter_path(day) + f"{kind}.{day:%Y%m%d}.idx"
                index = priority_indices.pop(day_text, None)
                raw_index = None
                if index is None:
                    cached = db.execute("SELECT records FROM day_index WHERE day = ?", (day_text,)).fetchone()
                    if cached:
                        index = json.loads(cached[0])
                    else:
                        parser = _parse_company if kind == "company" else parse_form_index
                        before = audit.skipped.total()
                        raw_index = client.get(url)
                        index = parser(raw_index, day, audit=audit)
                        if audit.skipped.total() == before:
                            with db:
                                db.execute("INSERT INTO day_index VALUES (?, ?)", (day_text, json.dumps(index)))
                if db.execute("SELECT 1 FROM day_index WHERE day = ?", (day_text,)).fetchone():
                    read_days.add(day)

                if retry_only:
                    priority_indices[day_text] = index
                    ordered = ((a, r) for a, r in index.items() if pending.get(a) == day_text)
                else:
                    ordered = index.items()
                    if cursor and cursor[0] == day_text and cursor[1] in index:
                        ordered = sorted(ordered, key=lambda row: row[0] != cursor[1])
                for accession, record in ordered:
                    if accession in filings:
                        continue
                    if (record["form"] == "4" and accession not in pending
                            and (accession in excluded or missing.get(accession))):
                        skipped.add(accession)
                        filers, raw_index = _indexed_filers(client, url, record, raw_index)
                        defects[accession] = (filers, "")
                        filings[accession] = None
                        continue
                    cached = db.execute("SELECT payload FROM filing WHERE accession = ?", (accession,)).fetchone()
                    if cached:
                        payload = json.loads(cached[0]) if cached[0] is not None else None
                    else:
                        before = audit.skipped.total()
                        raw = None
                        try:
                            raw = client.get(ARCHIVES + record["path"])
                            if accession in missing:
                                # A response, even malformed XML, breaks the 404 streak.
                                with db:
                                    db.execute("DELETE FROM missing_filing WHERE accession = ?", (accession,))
                            payload = parse_filing(raw, record, audit=audit)
                        except (FilingDeferred, FilingNotFound, FormError) as exc:
                            if isinstance(exc, FilingDeferred):
                                deferred_error = exc
                                pending.setdefault(accession, day_text)
                                with db:
                                    db.execute("INSERT OR IGNORE INTO pending_filing VALUES (?, ?)", (accession, day_text))
                                print(f"EDGAR filing deferred accession={accession}: {exc}", file=sys.stderr)
                                if not retry_only:
                                    _check_pending_limit(pending)
                            else:
                                reason = "notFound" if isinstance(exc, FilingNotFound) else "malformed"
                                bad_count += 1
                                print(f"EDGAR filing skipped accession={accession} reason={reason}", file=sys.stderr)
                                # An already recorded 404 is not new evidence of a bulk failure.
                                new_bad += not (reason == "notFound" and accession in missing)
                                if new_bad > MAX_BAD_FILINGS:
                                    raise SourceError("EDGAR bad filing limit exceeded; previous report retained") from None
                                if (isinstance(exc, FilingNotFound) and accession not in pending
                                        and _persistent_404(db, accession, day_text, observed_on)):
                                    skipped.add(accession)
                                else:
                                    failures[reason] += 1
                            issuer_symbol = ""
                            issuers = set()
                            if raw is not None:
                                try:
                                    issuer, issuer_symbol = filing_issuer(raw, record["form"])
                                    issuers = {issuer}
                                except FormError:
                                    # Preserve the existing hard stop for an
                                    # amendment with unverified XML identity.
                                    if record["form"] == "4/A":
                                        raise
                            elif not isinstance(exc, FilingDeferred) or record["form"] == "4/A":
                                issuers, raw_index = _indexed_filers(client, url, record, raw_index)
                            if raw is not None and not issuers:
                                issuers, raw_index = _indexed_filers(client, url, record, raw_index)
                            if record["form"] == "4/A":
                                # A missing amendment can reverse an original.
                                # Do not accept a single filer as the issuer.
                                if not issuers:
                                    raise SourceError("EDGAR unavailable amendment identity; previous report retained") from None
                                audit.uncertain_amendments.update((issuer, None) for issuer in issuers)
                            if not isinstance(exc, FilingDeferred):
                                defects[accession] = (issuers, issuer_symbol)
                            filings[accession] = None
                            continue
                        # 4/A matters even if it corrects a P to a non-purchase. An
                        # original without a purchase must also remain matchable.
                        # Never cache date-quarantined data as a clean receipt.
                        if audit.skipped.total() == before:
                            with db:
                                db.execute("INSERT INTO filing VALUES (?, ?, ?)", (accession, day_text, json.dumps(payload)))
                                if accession in pending:
                                    db.execute("DELETE FROM pending_filing WHERE accession = ?", (accession,))
                            pending.pop(accession, None)
                    filings[accession] = payload
        except LocalBudget as exc:
            # Store the next (not last successful) request. Completed accessions
            # have already been committed; cache eviction costs rework, not correctness.
            _check_pending_limit(pending)
            result = publish_verified_window(db, report=report, indices=index_days, expected=expected,
                                             previous=previous, symbols=symbols, cursor=(day_text, accession),
                                             pending_filings=_pending_rows(pending))
            if result:
                return result
            raise SavedProgress(str(exc)) from None
        # Never promote a batch of 404s during a suspected bulk failure.
        if bad_count > max(1, int(MAX_BAD_FILING_RATE * len(filings))):
            raise SourceError("EDGAR bad filing fraction exceeded; previous report retained")
        with db:
            db.executemany("UPDATE missing_filing SET permanent = 1 WHERE accession = ?",
                           ((accession,) for accession in skipped))
    if audit.skipped:
        print(f"EDGAR invalid filing dates skipped={audit.skipped.total()} byField={dict(audit.skipped)}",
              file=sys.stderr)
    for accession, path in audit.undated_amendments.items():
        if accession not in filings:  # A duplicate joint index entry can supply a valid date.
            issuer = amendment_issuer(client.get(ARCHIVES + path))
            audit.uncertain_amendments.add((issuer, None))
    valid = [doc for doc in filings.values() if doc]
    if not valid:
        if deferred_error:
            raise SourceError(f"{deferred_error}; previous report retained")
        raise FormError("no valid EDGAR filings; previous report retained")
    issuer_symbols, roster_aliases = _issuer_symbols(universe, symbols, valid)
    attributed = [set().union(*(issuer_symbols[cik] for cik in issuers)) |
                  ({ticker} if (ticker := roster_aliases.get(issuer_symbol)) else set())
                  for issuers, issuer_symbol in defects.values()]
    amend_symbols = set().union(*(issuer_symbols[cik] for cik, _ in audit.uncertain_amendments))
    filter_coverage = classify_filter_coverage(
        expected_days=required_index_days(start, as_of, index_days), read_days=read_days,
        indexed_count=len(filings), defect_symbols=attributed, other_unconfirmed=amend_symbols,
        unresolved=bool(audit.skipped or pending),
    )
    # An undated amendment may invalidate a prior purchase. If the original
    # date is unknown, conservatively exclude all originals for that issuer.
    if audit.uncertain_amendments:
        valid = [doc for doc in valid if (doc["issuer"], None) not in audit.uncertain_amendments
                 and (doc["issuer"], date.fromisoformat(doc["original"] or doc["filed"])) not in audit.uncertain_amendments]
    stocks = aggregate(valid, symbols, as_of)
    incomplete = bool(failures or audit.skipped or pending)
    if incomplete and not stocks and (not pending or not valid or failures or audit.skipped):
        # A transport gap and otherwise verified non-purchases are publishable
        # only as an explicitly unknown/partial result, not a complete zero.
        raise FormError("no verifiable purchases after filing quarantine; previous report retained")
    transport_update = (pending or (previous or {}).get("pendingFilings")) and not (audit.skipped or failures["notFound"])
    if incomplete and previous and not transport_update and filter_coverage["status"] != "limited":
        # Keep the old baseline policy for unverified dates and unbounded 404s.
        # A bounded transport gap (including recovery) may coexist with an
        # isolated malformed document as in the recorded 502 run, but only
        # after traversing the entire index window and passing its defect limits.
        if (previous.get("coverage") or {}).get("partialWindow"):
            with closing(sqlite3.connect(cache)) as db:
                update = publish_verified_window(db, report=report, indices=index_days,
                                                 expected=expected, previous=previous, symbols=symbols)
            if update:
                return update
            raise SavedProgress("EDGAR recent verified window not improved; existing report retained")
        raise CollectionPending("EDGAR incomplete filing coverage; existing report retained")
    result = {"version": 1, "source": "SEC Form 4", "sourceUrl": DAILY_INDEX,
              "asOf": as_of.isoformat(), "generatedAt": stamp(), "stocks": stocks, "filterCoverage": filter_coverage}
    if incomplete:
        result["incomplete"] = True
        with closing(sqlite3.connect(cache)) as db:
            _, recent, count = snapshot_progress(db, index_days, expected)
        total = recent["expectedTradingDays"]
        result["recentIndexCoverage"] = {"targetDate": expected.isoformat(), "through": as_of.isoformat(),
                                         "coveredTradingDays": count, "expectedTradingDays": total,
                                         "coverageRatio": count / total if total else 0}
    if pending:
        result["pendingFilings"] = _pending_rows(pending)
    if skipped:
        result["permanentlySkipped404"] = sorted(skipped)
        print(f"::warning::SEC Form 4 permanently skipped {len(skipped)} persistent HTTP 404 filings")
    if failures:
        result["filingsSkipped"] = dict(failures)
    if audit.skipped:
        result["invalidDatesSkipped"] = dict(audit.skipped)
    write(report, result)
    progress = {"version": 1, "state": "pending-filings" if pending else "finished",
                "targetDate": expected.isoformat(), "generatedAt": stamp()}
    if pending:
        progress["pendingFilings"] = len(pending)
    write(report.with_name(PROGRESS), progress)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE_PATH)
    parser.add_argument("--universe", type=Path, default=ROOT / "docs/report/universe.json")
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args(argv)
    complete = publishable = False
    now = datetime.now(NEW_YORK)
    expected = previous_edgar_date(now)
    try:
        client = Client(os.environ.get("SEC_USER_AGENT", ""))
        try:
            identified_agent(client.user_agent)
        except ValueError as exc:
            raise SourceError(str(exc)) from None
        result = build(client=client, cache=args.cache, universe=args.universe, report=args.report,
                       as_of=expected, observed_on=now.date())
        print(f"SEC Form 4 through {result['asOf']}: {len(result['stocks'])} equities with purchases, {client.requests} EDGAR requests")
        publishable = True
        quality = (result.get("filterCoverage") or {}).get("status")
        # This output gates the existing scheduled delivery receipt. A
        # limited snapshot can be published and screened without authorizing it.
        complete = not result.get("incomplete", False) and quality in {None, "complete"}
        if result.get("incomplete") or quality == "limited":
            print("::warning::Publishing SEC Form 4 report with explicitly incomplete filing coverage")
    except CollectionPending as exc:
        if isinstance(exc, LocalBudget):
            # Rare: budget ran out while establishing the index window or resolving an
            # undated amendment. Do not reuse a previous run's fraction as today's.
            write(args.report.with_name(PROGRESS), {"version": 1, "state": "awaiting-verification",
                  "targetDate": expected.isoformat(), "generatedAt": stamp()})
        if isinstance(exc, (SavedProgress, LocalBudget)) and args.github_output:
            with args.github_output.open("a", encoding="utf-8") as stream:
                print("progress=true", file=stream)
        # The existing stale-baseline alarm protects previously delivered complete
        # reports. A new bootstrap is progress, not a delivery or a new LINE alarm.
        bootstrap = ((read(args.report, {}) or {}).get("coverage") or {}).get("partialWindow")
        sessions = 0 if bootstrap and isinstance(exc, (SavedProgress, LocalBudget)) else frozen_sessions(args.report, expected)
        if sessions > MAX_FROZEN_SESSIONS:
            print(f"::error::SEC Form 4 report unchanged for {sessions} US trading days: {exc}", file=sys.stderr)
            return 1  # Fail collect so notify-system-failure runs.
        print(f"::warning::{exc}; prior published report unchanged")
    except (SourceError, FormError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as stream:
            print(f"complete={str(complete).lower()}", file=stream)
            print(f"publishable={str(publishable).lower()}", file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
