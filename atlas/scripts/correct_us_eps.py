"""
Correct the stored US EPS that SEC's own filings prove wrong (sec_eps_correction).

  python scripts/correct_us_eps.py
  Env: SEC_USER_AGENT, SEC_FACTS_ARCHIVE (download_sec_facts.py), ATLAS_REPORT_DIR, US_CLASS_EPS_STORE.

Runs after fill_us_class_eps.py. The filed-loss-sign pass uses the same complete nightly archive and class-store gate and (when the
issuer did not tag a common numerator) at most two published footnotes/run; no new schedules or alerts. Prior cells/holds
are audited in LEDGER. Without the nightly archive and mature class store no files change;
half the filings prove nothing. A company with filings in the store is checked with its classes every time. One that
the store read and found no per-class figure for has a single line of shares: companyfacts alone tells whether its
values are on one share basis. It is checked again when its facts or its file change (LEDGER), as many a run as fit in
BUDGET_SECONDS. The ticker map is fetched once; prior source failures leave cells unchanged.
"""
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import zlib

import build_financials as fin
from build_valuation_us import read_json, write_atomic
from fill_us_class_eps import STORE, company_files, fetch_text, load_store, quarters
from refresh_sec_eps_gaps import eligible
import filed_eps_sign as sign
import filed_share_units
import sec_class_eps as classes
import sec_client
import sec_eps_correction

RULES = 1                       # raise it when a change of sec_eps_correction can correct files it left as they were
LEDGER = "../.cache/us-eps-checked.json"
BUDGET_SECONDS = 150


def complete(store, today):
    """The two newest data sets may not be published yet."""
    return all(name in store["done"] for name in quarters(today)[2:])


def state_of(document, archive, cik):
    """A checksum of what the check of one file without classes depends on."""
    blocks = [{name: block.get(name) for name in ("end", "secEnd")} | {name: (block.get("values") or {}).get(name) for name in (
        *classes.EPS, "dilutedShares", "netIncome")} for kind in classes.KINDS for block in (document.get(kind) or {},)]
    return zlib.crc32(json.dumps([RULES, archive.checksum(cik), document.get("split"), blocks]).encode())


def correct_files(store, out, ciks_of, archive, now, checked=None, clock=time.monotonic):
    """→ [(symbol, kind, end, field, old, new, reason)] of the corrected cells; checked: {symbol: state_of()} of earlier runs."""
    files, done, checked, stop, left = company_files(out, ciks_of), [], {} if checked is None else checked, clock() + BUDGET_SECONDS, 0
    # Several tickers of one company without class facts: nothing tells whose EPS it is
    alone = {cik for cik, symbols in files.items() if len(symbols) == 1 and cik in (store.get("newest") or {})}
    for cik in [*sorted(set(files) & set(store["companies"])), *sorted(alone - set(store["companies"]))]:
        filings, documents = store["companies"].get(cik) or {}, []
        for symbol in files[cik]:
            state, document = fin.load_document(out / f"{symbol}.json", symbol)
            if state == "ok" and eligible(document, symbol):
                documents.append(document)
        if not filings:
            documents = [document for document in documents if checked.get(document["symbol"]) != state_of(document, archive, cik)]
            if documents and clock() > stop:
                left += 1
                continue
        facts = archive.company_facts(cik) if documents else None
        if not facts:
            continue
        cover = (store["covers"].get(cik) or {}).get("rows")
        single = classes.one_line(documents, filings, any(classes.ONE_LINE in store["proven"].get(d["symbol"], ()) for d in documents))
        for document in documents:
            symbol = document["symbol"]
            try:
                updated, cells = sec_eps_correction.correct(
                    document, filings, facts, now.date().isoformat(), cover, len(files[cik]), single, store["proven"].get(symbol))
            except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError, ZeroDivisionError) as error:
                print(f"::warning::{symbol}: EPS not corrected ({type(error).__name__}); file kept")
                continue
            if updated:
                updated["generatedAt"] = now.isoformat().replace("+00:00", "Z")
                write_atomic(str(out / f"{symbol}.json"), updated)
                done += [(symbol, *cell) for cell in cells]
            if not filings:
                checked[symbol] = state_of(updated or document, archive, cik)
    if left:
        print(f"US EPS correction: {left} companies left for the next run")
    return done


def main(environ):
    archive = sec_client.facts_archive(environ)
    store = load_store(Path(environ.get("US_CLASS_EPS_STORE", STORE)))
    now = datetime.now(timezone.utc)
    if archive is None or not complete(store, now.date()):
        print("US EPS correction: the class facts or SEC's nightly file are not complete; nothing done")
        return
    out = Path(environ.get("ATLAS_FINANCIALS_DIR", Path(environ.get("ATLAS_REPORT_DIR", "../docs/report")) / "financials"))
    try:
        client = sec_client.SecClient(sec_client.resolve_user_agent(environ), backoff=(), stop_on_forbidden=True)
        ledger = Path(environ.get("US_EPS_LEDGER", LEDGER))
        checked = read_json(ledger) if ledger.is_file() else None
        checked = checked if isinstance(checked, dict) else {}
        ciks = client.ticker_map()
        done = correct_files(store, out, ciks, archive, now, checked)
        receipts = checked.setdefault("_filed_loss_notes_v1", {})
        notes = sign.load_notes(lambda url: fetch_text(client, url), receipts, checked.get("_filed_loss_pending"))
        pending = {}
        reviewed = sign.audit_files(out, ciks, archive, now, notes, write=write_atomic, pending=pending)
        checked["_filed_loss_pending"] = pending
        checked["_filed_loss_review"] = reviewed
        originals = filed_share_units.Originals(lambda url: fetch_text(client, url), checked.setdefault("_filed_share_originals", {}))
        share_units = filed_share_units.audit_files(out, ciks, archive, now, originals, write_atomic)
        print(f"US SEC diluted share units: {len(share_units)} proven cells")
        counts = Counter(d["reason"] for rows in reviewed.values() for d in rows)
        print(f"US SEC loss signs: {len(reviewed)} issuers / {sum(counts.values())} cells: {dict(counts)}")
        ledger.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(str(ledger), dict(sorted(checked.items())))
    except Exception as error:  # noqa: BLE001 - the other steps and the publication go on without it
        print(f"::warning::US EPS correction stopped ({type(error).__name__}: {error}); trying again on the next run")
        return
    print(f"US EPS correction: {len(done)} cells in {len({cell[0] for cell in done})} files: {dict(Counter(cell[-1] for cell in done))}")


if __name__ == "__main__":
    main(os.environ)
