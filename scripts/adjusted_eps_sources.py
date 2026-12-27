"""Bounded SEC 8-K Item 2.02 exhibit discovery, with a network-free replay client.

Only positive responses are cached. A stopped/incomplete filing is never interpreted
as evidence that an issuer did not report adjusted EPS. Cache URLs are exact SEC
URLs; there is no alternative host, redirect, or unauthenticated fallback.
"""

from datetime import date, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib import error, request
from urllib.parse import urlsplit

from atlas.scripts import backfill_q4_eps_8k as q4

# About four requests per quarter; one night must keep up with the busiest days of a reporting season.
MAX_HTTP = 700
MAX_WALL = 480
MAX_DOCUMENT = 24 * 1024 * 1024
SUBMISSION_TTL = 24 * 3600
REFUSAL_PAUSE = 24 * 3600
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}\Z")
HTML_FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,180}\.html?\Z", re.I)
EX99 = re.compile(r"EX-99(?:\.\d+)?\Z", re.I)
SUBMISSION_FILE = re.compile(r"CIK(\d{10})-submissions-\d+\.json\Z")


class Stop(RuntimeError):
    """Stop the entire run; retry_after is an absolute UTC epoch, not a delay."""

    def __init__(self, reason, retry_after=None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


def retry_epoch(value, now):
    if value is None:
        return None
    if str(value).strip().isdigit():
        return int(now) + int(value)
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(int(now), int(parsed.timestamp()))
    except (TypeError, ValueError, OverflowError):
        return None


def safe_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.query or parsed.fragment:
        return False
    if parsed.netloc == "data.sec.gov":
        return bool(re.fullmatch(r"/submissions/CIK\d{10}(?:-submissions-\d+)?\.json", parsed.path))
    if parsed.netloc != "www.sec.gov":
        return False
    if parsed.path == "/files/company_tickers.json":
        return True
    match = re.fullmatch(r"/Archives/edgar/data/\d{1,10}/\d{18}/([^/]+)", parsed.path)
    return bool(match and (HTML_FILE.fullmatch(match.group(1)) or match.group(1) == "index.json"))


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # An HTTP redirection is not a new permission or extra uncounted request.
        return None


class CachedSec:
    def __init__(self, cache_dir, budget=MAX_HTTP, wall=MAX_WALL, *, offline=False, opener=None,
                 clock=time.monotonic, epoch=time.time, sleep=time.sleep):
        self.directory = Path(cache_dir)
        self.offline = offline
        self.clock = clock
        self.epoch = epoch
        self.sleep = sleep
        self.deadline = clock() + max(0, wall)
        self.marker = self.directory / "retry-until"
        self.opener = opener or request.build_opener(NoRedirect()).open
        # Same identified-UA fallback as the existing Q4 release collector:
        # absent/blank optional CI secret means use the repository default,
        # not an empty User-Agent; malformed nonblank values still fail closed.
        configured = (os.environ.get("SEC_USER_AGENT") or "").strip()
        self.sec = None if offline else q4.Sec(
            q4.seed.resolve_user_agent({"SEC_USER_AGENT": configured} if configured else {}),
            budget=max(0, min(MAX_HTTP, budget)), opener=self._network,
            sleep=self._wait, clock=clock,
        )

    @property
    def requests(self):
        return self.sec.requests if self.sec else 0

    def key(self, url):
        if not safe_url(url):
            raise ValueError("untrusted SEC URL")
        return self.directory / (hashlib.sha256(url.encode("ascii")).hexdigest() + ".body")

    def remember(self, url, body):
        """Seed replay from trusted SEC response bytes, or persist a completed HTTP response."""
        if not isinstance(body, bytes) or not body or len(body) > MAX_DOCUMENT:
            raise ValueError("missing or oversized response bytes")
        self._atomic(self.key(url), body)

    def _atomic(self, dst, data):
        dst.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(data)
                f.close()
                os.replace(tmp, dst)
                os.utime(dst, (self.epoch(), self.epoch()))
            finally:
                tmp.unlink(missing_ok=True)

    def _wait(self, seconds):
        if self.clock() + seconds >= self.deadline:
            raise Stop("time-budget")
        self.sleep(seconds)

    def _check_pause(self):
        if self.marker.is_file():
            try:
                until = int(self.marker.read_text(encoding="ascii"))
            except (ValueError, OSError) as exc:
                raise Stop("invalid-rate-limit-checkpoint") from exc
            if until > self.epoch():
                raise Stop("SEC retry window", until)

    def _network(self, req):
        # Called for *every* request and every retry made by the existing Sec transport.
        left = self.deadline - self.clock()
        if left <= 0:
            raise Stop("time-budget")
        try:
            with self.opener(req, timeout=min(30, left)) as response:
                if getattr(response, "headers", {}).get("Retry-After") is not None:
                    self._deny("SEC Retry-After", response.headers.get("Retry-After"))
                body = response.read(MAX_DOCUMENT + 1)
                if len(body) > MAX_DOCUMENT:
                    raise Stop("oversized-response")
                return body
        except error.HTTPError as exc:
            retry = exc.headers.get("Retry-After") if exc.headers is not None else None
            if exc.code in (401, 403, 429) or retry is not None:
                self._deny(f"SEC HTTP {exc.code}", retry)
            if 300 <= exc.code < 400:
                raise Stop("SEC redirected-request") from exc
            raise

    def _deny(self, reason, value):
        now = self.epoch()
        until = retry_epoch(value, now)
        until = max(int(now) + REFUSAL_PAUSE, until or 0)
        self._atomic(self.marker, str(until).encode("ascii"))
        raise Stop(reason, until)

    def get(self, url):
        p = self.key(url)
        if p.is_file():
            # Only mutable listing responses age out. Historical indexes and
            # exhibits are accession-addressed, and remain useful across runs.
            mutable = url.startswith("https://data.sec.gov/") and "-submissions-" not in url
            if url.endswith("company_tickers.json"):
                mutable = True
            if self.offline or not mutable or self.epoch() - p.stat().st_mtime < SUBMISSION_TTL:
                return p.read_bytes()
        if self.offline:
            raise Stop("offline-cache-miss")
        self._check_pause()
        if self.clock() >= self.deadline:
            raise Stop("time-budget")
        try:
            data = self.sec.get(url)
        except q4.OutOfBudget as exc:
            raise Stop("request-budget") from exc
        except (q4.Forbidden, q4.NetworkError, error.HTTPError) as exc:
            raise Stop("SEC source unavailable") from exc
        if data:
            self.remember(url, data)
        return data

    def get_json(self, url):
        body = self.get(url)
        if body is None:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            # A successful status can still contain an error page. Never retain
            # malformed positive responses as permanent evidence.
            if not self.offline:
                self.key(url).unlink(missing_ok=True)
            raise Stop("invalid SEC JSON") from exc

    def get_text(self, url):
        body = self.get(url)
        return body.decode("utf-8", "replace") if body is not None else None


def make_live(cache_dir, budget=MAX_HTTP, wall=MAX_WALL, **kwargs):
    return CachedSec(cache_dir, budget, wall, **kwargs)


def make_offline(cache_dir):
    return CachedSec(cache_dir, offline=True)


def _iso(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def _cik10(cik):
    if isinstance(cik, bool) or not re.fullmatch(r"\d{1,10}", str(cik)):
        return None
    n = int(cik)
    return f"{n:010d}" if n else None


def _window(target):
    end = target.get("secEnd") or target.get("sourceEnd") or target.get("end")
    if not _iso(end):
        raise ValueError("missing quarter end")
    final = date.fromisoformat(end)
    # Include close dates around fiscal-calendar labels, as well as delayed
    # releases. 8-K announcements may precede a later 10-Q or 10-K filing.
    # Explicit trustworthy release dates are *not* necessary for a complete search.
    low = final + timedelta(days=1)
    high = final + timedelta(days=150)
    announced = target.get("announcedOn")
    if _iso(announced):
        near = date.fromisoformat(announced)
        # A confirmed announcement supplies a tighter filing window. A
        # financial-row filing date is not evidence of the announcement date.
        if low <= near <= high and target.get("announcementConfirmed") is True:
            low = max(low, near - timedelta(days=3))
            high = min(high, near + timedelta(days=7))
    return low.isoformat(), high.isoformat()


def _rows(block):
    """A truncated or misaligned filing listing is an incomplete search."""
    names = ("form", "filingDate", "accessionNumber", "items")
    if not isinstance(block, dict) or any(not isinstance(block.get(k), list) for k in names):
        raise ValueError("invalid SEC submissions columns")
    arrays = [block[k] for k in names]
    if len({len(a) for a in arrays}) != 1:
        raise ValueError("misaligned SEC submissions columns")
    for row in zip(*arrays, strict=True):
        if not all(isinstance(x, str) for x in row):
            raise ValueError("invalid SEC submissions item")
        if not _iso(row[1]) or not ACCESSION.fullmatch(row[2]):
            raise ValueError("invalid SEC filing identity")
        yield row


def _classified(index):
    """Read exact EX-99 types from the SEC document-format table, never filenames alone."""
    if not index:
        return None
    names = set(q4.index_exhibits(index))
    proven = set()
    saw_documents = False
    for table in q4.tables_of(index):
        columns = None
        for row in table:
            cols = [x.strip() for x in row]
            lower = [x.lower() for x in cols]
            if {"document", "type"} <= set(lower):
                columns = lower.index("document"), lower.index("type")
                saw_documents = True
                continue
            if columns is None:
                continue
            if max(columns) >= len(cols):
                return None
            doc_col, type_col = columns
            if not EX99.fullmatch(cols[type_col]):
                continue
            # PDF/text/unsupported types are still exhibits; absence of HTML is
            # not proof that all possible adjusted EPS values were inspected.
            filename = cols[doc_col]
            if not HTML_FILE.fullmatch(filename) or filename not in names:
                return None
            proven.add(filename)
    # Require the official index document-format table, not an error page.
    return sorted(proven) if saw_documents else None


def list_exhibits(client, cik, target):
    """All in-scope, explicitly classified EX-99 exhibits; or complete:false.

    No caller may consume an incomplete result's exhibits: the array is empty on
    every incomplete result. Global time/budget/refusal/cache-miss Stop propagates.
    """
    def incomplete(reason):
        return {"complete": False, "reason": reason, "exhibits": []}

    ident = _cik10(cik)
    if ident is None:
        return incomplete("unverified CIK")
    try:
        low, high = _window(target)
    except ValueError as exc:
        return incomplete(str(exc))
    listing = client.get_json(q4.SUBMISSIONS_URL.format(cik=int(ident)))
    if not isinstance(listing, dict) or _cik10(listing.get("cik")) != ident:
        return incomplete("SEC submissions CIK mismatch")
    filings = listing.get("filings")
    if not isinstance(filings, dict) or not isinstance(filings.get("files"), list):
        return incomplete("invalid SEC filing listing")
    blocks = [filings.get("recent")]
    for shard in filings["files"]:
        if not isinstance(shard, dict):
            return incomplete("invalid SEC historical listing")
        start, stop = shard.get("filingFrom"), shard.get("filingTo")
        if _iso(start) and _iso(stop) and start <= stop and (stop < low or start > high):
            continue
        name = shard.get("name")
        match = SUBMISSION_FILE.fullmatch(name or "") if isinstance(name, str) else None
        if not match or match.group(1) != ident:
            return incomplete("SEC historical listing CIK mismatch")
        block = client.get_json("https://data.sec.gov/submissions/" + name)
        if not isinstance(block, dict):
            return incomplete("SEC historical listing unavailable")
        blocks.append(block)
    selected = {}
    try:
        seen = {}
        for block in blocks:
            for form, filed, acc, items in _rows(block):
                row = (form, filed, items)
                if acc in seen and seen[acc] != row:
                    return incomplete("conflicting SEC filing identity")
                seen[acc] = row
                if form not in ("8-K", "8-K/A") or not low <= filed <= high:
                    continue
                if "2.02" not in re.split(r"[,;\s]+", items):
                    continue
                selected[acc] = filed
    except ValueError as exc:
        return incomplete(str(exc))
    exhibits = []
    for accession, filed in sorted(selected.items(), key=lambda x: (x[1], x[0])):
        base = q4.ARCHIVE_URL.format(cik=int(ident), folder=accession.replace("-", ""))
        names = _classified(client.get_text(base + accession + "-index.htm"))
        if names is None:
            return incomplete("EX-99 index missing or unsupported")
        for name in names:
            url = base + name
            html = client.get_text(url)
            if not html or not re.search(r"<(?:html|table|div|body|p)\b", html, re.I):
                return incomplete("EX-99 exhibit unavailable")
            exhibits.append({"filed": filed, "accession": accession, "url": url, "html": html})
    reason = "complete" if exhibits else "no classified EX-99" if selected else "no Item 2.02 filing"
    return {"complete": True, "reason": reason, "exhibits": exhibits}
