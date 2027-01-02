"""SEC EDGAR access and lazy Yahoo split-history transport for the financial seeder."""

import gzip
import http.client
import importlib.util
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request
import zipfile
import zlib

from build_financials import CHART_URL, REQUEST_DELAY, connect_yahoo, financials_key, market_of

DEFAULT_USER_AGENT = "SecSeed w556087587@gmail.com"
USER_AGENT_ENV = "SEC_USER_AGENT"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
# Every company's companyfacts in one file, rebuilt by SEC each night (download_sec_facts.py puts it on disk)
BULK_FACTS_URL = "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
FACTS_ARCHIVE_ENV = "SEC_FACTS_ARCHIVE"
MIN_INTERVAL = 0.13                     # seconds slept after every request (SEC allows 10/s; this is ~7.5/s)
BACKOFF_DELAYS = (2, 4, 8, 16, 32)      # seconds before retry 1..5 of one URL (6 attempts in all)
MAX_CONSECUTIVE_FAILURES = 10           # failed attempts in a row (across URLs) → TooManyFailures
REQUEST_TIMEOUT = 60
ESTIMATE_SECONDS_PER_REQUEST = 0.2
CHART_PARAMS = {"events": "split", "range": "max", "interval": "1mo"}
MAX_CHART_FAILURES = 3                  # chart requests failing in a row → no more split checks this run
PENDING = "split-check-pending"

class UserAgentError(ValueError):
    """SEC_USER_AGENT is set but unusable."""


class FetchError(Exception):
    """One URL could not be fetched (attempts exhausted, or a non-retryable status); status: the HTTP code, if any."""

    def __init__(self, message="", status=None):
        super().__init__(message)
        self.status = status


class TooManyFailures(Exception):
    """MAX_CONSECUTIVE_FAILURES failed requests in a row: stop the run, keep the files already written."""


class SecForbidden(RuntimeError):
    """SEC answered HTTP 403 to a request of a --due run (SecClient.stop_on_forbidden): the run stops at once."""

    def __init__(self, url):
        super().__init__(f"SEC returned HTTP 403 for {url}")
        self.url = url


def resolve_user_agent(environ):
    """User-Agent for SEC requests: env SEC_USER_AGENT, default DEFAULT_USER_AGENT; set-but-blank is an error."""
    if USER_AGENT_ENV not in environ:
        return DEFAULT_USER_AGENT
    value = environ[USER_AGENT_ENV]
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise UserAgentError(f"{USER_AGENT_ENV} is set but empty: SEC requires a User-Agent with contact details")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in value):
        raise UserAgentError(f"{USER_AGENT_ENV} must be printable ASCII on one line")
    return value


def refusal_reason(environ):
    """Why this run must not start (CI / GitHub Actions), or None."""
    for name in ("CI", "GITHUB_ACTIONS"):
        value = environ.get(name)
        if isinstance(value, str) and value.strip().lower() not in ("", "0", "false", "no", "off"):
            return f"{name} is set: seed_financials_sec.py is for local manual use only, never in CI"
    return None


def cik10(cik):
    """10-digit zero-padded CIK string (the form data.sec.gov URLs use)."""
    return "%010d" % int(cik)


def decode_json(body):
    """Response bytes (possibly gzip) → JSON object; ValueError when it is not one."""
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error) as error:
            raise ValueError(f"bad gzip body: {error}") from error
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, (dict, list)):
        raise ValueError("JSON is not an object")
    return payload


def urllib_opener(request):
    """The real opener: urllib only → (status, body bytes); network errors propagate."""
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        try:
            body = error.read()
        except (OSError, http.client.HTTPException):
            body = b""
        finally:
            error.close()
        return error.code, body


def sec_request(url, user_agent, accept="application/json"):
    """Share declared identity and origin with the radar, including non-JSON index files."""
    request = urllib.request.Request(url, headers={
        "User-Agent": user_agent, "Accept-Encoding": "gzip", "Accept": accept,
    })
    request.add_unredirected_header("Host", request.host)
    return request


