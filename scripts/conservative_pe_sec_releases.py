"""Official earnings press releases (8-K Item 2.02, or a 6-K for a Taiwan stock's ADR issuer; Exhibit 99.1) from SEC EDGAR.

`fetch` runs in the workflow before analysis: it reads the restored 8-K radar, picks recent
earnings filings of US companies that already have a conservative PE report, and keeps each
filing's Exhibit 99.1 text once per accession (two EDGAR requests per filing, shared cooldown,
declared SEC contact only). It also reads the EDGAR submissions list of US stocks for the earnings
releases of the last half year, those the analysis redoes next first, once a quarter per stock, and keeps the litigation paragraphs of each US stock's
newest 10-Q or 10-K (see conservative_pe_sec_legal), refreshed when a newer quarterly filing exists. A stock
outside the segment file has the risk-factor headings of its newest 10-K read the same way.
`load`, `load_legal` and `load_discussion` are offline and gives the analysis the newest releases within its window. SEC filings are
public records; the text is kept only as model input, never published.
"""

from __future__ import annotations

import argparse
import datetime as dt
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys

from scripts import conservative_pe_sec_discussion as discussion
from scripts import conservative_pe_sec_legal as legal_note
from scripts import conservative_pe_sec_losses as losses

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/conservative-pe/sec-releases"
RADAR = ROOT / "docs/report/research/sec-radar.json"
US_SEC = ROOT / "docs/report/fundamentals/us-sec.json"
REPORTS = ROOT / "docs/report/conservative-pe"
WINDOW_DAYS = 30
HALF_YEAR_DAYS = 183
KEEP_DAYS = 500  # four quarterly releases through the next reporting window
HISTORY_SYMBOLS = 40
SIC_BACKFILL_LIMIT = 40
HISTORY_RECHECK_DAYS = 80  # a newer quarterly release is due about every quarter
HISTORY_RECHECK_GAP = 14
FINANCIALS = ROOT / "docs/report/financials"
EXCERPT_WEAK = 700  # of the excerpt, kept for what got worse further down the release
BODY_LIMIT = 12_000
EXCERPT_LIMIT = 2_000  # long enough for the guidance table's narrative, not only the headline
LEGAL_RECHECK_DAYS = 80  # a newer 10-Q is due about every quarter
LEGAL_RECHECK_GAP = 30
MAX_FILINGS = 40
VERSION = 1
LOSSES_LIMIT = 60  # one companyfacts file a stock, once a quarter
LOSSES_RECHECK_GAP = 14
LOSSES_ASSETS = 2  # banks and insurers owe most of what they hold; a smaller insurer holds about three times its equity
RISK_RECHECK_DAYS = 60  # a 10-K is due once a year; look again now and then
LEGAL_READER = 4  # 4: preserves MD&A subjects and numeric bank evidence; old filings are reread under the existing history cap
READER = 3  # bumped when the reader can find releases an older one missed (3: "EX-99."); text-less rows are read again
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
# Taiwan stocks whose ADR issuer files its quarterly results release with the SEC on Form 6-K.
ADR_CIKS = {"2330.TW": "0001046179"}  # TSMC (NYSE: TSM)
EARNINGS_6K = re.compile(r"[a-z]+-\d{8}x6k\.html?")  # e.g. tsm-20261015x6k.htm; monthly revenue and board notices differ
RESULTS_TEXT = re.compile(r"\breports?\b.{0,160}\bquarter\b|\bquarter\b.{0,80}\b(?:results|earnings)\b", re.I | re.S)
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
DOCUMENT = re.compile(r"[A-Za-z0-9_.-]+\.html?")
BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "center"}
# Sections after the business narrative: legal boilerplate, company profile, contacts, tables.
STOP = re.compile(r"^(?:forward[- ]looking statements?|safe harbor|cautionary (?:note|statement)|"
                  r"about [A-Z]|non-gaap financial measures?|use of non-gaap|investor (?:relations )?contacts?|"
                  r"media contacts?|conference call|webcast|(?:condensed )?consolidated (?:statements?|balance sheets?))",
                  re.I)


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in BLOCK:
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def plain_text(body):
    parser = Text()
    parser.feed(body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body)
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


class IndexTable(HTMLParser):
    """Rows of the filing index's document table: cell texts plus the row's document link."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell, self.href = [], None, None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.href = [], None
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag == "a" and self.row is not None and self.href is None:
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append((self.row, self.href))
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def folder(cik, accession):
    return f"/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/"


RELEASE_WORDS = re.compile(r"earnings|results|press release|news release", re.I)


def exhibit_kind(cell):
    """EX-99, EX-99., EX-99.1, EX-99.01 and EX-99.1 (PRESS RELEASE) all name an Exhibit 99 document."""
    match = re.fullmatch(r"EX-99(?:\.0?(\d{1,2})|\.)?(?:\s.*)?", cell.upper())
    if not match:
        return None
    return f"EX-99.{int(match.group(1))}" if match.group(1) else "EX-99"


def exhibit_types(index_html):
    parser = IndexTable()
    parser.feed(index_html.decode("utf-8", errors="replace") if isinstance(index_html, bytes) else index_html)
    return [cell for cells, _ in parser.rows for cell in cells if cell.upper().startswith("EX-")]


def exhibit_url(index_html, cik, accession):
    parser = IndexTable()
    parser.feed(index_html.decode("utf-8", errors="replace") if isinstance(index_html, bytes) else index_html)
    base = folder(cik, accession)
    found, described = {}, []
    for cells, href in parser.rows:
        kind = next((exhibit_kind(cell) for cell in cells if exhibit_kind(cell)), None)
        if not kind or not isinstance(href, str):
            continue
        path = href.split("?", 1)[0]
        if path.startswith("/ix?doc="):
            path = path[len("/ix?doc="):]
        name = path.rsplit("/", 1)[-1]
        if path == base + name and DOCUMENT.fullmatch(name):
            url = "https://www.sec.gov" + path
            found.setdefault(kind, url)
            if any(RELEASE_WORDS.search(cell) for cell in cells):
                described.append(url)
    # The earnings release is Exhibit 99.1; a lone Exhibit 99 is the same document; otherwise the
    # first Exhibit 99 whose description calls it a press release or results.
    if found.get("EX-99.1"):
        return found["EX-99.1"]
    if len(found) == 1 and found.get("EX-99"):
        return found["EX-99"]
    return described[0] if described else None


def iso_day(value):
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def report_symbols(reports=REPORTS):
    return {path.stem for path in Path(reports).glob("*.json")
            if SYMBOL.fullmatch(path.stem) and not path.stem.endswith((".TW", ".TWO"))}


def candidates(radar, symbols, today):
    """Newest earnings 8-K per covered symbol within the window, newest first."""
    newest = {}
    for event in radar.get("events", []) if isinstance(radar, dict) else []:
        if not isinstance(event, dict) or event.get("form") not in ("8-K", "8-K/A"):
            continue
        day, accession, cik = iso_day(event.get("date")), event.get("accession"), event.get("cik")
        items = event.get("items") or []
        if (not day or not 0 <= (today - day).days <= WINDOW_DAYS or "2.02" not in items
                or not isinstance(accession, str) or not ACCESSION.fullmatch(accession)
                or not isinstance(cik, str) or not cik.isdigit()):
            continue
        for symbol in event.get("symbols") or [event.get("symbol")]:
            if symbol in symbols and (symbol not in newest or (day, event["form"] == "8-K") > newest[symbol][:2]):
                newest[symbol] = (day, event["form"] == "8-K", accession, cik)
    rows = [dict(symbol=s, date=v[0].isoformat(), accession=v[2], cik=v[3]) for s, v in newest.items()]
    return sorted(rows, key=lambda row: (row["date"], row["symbol"]), reverse=True)


def cache_file(cache, symbol):
    return Path(cache) / f"{symbol}.json"


def read_document(cache, symbol):
    path = cache_file(cache, symbol)
    try:
        data = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != VERSION or data.get("symbol") != symbol:
        return {}
    return data


def read_cache(cache, symbol):
    return [row for row in read_document(cache, symbol).get("releases", []) if valid_release(row)]


def history_due(symbol, today, cache=CACHE):
    """Never looked up, or no release newer than about a quarter: the radar does not follow every company."""
    read_on = iso_day(read_document(cache, symbol).get("historyReadOn"))
    if read_on is None:
        return True
    newest = max((iso_day(row["date"]) for row in read_cache(cache, symbol)), default=read_on)
    return (today - newest).days >= HISTORY_RECHECK_DAYS and (today - read_on).days >= HISTORY_RECHECK_GAP


def history_read(symbol, cache=CACHE):
    """Whether this stock's half year of earnings releases has been looked up on EDGAR."""
    return iso_day(read_document(cache, symbol).get("historyReadOn")) is not None


