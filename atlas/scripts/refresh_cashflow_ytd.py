"""Local-only substep of the financials job. No ZIP / ticker witness means no requests and no changes."""

import argparse
import json
import os
import time
from collections import Counter
from copy import deepcopy
from datetime import date
from pathlib import Path
from zipfile import BadZipFile

import filed_cashflow_covers as cover
from build_valuation_us import write_atomic
from filed_cashflow_ytd import TAGS, apply
from refresh_sec_eps_gaps import eligible
from sec_client import FactsArchive, parse_ticker_map

ROOT = Path(__file__).resolve().parents[2]
# Local ZIP reads only: the seconds bound a night, so the first whole pass takes a few nights, not weeks.
LIMIT, SECONDS = 2000, 45
CURSOR = "cashflowAfterV1"


def run(
    directory,
    archive,
    mapping,
    cutoff,
    *,
    covers=None,
    full=False,
    clock=time.monotonic,
    stop=None,
    diagnostics=None,
):
    """The scheduled and replay entry points share *all* target, proof and storage logic."""
    totals, issuers, visited, changed = Counter(), set(), 0, 0
    if covers is None:
        covers = cover.load(
            Path(
                os.environ.get("US_CLASS_EPS_STORE", ROOT / ".cache/us-class-eps.json")
            )
        )
    index_path = directory / "index.json"
    index = json.loads(index_path.read_bytes())
    state = (
        index.get("usQuarterRecovery") or {}
    )  # persisted by the existing general history rotation
    after = "" if full else state.get(CURSOR, "")
    completed = after
    files = sorted(
        (p for p in directory.glob("*.json") if p.stem in mapping),
        key=lambda p: (p.stem <= after, p.stem),
    )
    for path in files:
        if not full and (visited >= LIMIT or (stop is not None and clock() >= stop)):
            break
        key = path.stem
        doc = json.loads(path.read_bytes())
        if not eligible(doc, key):
            completed = key
            continue
        q = doc.get("quarterly") or {}
        values = q.get("values") or {}
        if not q.get("end") or all(f in values and None not in values[f] for f in TAGS):
            completed = key
            continue
        visited += 1
        cik = mapping[key]
        facts = archive.company_facts(cik)
        if not facts:
            totals["unavailable-issuer"] += 1
            completed = key
            continue
        before = deepcopy(q)
        log = [] if diagnostics is not None else None
        stats = apply(doc, key, cik, facts, cutoff, covers=covers, diagnostics=log)
        if diagnostics is not None and log:
            diagnostics[key] = log
        totals.update({f"{field}/{reason}": n for (field, reason), n in stats.items()})
        if any(stats[field, "filled"] for field in TAGS):
            issuers.add(int(cik))  # two classes with one SEC issuer are one company
        if before != q:
            write_atomic(str(path), doc)
            changed += 1
        completed = key
    else:
        if not full:
            completed = ""  # completed a whole pass in this invocation
    if not full and completed != after:
        index["usQuarterRecovery"] = dict(state, **{CURSOR: completed})
        write_atomic(str(index_path), index)
    return {
        "visited": visited,
        "filledIssuers": len(issuers),
        "changedFiles": changed,
        "counts": dict(totals),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "docs/report/financials")
    parser.add_argument(
        "--archive", type=Path, default=os.environ.get("SEC_FACTS_ARCHIVE")
    )
    parser.add_argument(
        "--tickers", type=Path, default=os.environ.get("ATLAS_GROSS_TICKER_FILE")
    )
    parser.add_argument(
        "--replay-all",
        action="store_true",
        help="scan the complete local snapshot without a budget",
    )
    parser.add_argument(
        "--diagnostics", type=Path, help="offline audit file, never published"
    )
    args = parser.parse_args()
    if args.diagnostics and not args.replay_all:
        parser.error("diagnostics is only for offline whole-snapshot replay")
    if (
        not args.archive
        or not args.archive.is_file()
        or not args.tickers
        or not args.tickers.is_file()
    ):
        print("SEC 現金流：沒有既有整包或代號名單，不連線、不改資料")
        return
    room = float(os.environ.get("JOB_STARTED") or time.time()) + 60 * 60 - time.time()
    stop = time.monotonic() + max(0, min(SECONDS, room))
    why = {} if args.diagnostics else None
    try:
        mapping = parse_ticker_map(json.loads(args.tickers.read_bytes()))
        archive = FactsArchive(args.archive)
        try:
            result = run(
                args.dir,
                archive,
                mapping,
                date.today().isoformat(),
                full=args.replay_all,
                stop=stop,
                diagnostics=why,
            )
        finally:
            archive.members.close()
    except (OSError, ValueError, BadZipFile) as err:
        if args.replay_all:
            raise
        print(f"SEC 現金流：本輪本機來源不可用（{type(err).__name__}），下次接續")
        return
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if why is not None:
        args.diagnostics.write_text(json.dumps(why, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
