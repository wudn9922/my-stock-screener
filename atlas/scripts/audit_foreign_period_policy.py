"""Read-only replay of the same foreign-period rules as the daily job. Print JSONL; never writes financials."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from zipfile import ZipFile

import build_financials as fin
import foreign_history_fill as history
import foreign_period_review as review
import foreign_presentation_periods as presentations


def candidates(doc):
    cells = []
    for i, end, parts in history.targets(doc):
        for field in history.AMOUNTS:
            annual = doc["annual"]["values"].get(field)
            quarters = doc["quarterly"]["values"].get(field)
            if (
                annual
                and quarters
                and annual[i] is not None
                and all(quarters[j] is not None for j, _ in parts)
                and (end not in doc["quarterly"]["end"] or quarters[doc["quarterly"]["end"].index(end)] is None)
            ):
                cells.append([end, field])
    return cells


def stored_duration(doc, end, now):
    """List-only verdict from existing period receipts, never infer a duration from spacing alone."""
    from us_fiscal_basis import fiscal_transition

    section = doc["annual"]
    i = section["end"].index(end)
    transition = fiscal_transition(doc["symbol"], now.date().isoformat())
    if transition and transition.get("end") == end:
        return {"status": "filed-transition", "accession": transition["accession"], "start": transition["start"]}

    def at(key):
        return (section.get(key) or [None] * len(section["end"]))[i] or {}

    receipts = [at("epsFiling"), at("secFilingBasis")]
    receipts += [v.get("original") or {} for v in at("fiscalEdition").values() if isinstance(v, dict)]
    for r in receipts:
        if not isinstance(r, dict) or r.get("end") != end or not (src := r.get("accn") or r.get("accession")):
            continue
        start, stop = fin.parse_day(r.get("start")), fin.parse_day(end)
        if start and stop and 350 <= (stop - start).days + 1 <= 380:
            return {"status": "filed-twelve-month-amount", "accession": src, "start": r["start"]}
    return {"status": "duration-unconfirmed", "reason": "no-issued-duration-for-this-end"}


def apply(doc, cik, payload, now):
    curr = doc
    switch = None
    decision = None
    if presentations.receipt(cik, curr["currency"], "USD"):
        changed, decision = presentations.rebuild(curr, cik, payload, "USD", now)
        if changed:
            switch = [
                curr["currency"],
                changed["currency"],
                changed["annual"]["end"],
                changed["semiannual"]["end"],
            ]
            curr = changed
    amended, short = review.review_annual(curr, cik, payload, now)
    curr = amended or curr
    half = presentations.update_halves(curr, cik, payload, now)
    curr = half or curr
    amended, changes, holds = history.extend(curr, None, payload, cik, now, adr=False)
    curr = amended or curr
    return curr, {
        "currency": switch,
        "currencyHold": decision,
        "durations": short,
        "q4": changes,
        "q4Holds": holds.periods,
        "revisions": [r for r in curr["quality"].get("revisions", []) if r not in doc["quality"].get("revisions", [])],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument(
        "--archive",
        type=Path,
        help="SEC original companyfacts ZIP. Without it only independently reviewed receipts are replayed.",
    )
    p.add_argument(
        "--filing-extracts",
        type=Path,
        help="Optional audited, local per-CIK XBRL field excerpts. These are not the bulk archive.",
    )
    p.add_argument("--as-of", required=True)
    args = p.parse_args()
    now = datetime.fromisoformat(args.as_of).replace(tzinfo=timezone.utc)
    out = args.report / "financials"
    index = json.loads((out / "index.json").read_text())
    tickers = json.loads((args.report / "fundamentals/us-market-progress.json").read_text())["tickerMap"]
    listed = set((index.get("foreignCoverage") or {}).get("files") or {})
    stats = Counter()
    archive = ZipFile(args.archive) if args.archive else None
    members = set(archive.namelist()) if archive else set()
    try:
        for path in sorted(out.glob("*.json")):
            if path.stem == "index":
                continue
            d = json.loads(path.read_text())
            if d.get("market") != "US" or "annual" not in d:
                continue
            sym = d["symbol"]
            cik = tickers.get(sym)
            foreign = fin.foreign_filer(d)
            short = review.short_ends(d)
            if not foreign and not short:
                continue
            if foreign:
                stats["foreign"] += 1
            else:
                stats["domesticShort"] += 1
            member = f"CIK{str(cik).zfill(10)}.json"
            payload = json.loads(archive.read(member)) if member in members else None
            if foreign and sym not in listed:
                # Off-roster records are examined but the scheduled period lane never
                # mutates them (a note/other listing may share an operating issuer CIK).
                stats["foreignOffRoster"] += 1
                print(
                    json.dumps(
                        {
                            "symbol": sym,
                            "cik": cik,
                            "status": "off-roster-read-only",
                            "secondPass": 0,
                        }
                    )
                )
                continue
            source = "bulk" if payload is not None else "none"
            if payload is None and args.filing_extracts and (f := args.filing_extracts / member).is_file():
                payload = json.loads(f.read_text())
                source = "reviewed-filing-excerpt"
                stats["excerpts"] += 1
            current, res = (
                apply(d, cik, payload, now)
                if foreign
                else (
                    d,
                    {"domesticListOnly": {end: stored_duration(d, end, now) for end in sorted(short)}},
                )
            )
            if not foreign and payload and short:
                # Do NOT apply the foreign period writer or alter a domestic file.
                import sec_ifrs

                interim = review.detected_interims(d, payload, sec_ifrs.US_GAAP_FOREIGN_BASIS, now)
                for end, (i, y) in interim.items():
                    res["domesticListOnly"][end] = {
                        "status": "filed-interim-overlapping-audited-year",
                        "interim": i,
                        "annual": y,
                    }
            if foreign:
                before = candidates(d)
                after = candidates(current)
                twice, _ = apply(current, cik, payload, now)
                if twice != current:
                    raise ValueError(f"{sym}: second replay changed document")
                for field in history.AMOUNTS:
                    prior = sum(f == field for _, f in before)
                    later = sum(f == field for _, f in after)
                    stats[f"before.{field}.cells"] += prior
                    stats[f"before.{field}.symbols"] += bool(prior)
                    stats[f"after.{field}.cells"] += later
                stats["foreignShort"] += bool(short)
                stats["archiveIssuers"] += source == "bulk"
                stats["changedIssuers"] += current != d
                if d["annual"]["end"] and d["annual"]["end"][-1] <= "2024-12-31":
                    res["staleAnnual"] = {
                        "last": d["annual"]["end"][-1],
                        "currencyObservation": index.get("currencyObservations", {}).get(sym),
                        "coverage": (index.get("foreignCoverage", {}).get("files", {}).get(sym) or {}).get("reason"),
                    }
            print(
                json.dumps(
                    {
                        "symbol": sym,
                        "cik": cik,
                        "SEC": f"https://www.sec.gov/edgar/browse/?CIK={int(cik)}" if cik else None,
                        "evidence": source,
                        **res,
                    },
                    ensure_ascii=False,
                )
            )
    finally:
        if archive:
            archive.close()
    print(
        json.dumps(
            {
                "summary": dict(stats),
                "input": "SEC bulk + reviewed filings"
                if archive
                else "reviewed filings only; unobserved bulk facts held",
                "secondPass": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
