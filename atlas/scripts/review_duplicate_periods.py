"""Offline, read-only by default. Reuse the nightly SEC archive: no HTTP or new schedule."""

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import date
import json
import os
from pathlib import Path
from zipfile import BadZipFile

from build_valuation_us import write_atomic
import duplicate_filed_periods as periods
from sec_client import FactsArchive, parse_ticker_map

HERE = Path(__file__).resolve().parent


def unresolved(doc, events):
    """Leave disputed *values* intact. Keep a compact field-level reason even if a peer is
    subsequently corrected. Clear it when the field changes or a filing verifies the pair."""
    quality = doc.get("quality") or {}
    before = quality.get("duplicatePeriodReview", [])
    kept = {}
    for r in before:
        sec = doc.get(r["period"], {})
        if r["end"] in sec.get("end", []):
            i = sec["end"].index(r["end"])
            if periods.cell(sec.get("values", {}), r["field"], i) == r["kept"]:
                kept[r["period"], r["end"], r["field"]] = r
    for row in events:
        for f, v in row["fields"].items():
            key = (row["period"], row["end"], f)
            kept.pop(key, None)
            if (
                v["old"] == v["new"]
                and not v.get("proof")
                and row["status"] != "original-supports-stored-pair"
                and v.get("reason") != "not-a-duplicate-peer-field"
            ):
                kept[key] = {
                    "period": key[0],
                    "end": key[1],
                    "field": f,
                    "kept": v["old"],
                    "why": v["reason"],
                    "duplicateEnds": row["peerEnds"],
                }
    after = [kept[k] for k in sorted(kept)]
    if after == before:
        return False
    if after:
        doc.setdefault("quality", {})["duplicatePeriodReview"] = after
    else:
        quality.pop("duplicatePeriodReview", None)
    return True


def snapshot(directory):
    """Only already-proven receipts and open issues, not every numeric value."""
    out = {}
    for file in directory.glob("*.json"):
        doc = json.loads(file.read_bytes())
        if doc.get("market") != "US" or doc.get("symbol") != file.stem:
            continue
        q = doc.get("quality") or {}
        r = [v for v in q.get("revisions", []) if v.get("kind") == periods.KIND]
        held = q.get("duplicatePeriodReview", [])
        if r or held:
            out[file.stem] = {
                "symbol": file.stem,
                "currency": doc["currency"],
                "quality": {"revisions": r, "duplicatePeriodReview": held},
            }
    return out


