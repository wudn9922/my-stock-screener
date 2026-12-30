"""Read-only ledger reconciliation. CSV includes even superseded records and vendor-only observations."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import sys

from filing_gross_profit import cell
from sec_client import FactsArchive, parse_ticker_map

FIELDS = (
    "symbol",
    "period",
    "end",
    "field",
    "kind",
    "seen",
    "old",
    "new",
    "current",
    "latest",
    "classification",
    "accession",
    "url",
    "laterKind",
    "details",
)
TAGS = (
    "ProfitLoss",
    "NetIncomeLoss",
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "NetIncomeLossAttributableToNoncontrollingInterest",
)


def annual_facts(raw, end, accn, unit):
    out = defaultdict(set)
    e = date.fromisoformat(end)
    gaap = (raw or {}).get("facts", {}).get("us-gaap", {})
    for tag in TAGS:
        for f in gaap.get(tag, {}).get("units", {}).get(unit, ()):
            if (
                f.get("accn") != accn
                or f.get("end") != end
                or not f.get("start")
                or f.get("form") not in ("10-K", "10-K/A")
                or any(f.get(k) for k in ("segment", "dimensions", "axis", "coreg"))
            ):
                continue
            if 335 <= (e - date.fromisoformat(f["start"])).days <= 395:
                out[tag].add(f["val"])
    return out


def scan(d, cik, archive):
    groups = defaultdict(list)
    for r in (d.get("quality") or {}).get("revisions") or ():
        groups[r.get("period"), r.get("end"), r.get("field")].append(r)
    raw = None
    for (kind, end, field), sequence in groups.items():
        sec = d.get(kind) or {}
        if end not in sec.get("end", ()):
            continue
        i = sec["end"].index(end)
        current = cell(sec.get("values", {}), field, i)
        for n, r in enumerate(sequence):
            if current != r.get("old") or current == r.get("new"):
                continue
            later = sequence[n + 1 :]
            superseding = next((s for s in reversed(later) if s.get("new") == current), {})
            acc = r.get("accn") or r.get("accession") or ",".join(r.get("accessions") or ())
            src = r.get("source") or ""
            if not src.startswith("https://www.sec.gov/"):
                src = (
                    f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
                    if cik and acc and "," not in acc
                    else ""
                )
            details = {}
            if r.get("kind") == "yahoo-differs":
                why = "vendor-comparison-not-a-write"
            elif superseding:
                why = "explicit-subsequent-correction"
            elif (
                r.get("kind") == "restated"
                and field in ("epsBasic", "epsDiluted")
                and (
                    isinstance(current, (int, float))
                    and isinstance(r["new"], (int, float))
                    and abs(current - r["new"]) < 1e-12
                )
            ):
                why = "floating-point-same-published-precision"
            elif r.get("kind") == "restated" and kind == "annual" and field == "netIncome":
                if raw is None and archive and cik:
                    raw = archive.company_facts(cik) or {}
                actual_end = r.get("secEnd") or cell(sec, "secEnd", i) or end
                evidence = annual_facts(raw, actual_end, acc, d.get("currency"))
                nci = evidence[TAGS[3]]
                if evidence["NetIncomeLoss"] == {current}:
                    why = "filed-parent-attribution"
                elif evidence["ProfitLoss"] == {r["new"]} and len(nci) == 1 and r["new"] - next(iter(nci)) == current:
                    why = "parent-vs-total-verified-by-nci-bridge"
                elif evidence["ProfitLoss"] == {r["new"]}:
                    why = "consolidated-not-parent-no-exact-bridge-retain"
                else:
                    why = "restated-source-unconfirmed-retain"
                details = {tag: sorted(values) for tag, values in evidence.items() if values}
            else:
                why = "inspect-source-and-production-order"
            yield {
                "symbol": d["symbol"],
                "period": kind,
                "end": end,
                "field": field,
                "kind": r.get("kind"),
                "seen": r.get("seen"),
                "old": r["old"],
                "new": r["new"],
                "current": current,
                "latest": not later,
                "classification": why,
                "accession": acc,
                "url": src,
                "laterKind": superseding.get("kind", ""),
                "details": json.dumps(details, sort_keys=True, separators=(",", ":")) if details else "",
            }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dir", type=Path, required=True)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--tickers", type=Path, required=True)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    archive = FactsArchive(args.archive)
    mapping = parse_ticker_map(json.loads(args.tickers.read_bytes()))
    counts = Counter()
    try:
        with args.csv.open("w", newline="") as stream:
            w = csv.DictWriter(stream, fieldnames=FIELDS)
            w.writeheader()
            for path in sorted(args.dir.glob("*.json")):
                d = json.loads(path.read_bytes())
                if d.get("market") != "US" or d.get("symbol") != path.stem:
                    continue
                for rec in scan(d, mapping.get(path.stem), archive):
                    w.writerow(rec)
                    counts[rec["classification"]] += 1
    finally:
        archive.members.close()
    print(json.dumps(counts, sort_keys=True), file=sys.stderr)


if __name__ == "__main__":
    main()
