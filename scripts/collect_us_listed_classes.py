"""Refresh private membership evidence inside the existing serial SEC IPO lane."""
import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

from scripts import universe_sources as src
from scripts import us_listed_equity as eq
from scripts import us_taxonomy as tax
from scripts import us_taxonomy_collect as tc

DIRECTORY = "https://www.nasdaqtrader.com/dynamic/SymDir/"
LIMIT = 3_000_000


def download(name):
    with urlopen(DIRECTORY + name, timeout=4) as res:
        raw = res.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("oversized directory")
    return raw.decode("utf-8-sig")


def refresh(path, today, read_directory, get, *, targets=None, prior=None, log=print):
    if not get:
        log("SEC contact not configured; listing evidence skipped.")
        return False
    try:
        state = json.loads(path.read_text()) if path.is_file() else {"version": 1}
        if not isinstance(state, dict) or state.get("version") != 1:
            log("Invalid evidence cache; leaving prior receipts unchanged.")
            return False
        # A short/truncated response must not erase a previous proof.
        raw = tuple(read_directory(n) for n in ("nasdaqlisted.txt", "otherlisted.txt"))
        if not all(src._current_directory(r, today) and len(src.parse_pipe_table(r)) >= 1_000 for r in raw):
            log("Directory incomplete or out of date; retaining prior receipts.")
            return False
        before = json.dumps(state, sort_keys=True)
        candidates = src.listed_class_candidates(*raw, today)
        if not candidates and not targets:
            log("No current eligible directory classes; retaining prior receipts.")
            return False
        budget = tc.Budget(get)
        # Still inside the original 50s step; reserve time for the atomic checkpoint.
        deadline = time.monotonic() + eq.MAX_SECONDS + 4
        eq.resolve(candidates, today, state, budget, log=log)
        tc.refresh(state, targets, today, budget, deadline, log=log, prior=prior)
        after = json.dumps(state, sort_keys=True)
        if before == after or (not state.get("taxonomyDay") and not any(isinstance(r, dict) and r.get("checked")
                                        for r in (state.get("classes") or {}).values())):
            log("No completed change to listing evidence; retaining prior receipts.")
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(after + "\n")
        tmp.replace(path)
        return True
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log(f"Listing inputs unavailable ({type(exc).__name__}); retaining prior receipts.")
        return False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    # Any network call must participate in the configured shared first/last
    # cooldown checkpoint, not a concurrent new universe reader.
    if os.environ.get("ATLAS_SEC_LANE") != "ipo":
        return
    try:
        doc = json.loads(Path("docs/report/universe.json").read_bytes())
        targets = tax.collect_input(doc)
        prior = (((doc.get("markets") or {}).get("US") or {}).get("profileTaxonomy") or {}).get("overrides")
    except (OSError, ValueError, TypeError, AttributeError):
        targets, prior = {}, {}
    if refresh(Path(eq.CACHE), datetime.now(UTC).date().isoformat(), download, eq.network_get(),
               targets=targets, prior=prior) and a.output:
        with a.output.open("a") as f:
            print("changed=true", file=f)


if __name__ == "__main__":
    main()
