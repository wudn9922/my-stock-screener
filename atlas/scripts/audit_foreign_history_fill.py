"""Replay the scheduled foreign-history policy on local files + an SEC nightly ZIP; never writes either."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from zipfile import ZipFile

from refresh_financials_us_rotation import cohort

import build_financials as fin
import foreign_history_fill as filler


def replay(directory, archive, tickers, now, universe):
    if not universe:
        raise ValueError("missing fresh full-market universe")
    with ZipFile(archive) as src:
        files = set(src.namelist())
        for path in sorted(directory.glob("*.json")):
            if path.stem not in universe:
                continue  # e.g. an archived BMO-issued ETN is not the listed operating company
            doc = json.loads(path.read_text())
            if not fin.foreign_filer(doc) or doc.get("market") != "US":
                continue
            key = doc["symbol"]
            candidates = list(filler.targets(doc))
            if not candidates and key not in filler.TWINS:
                continue
            tw = None
            if key in filler.TWINS:
                partner = filler.TWINS[key][0]
                state, value = fin.load_document(directory / f"{partner}.json", partner)
                tw = value if state == "ok" else None
            cik = tickers.get(key)
            member = f"CIK{str(cik).zfill(10)}.json"
            facts = json.loads(src.read(member)) if member in files else None
            updated, changes, holds = filler.extend(doc, tw, facts, cik, now)
            final = updated or doc
            before = json.dumps(final, sort_keys=True)
            twice, more, _ = filler.extend(final, tw, facts, cik, now)
            if twice is not None or more or json.dumps(final, sort_keys=True) != before:
                raise ValueError(f"{key}: second pass is not a no-op: {more}")
            details = []
            for kind, end, names, new in changes:
                section = final[kind]
                i = section["end"].index(end)
                details.append([kind, end, new, {n: [section["values"][n][i],
                    section[filler.PROOF][i]["fields"][n]] for n in names}])
            yield dict(symbol=key, candidates=len(candidates), addedPeriods=sum(x[3] for x in changes),
                       cells=sum(len(x[2]) for x in changes), holds=dict(holds), holdPeriods=holds.periods, details=details)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path, required=True, help="directory containing production universe.json")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--tickers", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    today = datetime.fromisoformat(args.as_of).replace(tzinfo=timezone.utc)
    mapping = {r["ticker"].upper(): r["cik_str"] for r in json.loads(args.tickers.read_text()).values()}
    total = Counter()
    for r in replay(args.directory, args.archive, mapping, today, set(cohort(args.report_dir, today.date()))):
        print(json.dumps(r, separators=(",", ":")))
        total.update(companies=1, changed=int(bool(r["cells"])), cells=r["cells"], periods=r["addedPeriods"])
    print(json.dumps({"total": dict(total), "secondPass": 0}))


if __name__ == "__main__":
    main()