class FactsArchive:
    """SEC's nightly companyfacts.zip on disk: the same payload as FACTS_URL, without a request."""

    def __init__(self, path):
        self.members = zipfile.ZipFile(path)
        self.names = set(self.members.namelist())

    def checksum(self, cik):
        """The archive's own checksum of one CIK's payload."""
        name = f"CIK{cik10(cik)}.json"
        return self.members.getinfo(name).CRC if name in self.names else None

    def company_facts(self, cik):
        """The payload of one CIK, or None when the archive has none or an unreadable one."""
        name = f"CIK{cik10(cik)}.json"
        if name not in self.names:
            return None
        try:
            payload = json.loads(self.members.read(name))
        except (OSError, ValueError, zipfile.BadZipFile, zlib.error):
            return None
        return payload if isinstance(payload, dict) else None


def facts_archive(environ):
    """The archive this run downloaded (env SEC_FACTS_ARCHIVE), or None: the client then asks company by company."""
    path = environ.get(FACTS_ARCHIVE_ENV)
    if not path or not os.path.isfile(path):
        return None
    try:
        return FactsArchive(path)
    except (OSError, zipfile.BadZipFile) as error:
        print(f"::warning::SEC companyfacts archive unusable ({type(error).__name__}); asking company by company")
        return None


