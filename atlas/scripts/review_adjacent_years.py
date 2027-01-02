"""Review *all* domestic files against the existing local SEC bulk snapshot (no HTTP).

Default is a dry run. --audit emits a JSONL decision and reason for every populated
reviewable annual/quarterly cell (changed, held or unchanged), with filing evidence where
available. Missing inputs never result in blanking a value.
"""

import argparse
import json
import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from build_valuation_us import write_atomic
from sec_adjacent_year import eligible, fields, number, review
from sec_client import FactsArchive, parse_ticker_map

ROOT = Path(__file__).resolve().parents[2]


def changed_cells(before, after):
    changes = set()
    for period in ("quarterly", "annual"):
        source, target = (d.get(period) or {} for d in (before, after))
        for field, col in (source.get("values") or {}).items():
            changes.update(
                (period, end, field)
                for end, old, new in zip(source["end"], col, target["values"][field], strict=True)
                if new != old
            )
    return changes


def run(directory, bulk, mapping, today, *, apply=False, audit=None):
    counts = Counter(
        domestic=0,
        changedCompanies=0,
        changedCells=0,
        unaccountedChanges=0,
        repeatChanges=0,
    )
    reasons, issuers = Counter(), Counter(mapping.values())
    for path in sorted(directory.glob("*.json")):
        if path.name == "index.json":
            continue
        doc = json.loads(path.read_bytes())
        if not eligible(doc):
            continue
        counts["domestic"] += 1
        cik = mapping.get(path.stem) if path.stem == doc.get("symbol") else None
        facts = bulk.company_facts(cik) if cik else None
        if not facts or str(facts.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
            counts["missingIssuerSnapshot"] += 1
            if audit:
                for period in ("quarterly", "annual"):
                    section = doc.get(period) or {}
                    for field in fields(doc):
                        for end, value in zip(
                            section.get("end", ()),
                            (section.get("values") or {}).get(field, ()),
                            strict=False,  # a field may be entirely absent
                        ):
                            if number(value):
                                print(
                                    json.dumps(
                                        {
                                            "symbol": path.stem,
                                            "status": "held",
                                            "period": period,
                                            "end": end,
                                            "field": field,
                                            "old": value,
                                            "reason": "missing-issuer-snapshot",
                                        }
                                    ),
                                    file=audit,
                                )
            continue
        checked = [] if audit else None
        result, changes, held = review(doc, facts, cik, today, shared=issuers[cik] != 1, checked=checked)
        decided = {(r["period"], r["end"], r["field"]) for r in (*changes, *held)}
        # A previous Q4 residual may have no direct original fact of its own; count it only once.
        unchanged = (r for r in checked or () if (r["period"], r["end"], r["field"]) not in decided)
        for status, rows in (
            ("changed", changes),
            ("held", held),
            ("unchanged", unchanged),
        ):
            for row in rows:
                reasons[status + ":" + row["reason"]] += 1
                if audit:
                    print(
                        json.dumps(
                            dict(symbol=path.stem, status=status, **row),
                            ensure_ascii=False,
                        ),
                        file=audit,
                    )
        if result is doc:
            continue
        expected = {(r["period"], r["end"], r["field"]) for r in changes}
        if changed_cells(doc, result) != expected or len(expected) != len(changes):
            raise ValueError(f"{path.stem}: change is missing or unaccounted for")
        replay = review(result, facts, cik, today, shared=issuers[cik] != 1)[0]
        if replay != result:
            raise ValueError(f"{path.stem}: repeated review produced changes")
        counts["changedCompanies"] += 1
        counts["changedCells"] += len(changes)
        if apply:
            write_atomic(str(path), result)
    return dict(counts, reasons=dict(sorted(reasons.items())))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir", type=Path, default=ROOT / "docs/report/financials")
    p.add_argument("--archive", type=Path, default=os.getenv("SEC_FACTS_ARCHIVE"))
    p.add_argument("--tickers", type=Path, default=os.getenv("ATLAS_GROSS_TICKER_FILE"))
    p.add_argument("--as-of", default=datetime.now(UTC).date().isoformat())
    p.add_argument("--audit", type=Path)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if not all(p and p.is_file() for p in (args.archive, args.tickers)):
        print(
            "US adjacent-year review NOT RUN: local SEC archive or ticker map unavailable; no change, no SEC requests."
        )
        return
    if not args.dir.is_dir() or not next(args.dir.glob("*.json"), None):
        raise ValueError("financials snapshot not available")
    mapping = parse_ticker_map(json.loads(args.tickers.read_bytes()))
    if not mapping:
        raise ValueError("empty ticker map")
    archive = FactsArchive(args.archive)
    try:
        if args.audit:
            with args.audit.open("w", encoding="utf-8") as audit:
                result = run(
                    args.dir,
                    archive,
                    mapping,
                    args.as_of,
                    apply=args.apply,
                    audit=audit,
                )
        else:
            result = run(args.dir, archive, mapping, args.as_of, apply=args.apply)
        print(json.dumps(result, sort_keys=True))
    finally:
        archive.members.close()


if __name__ == "__main__":
    main()
