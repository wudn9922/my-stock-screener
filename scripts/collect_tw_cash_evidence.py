"""Record licensed cash-event evidence, once on the existing 08:35 Taiwan run.

Each input may fail independently. A verified source announcement survives a
reference outage as *pending*, never as a guessed zero or as a usable factor.
Only public exchange fields for the targeted session are persisted, not bars.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, replace
from datetime import date, datetime, time, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re
import shutil
import tempfile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from breakout_alert.cash_dividend_basis import SessionBook
from scripts.tw_cash_decision import (
    LICENSE, ORIGINS, TPEX_ANNOUNCEMENTS, TPEX_REFERENCE, TWSE_ANNOUNCEMENTS, TWSE_REFERENCE,
    TZ, action, csv_rows, flat, notices, number, session_date, tpex_book, twse_book,
)
from scripts.tpex_retry import tpex_read

LIMIT = 4 * 1024 * 1024
TIMEOUT = 20
# TPEx dropped connections at this hour on 2026-12-30 and 12-31. Only an interrupted read
# (timeout, reset, HTTP 520-527) is repeated, never a refusal; the worst case ends before the open.
TPEX_DELAYS = (15, 45)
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
    with build_opener(NoRedirect()).open(request, timeout=TIMEOUT) as response:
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


def read_source(url, *, read=None, wait=sleep):
    return tpex_read(read or fetch, url, wait=wait, delays=TPEX_DELAYS)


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
    positive = {}
    # A malformed unrelated row or a duplicate disclosure must not erase the
    # existence of identifiable positive issuer/date records from the valid rows.
    for row in plan:
        try:
            match = notices([row], venue, day)
            for code, value in match.items():
                if code in positive and positive[code] != value:
                    positive[code] = ("?", None)
                else:
                    positive[code] = value
        except (ValueError, KeyError, TypeError):
            continue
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


def upcoming_notices(venue, day, rows):
    cols = ("Code", "Date") if venue == "TWSE" else ("股票代號", "除權息日期")
    suffix = ".TW" if venue == "TWSE" else ".TWO"
    out = set()
    for row in rows:
        try:
            sym, effective = flat(row[cols[0]]) + suffix, session_date(row[cols[1]])
            flag = flat(row.get("Exdividend" if venue == "TWSE" else "除權息")).replace("除", "")
            cash = number(row.get("CashDividend" if venue == "TWSE" else "現金股利"))
            if flag == "權" and cash == 0:
                continue  # proved stock-only, no cash leg
            if SYMBOL.fullmatch(sym) and day < effective and (effective - day).days <= 180:
                out.add((effective, sym))
        except (ValueError, KeyError, TypeError):
            continue
    return tuple(sorted(out))


def explain(venue, failure, error):
    """The published receipt keeps only the error type; the run log needs the reason to be repairable."""
    print(f"TW cash evidence: {venue} {failure} ({' '.join(str(error).split())[:200]})")


def collect(day, prev, ordinary, archive, *, reader=read_source, clock=lambda: datetime.now(timezone.utc), delayed_slot=False):
    records = []
    # Four authorized sources per existing slot; read_source repeats only an interrupted TPEx read.
    for venue, urls in SOURCES.items():
        tables, failures = [], []
        for url in urls:
            try:
                tables.append(reader(url))
            except (HTTPError, URLError, OSError, HTTPException, ValueError, UnicodeError, KeyError) as err:
                tables.append([])
                failures.append(f"{'notice' if url == urls[0] else 'reference'}:{type(err).__name__}")
                explain(venue, failures[-1], err)
        at = clock()
        plan, refs = tables
        try:
            if failures:
                raise ValueError("missing component")
            if venue == "TWSE":
                book = twse_book(day, prev, at, plan, refs, ordinary, delayed_slot=delayed_slot)
            else:
                candidates = notices(plan, venue, day)
                prior = prior_trades(archive, [c + ".TWO" for c in candidates], prev)
                book = tpex_book(day, prev, at, plan, refs, prior, delayed_slot=delayed_slot)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if not failures:
                failures.append("validation:" + type(exc).__name__)
                explain(venue, failures[-1], exc)
            book = pending_positives(venue, day, at, plan, refs)
        records.append((replace(book, announced=upcoming_notices(venue, day, plan)), failures))
    return records


def public_receipt(book, failures):
    events = []
    for x in book.events:
        # Both adapters only set before_session after matching the actual previous
        # exchange session and (for TPEx) its separately archived traded price.
        # A single proof implementation serves Python and the read-only browser;
        # an unusable reference is published explicitly as null, never 1.
        factor = x.verified_factor(book.venue, x.before_session)
        events.append({**{k: str(v) for k, v in asdict(x).items() if v is not None},
                       "decisionFactor": str(factor) if factor is not None else None})
    return {"venue": book.venue, "session": book.effective.isoformat(),
            "knownAt": book.known_at.astimezone(timezone.utc).isoformat(),
            "complete": book.complete, "source": ORIGINS[book.venue], "license": LICENSE,
            "events": events, "unchanged": sorted(book.unchanged), "unavailable": failures,
            "announced": [[d.isoformat(), symbol] for d, symbol in book.announced]}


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


def compact_live(path, current, session):
    """Keep a bounded market-wide recent-events file; one anonymous read serves every watchlist.

    Retain immutable time-stamped revisions. Omit big issuer lists and any weak
    claims that a venue/day was complete: missing coverage is not 'no actions'.
    """
    from datetime import timedelta

    prior = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "version": 1, "scope": "positive-evidence-only", "sessions": {}}
    if (prior.get("version") != 1 or prior.get("scope") != "positive-evidence-only"
            or not isinstance(prior.get("sessions"), dict)):
        raise ValueError("live evidence integrity error")
    floor = (session - timedelta(days=800)).isoformat()
    if any(date.fromisoformat(k) > session for k in prior["sessions"]):
        raise ValueError("cannot publish over newer evidence")
    rows = json.loads(current.read_text(encoding="utf-8"))
    if rows["session"] != session.isoformat() or rows["version"] != 1:
        raise ValueError("wrong effective date")
    sessions = {k: v for k, v in prior["sessions"].items() if k >= floor}
    # Distinguish an issuer actually seen pending the check from unrelated
    # symbols not listed by these feeds. Keep receipts even for an unavailable day.
    # Retain no-action evidence only for preannounced tickers. Thus an omitted
    # ticker in a partial source never proves a cancellation, but two validated
    # same-day feeds can clear a previously proposed action.
    # A positive future notice persists independently of later missing snapshots.
    # Store its first receipt instead of reprinting every future ticker hundreds
    # of times across an 800-day tape. Preserve every actual fact/correction.
    earlier = {(d, sym) for k, prev in sessions.items() if k < session.isoformat()
               for r in prev for d, sym in r.get("announced", ())}
    hinted = {sym for d, sym in earlier if d == session.isoformat()}
    records = [{**{k: row[k] for k in ("venue","session","knownAt","source","events","unavailable")},
                "announced": [a for a in row.get("announced", []) if tuple(a) not in earlier],
                "cleared": sorted(hinted & set(row["unchanged"]))}
               for row in rows["observations"]]
    key = session.isoformat()
    if key in sessions and records[:len(sessions[key])] != sessions[key]:
        raise ValueError("existing same-day observations cannot be rewritten")
    sessions[key] = records
    doc = {**prior, "through": key, "license": LICENSE, "sessions": sessions}
    if doc == prior:
        return False
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as buf:
        json.dump(doc, buf, ensure_ascii=False, separators=(",", ":"))
        tmp = Path(buf.name)
    tmp.replace(path)
    return True


def install_receipts(directory, session, records):
    """Validate the complete pair off to the side before either generated file changes."""
    directory.mkdir(parents=True, exist_ok=True)
    targets = (directory / "tw" / (session.isoformat() + ".json"), directory / "tw-recent.json")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        working = [Path(tmp) / t.name for t in targets]
        backups = [p.with_suffix(".prior") for p in working]
        for src, dest, backup in zip(targets, working, backups, strict=True):
            if src.exists():
                shutil.copyfile(src, dest)
                shutil.copyfile(src, backup)
        changed = save(working[0], session, records)
        updated = compact_live(working[1], working[0], session)
        if not (changed or updated):
            return False
        targets[0].parent.mkdir(exist_ok=True)
        installed = []
        try:
            for i, modified in enumerate((changed, updated)):
                if modified:
                    working[i].replace(targets[i])
                    installed.append(i)
        except OSError:
            for i in reversed(installed):
                if backups[i].exists():
                    backups[i].replace(targets[i])
                else:
                    targets[i].unlink()
            raise
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--archive", type=Path, default=Path(".cache/kline-archive"))
    args = parser.parse_args()
    now = datetime.now(timezone.utc).astimezone(TZ)
    if not time(8, 30) <= now.time() < time(13, 30):
        print("TW cash evidence: outside morning / regular session; no receipt asserted")
        return
    if now.time() >= time(9):
        print("TW cash evidence: scheduled pre-open collection arrived late; use only actual knowledge timestamps")
    report = args.root / "docs/report"
    calendar = json.loads((report / "market-calendar.json").read_text(encoding="utf-8"))
    prev = previous_market_session(calendar, now.date())
    if prev is None:
        print("TW cash evidence: no verified trading session; no requests or publication")
        return
    ordinary = listed_universe(json.loads((args.root / "atlas/public/symbols/taiwan.json").read_text(encoding="utf-8")))
    records = collect(now.date(), prev, ordinary, args.archive, delayed_slot=True)
    changed = install_receipts(report / "cash-decision", now.date(), records)
    for book, errors in records:
        print(f"TW cash evidence: {book.venue} events={len(book.events)} corroborated-no-action={len(book.unchanged)}"
              f" degraded={','.join(errors) or 'no'}; saved={changed}")


if __name__ == "__main__":
    main()