def run(directory, bulk, mapping, audit, apply=False, dest=None, previous=None):
    book = json.loads(HERE.joinpath("duplicate_release_tables.json").read_bytes())
    counts, groups, extra = Counter(), Counter(), Counter()
    changed_files = set()
    by_cik = Counter(mapping.values())
    for path in sorted(directory.glob("*.json")):
        doc = json.loads(path.read_bytes())
        if doc.get("market") != "US" or doc.get("symbol") != path.stem:
            continue
        prior = (previous or {}).get(path.stem)
        changed = periods.restore(doc, prior)
        if (
            prior
            and prior.get("currency") == doc["currency"]
            and "duplicatePeriodReview" not in doc.get("quality", {})
        ):
            old = prior["quality"].get("duplicatePeriodReview")
            if old:
                doc.setdefault("quality", {})["duplicatePeriodReview"] = old
                changed = True
        original = list(periods.groups(doc))
        proven = any(r.get("kind") == periods.KIND for r in (doc.get("quality") or {}).get("revisions") or [])

        def fingerprint(kind, idxs, document=doc):
            section = document[kind]
            i = idxs[0]
            return (
                kind,
                tuple(section["end"][j] for j in idxs),
                tuple(periods.cell(section["values"], f, i) for f in periods.PAIR),
            )

        seen = {fingerprint(k, ids) for k, ids in original}
        groups.update(k for k, idxs in original)
        cik = mapping.get(path.stem)
        if bulk and mapping and (original or proven):
            data = bulk.company_facts(cik) if cik else None
            facts = periods.Facts(doc, cik, data)
            recorded = set()
            for depth in range(1 + sum(len(doc.get(k, {}).get("end", [])) for k in ("quarterly", "annual"))):
                # A repaired row can expose the next link in a chain of wrong years.
                # Neither corrected values nor the audit ledger count as an original filing.
                events, modified = periods.review(
                    doc, cik, data, book, date.today().isoformat(), facts=facts, shared_cik=by_cik[cik] > 1
                )
                changed = unresolved(doc, events) or modified or changed
                mutated = False
                for evt in events:
                    evt["discoveryPass"] = depth + 1
                    key = (evt["period"], evt["end"], tuple(evt["oldPair"]), evt["status"])
                    if audit and key not in recorded:
                        audit.write(json.dumps(evt, ensure_ascii=False, separators=(",", ":")) + "\n")
                    recorded.add(key)
                    for f, r in evt["fields"].items():
                        if r["old"] != r["new"]:
                            mutated = True
                            counts[f] += 1
                            changed_files.add(path.stem)
                if not mutated:
                    closing = periods.closing_quarters(doc, facts, cik, by_cik[cik] > 1, date.today().isoformat())
                    for evt in closing:
                        if audit:
                            audit.write(json.dumps(evt, ensure_ascii=False, separators=(",", ":")) + "\n")
                        counts.update(list(evt["fields"]))
                        changed_files.add(path.stem)
                    if not closing:
                        break
                    changed = True
                now = {fingerprint(k, idxs) for k, idxs in periods.groups(doc)}
                extra.update(key[0] for key in now - seen)
                seen.update(now)
            else:
                raise ValueError(f"{path.stem}: period repair did not converge")
        elif not original and doc.get("quality", {}).get("duplicatePeriodReview"):
            changed = unresolved(doc, []) or changed
        if changed and apply:
            write_atomic(str((dest or directory) / path.name), doc)
    return {
        "groups": dict(groups),
        "additionalGroups": dict(extra),
        "correctedSymbols": len(changed_files),
        "correctedCells": sum(counts.values()),
        "byField": dict(counts),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir", type=Path, default=HERE.parents[1] / "docs/report/financials")
    p.add_argument("--archive", type=Path, default=os.getenv("SEC_FACTS_ARCHIVE"))
    p.add_argument("--tickers", type=Path, default=os.getenv("ATLAS_GROSS_TICKER_FILE"))
    p.add_argument(
        "--audit", type=Path, help="one JSONL record per suspect period, every evaluated value and its evidence"
    )
    p.add_argument("--apply", action="store_true")
    p.add_argument("--dest", type=Path, help="write modified files to another existing directory for offline replay")
    p.add_argument("--snapshot", type=Path, help="capture verified records before the import; no network")
    p.add_argument("--previous", type=Path, help="pre-import snapshot to protect receipts across complete rebuilds")
    args = p.parse_args()
    if args.snapshot:
        args.snapshot.write_text(json.dumps(snapshot(args.dir), separators=(",", ":")))
        return
    prior = json.loads(args.previous.read_bytes()) if args.previous else None
    if args.previous and not isinstance(prior, dict):
        raise ValueError("invalid duplicate-period pre-import snapshot")
    bulk = None
    if args.archive and args.archive.is_file():
        try:
            bulk = FactsArchive(args.archive)
        except (BadZipFile, OSError):
            pass
    mapping = (
        parse_ticker_map(json.loads(args.tickers.read_bytes())) if args.tickers and args.tickers.is_file() else {}
    )
    if not bulk or not mapping:
        print("本輪無 SEC 離線整包或代號表；只保護已證實的修正，不補抓、不重寫待核對原因。")
    try:
        with args.audit.open("w", encoding="utf-8") if args.audit else nullcontext() as audit:
            print(json.dumps(run(args.dir, bulk, mapping, audit, args.apply, args.dest, prior), sort_keys=True))
    finally:
        if bulk is not None:
            bulk.members.close()


if __name__ == "__main__":
    main()