def valid_release(row):
    return (isinstance(row, dict) and isinstance(row.get("accession"), str) and ACCESSION.fullmatch(row["accession"])
            and iso_day(row.get("date")) is not None
            and isinstance(row.get("url"), str) and row["url"].startswith("https://www.sec.gov/Archives/edgar/data/")
            and (row.get("body") is None or isinstance(row["body"], str) and len(row["body"]) <= BODY_LIMIT)
            and (row.get("reader") is None or isinstance(row["reader"], int))
            and row.get("form", "8-K") in ("8-K", "6-K"))


def valid_legal(row):
    return (isinstance(row, dict) and isinstance(row.get("accession"), str) and ACCESSION.fullmatch(row["accession"])
            and row.get("form") in legal_note.FORMS and iso_day(row.get("date")) is not None
            and isinstance(row.get("url"), str) and row["url"].startswith("https://www.sec.gov/Archives/edgar/data/")
            and isinstance(row.get("body"), str) and len(row["body"]) <= legal_note.BODY_LIMIT
            and isinstance(row.get("discussion", ""), str) and len(row.get("discussion", "")) <= discussion.BODY_LIMIT
            and discussion.valid_bank_text(row.get("bankDiscussion", "")))


def legal_due(cache, symbol, today):
    """Never looked up, or looked up a month ago and the filing read then is a quarter old."""
    document = read_document(cache, symbol)
    checked = iso_day(document.get("legalCheckedOn"))
    if checked is None or document.get("legalReader", 1) < LEGAL_READER:
        return True
    if (today - checked).days < LEGAL_RECHECK_GAP:
        return False
    row = document.get("legal")
    return (not valid_legal(row) or (today - iso_day(row["date"])).days >= LEGAL_RECHECK_DAYS
            or (discussion.is_bank(document.get("sic")) and "bankDiscussion" not in row))


def read_legal(http, cache, symbol, submissions, cik, today):
    """Keep the newest 10-Q/10-K's litigation paragraphs; one document request only when the filing is new."""
    filing = legal_note.legal_filing(submissions, cik, today)
    document = read_document(cache, symbol)
    old = document.get("legal")
    is_bank = discussion.is_bank(document.get("sic"))
    if filing is None or (valid_legal(old) and old["accession"] == filing["accession"]
                          and document.get("legalReader", 1) >= LEGAL_READER
                          and (not is_bank or "bankDiscussion" in old)):
        keep(cache, symbol, None, today, legal_checked_on=today.isoformat())
        return False
    page = http.get(filing["url"])
    # A filing without litigation paragraphs is remembered too, so it is not read again.
    body, bank = discussion.discussion_parts(page, document.get("sic"))
    row = dict(filing, body=legal_note.legal_text(page), discussion=body)
    if is_bank:
        row["bankDiscussion"] = bank  # empty means this reader looked but found no numerical evidence
    keep(cache, symbol, None, today, legal=row,
         legal_checked_on=today.isoformat())
    return True


def annual_filing(submissions, cik, today):
    """The newest original 10-K of the last 540 days with its fiscal year end, or None."""
    if not isinstance(submissions, dict) or str(submissions.get("cik", "")).lstrip("0") != str(int(cik)):
        return None
    recent = (submissions.get("filings") or {}).get("recent") or {}
    columns = [recent.get(key) for key in ("form", "accessionNumber", "filingDate", "reportDate", "primaryDocument")]
    if not all(isinstance(column, list) for column in columns):
        return None
    rows = [dict(accession=accession, date=day, periodEnd=end,
                 url="https://www.sec.gov" + folder(cik, accession) + document)
            for form, accession, day, end, document in zip(*columns, strict=False)
            if form == "10-K" and isinstance(accession, str) and ACCESSION.fullmatch(accession)
            and isinstance(document, str) and DOCUMENT.fullmatch(document) and iso_day(day) and iso_day(end)
            and end <= day and 0 <= (today - iso_day(day)).days <= 540]
    return max(rows, key=lambda row: row["date"], default=None)


def valid_risks(row):
    from scripts.build_conservative_pe import valid_risk_factors
    return (isinstance(row, dict) and isinstance(row.get("accession"), str) and ACCESSION.fullmatch(row["accession"])
            and iso_day(row.get("date")) is not None and iso_day(row.get("periodEnd")) is not None
            and isinstance(row.get("url"), str) and row["url"].startswith("https://www.sec.gov/Archives/edgar/data/")
            and valid_risk_factors(row.get("headings")))