class SecClient:
    """
    Rate-limited, polite SEC client. opener(request) → (status, bytes) (raises OSError on network
    failure) and sleeper(seconds) are injectable for tests.

    - Every request is followed by sleeper(MIN_INTERVAL), whatever its outcome.
    - 429 / 403 / 5xx / network errors / unparsable bodies are retried after sleeper(backoff[n]);
      other statuses fail at once. A URL gives up with FetchError after len(backoff) + 1 attempts.
    - Every failed attempt counts towards consecutive_failures (across URLs); a good answer (and a
      404 where allowed) resets it. At max_failures → TooManyFailures.
    - stop_on_forbidden (--due runs): an HTTP 403 is not retried; it raises SecForbidden at once.
    - archive (FactsArchive): company facts come from it; only a company it does not hold is requested.
    """

    def __init__(self, user_agent, opener=None, sleeper=None,
                 backoff=BACKOFF_DELAYS, max_failures=MAX_CONSECUTIVE_FAILURES, stop_on_forbidden=False,
                 archive=None):
        self.archive = archive
        self.user_agent = user_agent
        self.opener = opener or urllib_opener
        self.sleeper = sleeper or time.sleep
        self.backoff = tuple(backoff)
        self.max_failures = max_failures
        self.stop_on_forbidden = stop_on_forbidden
        self.consecutive_failures = 0
        self.requests = 0
        self.failed_attempts = 0
        self.bytes_received = 0

    def _request(self, url, accept="application/json"):
        request = sec_request(url, self.user_agent, accept)
        self.requests += 1
        try:
            return self.opener(request)
        finally:
            self.sleeper(MIN_INTERVAL)

    def _failed(self, url, problem):
        self.failed_attempts += 1
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.max_failures:
            raise TooManyFailures(f"{self.consecutive_failures} consecutive failed requests (last: {problem} for {url})")

    def get_html(self, url):
        """One rate-limited SEC filing or filing index. No retries on a refusal."""
        try:
            status, body = self._request(url, "text/html")
            self.bytes_received += len(body or b"")
            if status == 403 and self.stop_on_forbidden:
                raise SecForbidden(url)
            if status != 200:
                self._failed(url, f"HTTP {status}")
                raise FetchError(f"HTTP {status} for {url}", status)
            if body[:2] == b"\x1f\x8b":
                body = gzip.decompress(body)
            self.consecutive_failures = 0
            return body.decode("utf-8", errors="replace")
        except (OSError, EOFError, zlib.error, http.client.HTTPException) as error:
            self._failed(url, str(error))
            raise FetchError(f"unreadable SEC filing: {url}") from error

    def get_json(self, url, allow_404=False):
        """Decoded JSON of `url`; None for a 404 when allow_404. FetchError / TooManyFailures otherwise."""
        for attempt in range(len(self.backoff) + 1):
            retry, problem, status = True, None, None
            try:
                status, body = self._request(url)
            except (OSError, http.client.HTTPException) as error:
                problem = f"{type(error).__name__}: {error}"
            else:
                self.bytes_received += len(body or b"")
                if status == 200:
                    try:
                        payload = decode_json(body)
                    except ValueError as error:
                        problem = f"unreadable response ({error})"
                    else:
                        self.consecutive_failures = 0
                        return payload
                elif status == 404 and allow_404:
                    self.consecutive_failures = 0
                    return None
                elif status == 403 and self.stop_on_forbidden:
                    raise SecForbidden(url)
                else:
                    problem = f"HTTP {status}"
                    retry = status in (403, 429) or status >= 500
            self._failed(url, problem)
            if not retry or attempt == len(self.backoff):
                raise FetchError(f"{problem} for {url}", status)
            self.sleeper(self.backoff[attempt])
        raise FetchError(f"no attempt for {url}")       # unreachable: the loop returns or raises

    def ticker_map(self):
        """{financials key: 10-digit CIK} from company_tickers.json."""
        raw = self.get_json(TICKERS_URL)
        mapping = parse_ticker_map(raw)
        # The gross-profit audit reuses this run's published directory (no extra SEC request).
        dest = os.environ.get("ATLAS_GROSS_TICKER_FILE")
        if dest and mapping and not Path(dest).exists():
            from build_valuation_us import write_atomic
            try:
                write_atomic(dest, raw)
            except OSError:
                # The normal SEC reads never depend on this optional local witness.
                pass
        self.bind_basis_symbols(mapping)
        return mapping

    def bind_basis_symbols(self, mapping):
        """Keep same-run capture active even when the current SEC directory came from disk."""
        if os.environ.get("ATLAS_BASIS_FACTS_DIR"):
            # No inference for multiple classes sharing a CIK.
            unique = {}
            for key, value in mapping.items():
                unique[value] = key if value not in unique else None
            self.basis_symbols = unique

    def company_facts(self, cik):
        """companyfacts payload of one CIK, or None when SEC has none (404)."""
        value = self.archive.company_facts(cik) if self.archive else None
        if value is None:
            value = self.get_json(FACTS_URL.format(cik=cik10(cik)), allow_404=True)
        directory = os.environ.get('ATLAS_BASIS_FACTS_DIR')
        symbol = getattr(self, 'basis_symbols', {}).get(cik10(cik))
        if directory and symbol and value:
            from financial_basis_publication import capture
            fin = os.environ.get('ATLAS_FINANCIALS_DIR') or Path(os.environ.get('ATLAS_REPORT_DIR') or '../docs/report')/'financials'
            try:
                capture(directory, symbol, cik10(cik), value, fin)
            except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
                # A failed optional witness cannot block the normal statement refresh.
                print(f'::warning::Financial basis witness unavailable for {symbol}: {type(error).__name__}')
        return value


def parse_ticker_map(payload):
    """company_tickers.json ({"0": {"cik_str": 320193, "ticker": "AAPL", ...}, ...}) → {key: 10-digit CIK}."""
    entries = payload.values() if isinstance(payload, dict) else payload if isinstance(payload, list) else []
    mapping = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        cik = entry.get("cik_str")
        if isinstance(cik, str) and cik.strip().isdigit():
            cik = int(cik)
        key = financials_key(entry.get("ticker"))
        if key is None or market_of(key) != "US" or isinstance(cik, bool) or not isinstance(cik, int) or cik <= 0:
            continue
        mapping.setdefault(key, cik10(cik))        # the first listing of a ticker wins
    return mapping


