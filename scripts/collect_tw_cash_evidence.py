"""Record licensed cash-event evidence, once on the existing 08:35 Taiwan run.

Each input may fail independently. A verified source announcement survives a
reference outage as *pending*, never as a guessed zero or as a usable factor.
Only public exchange fields for the targeted session are persisted, not bars.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import date, datetime, time, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from breakout_alert.cash_dividend_basis import SessionBook
from scripts.tw_cash_decision import (
    LICENSE, ORIGINS, TPEX_ANNOUNCEMENTS, TPEX_REFERENCE, TWSE_ANNOUNCEMENTS, TWSE_REFERENCE,
    TZ, action, csv_rows, flat, notices, number, session_date, tpex_book, twse_book,
)

LIMIT = 4 * 1024 * 1024
COLS = {
    TWSE_REFERENCE: ("證券代號", "最近成交日", "前日收盤價", "本日開盤競價基準"),
    TPEX_ANNOUNCEMENTS: ("股票代號", "除權息日期", "除權息", "現金股利"),
    TPEX_REFERENCE: ("代號", "除權息日期", "除權息前收盤價", "除權息參考價", "權或息", "息值", "現金股利"),
}
ROOT = Path(__file__).resolve().parents[1]
SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?(?:\.TW|\.TWO)")
SOURCES = {"TWSE": (TWSE_ANNOUNCEMENTS, TWSE_REFERENCE), "TPEX": (TPEX_ANNOUNCEMENTS, TPEX_REFERENCE)}


class NoRedirect(HTTPRedirectHandler):
    # A refused request/redirect never causes an alternate host or user-agent attempt.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url):
    if url not in {x for pair in SOURCES.values() for x in pair}:
        raise ValueError("unrecognized licensed source")
    request = Request(url, headers={"User-Agent": "Atlas-cash-evidence/1 (github.com/wudn9922/my-stock-screener)"})
    with build_opener(NoRedirect()).open(request, timeout=6) as response:
        size = response.headers.get("Content-Length")
        if size is not None and not 0 < int(size) <= LIMIT:
            raise ValueError("unexpected source size")
        payload = response.read(LIMIT + 1)
        if not 0 < len(payload) <= LIMIT or size is not None and len(payload) != int(size):
            raise ValueError("incomplete source")
    try:
        body = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Government-listed TPEx files may use Taiwanese Big5. JSON is UTF-8 only.
        if url == TWSE_ANNOUNCEMENTS:
            raise
        body = payload.decode("cp950")
    if url == TWSE_ANNOUNCEMENTS:
        rows = json.loads(body)
        if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) for r in rows):
            raise ValueError("invalid exchange notice list")
        return rows
    return csv_rows(body, COLS[url])


def previous_market_session(calendar, day):
    if not calendar["validFrom"] <= day.isoformat() <= calendar["validTo"]:
        return None
    sessions = calendar["markets"]["TW"]["sessions"]
    if day.isoformat() not in sessions:
        return None
    prior = [date.fromisoformat(k) for k in sessions if k < day.isoformat()]
    return max(prior, default=None)


def listed_universe(doc):
    if doc.get("version") != 1:
        raise ValueError("unknown symbol scope")
    return {x["ticker"] for x in doc["entries"] if x.get("market") == "TWSE" and x.get("kind") == "stock"
            and x.get("symbol") == str(x.get("ticker")) + ".TW" and re.fullmatch("[0-9]{4}", str(x.get("ticker")))}


def prior_trades(root, syms, prev):
    result = {}
    for sym in syms:
        if not SYMBOL.fullmatch(sym):
            raise ValueError("invalid issuer symbol")
        path = root / "tw" / sym / (str(prev.year) + ".csv")
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", newline="") as handle:
            matches = [row for row in csv.DictReader(handle) if row.get("Date") == prev.isoformat()]
        if len(matches) == 1:
            p, v = number(matches[0].get("Close")), number(matches[0].get("Volume"))
            if p and v and p > 0 and v > 0:
                result[sym] = (prev, p)
    return result


def pending_positives(venue, day, at, plan, refs):
    suffix = ".TW" if venue == "TWSE" else ".TWO"
    # A reference whose price moved, by itself, is NOT an indication of a dividend.
    try:
        positive = notices(plan, venue, day)
    except (ValueError, KeyError, TypeError):
        positive = {}
    if venue == "TPEX":
        for row in refs:
            try:
                if session_date(row["除權息日期"]) != day:
                    continue
                code = flat(row["代號"])
                if SYMBOL.fullmatch(code + suffix):
                    positive.setdefault(code, ("?", None))
            except (ValueError, KeyError, TypeError):
                continue
    return SessionBook(venue, day, at, False, tuple(action(code + suffix, amount, "pending", origin=ORIGINS[venue])
                       for code, (_, amount) in sorted(positive.items())))


def collect(day, prev, ordinary, archive, *, reader=fetch, clock=lambda: datetime.now(timezone.utc)):
    records = []
    # At most one request for each of these four authorized sources per existing slot.
    for venue, urls in SOURCES.items():
        tables, failures = [], []
        for url in urls:
            try:
                tables.append(reader(url))
            except (HTTPError, URLError, OSError, HTTPException, ValueError, UnicodeError, KeyError) as err:
                tables.append([])
                failures.append(f"{'notice' if url == urls[0] else 'reference'}:{type(err).__name__}")
        at = clock()
        plan, refs = tables
        try:
            if failures:
                raise ValueError("missing component")
            if venue == "TWSE":
                book = twse_book(day, prev, at, plan, refs, ordinary)
            else:
                candidates = notices(plan, venue, day)
                prior = prior_trades(archive, [c + ".TWO" for c in candidates], prev)
                book = tpex_book(day, prev, at, plan, refs, prior)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if not failures:
                failures.append("validation:" + type(exc).__name__)
            book = pending_positives(venue, day, at, plan, refs)
        records.append((book, failures))
    return records


def public_receipt(book, failures):
    events = [{k: str(v) for k, v in asdict(x).items() if v is not None} for x in book.events]
    return {"venue": book.venue, "session": book.effective.isoformat(),
            "knownAt": book.known_at.astimezone(timezone.utc).isoformat(),
            "complete": book.complete, "source": ORIGINS[book.venue], "license": LICENSE,
            "events": events, "unchanged": sorted(book.unchanged), "unavailable": failures}


def save(path, day, books):
    value = (json.loads(path.read_text(encoding="utf-8")) if path.exists()
             else {"version": 1, "session": day.isoformat(), "observations": []})
    if value.get("version") != 1 or value["session"] != day.isoformat() or not isinstance(value["observations"], list):
        raise ValueError("existing evidence cannot be safely extended")
    # Validate the entire envelope before touching the existing day file.
    for old in value["observations"]:
        if not isinstance(old, dict) or old.get("venue") not in SOURCES or old.get("session") != day.isoformat():
            raise ValueError("corrupt existing cash-event observation")
        if datetime.fromisoformat(old["knownAt"]).utcoffset() is None or not isinstance(old.get("events"), list):
            raise ValueError("corrupt existing cash-event evidence")
    changed = False
    for book, failures in books:
        receipt = public_receipt(book, failures)
        previous = next((v for v in reversed(value["observations"]) if v["venue"] == book.venue), None)
        if previous and {k: v for k, v in previous.items() if k != "knownAt"} == {
                k: v for k, v in receipt.items() if k != "knownAt"}:
            continue  # preserve true first-seen time
        if previous and datetime.fromisoformat(previous["knownAt"]) >= book.known_at:
            raise ValueError("non-monotonic observation")
        # Never remove old observations on a later refusal or correction. Decisions
        # before a revision still see their original evidence.
        value["observations"].append(receipt)
        changed = True
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as buf:
            json.dump(value, buf, ensure_ascii=False, separators=(",", ":"))
            tmp = Path(buf.name)
        tmp.replace(path)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--archive", type=Path, default=Path(".cache/kline-archive"))
    args = parser.parse_args()
    now = datetime.now(timezone.utc).astimezone(TZ)
    if not time(8, 30) <= now.time() < time(9):
        print("TW cash evidence: queued outside pre-open, no pre-open observations asserted")
        return
    report = args.root / "docs/report"
    calendar = json.loads((report / "market-calendar.json").read_text(encoding="utf-8"))
    prev = previous_market_session(calendar, now.date())
    if prev is None:
        print("TW cash evidence: no verified trading session; no requests or publication")
        return
    ordinary = listed_universe(json.loads((args.root / "atlas/public/symbols/taiwan.json").read_text(encoding="utf-8")))
    records = collect(now.date(), prev, ordinary, args.archive)
    changed = save(report / "cash-decision/tw" / (now.date().isoformat() + ".json"), now.date(), records)
    for book, errors in records:
        print(f"TW cash evidence: {book.venue} events={len(book.events)} corroborated-no-action={len(book.unchanged)}"
              f" degraded={','.join(errors) or 'no'}; saved={changed}")


if __name__ == "__main__":
    main()