def risks_due(cache, symbol, today):
    checked = iso_day(read_document(cache, symbol).get("risksCheckedOn"))
    return checked is None or (today - checked).days >= RISK_RECHECK_DAYS


def read_risks(http, cache, symbol, submissions, cik, today):
    """Keep the newest 10-K's own risk-factor headings; one document request only when the filing is new."""
    from scripts.build_conservative_pe import risk_factors
    filing, old = annual_filing(submissions, cik, today), read_document(cache, symbol).get("risks")
    if filing is None or (valid_risks(old) and old["accession"] == filing["accession"]):
        keep(cache, symbol, None, today, risks_checked_on=today.isoformat())
        return False
    headings, reason = risk_factors(http.get(filing["url"]))
    print(f"sec_risk_headings symbol={symbol} count={len(headings)} reason={reason or '-'}", flush=True)
    # A 10-K without readable headings is remembered too, so it is not read again.
    keep(cache, symbol, None, today, risks=dict(filing, headings=headings), risks_checked_on=today.isoformat())
    return True


def lender_quarter(symbol, financials=FINANCIALS):
    """The newest quarter end of a US stock that looks like a bank or insurer (no cost of revenue), else None."""
    try:
        quarterly = json.loads((Path(financials) / (symbol + ".json")).read_text(encoding="utf-8"))["quarterly"]
        values, end = quarterly["values"], iso_day(quarterly["end"][-1])
        assets, equity = values["totalAssets"][-1], values["equity"][-1]
        costs = [row for name in ("costOfRevenue", "grossProfit") for row in (values.get(name) or [])[-4:]]
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    if not all(type(v) in (int, float) and v > 0 for v in (assets, equity)) or any(row is not None for row in costs):
        return None
    return end if assets >= LOSSES_ASSETS * equity else None


def losses_due(cache, symbol, today, financials=FINANCIALS):
    """A bank or insurer whose newest quarter is not in the figures kept, unless it was looked up lately."""
    document = read_document(cache, symbol)
    if document.get("sic") in losses.UTILITY_SICS:
        try:
            end = iso_day(json.loads((Path(financials) / (symbol + ".json")).read_text())["quarterly"]["end"][-1])
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return False
    else:
        end = lender_quarter(symbol, financials)
    if end is None:
        return False
    row = document.get("losses")
    checked = iso_day(row.get("checkedOn")) if isinstance(row, dict) else None
    if checked is None or not losses.valid(row.get("data")):
        return True
    newest = max((iso_day(part["now"][0]) for part in row["data"].values()), default=checked)
    return (end - newest).days > 7 and (today - checked).days >= LOSSES_RECHECK_GAP


def read_losses(http, cache, symbol, cik, today):
    facts = json.loads(http.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"))
    data = losses.summary(facts, read_document(cache, symbol).get("sic"))
    print(f"sec_losses symbol={symbol} rows={','.join(sorted(data)) or '-'}", flush=True)
    # A stock that is neither a bank nor an insurer is remembered too.
    keep(cache, symbol, None, today, loss_figures=dict(checkedOn=today.isoformat(), data=data))
    return bool(data)


def keep(cache, symbol, release, today, *, history_read_on=None, legal=None, legal_checked_on=None,
         risks=None, risks_checked_on=None, loss_figures=None, sic=None):
    document = read_document(cache, symbol)
    rows = [row for row in read_cache(cache, symbol)
            if (release is None or row["accession"] != release["accession"])
            and (today - iso_day(row["date"])).days <= KEEP_DAYS]
    rows = sorted([*([release] if release else []), *rows], key=lambda row: row["date"], reverse=True)[:4]
    payload = {"version": VERSION, "symbol": symbol, "releases": rows}
    # An empty string means a matching SEC submission supplied no classification.
    # Keep that result until the next regular lookup, without repeating the backfill.
    if sic is not None or "sic" in document:
        payload["sic"] = sic if sic is not None else document["sic"]
    if history_read_on or iso_day(document.get("historyReadOn")):
        payload["historyReadOn"] = history_read_on or document["historyReadOn"]
    if legal is not None or valid_legal(document.get("legal")):
        payload["legal"] = legal if legal is not None else document["legal"]
    if legal_checked_on or iso_day(document.get("legalCheckedOn")):
        payload["legalCheckedOn"] = legal_checked_on or document["legalCheckedOn"]
    if legal_checked_on:
        payload["legalReader"] = LEGAL_READER  # every legal lookup is made by this reader
    elif isinstance(document.get("legalReader"), int):
        payload["legalReader"] = document["legalReader"]
    if risks is not None or valid_risks(document.get("risks")):
        payload["risks"] = risks if risks is not None else document["risks"]
    if risks_checked_on or iso_day(document.get("risksCheckedOn")):
        payload["risksCheckedOn"] = risks_checked_on or document["risksCheckedOn"]
    # A pre-SIC companyfacts lookup may have cached an empty lender summary for a utility.
    was_utility = document.get("sic") in losses.UTILITY_SICS
    is_utility = payload.get("sic") in losses.UTILITY_SICS
    if loss_figures or (was_utility == is_utility and isinstance(document.get("losses"), dict)):
        payload["losses"] = loss_figures or document["losses"]
    path = cache_file(cache, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False))
    temporary.replace(path)


