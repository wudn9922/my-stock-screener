"""Official earnings press releases (8-K Item 2.02, Exhibit 99.1) from SEC EDGAR.

`fetch` runs in the workflow before analysis: it reads the restored 8-K radar, picks recent
earnings filings of US companies that already have a conservative PE report, and keeps each
filing's Exhibit 99.1 text once per accession (two EDGAR requests per filing, shared cooldown,
declared SEC contact only). `load` is offline and gives the analysis the newest release within
30 days. SEC filings are public records; the text is kept only as model input, never published.
"""

from __future__ import annotations

import argparse
import datetime as dt
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/conservative-pe/sec-releases"
RADAR = ROOT / "docs/report/research/sec-radar.json"
REPORTS = ROOT / "docs/report/conservative-pe"
WINDOW_DAYS = 30
KEEP_DAYS = 120
BODY_LIMIT = 12_000
EXCERPT_LIMIT = 1_200
MAX_FILINGS = 40
VERSION = 1
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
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


def exhibit_url(index_html, cik, accession):
    parser = IndexTable()
    parser.feed(index_html.decode("utf-8", errors="replace") if isinstance(index_html, bytes) else index_html)
    base = folder(cik, accession)
    found = {}
    for cells, href in parser.rows:
        kind = next((cell.upper() for cell in cells if re.fullmatch(r"EX-99(?:\.\d{1,2})?", cell.upper())), None)
        if not kind or not isinstance(href, str):
            continue
        path = href.split("?", 1)[0]
        if path.startswith("/ix?doc="):
            path = path[len("/ix?doc="):]
        name = path.rsplit("/", 1)[-1]
        if path == base + name and DOCUMENT.fullmatch(name):
            found.setdefault(kind, "https://www.sec.gov" + path)
    # The earnings release is Exhibit 99.1; a lone EX-99 is the same document.
    return found.get("EX-99.1") or (found.get("EX-99") if len(found) == 1 else None)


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


def read_cache(cache, symbol):
    path = cache_file(cache, symbol)
    try:
        data = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("version") != VERSION or data.get("symbol") != symbol:
        return []
    return [row for row in data.get("releases", []) if valid_release(row)]


def valid_release(row):
    return (isinstance(row, dict) and isinstance(row.get("accession"), str) and ACCESSION.fullmatch(row["accession"])
            and iso_day(row.get("date")) is not None
            and isinstance(row.get("url"), str) and row["url"].startswith("https://www.sec.gov/Archives/edgar/data/")
            and (row.get("body") is None or isinstance(row["body"], str) and len(row["body"]) <= BODY_LIMIT))


def keep(cache, symbol, release, today):
    rows = [row for row in read_cache(cache, symbol)
            if row["accession"] != release["accession"] and (today - iso_day(row["date"])).days <= KEEP_DAYS]
    rows = sorted([release, *rows], key=lambda row: row["date"], reverse=True)[:4]
    path = cache_file(cache, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"version": VERSION, "symbol": symbol, "releases": rows}, ensure_ascii=False))
    temporary.replace(path)


def fetch(cache=CACHE, radar=RADAR, reports=REPORTS, *, http=None, today=None, limit=MAX_FILINGS):
    """Bounded EDGAR read; returns (kept, skipped). Stops at the first cooldown."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    try:
        radar_data = json.loads(Path(radar).read_text())
    except (OSError, ValueError):
        return 0, 0
    todo = [row for row in candidates(radar_data, report_symbols(reports), today)
            if row["accession"] not in {r["accession"] for r in read_cache(cache, row["symbol"])}][:limit]
    if not todo:
        return 0, 0
    if http is None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from build_sec_radar import SecHttp
        http = SecHttp({})
    kept = skipped = 0
    for row in todo:
        base = "https://www.sec.gov" + folder(row["cik"], row["accession"])
        try:
            url = exhibit_url(http.get(base + row["accession"] + "-index.htm"), row["cik"], row["accession"])
            body = plain_text(http.get(url))[:BODY_LIMIT] if url else None
        except Exception as error:  # noqa: BLE001 - one filing never stops the others, a cooldown does
            if type(error).__name__ == "Cooldown":
                print("SEC cooldown; remaining releases wait for the next run", flush=True)
                break
            skipped += 1
            continue
        # A filing without a usable Exhibit 99 is remembered so it is not read again.
        keep(cache, row["symbol"], dict(accession=row["accession"], date=row["date"],
                                        url=url or base + row["accession"] + "-index.htm", body=body), today)
        kept += 1
    return kept, skipped


def excerpt(body, limit=EXCERPT_LIMIT):
    """Headline, summary and management narrative; stops before boilerplate and statement tables."""
    kept, size = [], 0
    for line in body.split("\n"):
        if STOP.match(line):
            if kept:
                break
            continue
        letters = sum(ch.isalpha() for ch in line)
        if len(line) < 25 or letters < len(line) * .55:
            continue  # table rows, page furniture, single words
        if size + len(line) + 1 > limit:
            if not kept:
                kept.append(line[:limit].rstrip())
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept)


def load(public, today, *, cache=CACHE):
    """The newest release with text filed within the window, offline."""
    if public.get("market") != "US":
        return None
    for row in read_cache(cache, public.get("symbol")):
        day = iso_day(row["date"])
        if row.get("body") and 0 <= (today - day).days <= WINDOW_DAYS and (text := excerpt(row["body"])):
            return dict(url=row["url"], date=row["date"], body=row["body"], excerpt=text)
    return None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["fetch"])
    cli.add_argument("--limit", type=int, default=MAX_FILINGS)
    opts = cli.parse_args()
    try:
        kept, skipped = fetch(limit=max(0, min(opts.limit, MAX_FILINGS)))
    except ValueError as error:  # e.g. no declared SEC contact: analysis goes on without releases
        print(f"SEC earnings releases not read: {type(error).__name__}")
        return
    print(f"SEC earnings releases kept: {kept}; filings not readable this run: {skipped}")


if __name__ == "__main__":
    main()
