"""Read-only replay using the saved SEC ticker directory + newer directory changes and submissions.zip.

python -m scripts.audit_us_taxonomy --universe universe.json --progress us-market-progress.json \
  --covers us-cap-covers.json --submissions submissions.zip --day YYYY-MM-DD
"""
import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import us_listed_equity as eq
from scripts import us_market_cap_basis as cap
from scripts import us_taxonomy as tax


def audit(doc, base, covers, read_submissions, day):
    us, fields = doc["markets"]["US"], doc["fields"]
    before = us["rows"]
    rows = [r.copy() for r in before]
    targets = tax.collect_input(doc)
    idx = fields.index("symbol")
    # The input may already contain prior overlays. They are NOT Nasdaq sources.
    for row in rows:
        prev = ((us.get("profileTaxonomy") or {}).get("overrides") or {}).get(row[idx], {})
        for field in prev.get("fields") or ():
            row[fields.index(field)] = None
    by_cik = {}
    cache = {}
    for s, name in targets.items():
        key = cap.issuer_on(s, base, covers, day)
        if not key:
            cache[s] = {"name": name, "reason": "no-unique-sec-listing"}
            continue
        by_cik.setdefault(key.zfill(10), []).append(s)
    for cik, sub in read_submissions(by_cik):
        symbols = by_cik[cik]
        directory = {}
        # No network. The archived issuer's ticker AND the independent company_tickers
        # snapshot must agree. Exchange on offline replay is the one in submissions.
        for s, venue in zip(sub.get("tickers") or (), sub.get("exchanges") or (), strict=True):
            s = eq.ticker(s)
            if s and cap.issuer_on(s, base, covers, day) == str(int(cik)):
                directory[s] = (cik, tax.venue(venue))
        for s in symbols:
            cache[s] = tax.checked_receipt(s, targets[s], cik, sub, directory, day)
    nasdaq_rows = [row.copy() for row in rows]
    proposed = tax.apply(rows, fields, cache, us.get("profileTaxonomy"))
    results = []
    changed_other = 0
    a, b = (fields.index(k) for k in tax.FIELDS)
    catalog = {(row[a], row[b]) for row in before if row[a] and row[b]}
    unknown_labels = set()
    for old, new, nasdaq in zip(before, rows, nasdaq_rows, strict=True):
        s = old[idx]
        for i, (x, y) in enumerate(zip(old, new, strict=True)):
            if x != y and (s not in targets or i not in (a, b) or nasdaq[i]):
                changed_other += 1
        if s in targets:
            entry = proposed["overrides"].get(s) or {}
            if entry and tuple(entry["pair"]) not in catalog:
                unknown_labels.add(tuple(entry["pair"]))
            evidence = cache.get(s) or {}
            results.append({"symbol": s, "cik": evidence.get("cik"), "sic": evidence.get("sic"),
                            "before": [old[a], old[b]], "after": [new[a], new[b]], "source": entry.get("fields"),
                            "donors": entry.get("donors"), "reason": proposed["unresolved"].get(s)})
    return {"rows": len(rows), "candidates": len(targets), "alreadyComplete": len(rows) - len(targets),
            "otherCellsChanged": changed_other, "unknownLabels": sorted(unknown_labels),
            "summary": dict(Counter(r["reason"] or next(iter(r["source"].values())) for r in results)),
            "results": results}


def read_archive(path, ciks):
    # submissions.zip has about a million members. Python ZipFile builds a very
    # large in-memory index even for one member. Extract only flat, numeric CIK names.
    if not ciks:
        return
    with TemporaryDirectory() as tmp:
        names = [f"CIK{c}.json" for c in ciks if len(c) == 10 and c.isascii() and c.isdigit()]
        if not names:
            return
        run = subprocess.run(["unzip", "-j", "-q", str(path), *names, "-d", tmp], check=False)
        if run.returncode not in (0, 1, 11):
            raise ValueError(f"unreadable SEC archive ({run.returncode})")
        for name in names:
            file = Path(tmp, name)
            if file.is_file():
                yield name[3:-5], json.loads(file.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("universe", "progress", "covers", "submissions"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--day", required=True)
    args = parser.parse_args()
    report = audit(json.loads(args.universe.read_bytes()), json.loads(args.progress.read_bytes())["tickerMap"],
                   json.loads(args.covers.read_bytes()), lambda ciks: read_archive(args.submissions, ciks), args.day)
    print(json.dumps(report, ensure_ascii=False))
    if report["otherCellsChanged"] or report["unknownLabels"]:
        raise SystemExit("non-target cells or taxonomy labels changed")


if __name__ == "__main__":
    main()