class SplitUnavailable(RuntimeError):
    """No split check is possible in this run (Yahoo could not be reached)."""


def _default_yahoo():
    """build_valuation_us.Yahoo(), the session build_financials uses (needs curl_cffi, see SplitChecker)."""
    from build_valuation_us import Yahoo
    return Yahoo()


def _missing_curl_cffi():
    """Why the default Yahoo session cannot work at all (curl_cffi not importable), or None."""
    if importlib.util.find_spec("curl_cffi") is None:
        return "curl_cffi is not installed (pip install curl_cffi)"
    return None


def drop_pre_epoch_splits(payload):
    """
    Remove split events dated before 1970 from a Yahoo chart payload (in place). build_financials.parse_splits
    converts timestamps with datetime.fromtimestamp, which raises OSError for negative values on Windows
    (KO has 1920s/30s splits); those events predate every SEC XBRL period, so they are irrelevant here.
    """
    chart = payload.get("chart") if isinstance(payload, dict) else None
    results = chart.get("result") if isinstance(chart, dict) else None
    for result in results if isinstance(results, list) else []:
        events = result.get("events") if isinstance(result, dict) else None
        splits = events.get("splits") if isinstance(events, dict) else None
        if isinstance(splits, dict):
            for name in [n for n, e in splits.items()
                         if isinstance(e, dict) and isinstance(e.get("date"), (int, float)) and e["date"] < 0]:
                del splits[name]
    return payload


class SplitChecker:
    """
    Lazily connected Yahoo chart client for split events (build_financials.main()'s fetch_chart).

    The session is created by the first fetch_chart() call (build_financials.connect_yahoo, with
    `factory` / `sleep`), at most once: a failed connection is remembered and every later call raises
    SplitUnavailable at once. With the default factory a missing curl_cffi fails at once, without
    connect_yahoo's patient retries (30 + 60 + 120 s for an error no retry can fix). Every chart request
    is followed by sleep(REQUEST_DELAY); MAX_CHART_FAILURES failed chart requests in a row also end split
    checking for the run.
    """

    def __init__(self, factory=None, sleep=None, log=None):
        self.default = factory is None
        self.factory = factory or _default_yahoo
        self.sleep = sleep or time.sleep
        self.log = log or (lambda text: print(text, flush=True))
        self.yahoo = None
        self.requests = 0
        self.failures = 0
        self.failed = None          # why split checks stopped, once they did

    def state(self):
        if self.failed:
            return f"unavailable ({self.failed})"
        return "connected" if self.yahoo is not None else "not needed"

    def fetch_chart(self, key):
        if self.failed:
            raise SplitUnavailable(self.failed)
        if self.yahoo is None:
            try:
                missing = _missing_curl_cffi() if self.default else None
                if missing:
                    raise SplitUnavailable(missing)
                self.yahoo = connect_yahoo(self.factory, self.sleep)
            except Exception as error:  # noqa: BLE001 - seeding goes on without split checks
                self.failed = f"Yahoo connection failed: {type(error).__name__}: {error}"
                self.log(f"{self.failed}; continuing without split checks (tickers flagged {PENDING})")
                raise SplitUnavailable(self.failed) from error
        self.requests += 1
        try:
            payload = self.yahoo.get_json(CHART_URL.format(symbol=key), dict(CHART_PARAMS))
        except Exception as error:
            self.failures += 1
            if self.failures >= MAX_CHART_FAILURES:
                self.failed = f"{self.failures} chart requests failed in a row (last: {type(error).__name__}: {error})"
                self.log(f"Yahoo: {self.failed}; continuing without split checks")
            raise
        finally:
            self.sleep(REQUEST_DELAY)
        self.failures = 0
        return drop_pre_epoch_splits(payload)
