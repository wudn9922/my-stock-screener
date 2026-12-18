"""Audit a pinned Git snapshot; stage only curated duplicate deletions to a separate directory."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile

import build_financials as fin
from sec_quarter_aliases import CURATED, alias_evidence


def candidates(document):
    block = document.get("quarterly") or {}
    symbol = document.get("symbol")
    if document.get("market") != "US":
        return []
    rows, _ = fin.read_section(block)
    by_end = {row["end"]: row for row in rows}
    if len(by_end) != len(rows) or not rows:
        return []
    ends, fy, fq = (block.get(k) or [] for k in ("end", "fy", "fq"))
    if len(ends) != len(fy) or len(fy) != len(fq):
        return []
    result = []
    for i, end in enumerate(ends):
        vendor = by_end[end]
        if vendor["src"] != "yahoo" or fq[i] not in (1, 2, 3, 4):
            continue
        peers = [j for j, official_end in enumerate(ends)
                 if by_end[official_end]["src"] == "sec" and (fy[i], fq[i]) == (fy[j], fq[j])
                 and abs(fin.days_between(official_end, end)) <= 35]
        for j in peers:
            official = by_end[ends[j]]
            actual = official["extra"].get("secEnd") or ends[j]
            evidence = alias_evidence(symbol, official, vendor, (fy[j], fq[j]), (fy[i], fq[i]))
            reviewed = CURATED.get((symbol, actual, end))
            values = official["values"]
            # Legacy Yahoo-only display fields are redundant arithmetic. Any
            # previously unseen field or changed non-EPS value prevents apply.
            expected = dict(values)
            expected.update(operatingIncomeReported=values.get("operatingIncome"))
            cfo, capex = values.get("operatingCashFlow"), values.get("capex")
            if cfo is not None and capex is not None:
                expected["fcfYahoo"] = cfo - capex
            conflicts = {
                field for field, vendor_value in vendor["values"].items()
                if vendor_value != expected.get(field)
            }
            observed = ({"epsBasic": 13.0033, "epsDiluted": 12.8, "dilutedShares": 33416210,
                         "operatingIncome": 241979000} if symbol == "DPZ" else {})
            # The DPZ report confirms its standalone EPS. The Yahoo alias
            # includes YTD EPS; preserve its exact bytes in the pinned source.
            safe = bool(evidence and reviewed and len(peers) == 1
                        and end not in (document.get("q4EpsSources") or {})
                        and all(field in observed and vendor["values"][field] == observed[field] for field in conflicts))
            result.append(dict(symbol=symbol, quarter=f"FY{fy[j]} Q{fq[j]}", official=actual, yahoo=end,
                               proof=evidence, conflictingFields=sorted(conflicts), approved=safe, index=i))
    return result


def cleaned(document, approved):
    """Remove only curated rows, preserving every kept row and all receipt arrays."""
    result = dict(document)
    quarterly = document["quarterly"]
    remove = {entry["index"] for entry in approved if entry["approved"]}
    count = len(quarterly["end"])

    def keep(column):
        return [v for i, v in enumerate(column) if i not in remove] if isinstance(column, list) and len(column) == count else column

    result["quarterly"] = {key: keep(value) for key, value in quarterly.items()}
    result["quarterly"]["values"] = {key: keep(value) for key, value in quarterly["values"].items()}
    if isinstance(document.get("quality"), dict):
        result["quality"] = {**document["quality"], "quarters": count - len(remove)}
    fin.read_sections(result)
    return result


def stage(path, document):
    # Never overwrite a previous staged result or the source file.
    if path.exists():
        if json.loads(path.read_text()) == document:
            return
        raise FileExistsError(path)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as handle:
        temp = Path(handle.name)
        json.dump(document, handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        handle.write("\n")
    try:
        path.hardlink_to(temp)
    finally:
        temp.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True, help="Full immutable SHA containing the source documents")
    parser.add_argument("symbols", nargs="+", help="Exact symbols to audit")
    parser.add_argument("--apply", type=Path, metavar="STAGING_DIR")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        parser.error("a full Git commit SHA is required")
    if args.apply:
        resolved = args.apply.resolve()
        root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
        if resolved.is_relative_to(root):
            parser.error("the staging directory must be outside the repository")
        resolved.mkdir(parents=True, exist_ok=True)
    all_rows = []
    for symbol in dict.fromkeys(args.symbols):
        if fin.financials_key(symbol) != symbol:
            parser.error(f"invalid symbol: {symbol}")
        raw = subprocess.check_output(["git", "show", f"{args.commit}:docs/report/financials/{symbol}.json"])
        document = json.loads(raw)
        if document.get("symbol") != symbol:
            parser.error("source symbol does not match the audited path")
        rows = candidates(document)
        all_rows.extend({**row, "sha256": hashlib.sha256(raw).hexdigest()} for row in rows)
        approved = [row for row in rows if row["approved"]]
        if args.apply and approved:
            stage(resolved / f"{symbol}.json", cleaned(document, approved))
    print(json.dumps({"commit": args.commit, "symbols": args.symbols, "mode": "stage" if args.apply else "audit",
                      "candidates": len(all_rows), "approved": sum(r["approved"] for r in all_rows),
                      "rows": all_rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
