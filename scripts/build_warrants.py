"""Publish Taiwan warrant terms by Atlas underlying symbol from exchange and MOPS releases."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import html
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import re
import socket
import ssl
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
from time import sleep
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from lxml import etree
from lxml import html as lxml_html

if __package__:
    from .generated_branch import git
    from .jsonio import write_json_atomic
    from .output_guard import require, retain_keys, unique_keys
    from .tpex_retry import tpex_read, transient
else:
    from generated_branch import git
    from jsonio import write_json_atomic
    from output_guard import require, retain_keys, unique_keys
    from tpex_retry import tpex_read, transient


MASTERS = {
    "TWSE": "https://openapi.twse.com.tw/v1/opendata/t187ap37_L",
    "TPEx": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap37_O",
}
ISSUE_URL = "https://www.tpex.org.tw/openapi/v1/tpex_warrant_issue"
DIRECTORIES = {
    "https://openapi.twse.com.tw/v1/opendata/t187ap03_L": ("TW", "公司代號", "公司簡稱"),
    "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O": ("TWO", "SecuritiesCompanyCode", "CompanyAbbreviation"),
    "https://openapi.twse.com.tw/v1/opendata/t187ap47_L": ("TW", "基金代號", "基金簡稱"),
    "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes": ("TWO", "SecuritiesCompanyCode", "CompanyName"),
}
MOPS = "https://mopsov.twse.com.tw/mops/web"
CODE = re.compile(r"[0-9]{5}[0-9A-Z]")
TICKER = re.compile(r"[0-9]{4,6}[A-Z]?")
SYMBOL = re.compile(r"(?:[0-9]{4,6}[A-Z]?\.(?:TW|TWO)|\^[A-Z0-9]{1,12}|IX[0-9]{4})")
KINDS = {"認購": "call", "認售": "put"}
INDEX_NAMES = {"臺股指數": "^TWII", "台股指數": "^TWII", "櫃買指數": "^TWOII"}
MISSING = {"", "-", "--"}
OUTPUT = Path("docs/report/warrants")
PUBLICATION_STATE = Path(".cache/warrant-publication-state.json")
PUBLICATION_SUBJECT = "Regenerate warrants outputs"
SQUASH_SUBJECT = "Daily generated snapshot (current tree unchanged)"
DIRECTORY = Path("atlas/public/symbols/taiwan.json")
MIN_WARRANTS = 1000
HOLD_MAX_AGE_DAYS = 7


@dataclass(frozen=True)
class Warrant:
    market: str
    code: str
    name: str
    kind: str
    underlying_name: str
    strike_price: float | None
    exercise_ratio: float | None
    expiry: date
    last_trade: date

    @property
    def key(self):
        return self.market, self.code, self.name


def field(row, key):
    value = row.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Missing or invalid {key}")
    return value.strip()


def exchange_date(text):
    if not re.fullmatch(r"[0-9]{7,8}", text):
        raise ValueError(f"Invalid exchange date: {text!r}")
    year = int(text[:-4]) + (1911 if len(text) == 7 else 0)
    return date(year, int(text[-4:-2]), int(text[-2:]))


def positive_decimal(text, divisor=1):
    if text in MISSING:
        return None
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text):
        raise ValueError(f"Invalid warrant price or ratio: {text!r}")
    value = Decimal(text.replace(",", "")) / divisor
    if value == 0:
        return None
    if not 0 < value < Decimal("1e12"):
        raise ValueError(f"Warrant price or ratio out of range: {text!r}")
    return float(value)


def release(payload, date_key, code_key, through):
    if not isinstance(payload, list) or not payload or any(not isinstance(row, dict) for row in payload):
        raise ValueError("Expected a non-empty exchange release array")
    dates = {exchange_date(field(row, date_key)) for row in payload}
    if len(dates) != 1 or max(dates) > through:
        raise ValueError("Exchange response has mixed or future release dates")
    records = {}
    for row in payload:
        code = field(row, code_key)
        if not CODE.fullmatch(code) or code in records:
            raise ValueError(f"Invalid or duplicate warrant code: {code!r}")
        records[code] = row
    return dates.pop(), records


def parse_master(payload, market, through):
    source_date, rows = release(payload, "出表日期", "權證代號", through)
    warrants = []
    for code, row in rows.items():
        last_trade = exchange_date(field(row, "最後交易日"))
        expiry = exchange_date(field(row, "履約截止日"))
        if last_trade > expiry:
            raise ValueError(f"{code} has a last trading date after expiry")
        if last_trade < through:
            continue
        kind = KINDS.get(field(row, "權證類型"))
        if kind is None:
            continue
        name = field(row, "權證簡稱")
        underlying = field(row, "標的證券/指數")
        if not name or not underlying:
            raise ValueError(f"{code} is missing its name or underlying")
        warrants.append(Warrant(
            market, code, name, kind, underlying,
            positive_decimal(field(row, "最新履約價格(元)/履約指數")),
            positive_decimal(field(row, "最新標的履約配發數量(每仟單位權證)"), 1000),
            expiry, last_trade,
        ))
    if not warrants:
        raise ValueError(f"{market} release contains no supported warrants through {through}")
    return source_date.isoformat(), warrants


def normalize_name(name):
    name = unicodedata.normalize("NFKC", html.unescape(name)).strip()
    return re.sub(r"\(原名:[^()]+\)$", "", name).strip()


def option_text(option):
    return " ".join(option.text_content().split())


def parse_issuer_names(body):
    options = lxml_html.fromstring(body).xpath("//select[@name='co_id']/option[@value]")
    issuers = {option.get("value"): option_text(option) for option in options}
    if not issuers or any(not re.fullmatch(r"[0-9A-Z]{4}", code) or not name for code, name in issuers.items()):
        raise ValueError("Unexpected MOPS issuer selector")
    return issuers


def parse_issuer_options(body, issuer_code, warrant_class):
    if "</html>" not in body.lower():
        raise ValueError("Incomplete MOPS response")
    doc = lxml_html.fromstring(body)
    def selected(name):
        return doc.xpath(f"//select[@name='{name}']/option[@selected]/@value")
    if selected("co_id") != [issuer_code] or selected("warrant_class") != [warrant_class]:
        raise ValueError("MOPS returned a different issuer or warrant class")
    result = {}
    for field_name in ("warrant_id", "stock_no"):
        selects = doc.xpath(f"//select[@name='{field_name}']")
        if len(selects) != 1:
            raise ValueError(f"Missing MOPS {field_name} selector")
        result[field_name] = [
            (option.get("value").strip(), option_text(option))
            for option in selects[0].xpath("./option[@value]")
            if option.get("value").strip() and option_text(option)
        ]
    return result["warrant_id"], result["stock_no"]


def parse_detail(body, code, underlying_name):
    doc = lxml_html.fromstring(body)
    fields = {}
    underlying = []
    for table in doc.xpath("//table[not(.//table)]"):
        rows = [[option_text(cell) for cell in tr.xpath("./td|./th")] for tr in table.xpath(".//tr")]
        for i, cells in enumerate(rows):
            if len(cells) == 2 and cells[0] in ("權證代號", "申請機構名稱"):
                fields[cells[0]] = cells[1]
            if cells and cells[0] == "標的代號":
                underlying = [row for row in rows[i + 1:] if len(row) >= 2]
    if fields.get("權證代號") != code or not fields.get("申請機構名稱"):
        raise ValueError("MOPS record does not match the requested warrant")
    ticker = underlying[0][0] if len(underlying) == 1 and normalize_name(underlying[0][1]) == normalize_name(underlying_name) else None
    return fields["申請機構名稱"], ticker


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class IncompleteExchangeResponse(ValueError):
    """A truncated body is retryable, but cannot justify publishing or a verified hold."""


def fetch(url, params=None, *, timeout=45, max_bytes=64 * 1024 * 1024):
    request = Request(url, data=urlencode(params).encode() if params is not None else None,
                      headers={"User-Agent": "Atlas Warrant Reference Data", "Accept": "application/json, text/html"})
    with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        try:
            body = response.read(max_bytes + 1)
        except IncompleteRead:
            raise IncompleteExchangeResponse("Exchange response was truncated") from None
        try:
            advertised = int(getattr(response, "headers", {}).get("Content-Length", ""))
        except (TypeError, ValueError):
            advertised = 0
    if len(body) <= max_bytes and len(body) < advertised:
        raise IncompleteExchangeResponse("Exchange response was shorter than Content-Length")
    if not body or len(body) > max_bytes:
        raise ValueError("Exchange response is empty or exceeds the size limit")
    return body.decode("utf-8-sig")


def _read_exchange_json(url, *, allow_twse=False):
    def read_json(source):
        body = fetch(source)
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            tail = body[exc.pos:]
            truncated = (
                exc.pos >= len(body.rstrip())
                or exc.msg.startswith("Unterminated string")
                or (exc.msg == "Expecting value"
                    and tail in {"t", "tr", "tru", "f", "fa", "fal", "fals", "n", "nu", "nul", "-"})
                or (exc.msg == "Invalid \\uXXXX escape" and re.fullmatch(r"\\?u[0-9a-fA-F]{0,4}", tail))
                or (exc.msg == "Expecting ',' delimiter" and re.fullmatch(r"\.|[eE][+-]?", tail)
                    and exc.pos > 0 and body[exc.pos - 1].isdigit())
            )
            if not truncated:
                raise
            raise IncompleteExchangeResponse("Exchange JSON ended before it was complete") from None

    return tpex_read(read_json, url, wait=sleep, allow_twse=allow_twse,
                     extra=(IncompleteExchangeResponse, UnicodeDecodeError))


def fetch_issuer_names():
    url = f"{MOPS}/t110sb02"
    try:
        body = fetch(url, max_bytes=1_000_000)
    except OSError as exc:
        # HTTP status, certificate errors, and invalid responses are not transport retries.
        reason = exc.reason if isinstance(exc, URLError) else exc
        retryable = (
            isinstance(reason, (TimeoutError, ConnectionError, ssl.SSLEOFError))
            or (isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)
            or (isinstance(reason, ssl.SSLError)
                and getattr(reason, "reason", None) == "SSLV3_ALERT_HANDSHAKE_FAILURE")
        )
        if isinstance(exc, HTTPError) or not retryable:
            raise
        print("MOPS issuer selector transport error; retrying once in 10 seconds.", file=sys.stderr)
        sleep(10)
        body = fetch(url, max_bytes=1_000_000)
    return parse_issuer_names(body)


def fetch_mops_options(item):
    issuer_code, warrant_class = item
    params = {
        "step": "2", "firstin": "true", "TYPEK": "", "co_id": issuer_code,
        "warrant_class": warrant_class, "publish_date": "", "close_date": "",
        "warrant_id": "", "stock_no": "",
    }
    body = fetch(f"{MOPS}/ajax_t110sb02", params, max_bytes=4 * 1024 * 1024)
    return parse_issuer_options(body, issuer_code, warrant_class)


def fetch_detail(warrant):
    market, form = ("sii", "q1") if warrant.market == "TWSE" else ("otc", "q2")
    params = {
        "step": "1", "firstin": "1", "off": "1", "keyword4": "", "TYPEK2": market,
        "queryName": "GOOD_ID", "inpuType": "co_id", "TYPEK": "all", "GOOD_ID": warrant.code,
    }
    body = fetch(f"{MOPS}/ajax_t05st48_{form}", params, timeout=15, max_bytes=1_000_000)
    if not lxml_html.fromstring(body).xpath("//form[@name='autoForm' and @action='/mops/web/ajax_t05st48']"):
        raise ValueError("MOPS detail form was not returned")
    detail = fetch(f"{MOPS}/ajax_t05st48", {
        "run": "", "step": "1", "TYPEK": market, "GOOD_ID": warrant.code, "firstin": "true", "off": "1",
    }, timeout=15, max_bytes=1_000_000)
    return parse_detail(detail, warrant.code, warrant.underlying_name)


class Underlyings:
    def __init__(self, directory):
        self.names = defaultdict(set)
        self.codes = defaultdict(set)
        for row in directory["entries"]:
            name, symbol, code = row["name"], row["symbol"], row["ticker"]
            if not SYMBOL.fullmatch(symbol):
                continue
            self.names[normalize_name(name)].add(symbol)
            self.codes[code].add(symbol)

    def add_official_directory(self, payload, suffix, code_key, name_key, wanted):
        if not isinstance(payload, list) or not payload or any(not isinstance(row, dict) for row in payload):
            raise ValueError("Unexpected official underlying directory")
        official = {}
        for row in payload:
            ticker, name = field(row, code_key), field(row, name_key)
            if TICKER.fullmatch(ticker) and name:
                official[ticker] = f"{ticker}.{suffix}", normalize_name(name)
        if not official:
            raise ValueError("Official directory contains no underlying codes")
        for ticker, (symbol, name) in official.items():
            if name in wanted or ticker in self.codes:
                self.names[name].add(symbol)
                self.codes[ticker].add(symbol)

    def resolve(self, name, code=None):
        original = normalize_name(name)
        if original in INDEX_NAMES:
            return INDEX_NAMES[original]
        candidates = self.names[original]
        if code is not None and re.fullmatch(r"IX[0-9]{4}", code):
            return code
        if code is not None and TICKER.fullmatch(code):
            by_code = self.codes[code]
            same_name = candidates & by_code
            if len(same_name) == 1:
                return next(iter(same_name))
            if len(by_code) == 1 and not candidates:
                return next(iter(by_code))
            return None
        return next(iter(candidates)) if len(candidates) == 1 else None


def read_previous(output, as_of):
    identities = {}
    if output.is_symlink():
        raise ValueError("Refusing a symlinked warrant directory")
    for path in sorted(output.glob("*.json")):
        if not SYMBOL.fullmatch(path.stem) or not path.is_file() or path.is_symlink():
            continue
        previous = json.loads(path.read_text())
        receipt = previous.get("asOf") if isinstance(previous, dict) else None
        rows = previous.get("warrants") if isinstance(previous, dict) else None
        if (not isinstance(previous, dict) or previous.get("version") != 1 or previous.get("underlying") != path.stem
                or not isinstance(receipt, dict) or not all(iso_day(receipt.get(m)) for m in as_of)
                or not isinstance(rows, list)
                or not all(isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("market", "code", "name"))
                           for r in rows)):
            raise ValueError(f"Invalid previous warrant file: {path.name}")
        for market, source_date in as_of.items():
            if receipt[market] > source_date:
                raise ValueError(f"{market} release would move backwards")
        for row in rows:
            identities[row["market"], row["code"], row["name"]] = (path.stem, row.get("issuer"))
    return identities


def documents(warrants, as_of, through, issues, underlyings, issuers, previous, details=None, skipped=None):
    groups = defaultdict(list)
    unknown_underlyings = set()
    details = details or {}
    for warrant in warrants:
        issue = issues.get(warrant.code) if warrant.market == "TPEx" else None
        code = None
        if issue and normalize_name(field(issue, "Name")) == normalize_name(warrant.name):
            if exchange_date(field(issue, "ListedDate")) > through:
                continue
            code = field(issue, "UnderlyingStockCode")
        previous_symbol, previous_issuer = previous.get(warrant.key, (None, None))
        detail_issuer, detail_code = details.get(warrant.key, (None, None))
        official_code = detail_code or code
        underlying = underlyings.resolve(warrant.underlying_name, official_code)
        if not underlying and (not official_code or previous_symbol and previous_symbol.split('.')[0] == official_code):
            underlying = previous_symbol
        if not underlying:
            unknown_underlyings.add(warrant.underlying_name)
            if skipped is not None:
                skipped[warrant.market] += 1
            continue
        issuer_matches = issuers.get((warrant.code, normalize_name(warrant.name)), set())
        issuer = detail_issuer or (next(iter(issuer_matches)) if len(issuer_matches) == 1 else None)
        if not issuer_matches and not issuer:
            issuer = previous_issuer
        suffix = "TW" if warrant.market == "TWSE" else "TWO"
        groups[underlying].append({
            "code": warrant.code, "symbol": f"{warrant.code}.{suffix}", "name": warrant.name,
            "type": warrant.kind, "strikePrice": warrant.strike_price, "exerciseRatio": warrant.exercise_ratio,
            "expiryDate": warrant.expiry.isoformat(), "lastTradingDate": warrant.last_trade.isoformat(),
            "issuer": issuer, "market": warrant.market,
        })
    result = {
        symbol: {"version": 1, "underlying": symbol, "asOf": as_of,
                 "warrants": sorted(rows, key=lambda row: (row["market"], row["code"]))}
        for symbol, rows in groups.items()
    }
    return result, sorted(unknown_underlyings)


def write_documents(output, contents, retired=()):
    if not contents or any(not SYMBOL.fullmatch(symbol) for symbol in contents):
        raise ValueError("Refusing to publish an empty or invalid warrant catalogue")
    if output.is_symlink() or any(not SYMBOL.fullmatch(symbol) or symbol in contents for symbol in retired):
        raise ValueError("Refusing invalid warrant retention target")
    targets = [output / f"{symbol}.json" for symbol in contents]
    obsolete = [output / f"{symbol}.json" for symbol in sorted(retired)]
    if any(path.is_symlink() for path in (*targets, *obsolete)):
        raise ValueError("Refusing a symlinked warrant snapshot")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp)
        for symbol, body in contents.items():
            (staged / f"{symbol}.json").write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n")
        output.mkdir(exist_ok=True)
        for path in staged.iterdir():
            path.replace(output / path.name)
        for path in obsolete:
            path.unlink()


def iso_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value) is not None
    except ValueError:
        return False


def validate_catalogue(output, contents, as_of, through, listed=None):
    # Compare active prior warrant codes by listing venue, not by underlying suffix.
    if output.is_symlink():
        raise ValueError("Refusing a symlinked warrant directory")
    require(isinstance(as_of, dict) and set(as_of) == set(MASTERS) and all(as_of.values()),
            f"warrants {through}", "complete receipts from TWSE and TPEx are required")
    current, prior = defaultdict(list), defaultdict(list)
    retained_by_file = {}
    for _symbol, doc in contents.items():
        for row in doc["warrants"]:
            current[row["market"]].append(row["code"])
    for path in output.glob("*.json"):
        # Only this producer's regular per-underlying files can be retired.
        # Do not read unrelated paths as if they were a valid market receipt.
        if not SYMBOL.fullmatch(path.stem) or not path.is_file() or path.is_symlink():
            continue
        doc = json.loads(path.read_text())
        require(isinstance(doc, dict) and doc.get("version") == 1 and doc.get("underlying") == path.stem
                and isinstance(doc.get("warrants"), list),
                f"warrants {through}", f"invalid earlier snapshot: {path.name}")
        require(isinstance(doc.get("asOf"), dict) and set(doc["asOf"]) == set(MASTERS)
                and all(isinstance(doc["asOf"][market], str) and doc["asOf"][market] <= source
                        for market, source in as_of.items()),
                f"warrants {through}", f"stale source receipt for {path.name}")
        require(all(isinstance(row, dict) and row.get("market") in MASTERS and isinstance(row.get("code"), str)
                    and iso_day(row.get("expiryDate")) for row in doc["warrants"]),
                f"warrants {through}", f"invalid earlier warrant row: {path.name}")
        live = set()
        for row in doc["warrants"]:
            if date.fromisoformat(row["expiryDate"]) >= through:
                key = row["market"], row["code"]
                live.add(key)
                prior[key[0]].append(key[1])
        retained_by_file[path.stem] = (doc, live)
    for market in MASTERS:
        label = f"{market} warrants {as_of[market]} through {through}"
        now = unique_keys(current[market], label)
        before = unique_keys(prior[market], label + " prior active")
        retain_keys(now, before, label, min_share=.85)
    require(bool(contents), f"warrants {through}", "no mapped underlying documents")
    placed = {(market, code) for market, codes in current.items() for code in codes}
    absent = retained_by_file.keys() - contents.keys()
    # A pass at the market level can still hide all missing rows for ONE
    # underlying. Keep such a file; delete only if its active terms are present
    # under a corrected underlying or the file contains no unexpired terms.
    retired, preserved = set(), {}
    for symbol in absent:
        old, live = retained_by_file[symbol]
        unmapped = live - placed
        if listed is not None:
            # A term absent from both current masters left the exchange
            # (knock-out, recall, last trading day); only listed terms are kept.
            unmapped &= listed
        if not unmapped:
            retired.add(symbol)
        elif unmapped != live or listed is not None and unmapped != {(r["market"], r["code"]) for r in old["warrants"]}:
            # One part was remapped. Keep only the other, still-live terms
            # under their previous receipt, so the next run sees no duplicates.
            preserved[symbol] = {**old, "warrants": [
                row for row in old["warrants"] if (row["market"], row["code"]) in unmapped
            ]}
    return retired, preserved


def publish_documents(output, contents, as_of, through, listed=None):
    retired, preserved = validate_catalogue(output, contents, as_of, through, listed)
    write_documents(output, {**contents, **preserved}, retired)
    if preserved:
        print(f"Warrant files kept for still-listed unmapped terms: {len(preserved)} "
              f"({sum(len(doc['warrants']) for doc in preserved.values())} warrants)", flush=True)
    return retired


def official_warrant_release(url, market, stage):
    try:
        return _read_exchange_json(url, allow_twse=True)
    except OSError as exc:
        if transient(exc):
            # The stage labels are set by the caller, not by a response.
            print(f"::warning::{market} warrant {stage} unavailable ({type(exc).__name__}); "
                  "existing catalogue files unchanged; no publication or delivery receipt", file=sys.stderr)
        raise


def fetch_official_catalogue(through):
    as_of, warrants = {}, []
    for market, url in MASTERS.items():
        raw = official_warrant_release(url, market, "master")
        as_of[market], rows = parse_master(raw, market, through)
        if len(rows) < MIN_WARRANTS:
            raise ValueError(f"{market} master shrank to {len(rows)} current warrants")
        warrants.extend(rows)
    _, issues = release(official_warrant_release(ISSUE_URL, "TPEx", "new listings"), "Date", "Code", through)
    return as_of, warrants, issues


def _git_rows(revision, path):
    for item in git("ls-tree", "-rz", revision, "--", path.as_posix()).split(b"\0"):
        if item:
            meta, filename = item.decode().split("\t", 1)
            mode, kind, blob = meta.split()
            yield mode, kind, blob, Path(filename)


def _git_hashes(paths):
    requests = "".join(path.as_posix() + "\n" for path in paths).encode()
    return git("hash-object", "--no-filters", "--stdin-paths", data=requests).decode().splitlines()


def _warrant_paths(output):
    paths = sorted(output.iterdir())
    if (not paths or any(p.suffix != ".json" or not SYMBOL.fullmatch(p.stem) or not p.is_file()
                         or p.is_symlink() or p.stat().st_mode & 0o111 for p in paths)):
        raise ValueError("Invalid generated warrant paths")
    return paths


def _catalogue_is_holdable(paths, published, through, source_days):
    seen, active = set(), defaultdict(int)
    newest = {}
    for path in paths:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1
                or doc.get("underlying") != path.stem or not isinstance(doc.get("asOf"), dict)
                or set(doc["asOf"]) != set(MASTERS)
                or not isinstance(doc.get("warrants"), list) or not doc["warrants"]):
            return False
        for market, raw in doc["asOf"].items():
            day = date.fromisoformat(raw)
            if day.isoformat() != raw or day > published or not 0 <= (through - day).days <= HOLD_MAX_AGE_DAYS:
                return False
            newest[market] = max(raw, newest.get(market, raw))
        for row in doc["warrants"]:
            market, code = row["market"], row["code"]
            key = market, code
            last, expiry = (date.fromisoformat(row[k]) for k in ("lastTradingDate", "expiryDate"))
            suffix = "TW" if market == "TWSE" else "TWO"
            if (market not in MASTERS or not CODE.fullmatch(code) or key in seen
                    or row["symbol"] != f"{code}.{suffix}" or row["type"] not in ("call", "put")
                    or not isinstance(row["name"], str) or not row["name"].strip()
                    or last > expiry or last.isoformat() != row["lastTradingDate"]
                    or expiry.isoformat() != row["expiryDate"]):
                return False
            seen.add(key)
            if last >= through:
                active[market] += 1
    return (source_days is None or source_days == newest) and all(active[m] >= MIN_WARRANTS for m in MASTERS)


def _write_publication_state(output, as_of, through):
    """Checkpoint the Git tree of the catalogue just built from official releases."""
    paths = _warrant_paths(output)
    if not _catalogue_is_holdable(paths, through, through, as_of):
        # Normal publication still follows its independent coverage guard;
        # a catalogue ineligible for outage fallback cannot earn fresh proof.
        print("::warning::Warrant catalogue not eligible for a new verified hold checkpoint")
        return
    # Git's canonical, flat subtree bytes. This computes an object ID without
    # writing Git objects or hashing filtered versions of the catalogue files.
    tree_bytes = b"".join(b"100644 " + path.name.encode("ascii") + b"\0" + bytes.fromhex(blob)
                          for path, blob in zip(paths, _git_hashes(paths), strict=True))
    tree = git("hash-object", "-t", "tree", "--stdin", data=tree_bytes).decode().strip()
    write_json_atomic(PUBLICATION_STATE, {
        "version": 1,
        "owner": "warrants",
        "workflow": "warrant-data.yml",
        "sources": {**MASTERS, "TPExListings": ISSUE_URL},
        "sourceDays": as_of,
        "verifiedDay": through.isoformat(),
        "catalogueTree": tree,
    }, compact=True, ensure_ascii=True, sort_keys=True, newline=True)


def _last_owned_change(anchor, path):
    raw = git("--no-replace-objects", "log", "-1", "--format=%H%x00%s%x00%ct", anchor, "--", path.as_posix())
    commit, subject, stamp = raw.decode().rstrip("\n").split("\0")
    return commit, subject, datetime.fromtimestamp(int(stamp), ZoneInfo("Asia/Taipei")).date()


def _is_snapshot_root(commit):
    # rev-list/log may suppress a real parent at a shallow boundary. Inspect
    # the selected immutable commit header without resolving or fetching parents.
    raw = git("--no-replace-objects", "cat-file", "commit", commit)
    headers, separator, _ = raw.partition(b"\n\n")
    return bool(separator) and not any(line.startswith(b"parent ") for line in headers.split(b"\n"))


def _held_publication(anchor, output, through):
    state_rows = list(_git_rows(anchor, PUBLICATION_STATE))
    if not state_rows:
        # A pre-checkpoint release can still be verified through its original
        # publication commit. A squash by itself never creates this evidence.
        commit, subject, published = _last_owned_change(anchor, output)
        if subject != PUBLICATION_SUBJECT or not 0 <= (through - published).days <= HOLD_MAX_AGE_DAYS:
            raise ValueError("No warrant publication to verify")
        return commit, published, None, commit[:12]
    [(mode, kind, blob, path)] = state_rows
    if (mode, kind, path) != ("100644", "blob", PUBLICATION_STATE):
        raise ValueError("Unexpected warrant publication state path")
    commit, subject, published = _last_owned_change(anchor, PUBLICATION_STATE)
    if subject != PUBLICATION_SUBJECT and not (subject == SQUASH_SUBJECT and _is_snapshot_root(commit)):
        raise ValueError("Warrant publication state was not written by the warrant owner")
    if not 0 < int(git("cat-file", "-s", blob)) <= 4096:
        raise ValueError("Invalid warrant publication state size")
    raw = git("cat-file", "blob", blob)
    proof = json.loads(raw)
    # Exact canonical JSON also rules out duplicate keys and alternate schemas.
    canonical = json.dumps(proof, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n"
    if (raw != canonical.encode() or set(proof) != {"version", "owner", "workflow", "sources", "sourceDays", "verifiedDay", "catalogueTree"}
            or type(proof["version"]) is not int or proof["version"] != 1
            or proof["owner"] != "warrants" or proof["workflow"] != "warrant-data.yml"
            or proof["sources"] != {**MASTERS, "TPExListings": ISSUE_URL}):
        raise ValueError("Invalid warrant publication state")
    checked = date.fromisoformat(proof["verifiedDay"])
    days = proof["sourceDays"]
    if (checked.isoformat() != proof["verifiedDay"] or not checked <= published <= through
            or not 0 <= (through - checked).days <= HOLD_MAX_AGE_DAYS
            or not isinstance(days, dict) or set(days) != set(MASTERS)):
        raise ValueError("Warrant publication state date cannot be verified")
    tree = git("rev-parse", f"{anchor}:{output.as_posix()}").decode().strip()
    if proof["catalogueTree"] != tree:
        raise ValueError("Warrant publication state does not match the restored tree")
    return anchor, checked, days, f"tree:{tree[:12]}"


def verified_previous_catalogue(output, through):
    """Validate a prior publication, including before/after a genuine tree-only squash."""
    if output != OUTPUT or output.is_symlink():
        return None
    try:
        git_dir = Path(git("rev-parse", "--absolute-git-dir").decode().strip())
        state = json.loads((git_dir / "generated-state.json").read_text())
        anchor = state["generated"]
        if not re.fullmatch(r"[0-9a-f]{40}", anchor) or state["main"] != git("rev-parse", "HEAD").decode().strip():
            return None
        commit, published, source_days, receipt = _held_publication(anchor, output, through)
        entries = {}
        for mode, kind, blob, path in _git_rows(commit, output):
            if mode != "100644" or kind != "blob" or path.parent != output or not SYMBOL.fullmatch(path.stem):
                return None
            entries[path] = blob
        paths = _warrant_paths(output)
        if set(entries) != set(paths):
            return None
        if _git_hashes(paths) != [entries[p] for p in paths]:
            return None
        return receipt if _catalogue_is_holdable(paths, published, through, source_days) else None
    except (CalledProcessError, OSError, KeyError, TypeError, ValueError, OverflowError):
        return None


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=OUTPUT)
    cli.add_argument("--allow-verified-hold", action="store_true",
                     help="Mark a temporary source outage held only for a proven prior publication")
    args = cli.parse_args(argv)
    through = datetime.now(ZoneInfo("Asia/Taipei")).date()
    try:
        as_of, warrants, issues = fetch_official_catalogue(through)
    except OSError as exc:
        receipt = (verified_previous_catalogue(args.output, through)
                   if args.allow_verified_hold and os.environ.get("GITHUB_OUTPUT") and transient(exc) else None)
        if receipt is None:
            raise
        print(f"::warning::Previous published warrant catalogue held ({receipt}); not a fresh delivery")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write("retained=true\n")
        return
    underlyings = Underlyings(json.loads(DIRECTORY.read_text()))
    wanted = {normalize_name(row.underlying_name) for row in warrants}
    for url, (suffix, code_key, name_key) in DIRECTORIES.items():
        try:
            underlyings.add_official_directory(_read_exchange_json(url), suffix, code_key, name_key, wanted)
        except (OSError, ValueError) as exc:
            print(f"Official directory {suffix}: {exc}. Using checked-in directory for this source.", file=sys.stderr)
    previous = read_previous(args.output, as_of)
    issuers = defaultdict(set)
    issuer_names = fetch_issuer_names()
    # MOPS exposes the warrant selector per issuer and type, so one request covers many codes.
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {
            pool.submit(fetch_mops_options, (code, kind)): (code, name)
            for code, name in issuer_names.items() for kind in ("1", "2")
        }
        for task, (code, name) in tasks.items():
            try:
                options, stocks = task.result()
            except (OSError, ValueError, etree.LxmlError) as exc:
                print(f"MOPS issuer {code}: {exc}", file=sys.stderr)
                continue
            for key, label in options:
                if CODE.fullmatch(key):
                    issuers[key, normalize_name(label)].add(name)
            for ticker, label in stocks:
                symbol = underlyings.resolve(label, ticker)
                if symbol:
                    underlyings.names[normalize_name(label)].add(symbol)
    if not issuers:
        raise ValueError("MOPS returned no warrant issuer identities")
    details = {}
    # A bounded supplemental lookup covers display names missing from the directory.
    candidates = {}
    for row in warrants:
        if row.key not in previous and not underlyings.resolve(row.underlying_name):
            candidates.setdefault(normalize_name(row.underlying_name), row)
    supplemental = list(candidates.values())
    picked = {row.key for row in supplemental}
    for row in warrants:
        if len(supplemental) >= 24:
            break
        known_issuer = previous.get(row.key, (None, None))[1] or issuers.get((row.code, normalize_name(row.name)))
        if row.key not in picked and not known_issuer:
            supplemental.append(row)
    for row in supplemental[:24]:
        try:
            issuer, ticker = fetch_detail(row)
            details[row.key] = (issuer, ticker)
            if ticker:
                symbol = underlyings.resolve(row.underlying_name, ticker)
                if symbol:
                    underlyings.names[normalize_name(row.underlying_name)].add(symbol)
        except (OSError, ValueError, etree.LxmlError) as exc:
            print(f"MOPS warrant {row.code}: {exc}", file=sys.stderr)
    skipped = defaultdict(int)
    contents, missing = documents(warrants, as_of, through, issues, underlyings, issuers, previous, details, skipped)
    print(f'Unmapped warrant counts {as_of}: ' + str({market: skipped[market] for market in MASTERS}), flush=True)
    retired = publish_documents(args.output, contents, as_of, through, {(row.market, row.code) for row in warrants})
    if (args.output == OUTPUT and args.allow_verified_hold and os.environ.get("GITHUB_OUTPUT")
            and os.environ.get("GENERATED_BRANCH_MODE") == "1"):
        _write_publication_state(args.output, as_of, through)
    print(f"Warrant files retired after validating term coverage: {len(retired)}", flush=True)
    rows = [row for doc in contents.values() for row in doc["warrants"]]
    print(f"Published {len(rows)} warrants across {len(contents)} underlyings. Missing issuer: "
          f"{sum(row['issuer'] is None for row in rows)}. Unmapped underlyings: {missing}")


if __name__ == "__main__":
    main()
