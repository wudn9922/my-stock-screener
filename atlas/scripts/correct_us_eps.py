"""
Correct the stored US EPS that SEC's own filings prove wrong (sec_eps_correction).

  python scripts/correct_us_eps.py
  Env: SEC_USER_AGENT, SEC_FACTS_ARCHIVE (download_sec_facts.py), ATLAS_REPORT_DIR, US_CLASS_EPS_STORE.

Runs after fill_us_class_eps.py, whose store it reads. Without the whole store or the nightly archive nothing is done:
half the filings prove nothing. One request (the ticker list); the step never fails the job.
"""
from collections import Counter
from datetime import datetime, timezone
import os
from pathlib import Path

import build_financials as fin
from build_valuation_us import write_atomic
from fill_us_class_eps import STORE, company_files, load_store, quarters
from refresh_sec_eps_gaps import eligible
import sec_class_eps as classes
import sec_client
import sec_eps_correction


def complete(store, today):
    """The two newest data sets may not be published yet."""
    return all(name in store["done"] for name in quarters(today)[2:])


def correct_files(store, out, ciks_of, archive, now):
    """→ [(symbol, kind, end, field, old, new, reason)] of the corrected cells."""
    files, done = company_files(out, ciks_of), []
    for cik in sorted(set(files) & set(store["companies"])):
        filings, documents = store["companies"][cik], []
        for symbol in files[cik]:
            state, document = fin.load_document(out / f"{symbol}.json", symbol)
            if state == "ok" and eligible(document, symbol):
                documents.append(document)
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
        done = correct_files(store, out, client.ticker_map(), archive, now)
    except Exception as error:  # noqa: BLE001 - the other steps and the publication go on without it
        print(f"::warning::US EPS correction stopped ({type(error).__name__}: {error}); trying again on the next run")
        return
    print(f"US EPS correction: {len(done)} cells in {len({cell[0] for cell in done})} files: {dict(Counter(cell[-1] for cell in done))}")


if __name__ == "__main__":
    main(os.environ)