def waiting_symbols(reports=REPORTS, financials=FINANCIALS, focus=()):
    """US stocks in the order their releases are looked up: named stocks, reports the analysis redoes next
    (without a ratio first, then the oldest), withdrawn or new stocks, reports already reviewed, then the rest."""
    from scripts.build_conservative_pe import SecSegments, half_year_reviewed
    named = [symbol for symbol in focus if SYMBOL.fullmatch(symbol) and not symbol.endswith((".TW", ".TWO"))
             and (Path(financials) / (symbol + ".json")).is_file()]
    segments = SecSegments().rows
    dated, returning, reviewed, others = [], [], [], []
    for path in sorted(Path(financials).glob("*.json")):
        symbol = path.stem
        if not SYMBOL.fullmatch(symbol) or symbol.endswith((".TW", ".TWO")) or symbol in named:
            continue
        try:
            old = json.loads((Path(reports) / path.name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Most stocks without a report never qualify for one; those with segment evidence did.
            (returning if symbol in segments else others).append((symbol,))
            continue
        old = old if isinstance(old, dict) else {}
        key = (old.get("affectedEarningsRatio") is not None, str(old.get("generatedAt", "")), symbol)
        (reviewed if half_year_reviewed(old) else dated).append(key)
    return named + [row[-1] for group in (dated, returning, reviewed, others) for row in sorted(group)]


def sec_ciks(path):
    """CIKs of the SEC financials file; the radar follows fewer companies."""
    from scripts.build_us_segments import cik_map
    try:
        return {symbol: str(cik).zfill(10) for symbol, cik in cik_map(json.loads(Path(path).read_text())).items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def known_ciks(radar):
    """CIKs the 8-K radar already resolved, by symbol."""
    found = {}
    if not isinstance(radar, dict):
        return found
    checked = radar.get("checkedSymbols")
    for symbol, row in (checked.items() if isinstance(checked, dict) else ()):
        if isinstance(row, dict) and isinstance(row.get("cik"), str) and row["cik"].isdigit():
            found[symbol] = row["cik"]
    for event in radar.get("events", []):
        cik = event.get("cik") if isinstance(event, dict) else None
        if isinstance(cik, str) and cik.isdigit():
            for symbol in event.get("symbols") or [event.get("symbol")]:
                if isinstance(symbol, str):
                    found.setdefault(symbol, cik)
    return found


def earnings_filings(submissions, cik, today, days=HALF_YEAR_DAYS):
    """Earnings 8-Ks (Item 2.02) of the last `days` from an EDGAR submissions document, newest first."""
    if not isinstance(submissions, dict) or str(submissions.get("cik", "")).lstrip("0") != str(int(cik)):
        return []
    recent = (submissions.get("filings") or {}).get("recent") or {}
    columns = [recent.get(key) for key in ("form", "accessionNumber", "filingDate", "items")]
    if not all(isinstance(column, list) for column in columns):
        return []
    rows = []
    for form, accession, day, items in zip(*columns, strict=False):
        filed = iso_day(day)
        if (form in ("8-K", "8-K/A") and isinstance(accession, str) and ACCESSION.fullmatch(accession)
                and filed and 0 <= (today - filed).days <= days and isinstance(items, str)
                and "2.02" in re.findall(r"\b[1-9]\.\d{2}\b", items)):
            rows.append(dict(date=filed.isoformat(), accession=accession, cik=str(int(cik)).zfill(10), amended=form != "8-K"))
    # One release per day: an amendment only when the original is missing.
    by_day = {}
    for row in sorted(rows, key=lambda row: row["amended"]):
        by_day.setdefault(row["date"], row)
    return sorted(by_day.values(), key=lambda row: row["date"], reverse=True)


def results_6k(submissions, cik, today, days=HALF_YEAR_DAYS):
    """Form 6-K filings that look like a quarterly results release, newest first."""
    if not isinstance(submissions, dict) or str(submissions.get("cik", "")).lstrip("0") != str(int(cik)):
        return []
    recent = (submissions.get("filings") or {}).get("recent") or {}
    columns = [recent.get(key) for key in ("form", "accessionNumber", "filingDate", "primaryDocument")]
    if not all(isinstance(column, list) for column in columns):
        return []
    rows = []
    for form, accession, day, document in zip(*columns, strict=False):
        filed = iso_day(day)
        if (form == "6-K" and isinstance(accession, str) and ACCESSION.fullmatch(accession)
                and isinstance(document, str) and EARNINGS_6K.fullmatch(document)
                and filed and 0 <= (today - filed).days <= days):
            rows.append(dict(date=filed.isoformat(), accession=accession, cik=str(int(cik)).zfill(10), form="6-K"))
    return sorted(rows, key=lambda row: row["date"], reverse=True)


def read_release(http, cache, symbol, row, today):
    """Keeps the filing's Exhibit 99 text; False when a 6-K turns out not to be a results release."""
    base = "https://www.sec.gov" + folder(row["cik"], row["accession"])
    index = http.get(base + row["accession"] + "-index.htm")
    url = exhibit_url(index, row["cik"], row["accession"])
    full_body = plain_text(http.get(url)) if url else None
    body = full_body[:BODY_LIMIT] if full_body is not None else None
    if row.get("form") == "6-K" and not RESULTS_TEXT.search((body or "")[:1500]):
        print(f"sec_6k_not_results symbol={symbol} accession={row['accession']}", flush=True)
        return False
    if url is None:
        types = ",".join(exhibit_types(index)[:8]) or "-"
        print(f"sec_release_no_exhibit symbol={symbol} accession={row['accession']} types={types}", flush=True)
    elif not excerpt(body or ""):
        print(f"sec_release_no_excerpt symbol={symbol} accession={row['accession']} chars={len(body or '')}", flush=True)
    if full_body and guidance_outside_body_limit(full_body):
        # A countable signal for newly fetched filings only; no extra request and no longer stored body.
        print(f"sec_guidance_beyond_body_limit symbol={symbol} accession={row['accession']}", flush=True)
    # A filing without a usable Exhibit 99 is remembered so it is not read again by this reader version.
    keep(cache, symbol, dict(accession=row["accession"], date=row["date"],
                             url=url or base + row["accession"] + "-index.htm", body=body, reader=READER,
                             **({"form": "6-K"} if row.get("form") == "6-K" else {})), today)
    return True


def unread_releases(cache, symbols, today):
    """Cached filings an older reader kept without text, within the half year, newest first."""
    rows = []
    for symbol in symbols:
        for row in read_cache(cache, symbol):
            cik = re.match(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/", row["url"])
            if (row.get("body") is None and row.get("reader", 1) < READER and cik
                    and (today - iso_day(row["date"])).days <= HALF_YEAR_DAYS):
                rows.append(dict(symbol=symbol, accession=row["accession"], date=row["date"],
                                 cik=cik.group(1).zfill(10)))
    return sorted(rows, key=lambda row: (row["date"], row["symbol"]), reverse=True)


def outside_segments(symbols):
    """Stocks without a readable row in the segment file, in the given order."""
    from scripts.build_conservative_pe import SecSegments, valid_segment_row
    rows = SecSegments().rows
    # No segment file restored: say nothing rather than read every stock's 10-K again.
    return [symbol for symbol in dict.fromkeys(symbols) if rows and not valid_segment_row(rows.get(symbol))]


def planned_symbols(selector, focus):
    """Use the analysis selector, holds, daily reservations and report priorities before applying SEC limits."""
    from scripts import build_conservative_pe as pe

    current, sec = pe.now(), pe.SecSegments()
    holds = pe.load_input_holds(current)
    selected = {s: c for s, c in pe.select_public(selector, current).items()
                if not holds.active(c, current.date(), sec)}
    state = pe.budget_state(pe.BUDGET, current)
    named, _ = pe.resolve_focus(focus, selected)
    chosen = pe.plan_reports(selected, state, pe.analysis_limit(os.environ), pe.OUTPUT, current, sec=sec, focus=named)
    return [company["symbol"] for company in chosen]


def fetch(cache=CACHE, radar=RADAR, reports=REPORTS, *, http=None, today=None, limit=MAX_FILINGS,
          financials=FINANCIALS, history=HISTORY_SYMBOLS, focus=(), focus_only=False, us_sec=None, planned=()):
    """Bounded EDGAR read; returns (kept, skipped). Stops at the first cooldown.

    focus_only: read nothing but the named stocks (a manual comparison that needs their filings now)."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    try:
        radar_data = json.loads(Path(radar).read_text())
    except (OSError, ValueError):
        return 0, 0
    covered_symbols = report_symbols(reports)
    todo = [row for row in candidates(radar_data, covered_symbols, today)
            if row["accession"] not in {r["accession"] for r in read_cache(cache, row["symbol"])}]
    todo = [row for row in [*todo, *unread_releases(cache, sorted(covered_symbols), today)]
            if not focus_only or row["symbol"] in focus][:limit]
    ciks = sec_ciks(us_sec or US_SEC) | known_ciks(radar_data)
    rest = waiting_symbols(reports, financials, focus)
    eligible = set(rest).intersection(ciks)
    order = [symbol for symbol in dict.fromkeys([*focus, *planned, *rest]) if symbol in eligible]
    waiting = [symbol for symbol in order if history_due(symbol, today, cache)][:history]
    # Every covered US stock keeps a current contingencies note, named and waiting stocks first.
    covered = [path.stem for path in sorted(Path(financials).glob("*.json"))
               if SYMBOL.fullmatch(path.stem) and not path.stem.endswith((".TW", ".TWO"))
               and (Path(reports) / path.name).is_file() and path.stem in ciks]
    legal_todo = [symbol for symbol in dict.fromkeys([*order, *covered])
                  if legal_due(cache, symbol, today)][:history]
    risk_todo = [symbol for symbol in outside_segments([*order, *covered])
                 if risks_due(cache, symbol, today)][:history]
    loss_order = list(dict.fromkeys([*order, *covered]))
    losses_todo = [symbol for symbol in loss_order
                   if losses_due(cache, symbol, today, financials)][:LOSSES_LIMIT]
    if focus_only:
        named = set(focus)
        losses_todo = [symbol for symbol in losses_todo if symbol in named]
        risk_todo = [symbol for symbol in risk_todo if symbol in named]
        waiting = [symbol for symbol in waiting if symbol in named]
        legal_todo = [symbol for symbol in legal_todo if symbol in named]
    lookups = set(waiting) | set(legal_todo) | set(risk_todo)
    extra = 0
    for symbol in order:
        if symbol in lookups or (focus_only and symbol not in focus):
            continue
        if "sic" not in read_document(cache, symbol):
            lookups.add(symbol)
            extra += 1
            if extra >= SIC_BACKFILL_LIMIT:
                break
    adr = [symbol for symbol in ADR_CIKS
           if (Path(reports) / f"{symbol}.json").is_file() and (not focus_only or symbol in focus)]
    if not todo and not lookups and not losses_todo and not adr:
        return 0, 0
    if http is None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from build_sec_radar import SecHttp
        http = SecHttp({})
    kept = skipped = 0
    try:
        for row in todo:
            try:
                read_release(http, cache, row["symbol"], row, today)
            except Exception as error:  # noqa: BLE001 - one filing never stops the others, a cooldown does
                if type(error).__name__ == "Cooldown":
                    raise
                skipped += 1
                continue
            kept += 1
        for symbol in (s for s in order if s in lookups):
            try:
                cik = ciks[symbol]
                submissions = json.loads(http.get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
                if str(submissions.get("cik", "")).lstrip("0") == str(int(cik)):
                    sic = str(submissions.get("sic") or "").strip()
                    if sic or "sic" not in read_document(cache, symbol):
                        keep(cache, symbol, None, today, sic=sic)
                    if (sic in losses.UTILITY_SICS and symbol not in losses_todo
                            and losses_due(cache, symbol, today, financials)):
                        losses_todo.append(symbol)
                if symbol in legal_todo and read_legal(http, cache, symbol, submissions, cik, today):
                    kept += 1
                if symbol in risk_todo and read_risks(http, cache, symbol, submissions, cik, today):
                    kept += 1
                if symbol not in waiting:
                    continue
                filings = earnings_filings(submissions, cik, today)
                stored = {r["accession"] for r in read_cache(cache, symbol)}
                for row in filings[:2]:
                    if row["accession"] not in stored:
                        read_release(http, cache, symbol, row, today)
                        kept += 1
            except Exception as error:  # noqa: BLE001 - one stock never stops the others, a cooldown does
                if type(error).__name__ == "Cooldown":
                    raise
                skipped += 1
                continue
            keep(cache, symbol, None, today, history_read_on=today.isoformat())
        for symbol in sorted(losses_todo, key=loss_order.index)[:LOSSES_LIMIT]:
            try:
                kept += read_losses(http, cache, symbol, ciks[symbol], today)
            except Exception as error:  # noqa: BLE001 - optional figures, a cooldown stops the run
                if type(error).__name__ == "Cooldown":
                    raise
                skipped += 1
        for symbol in adr:
            # One submissions request; at most two unread results 6-Ks (the newest and the one before).
            try:
                cik = ADR_CIKS[symbol]
                submissions = json.loads(http.get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
                stored = {r["accession"] for r in read_cache(cache, symbol)}
                for row in [row for row in results_6k(submissions, cik, today) if row["accession"] not in stored][:2]:
                    kept += bool(read_release(http, cache, symbol, row, today))
            except Exception as error:  # noqa: BLE001 - optional context, a cooldown stops the run
                if type(error).__name__ == "Cooldown":
                    raise
                skipped += 1
    except Exception as error:  # noqa: BLE001
        if type(error).__name__ != "Cooldown":
            raise
        print("SEC cooldown; remaining releases wait for the next run", flush=True)
    return kept, skipped


# File names, contacts, units and accounting notes ahead of the story: they crowd out what the company reports.
FURNITURE = re.compile(r"^\S+\.html?$|\S@\S|\bexhibit 99|^\(?(?:\$|dollars|amounts|unaudited)[^.]*\b(?:millions|thousands|except)\b[^.]*$|"
                       r"^(?:from|contacts?|media|investors?|source|for immediate release)\b[^.]{0,80}$|"
                       r"^note: .*\b(?:non-gaap|metrics)\b|\((?:media|investors?|investment community)\)$", re.I)
# A release opens with its good news; what fell or cost more (WEAK) stands in the segment paragraphs below.


# Guidance is distinct from a release's first 2,000-character narrative excerpt.
GUIDANCE_LINE_LIMIT = 3
GUIDANCE_CHAR_LIMIT = 600
GUIDANCE_WORD = re.compile(
    r"\b(?:outlook|guidance|guid(?:es|ing)|expect(?:s|ed|ing)?|forecast(?:s|ed|ing)?|"
    r"anticipat(?:es?|ed|ing)|project(?:s|ed|ing)?)\b", re.I)
GUIDANCE_PERIOD = re.compile(
    r"\b(?:full[- ](?:fiscal[- ])?year|(?:fiscal (?:year )?|FY\s*)20\d{2}|"
    r"(?:this|next|current|upcoming|coming|first|second|third|fourth|[1-4](?:st|nd|rd|th))"
    r" (?:fiscal )?quarter|(?:Q[1-4]|[1-4]Q)(?:\s*(?:20)?\d{2})?\b|"
    r"20\d{2} (?:financial )?(?:outlook|guidance|revenue|sales|earnings|EPS)|"
    r"(?:this|next|current|coming) (?:fiscal )?year|(?:fiscal )?(?:year|quarter) end(?:s|ing))\b", re.I)
GUIDANCE_METRIC = re.compile(
    r"\b(?:earnings per (?:diluted |common )?share|EPS|revenue[s]?|sales|"
    r"EBITDA|(?:gross|operating|profit) margin|operating (?:income|profit|earnings)|"
    r"net (?:income|earnings|profit)|(?:free )?cash flow|capital (?:spending|expenditures)|"
    r"capex|inflation|tax rate|diluted shares)\b", re.I)
GUIDANCE_FIGURE = re.compile(
    r"(?:[$€£]\s*[-(]?\s*\d|\b\d[\d,.]*\s*(?:%|bps\b|basis points\b|[MBK]\b|"
    r"million\b|billion\b|thousand\b))", re.I)
GUIDANCE_CHANGE = re.compile(
    r"\b(?:updat\w*|rais\w*|lower\w*|revis\w*|increas\w*|reduc\w*|"
    r"cut|cuts|lift\w*|previous(?:ly)?|prior guidance)\b", re.I)
GUIDANCE_TRANSACTION = re.compile(
    r"\b(?:acquisit\w*|acquir\w*|merger|combination|transaction|divest\w*|"
    r"disposition|sp[ui]n[- ]off|sold (?:business|operations)|sale of|contribution from)\b", re.I)
GUIDANCE_LEGAL = re.compile(
    r"\b(?:forward[- ]looking statements?|safe harbor|private securities litigation reform act|"
    r"actual results (?:could|may|might|will) differ|no obligation to update|"
    r"risks and uncertainties|words such as)\b", re.I)
GUIDANCE_LEGAL_HEADING = re.compile(
    r"^(?:information about |cautionary (?:note|statement)(?: regarding)?\s*)?"
    r"(?:forward[- ]looking(?: statements?)?(?: disclaimer| disclosure)?|safe harbor(?: statement)?|"
    r"cautionary (?:note|statements?))\s*[:.]?$", re.I)
GUIDANCE_HEADING = re.compile(
    r"^(?:(?:financial|business|operating|earnings|annual|quarterly|updated|revised|"
    r"full[- ]year|fiscal(?: year)?|20\d{2}|FY\s*20\d{2}|Q[1-4]|first|second|third|fourth|"
    r"quarter|next|year)\s+)*(?:outlook|guidance|expectations)"
    r"(?:\s+(?:for\s+)?(?:fiscal(?: year)?\s+)?(?:20\d{2}|FY\s*20\d{2}|Q[1-4]))?\s*[:.]?$",
    re.I)
GUIDANCE_COLUMNS = re.compile(
    r"\b(?:as of|previous|prior|original|old)\b.{0,100}\b(?:as of|current|new|updated|revised)\b", re.I)
GUIDANCE_SCHEDULE = re.compile(
    r"\b(?:will|plans? to|expects? to)\s+(?:\w+\s+){0,4}(?:discuss|provide|announce|"
    r"present|share|review|release)\b.{0,100}\b(?:outlook|guidance|forecast|details)\b", re.I)
GUIDANCE_HISTORICAL = re.compile(
    r"^(?:the )?(?:previous|prior|former|old) guidance\b|"
    r"\b(?:previously expect(?:ed|s)?|had expected|was expected|versus (?:our |its )?guidance|"
    r"(?:exceeded|met|below|above|compared (?:with|to)) (?:our |its |the )?(?:prior )?guidance)\b", re.I)


GUIDANCE_ROW_PREFIX = re.compile(
    r"\s*[•*\-–]?\s*(?:(?:total|annual|consolidated|adjusted|GAAP|non-GAAP|"
    r"reported|product|same-restaurant|diluted|net|an|a)\s+){0,5}", re.I)
GUIDANCE_COLUMN_CELL = re.compile(
    r"(?:(?:as of) [A-Za-z]+(?: [0-9]{1,2},)? 20\d{2}|"
    r"(?:previous|prior|original|old|current|new|updated|revised) guidance)", re.I)
GUIDANCE_AMOUNT = r"(?:[$€£]\s*)?[-(]?\s*\d[\d,.]*\s*(?:%|[MBK]|million|billion|thousand)?\)?"
GUIDANCE_AMOUNT_CELL = re.compile(
    GUIDANCE_AMOUNT + r"(?:\s*(?:to|–|—|-)\s*" + GUIDANCE_AMOUNT + r")?", re.I)
GUIDANCE_PAST = re.compile(r"\b(?:was|were|had been|reported|achieved)\b", re.I)
GUIDANCE_REASON = re.compile(
    r"\b(?:(?:the|this|that) (?:increase|decrease|change|revision|update|adjustment)|"
    r"(?:guidance|outlook)\b)\b.{0,100}\b(?:reflects?|due to|includ\w*|incorporat\w*|"
    r"attributable to|driven by)\b", re.I)


def _guidance_score(line):
    # Earnings and revenue ranges are more useful than capital spending or assumptions.
    if re.search(r"\b(?:EPS|earnings per (?:diluted |common )?share)\b", line, re.I):
        return 5
    if re.search(r"\b(?:revenue[s]?|sales)\b", line, re.I):
        return 4
    if re.search(r"\b(?:EBITDA|margin|net (?:income|earnings)|operating (?:income|profit))\b", line, re.I):
        return 3
    return 1


def guidance_lines(body):
    """Take whole original guidance sentences (or a heading/lead and its financial rows).

    Numbers must be financial measures, not just a fiscal year or a conference-call date.
    A labelled outlook list/table may put the period, business-transaction explanation,
    and figures on different lines. Keep that context and the old/new column headings
    together; never pass an unlabelled number as a forecast or invent a prior value.
    """
    candidates = []
    heading = lead = columns = None
    in_legal = False
    remaining = 0

    def add(index, line, context=()):
        parts = tuple(dict.fromkeys((*context, line)))
        if len(parts) > GUIDANCE_LINE_LIMIT or len("\n".join(parts)) > GUIDANCE_CHAR_LIMIT:
            return
        combined = " ".join(parts)
        score = (_guidance_score(line)
                 + 4 * bool(GUIDANCE_CHANGE.search(combined))
                 + 5 * bool(GUIDANCE_TRANSACTION.search(combined))
                 + 2 * bool(columns and columns in parts))
        candidates.append((score, index, parts))

    source_lines = body.splitlines()
    # At the known cache boundary an unfinished sentence/row is not a reliable number.
    if len(body) == BODY_LIMIT and source_lines and not source_lines[-1].endswith((".", "!", "?")):
        source_lines.pop()
    # A table with nested paragraphs often becomes one line per cell in plain_text.
    # Rejoin only consecutive, explicitly labelled old/new columns and exactly two
    # amount cells. Never infer a numeric relationship from an arbitrary nearby row.
    source_lines = [line.strip() for line in source_lines if line.strip()]
    skip_until = -1
    for index, line in enumerate(source_lines):
        if index <= skip_until:
            continue
        if not line or line in ("•", "*", "–", "-"):
            continue
        if GUIDANCE_LEGAL_HEADING.fullmatch(line) or re.match(
                r"^(?:about\b|(?:investor|media) contacts?\b|investor conference call\b|"
                r"conference call\b|webcast\b|(?:condensed )?consolidated (?:statements?|balance sheets?))",
                line, re.I):
            in_legal = in_legal or bool(GUIDANCE_LEGAL_HEADING.fullmatch(line))
            heading = lead = columns = None
            remaining = 0
            continue
        if GUIDANCE_HEADING.fullmatch(line):
            # Do not mistake boilerplate words for a section heading.
            if in_legal:
                continue
            heading, lead, columns, remaining = line, None, None, 16
            continue
        if in_legal or GUIDANCE_LEGAL.search(line):
            continue
        if remaining:
            remaining -= 1
        else:
            heading = lead = columns = None
        if heading or lead:
            if GUIDANCE_COLUMNS.search(line) and not GUIDANCE_FIGURE.search(line):
                columns = line
                continue
            if index + 1 < len(source_lines) and GUIDANCE_COLUMN_CELL.fullmatch(line):
                following = source_lines[index + 1]
                joined = line + " " + following
                if GUIDANCE_COLUMN_CELL.fullmatch(following) and GUIDANCE_COLUMNS.search(joined):
                    columns, skip_until = joined, index + 1
                    continue
            metric = GUIDANCE_METRIC.search(line)
            if (columns and metric and GUIDANCE_ROW_PREFIX.fullmatch(line[:metric.start()])
                    and re.fullmatch(r"\s*(?:\([^()]{1,50}\))?[:.]?\s*", line[metric.end():])
                    and index + 2 < len(source_lines)):
                values = source_lines[index + 1:index + 3]
                if (all(GUIDANCE_FIGURE.search(value) and GUIDANCE_AMOUNT_CELL.fullmatch(value)
                        for value in values)
                        and (index + 3 == len(source_lines)
                             or not GUIDANCE_AMOUNT_CELL.fullmatch(source_lines[index + 3]))):
                    line, skip_until = " ".join([line, *values]), index + 2

        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z“\"•])", line):
            has_word = bool(GUIDANCE_WORD.search(sentence))
            has_period = bool(GUIDANCE_PERIOD.search(sentence))
            metric = GUIDANCE_METRIC.search(sentence)
            has_figure = bool(metric and GUIDANCE_FIGURE.search(sentence))
            active = lead or heading
            if GUIDANCE_SCHEDULE.search(sentence) or (
                    GUIDANCE_HISTORICAL.search(sentence) and not re.search(
                        r"\b(?:now|rais\w*|lower\w*|revis\w*)\b", sentence, re.I)):
                continue
            # An adjacent explicit reason for a guidance revision belongs with that
            # forecast, not with an unrelated nearby acquisition headline.
            if (candidates and index <= candidates[-1][1] + 1
                    and GUIDANCE_TRANSACTION.search(sentence) and GUIDANCE_REASON.search(sentence)
                    and sentence not in candidates[-1][2]):
                score, origin, parts = candidates[-1]
                extended = (*parts, sentence)
                if len(extended) <= GUIDANCE_LINE_LIMIT and len("\n".join(extended)) <= GUIDANCE_CHAR_LIMIT:
                    candidates.append((score + 5, origin, extended))
            # A new guidance lead without figures supplies scope to the bullets below.
            if (has_word and has_period and not has_figure and not GUIDANCE_PAST.search(sentence)
                    and (GUIDANCE_CHANGE.search(sentence) or heading or
                         re.search(r"\b(?:company|we|management)\b", sentence, re.I))):
                lead, columns, remaining = sentence, None, 16
                continue
            if not has_figure:
                continue
            if has_word and has_period:
                # Prefer the explicit period over an unrelated old heading. Retain an
                # immediately preceding, explicit transaction reason for a revision.
                context = (lead,) if lead and GUIDANCE_TRANSACTION.search(lead) else ()
                add(index, sentence, context)
            elif active and GUIDANCE_PERIOD.search(active):
                # Only a table/bullet-style measure or forward sentence in this
                # bounded, explicitly labelled section inherits the period.
                financial_row = GUIDANCE_ROW_PREFIX.fullmatch(sentence[:metric.start()])
                if not has_word and (not financial_row or GUIDANCE_PAST.search(sentence)):
                    continue
                context = (active,) + ((columns,) if columns else ())
                add(index, sentence, context)
        # Beyond the guidance section, a short new topic heading or separator ends context.
        if remaining and (line in ("* * *", "***") or
                          (len(line) <= 80 and not GUIDANCE_FIGURE.search(line)
                           and not GUIDANCE_WORD.search(line) and not GUIDANCE_METRIC.search(line)
                           and not GUIDANCE_PERIOD.search(line) and len(line.split()) <= 6
                           and not line.endswith((".", ";", ",")))):
            heading = lead = columns = None
            remaining = 0

    # Fit the strongest complete groups, retaining original order within each group.
    output = []
    for _, _, parts in sorted(candidates, key=lambda row: (-row[0], row[1])):
        new = list(dict.fromkeys([*output, *parts]))
        if len(new) <= GUIDANCE_LINE_LIMIT and len("\n".join(new)) <= GUIDANCE_CHAR_LIMIT:
            output = new
        if len(output) == GUIDANCE_LINE_LIMIT:
            break
    normalized = " ".join(body.split())
    return sorted(output, key=lambda line: normalized.find(" ".join(line.split())))


def guidance_outside_body_limit(body):
    """Did the existing body cap hide a selected substantive guidance line?"""
    if len(body) <= BODY_LIMIT:
        return False
    cached_body = body[:BODY_LIMIT]
    cached = set(guidance_lines(cached_body))
    normalized = " ".join(cached_body.split())
    return any(line not in cached and GUIDANCE_METRIC.search(line) and GUIDANCE_FIGURE.search(line)
               and " ".join(line.split()) not in normalized for line in guidance_lines(body))


def weak_sentences(lines, limit):
    """Whole sentences with a figure about what got worse, in the release's own order."""
    kept, size = [], 0
    for line in lines:
        for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z•])", line):
            if 25 <= len(sentence) <= 350 and size + len(sentence) + 1 <= limit and discussion.WEAK.search(sentence) and discussion.WEAK_FIGURE.search(sentence):
                kept.append(sentence)
                size += len(sentence) + 1
    return kept


def excerpt(body, limit=EXCERPT_LIMIT):
    """Headline, summary and management narrative, then what got worse; stops before boilerplate and statement tables."""
    lines = []
    for line in body.split("\n"):
        if STOP.match(line):
            if lines:
                break
            continue
        letters = sum(ch.isalpha() for ch in line)
        if len(line) < 25 or letters < len(line) * .55 or FURNITURE.search(line):
            continue  # table rows, page furniture, single words
        lines.append(line)

    def head(room):
        count = size = 0
        while count < len(lines) and size + len(lines[count]) + 1 <= room:
            size += len(lines[count]) + 1
            count += 1
        return count, size

    count, _ = head(limit)
    if lines and not count:
        return lines[0][:limit].rstrip()
    if count < len(lines) and weak_sentences(lines[count:], EXCERPT_WEAK):
        short, size = head(limit - EXCERPT_WEAK)
        if short:
            return "\n".join([*lines[:short], *weak_sentences(lines[short:], limit - size - 1)])
    return "\n".join(lines[:count])


def load(public, today, *, cache=CACHE, days=WINDOW_DAYS, limit=1):
    """The newest releases with text filed within the window, offline, newest first."""
    if public.get("market") != "US" and public.get("symbol") not in ADR_CIKS:
        return []
    found = []
    for row in read_cache(cache, public.get("symbol")):
        day = iso_day(row["date"])
        if row.get("body") and 0 <= (today - day).days <= days and (text := excerpt(row["body"])):
            found.append(dict(url=row["url"], date=row["date"], body=row["body"], excerpt=text,
                              form=row.get("form", "8-K")))
    return found[:limit]


def load_legal(public, today, *, cache=CACHE):
    """The litigation paragraphs of the stock's newest 10-Q/10-K, offline; None when there are none."""
    if public.get("market") != "US":
        return None
    row = read_document(cache, public.get("symbol")).get("legal")
    if (not valid_legal(row) or not row["body"]
            or not 0 <= (today - iso_day(row["date"])).days <= legal_note.KEEP_DAYS
            or not (text := legal_note.legal_excerpt(row["body"]))):
        return None
    return dict(url=row["url"], date=row["date"], form=row["form"], body=row["body"], excerpt=text)


def load_discussion(public, today, *, cache=CACHE):
    """What got worse and why, from Management's Discussion of the stock's newest 10-Q/10-K, offline, or None."""
    if public.get("market") != "US":
        return None
    document = read_document(cache, public.get("symbol"))
    row = document.get("legal")
    if not valid_legal(row) or not 0 <= (today - iso_day(row["date"])).days <= legal_note.KEEP_DAYS:
        return None
    is_bank = discussion.is_bank(document.get("sic"))
    bank = row.get("bankDiscussion", "") if is_bank else ""
    excerpt = discussion.discussion_excerpt(row.get("discussion", ""), bank=bank)
    if not excerpt:
        return None
    return dict(url=row["url"] + "#mdna", date=row["date"], form=row["form"], excerpt=excerpt,
                bank=is_bank, bankExcerpt=bank)


def load_losses(public, *, cache=CACHE):
    """A US bank's or insurer's yearly credit losses, claims and interest margin, offline, or {}."""
    row = read_document(cache, public.get("symbol")).get("losses") if public.get("market") == "US" else None
    return row["data"] if isinstance(row, dict) and losses.valid(row.get("data")) else {}


def current_lender_figures(public):
    end = lender_quarter(public["symbol"])
    return end is not None and any(abs((iso_day(row["now"][0]) - end).days) <= 7
                                   for name, row in load_losses(public).items() if name in losses.KINDS)


def load_risks(public, today, *, cache=CACHE):
    """The newest 10-K's risk-factor headings, offline, when they belong to the baseline's fiscal year."""
    if public.get("market") != "US":
        return None
    row = read_document(cache, public.get("symbol")).get("risks")
    annual = iso_day((public.get("baseline") or {}).get("annualEnd"))
    if (not valid_risks(row) or not row["headings"] or annual is None or iso_day(row["date"]) > today
            or abs((iso_day(row["periodEnd"]) - annual).days) > 7 or (today - annual).days > 540
            or (today - iso_day(row["periodEnd"])).days > 540):
        return None
    return dict(url=row["url"], date=row["date"], periodEnd=row["periodEnd"], facts={}, metric="operating-income",
                riskFactors=list(row["headings"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["fetch"])
    cli.add_argument("--selector")
    cli.add_argument("--limit", type=int, default=MAX_FILINGS)
    cli.add_argument("--focus-only", action="store_true", help="read only the stocks in CONSERVATIVE_PE_FOCUS")
    opts = cli.parse_args()
    try:
        # Stocks named for a manual run have their half-year history read first.
        focus = [part for part in re.split(r"[\s,]+", os.environ.get("CONSERVATIVE_PE_FOCUS", "").upper())
                 if SYMBOL.fullmatch(part) or part in ADR_CIKS]
        if opts.focus_only and not focus:
            print("No named stocks; nothing read.")
            return
        kept, skipped = fetch(limit=max(0, min(opts.limit, MAX_FILINGS)), focus=focus, focus_only=opts.focus_only,
                              planned=planned_symbols(opts.selector, focus) if opts.selector else ())
    except ValueError as error:  # e.g. no declared SEC contact: analysis goes on without releases
        print(f"SEC earnings releases not read: {type(error).__name__}")
        return
    print(f"SEC earnings releases and contingency notes kept: {kept}; filings not readable this run: {skipped}")


if __name__ == "__main__":
    main()
