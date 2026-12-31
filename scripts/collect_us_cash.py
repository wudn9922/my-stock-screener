"""Run as python -m scripts.collect_us_cash. One bounded EDGAR pass per morning."""

import argparse
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import time

from breakout_alert.us_cash import NY, SOURCE, timeline, terms
from scripts.sec_cash_dividends import FORMS, extract
from scripts.sec_daily_index import company_rows
from scripts.sec_ipos import Edgar, configured_agent

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "docs/report/cash-decision/us.json"
LIMIT = 40 * 1024 * 1024


def pilot():
    with (ROOT / "config/sec-cash-pilot.csv").open() as f:
        rows = list(csv.DictReader(f))
    issuers = {r["cik"]: r for r in rows}
    if len(issuers) != 100 or len(rows) != 100 or len({r["symbol"] for r in rows}) != 100:
        raise ValueError("pilot requires 100 distinct issuers")
    return issuers


def empty():
    return dict(version=1, source=SOURCE, receipts=[], processed=[], queue={}, indexes=[])


def ingest(state, issuer, accession, raw, observed=None):
    if accession in state["processed"]:
        return
    if len(raw) > LIMIT:
        raise ValueError("oversized submission")
    rows = extract(raw, issuer, accession, observed)
    for r in rows:
        ex, reason = terms(r)
        # Keep only a filing's own explicit date on unresolved terms. The
        # candidate used internally for fail-closed handling is not a receipt.
        r["candidateEx"] = (ex.isoformat() if ex else None) if not reason else r["directEx"]
        r["pendingReason"] = reason or "requires-kline-reference"
    state["receipts"].extend(rows)
    state["processed"].append(accession)


def indexes(client, start, last):
    # EDGAR holidays differ from exchange holidays. Check actual directory
    # listings, never advance through an unpublished or malformed day.
    month = start.replace(day=1, month=1 + 3 * ((start.month - 1) // 3))
    while month <= last:
        folder = f"edgar/daily-index/{month.year}/QTR{(month.month - 1) // 3 + 1}/"
        listing = json.loads(client.read(folder + "index.json"))["directory"]["item"]
        for item in sorted(listing, key=lambda r: r["name"]):
            match = re.fullmatch(r"company\.(\d{8})\.idx", item["name"])
            if match and start <= (day := date.fromisoformat(match[1])) <= last:
                yield day, folder + item["name"]
        month = (month + timedelta(days=95)).replace(day=1)


def collect(state, client, today, clock=time.monotonic):
    issuers = pilot()
    last = today - timedelta(days=1)
    start = last - timedelta(days=6)
    if state["indexes"]:
        start = min(start, date.fromisoformat(max(state["indexes"])) + timedelta(days=1))
    deadline = clock() + 35
    for day, path in indexes(client, start, last):
        if day.isoformat() in state["indexes"]:
            continue
        if clock() >= deadline:
            break
        rows = list(company_rows(client.read(path).encode("latin1", "replace"), day))
        for cik, _, form, _, location in rows:
            accession = Path(location).stem
            if cik.zfill(10) in issuers and form in FORMS and accession not in state["processed"]:
                state["queue"][accession] = cik.zfill(10)
        state["indexes"].append(day.isoformat())
    for accession, cik in list(state["queue"].items())[:18]:
        if clock() >= deadline:
            break
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or cik not in issuers:
            raise ValueError("bad queue entry")
        body = client.read(f"edgar/data/{int(cik)}/{accession}.txt", limit=LIMIT)
        ingest(state, issuers[cik], accession, body.encode(), datetime.now(NY))
        del state["queue"][accession]
    if clock() >= deadline:
        raise TimeoutError("US cash collection deadline")


def replay(state, directory):
    for issuer in pilot().values():
        for accession in issuer["sampleAccession"].split():
            if accession not in state["processed"]:
                p = directory / f"{issuer['symbol']}_{accession}.txt"
                ingest(state, issuer, accession, p.read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--ready", type=Path, help="Create a marker only after a successful live update")
    args = parser.parse_args()
    if bool(args.replay) != bool(args.audit) or (
        args.audit and args.audit.resolve().is_relative_to(ROOT / "docs")
    ):
        parser.error("offline replay requires a separate audit file outside docs")
    if args.replay:
        update(args.audit, args.replay)
    else:
        try:
            if update(PUBLIC) and args.ready:
                args.ready.touch(exist_ok=False)
        except Exception as exc:
            # The live pilot is optional. Never downgrade offline audit failures.
            print(f"::warning::US cash collection deferred ({type(exc).__name__}); retaining prior file")


def update(path, directory=None):
    state = json.loads(path.read_bytes()) if path.exists() else empty()
    for key, kind in (("queue", dict), ("indexes", list), ("processed", list), ("receipts", list)):
        if not isinstance(state[key], kind):
            raise ValueError("invalid collection state")
    if any(not re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc) for acc in state["processed"]):
        raise ValueError("invalid filing history")
    for day in state["indexes"]:
        date.fromisoformat(day)
    issuers = pilot()
    for acc, cik in state["queue"].items():
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc) or cik not in issuers:
            raise ValueError("invalid pending filing")
    for receipt in state["receipts"]:
        if (
            receipt["accession"] not in state["processed"]
            or receipt["symbol"] != issuers[receipt["cik"]]["symbol"]
            or "price" in receipt
        ):
            raise ValueError("invalid announcement history")
    list(timeline(state))
    if directory:
        replay(state, directory)
    else:
        collect(state, Edgar(configured_agent()), datetime.now(NY).date())
    changes = list(timeline(state))
    print(
        "Filings",
        len(state["processed"]),
        "receipts",
        len(state["receipts"]),
        "decision updates",
        len(changes),
    )
    data = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("US cash file exceeds reader limit")
    if path.exists() and path.read_bytes() == data:
        print("No changes")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


if __name__ == "__main__":
    main()
