"""Network-free replay. The statement-pack 6-K index is metadata, NOT an attachment.

python atlas/scripts/audit_filed_interim.py --issuers 3-foreign-no-interim.csv \
  --index 3-sixk-index.csv.gz --submissions /path/to/submissions.zip \
  --reports docs/report/financials --filings /path/to/local/Archives/edgar/data --as-of 2027-01-02

Local layout matches SEC Archives: <int CIK>/<accession without dashes>/<original-index.htm + exhibits>.
No reports/files are written. Each issuer yields one JSON line, including all added fields
and the second-pass count. Unavailable attachments must not be described as unfiled.
"""

import argparse
import csv
import gzip
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import build_financials as fin
import filed_interim_evidence as gate
import fill_foreign_release_quarters as lane


def annual_ends(z, cik, asof):
    root = f"CIK{int(cik):010d}"
    try:
        current = json.loads(z.read(root + ".json"))
    except KeyError:
        return {}
    if str(int(current.get("cik") or 0)) != str(int(cik)):
        return {}
    filings = current.get("filings") or {}
    blocks = [filings.get("recent") or {}]
    for page in filings.get("files") or ():
        k = page.get("name", "")
        if re.fullmatch(root + r"-submissions-\d+\.json", k):
            try:
                blocks.append(json.loads(z.read(k)))
            except KeyError:
                continue
    return {
        end: acc
        for b in blocks
        for form, filed, end, acc in zip(
            *(
                b.get(k, [])
                for k in ("form", "filingDate", "reportDate", "accessionNumber")
            ),
            strict=False,
        )
        if form in ("20-F", "40-F")
        and filed <= asof
        and fin.parse_day(end)
        and end <= filed
    }


def replay(issuer, rows, doc, catalog, root, asof):
    cik = issuer["cik"]
    scanned, links, cells = 0, [], []
    for r in rows:
        if (
            r["cik"] != cik
            or r["filed"] > asof
            or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", r["accession"])
        ):
            continue
        acc = r["accession"]
        folder = acc.replace("-", "")
        loc = root / str(int(cik)) / folder
        if not loc.is_dir():
            continue
        index = loc / (acc + "-index.htm")
        if not index.is_file():
            continue
        prefix = f"/Archives/edgar/data/{int(cik)}/{folder}/"
        for remote, size in lane.filing_documents(index.read_text(errors="replace")):
            name = remote.removeprefix(prefix)
            if not re.fullmatch(r"[\w.-]+\.html?", name, re.IGNORECASE):
                continue
            f = loc / name
            if not f.is_file() or f.stat().st_size != size:
                continue
            scanned += 1
            part = gate.packet(
                f.read_text(errors="replace"), acc, name, r["filed"], doc
            )
            cells += part
            links.append(
                {"url": "https://www.sec.gov" + remote, "tableCells": len(part)}
            )
    result, reasons = gate.project(doc, cells, catalog, asof)
    second, _ = gate.project(result or doc, cells, catalog, asof)
    changes = []
    if result:
        for section in ("quarterly", "halfYear"):
            old = doc.get(section) or {}
            sec = result.get(section) or {}
            for i, end in enumerate(sec.get("end", ())):
                for column in ("filedInterim", "reportedPerShare"):
                    proofs = (sec.get(column) or [None] * len(sec["end"]))[i] or {}
                    oldproof = (
                        (old.get(column) or [None] * len(old.get("end", ())))[
                            old["end"].index(end)
                        ]
                        if end in old.get("end", ())
                        else {}
                    )
                    for field, proof in proofs.items():
                        if field not in (oldproof or {}):
                            changes.append(
                                {
                                    "section": section,
                                    "end": end,
                                    "field": field,
                                    "evidence": proof,
                                }
                            )
    if not scanned:
        reasons = {
            "local-attachment-unavailable-not-proof-of-absence"
            if rows
            else "no-listed-6k-in-input-index": 1
        }
    return {
        "symbol": issuer["symbol"],
        "cik": cik,
        "currency": doc.get("currency"),
        "listed6K": len(rows),
        "annualAnchors": len(catalog),
        "newestIndexed6K": max(
            (r["filed"] for r in rows if r["filed"] <= asof), default=None
        ),
        "recentIndexCount": sum("2025-07-01" <= r["filed"] <= asof for r in rows),
        "foreignCoverage": (doc.get("quality") or {}).get("issues", []),
        "originalsRead": scanned,
        "documents": links,
        "changes": changes,
        "reasons": reasons,
        "repeatChanges": int(second is not None),
    }


def main():
    a = argparse.ArgumentParser(description=__doc__)
    for name in ("issuers", "index", "reports", "submissions", "filings"):
        a.add_argument("--" + name, type=Path, required=True)
    a.add_argument("--as-of", type=date.fromisoformat, required=True)
    opts = a.parse_args()
    when = opts.as_of.isoformat()
    rows = defaultdict(list)
    with gzip.open(opts.index, "rt", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows[r["symbol"]].append(r)
    with opts.issuers.open(encoding="utf-8-sig") as f, ZipFile(opts.submissions) as z:
        for issuer in sorted(
            csv.DictReader(f), key=lambda r: -int(float(r["marketCap"] or 0))
        ):
            k = fin.financials_key(issuer["symbol"])
            status, d = fin.load_document(opts.reports / (k + ".json"), k)
            if status != "ok":
                result = {
                    "symbol": k,
                    "cik": issuer["cik"],
                    "reasons": {"financial-file-" + status: 1},
                    "changes": [],
                    "repeatChanges": 0,
                }
            else:
                catalog = annual_ends(z, issuer["cik"], when)
                result = replay(issuer, rows[k], d, catalog, opts.filings, when)
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
