"""Final offline gate after Yahoo/SEC (including rotation and foreign) or FinMind/MOPS import.

Default is a read-only per-cell replay. Production passes --apply. Neither path fetches an
issuer: the official bulk archive and the exchange classification are the existing inputs.
"""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess

from build_valuation_us import write_atomic
import filing_gross_profit as gp
import filing_gross_bridge as bridge
import filed_review_arbitration as arb
import sec_client
import sec_gross_reconcile as strict


def industry_map(universe):
    out = {}
    fields = universe.get("fields", [])
    if not {"symbol", "industry"} <= set(fields):
        return out
    s, j = map(fields.index, ("symbol", "industry"))
    for market in universe.get("markets", {}).values():
        for row in market.get("rows", []):
            if isinstance(row, list) and len(row) > max(s, j):
                out[row[s]] = row[j] or ""
    return out


def mops_formats(pages):
    """Last informative *original* table per symbol. A finance-industry agency
    that actually files a gross line is not an insurer using insurance statements.
    """
    out = {}
    for page, table in sorted(pages.items()):
        if not table or page[-4:] not in (":sii", ":otc"):
            continue
        for code, row in table.items():
            if not isinstance(row, dict):
                continue
            labels = {f: pair[1] for f, pair in row.items()
                      if isinstance(pair, list) and len(pair) == 2 and gp.number(pair[0]) and isinstance(pair[1], str)}
            if "netIncome" not in labels:
                continue
            symbol = code + (".TW" if page.endswith(":sii") else ".TWO")
            # Insurers may file operating cost yet have *no* gross line. A
            # genuine reported gross—not the existence of any cost—identifies
            # the commercial insurance agents in the same exchange sector.
            if "毛利" in labels.get("grossProfit", "") and "率" not in labels["grossProfit"]:
                out[symbol] = "commercial"
            elif labels.get("revenue") in ("收益", "淨收益", "利息淨收益+利息以外淨損益"):
                out[symbol] = "financial"
            elif ("grossProfit" not in labels and "pretaxIncome" not in labels
                  and labels.get("revenue") in (None, "營業收入")
                  and labels.get("operatingIncome") == "營業利益(損失)" and labels.get("nonOperating") == "營業外收入及支出"
                  and labels.get("taxProvision") == "所得稅費用(利益)" and labels["netIncome"] == "本期淨利(淨損)"):
                # Recognizable projection of the official insurance-table headings
                # in older t163sb04 caches (which do not store the layout itself).
                # It is NEVER used without the separate exchange financial sector.
                out[symbol] = "financial"
    return out


# SEC SIC 6200 mixes exchanges, brokers and infrastructure firms: unlike 6211 it
# cannot determine the format by itself. Only classify these reviewed consolidated
# issuer businesses, with the original 10-K/20-F as the auditable receipt.
BROKER_FILING = {
    "913760": "https://www.sec.gov/Archives/edgar/data/913760/000091376026000049/intl-20260930.htm",
    "1954269": "https://www.sec.gov/Archives/edgar/data/1954269/000121390026083626/ea0298842-20f_garden.htm",
    "1997464": "https://www.sec.gov/Archives/edgar/data/1997464/000199746426000018/mar-20251231.htm",
}


def noncommercial(industry, market, sic=None, tw_format=None, cik=None):
    # Never use the financial-sector-format quality flag: it can mean only that
    # operating income was missing. Real estate, financial technology etc. have gross profit.
    if market == "TW":
        if tw_format == "commercial":
            return False
        return ("金融保險" in industry and tw_format == "financial") or industry in {
            "證券", "證券業", "金融控股", "金融控股業", "保險業"}
    if sic:
        if sic == "6200" and str(cik).lstrip("0") in BROKER_FILING:
            return True
        # SEC 6211 = security brokers/dealers; 6712 = bank holding companies;
        # don't classify farms or exchange/data vendors from a name or the very
        # broad Nasdaq "Investment Bankers/Brokers/Service" category.
        if sic == "6211" or sic == "6712" or sic.startswith("63") and sic[:4] in {
                "6311", "6321", "6324", "6331", "6351", "6361", "6399"}:
            return True
        if sic in {"6411", "6231"}:   # insurance agents and exchange operators can file real gross profit
            return False
    return industry in ("Life Insurance", "Property-Casualty Insurers",
                        "Accident &Health Insurance", "Major Banks", "Commercial Banks", "Banks",
                        "Savings Institutions")


def official_mops(pages, symbol, kind, end):
    # MOPS t163sb04 is YTD in TWD thousands; don't equate Q2/Q3/Q4 YTD to
    # individual quarters (or subtract two releases). Only Q1 and FY are direct.
    if (kind == "annual" and not end.endswith("-12-31")) or (kind == "quarterly" and not end.endswith("-03-31")):
        return None
    code, _, suffix = symbol.partition(".")
    key = end[:4] + ("Q4" if kind == "annual" else "Q1") + (":sii" if suffix == "TW" else ":otc")
    row = (pages.get(key) or {}).get(code) or {}
    lines = [row.get(f) or [] for f in gp.FIELDS]
    if not all(isinstance(v, list) and len(v) == 2 and gp.number(v[0]) for v in lines):
        return None
    if not (lines[0][1] in ("營業收入", "營業收入合計") and lines[1][1] in ("營業成本", "營業成本合計")
            and "毛利" in lines[2][1] and "率" not in lines[2][1]):
        return None
    return tuple(v[0] * 1000 for v in lines)


def taiwan(section, i, vals, mops):
    sales, cost, gross = vals
    if mops:
        r, c, g = mops
        if gp.equal(r - c, g) and gp.equal(sales, r):
            if gp.equal(gross, g) and not gp.equal(cost, c):
                return gp.Decision("cost", "mops-consolidated-cost", "costOfRevenue", c, "MOPS/t163sb04", inputs=mops)
            if not gp.equal(gross, g) and gp.equal(cost, c):
                return gp.Decision("gross", "mops-consolidated-gross", value=g, source="MOPS/t163sb04", inputs=mops)
            if c < 0 and gp.equal(gross, g):
                return gp.Decision("keep", "mops-filed-negative-cost", value=g, source="MOPS/t163sb04", inputs=mops)
    base = gp.cell(section, "src", i)
    sources = gp.cell(section, "fieldSrc", i) or {}
    # Preservation, not reconstruction: all three lines already agree in one
    # TW filing stream. Never extend this exception to mixed Yahoo sources.
    origins = {sources.get(f, base) for f in gp.FIELDS}
    if len(origins) == 1 and next(iter(origins)) in ("mops", "finmind") and gp.number(cost) and cost < 0 and gp.equal(sales-cost, gross):
        return gp.Decision("keep", "reported-negative-cost-identity", value=gross, source=next(iter(origins)), inputs=vals)
    return gp.Decision("unverified", "no-matching-filing-scope")


def foreign_holds(document):
    """Respect active field-level foreign-basis quarantine even when independent PRs run in either order."""
    result = {}
    for r in (document.get("quality") or {}).get("revisions", []):
        if r.get("kind") == "foreign-filing-basis" and r.get("field") in gp.FIELDS:
            k = r.get("period"), r.get("end"), r["field"]
            if r.get("new") is None:
                result[k] = r.get("why") or "foreign-filing-basis"
            else:
                result.pop(k, None)
    return result


def targets(document, quarantined):
    # An upstream writer can reconstruct an entire section. Restore its hold
    # from the protected ledger rather than silently re-enabling the UI fallback.
    held = {(r.get("period"), r.get("end")): r.get("old") for r in
            (document.get("quality") or {}).get("revisions", []) if r.get("kind") == gp.KIND
            and r.get("field") == "grossProfit" and r.get("new") is None and gp.number(r.get("old"))}
    for kind in ("annual", "quarterly"):
        section = document.get(kind) or {}
        for i, end in enumerate(section.get("end", [])):
            vals = tuple(gp.cell(section.get("values", {}), k, i) for k in gp.FIELDS)
            old = gp.cell(section, "grossReview", i)
            if not old and vals[2] is None and (kind, end) in held:
                old = {"original": held[kind, end]}
            held_field = any((kind, end, f) in quarantined and v is None for f, v in zip(gp.FIELDS, vals, strict=True))
            if gp.suspect(vals[0], vals[2]) or isinstance(old, dict) or held_field:
                yield kind, section, i, end, vals, old


def review(document, industry, cik, archive, pages, day, sic=None, tw_format=None):
    """Mutates only this in-memory symbol. Returns events for audit, changed flag."""
    symbol, market = document["symbol"], document["market"]
    unresolved_format = (not industry and not sic) or (
        market == "TW" and "金融保險" in industry and tw_format is None) or (
        market == "US" and industry in ("Investment Bankers/Brokers/Service", "Specialty Insurers") and sic is None)
    finance = noncommercial(industry, market, sic, tw_format, cik) or (
        unresolved_format and document.get("grossProfitNotApplicable", False))
    pins = arb.pinned_values(document)
    changed, events = arb.restore(document, pins), []
    if finance and not document.get("grossProfitNotApplicable"):
        document["grossProfitNotApplicable"] = True
        changed = True
    elif not finance and document.pop("grossProfitNotApplicable", None):
        changed = True
    quarantined = foreign_holds(document)
    records = list(targets(document, quarantined))
    if finance:
        positions = {(r[0], r[2]) for r in records}
        for kind in ("annual", "quarterly"):
            sec = document.get(kind) or {}
            for i, end in enumerate(sec.get("end", [])):
                if (kind, i) not in positions and gp.cell(sec.get("values", {}), "grossProfit", i) is not None:
                    vals = tuple(gp.cell(sec["values"], f, i) for f in gp.FIELDS)
                    records.append((kind, sec, i, end, vals, None))
    indexed = None
    # Reading the 1.4 GB archive means local, per-issuer keyed reads only for
    # the small flagged set. No SEC request, previous-day lookup, or ticker guess.
    for kind, sec, i, end, current, old in records:
        sales, cost, gross = current
        if old and gross is None:
            gross = old.get("original")
        vals = (sales, cost, gross)
        blocked = tuple(f for f, v in zip(gp.FIELDS, current, strict=True) if v is None and (kind, end, f) in quarantined)
        if finance:
            d = gp.Decision("format", "financial-statement-no-gross-line", source="; ".join(x for x in (industry, f"SEC SIC {sic}" if sic else "",
                             BROKER_FILING.get(str(cik).lstrip("0"), "") if sic == "6200" else "",
                             "MOPS financial format" if tw_format == "financial" else "") if x))
        elif blocked:
            # Do not resurrect any cross-version/currency field, even if a
            # previously retained (old) gross happens to match an SEC number.
            d = gp.Decision("foreign-held", "foreign-filing-basis", value=current[2])
        elif not gp.suspect(sales, gross):
            d = None
        elif market == "TW":
            d = taiwan(sec, i, vals, official_mops(pages, symbol, kind, end))
        else:
            ref = cik
            if not ref and symbol in gp.HISTORICAL_CIK and end <= gp.HISTORICAL_CIK[symbol][1]:
                ref = gp.HISTORICAL_CIK[symbol][0]
            if indexed is None:
                raw = archive.company_facts(ref) if ref and archive else None
                indexed = gp.indexed(raw, document.get("currency"), ref)
            actual_end = gp.cell(sec, "secEnd", i) or end
            facts = indexed.get((kind, actual_end), {})
            standard = document.get("standard")
            if standard in ("us-gaap", "ifrs"):
                tax = "us-gaap" if standard == "us-gaap" else "ifrs-full"
                facts = {key: evidence for key, evidence in facts.items() if key[0] == tax}
            d = gp.decide(ref, facts, vals)
            if not facts and d.category == "unverified":
                # A transient missing archive/CIK, or a missing filing in today's
                # file, cannot erase the old *exact* receipt. Changed inputs
                # or currency/date do not inherit it.
                if (old and old.get("category") == "keep" and old.get("observed") == list(vals)
                        and old.get("currency") == document.get("currency") and old.get("asOf") == actual_end):
                    continue
                prior = (r for r in (document.get("quality") or {}).get("revisions", []) if
                         r.get("kind") == gp.KIND and r.get("period") == kind and r.get("end") == end
                         and r.get("field") in gp.FIELDS and r.get("observed") == list(vals)
                         and r.get("currency") == document.get("currency") and r.get("asOf") == actual_end
                         and gp.number(r.get("new")) and r.get("decision") in ("revenue", "gross", "cost"))
                found = list(prior)
                if found:
                    r = next((v for v in found if v["field"] == "revenue"), found[0])
                    secondary = next((v["new"] for v in found if r["field"] == "revenue" and v["field"] == "costOfRevenue"), None)
                    d = gp.Decision(r["decision"], r["reason"], r["field"], r["new"], r["source"],
                                    tuple(r["tags"]), tuple(r["inputs"]), secondary)
        if d and d.category in ("revenue", "cost", "gross") and arb.blocks_reverse(
                pins.get((kind, end, d.field)), current[gp.FIELDS.index(d.field)], d.value):
            # This identity fits a discredited reporting perimeter/period. It
            # cannot establish gross on the certified sales basis either.
            if kind == "quarterly" and d.field == "revenue" and indexed:
                changed = arb.mark_recast_boundary(document, sec, i, pins[(kind, end, d.field)], indexed) or changed
            d = gp.Decision("unverified", "filed-period-or-basis-conflict", source=d.source)
        marker = None
        if d and d.category in ("keep", "unverified", "revenue-unverified"):
            marker = {"category": d.category, "reason": d.reason, "original": gross}
            if d.source:
                marker["source"] = d.source
        if d and d.category == "cost" and gp.number(d.value) and d.value < 0 and gp.equal(sales - d.value, gross):
            marker = {"category": "keep", "reason": "mops-filed-negative-cost" if market == "TW" else "filed-negative-cost",
                      "original": gross, "source": d.source}
        asof = gp.cell(sec, "secEnd", i) or end
        if d and d.category == "foreign-held":
            marker = {"category": "basis-unverified", "reason": "foreign-filing-basis", "held": list(blocked)}
            if gp.number(gross):
                marker["original"] = gross
        if marker and marker["category"] == "keep":
            marker.update(observed=[sales, d.value if d.category == "cost" else cost, gross],
                          currency=document.get("currency"), asOf=asof)
        if marker and isinstance(old, dict) and all(old.get(k) == v for k, v in marker.items()):
            marker = old   # the same finding, already on file with its receipt
        if marker != gp.cell(sec, "grossReview", i):
            marks = sec.setdefault("grossReview", [None] * len(sec["end"]))
            marks[i] = marker
            if not any(marks):
                sec.pop("grossReview")
            changed = True
        if d is None:
            continue
        events.append({"symbol": symbol, "market": "TW" if market == "TW" else "foreign" if document.get("foreignReporter") else "US",
                       "period": kind, "end": end, "revenue": sales, "cost": cost, "gross": gross, "field": d.field,
                       "after": d.value, "category": d.category, "reason": d.reason, "source": d.source,
                       "tags": "|".join(d.tags), "filedInputs": "|".join(map(str, d.inputs))})
        if d.category in ("revenue-unverified", "foreign-held"):
            continue
        edits = [(d.field, d.value)]
        if d.also_cost is not None:
            edits.append(("costOfRevenue", d.also_cost))
        for field, new in edits:
            before = gp.cell(sec["values"], field, i)
            if before == new:
                continue
            sec["values"].setdefault(field, [None] * len(sec["end"]))[i] = new
            if gp.number(new) and d.category in ("revenue", "cost", "gross"):
                # A proved correction must not continue to advertise the
                # vendor of the superseded number as its field-level source.
                origin = "sec" if d.source.startswith("https://www.sec.gov/") else "mops" if d.source == "MOPS/t163sb04" else None
                field_src = gp.cell(sec, "fieldSrc", i) or {}
                if origin and field_src.get(field, gp.cell(sec, "src", i) or "yahoo") != origin:
                    sec.setdefault("fieldSrc", [None] * len(sec["end"]))[i] = {**field_src, field: origin}
            changed = True
            ledger = document.setdefault("quality", {}).setdefault("revisions", [])
            receipt = {"kind": gp.KIND, "period": kind, "end": end, "field": field, "old": before,
                       "new": new, "decision": d.category, "reason": d.reason, "source": d.source, "tags": list(d.tags),
                       "inputs": list(d.inputs), "observed": list(vals), "asOf": asof, "currency": document.get("currency")}
            if not any(all(r.get(k) == v for k, v in receipt.items()) for r in ledger):
                ledger.append({**receipt, "seen": day})
    # Earlier foreign years are physically separate (another currency/standard).
    # Do not apply evidence from the current series or combine old and new periods.
    for block in document.get("earlier") or ():
        if not isinstance(block, dict) or not block.get("annual") or block.get("currency") is None:
            continue
        standalone = {**block, "symbol": symbol, "market": market, "foreignReporter": True}
        earlier_events, touched = review(standalone, industry, cik, archive, pages, day, sic, tw_format)
        if touched:
            changed = True
            for key in ("annual", "quality", "grossProfitNotApplicable"):
                if key in standalone:
                    block[key] = standalone[key]
                else:
                    block.pop(key, None)
        events.extend({**row, "period": "earlier-" + row["period"]} for row in earlier_events)
    return events, changed


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def published_version(path):
    """The file as this job checked it out, or None for a company without one."""
    shown = subprocess.run(["git", "show", f"HEAD:./{path.name}"], cwd=path.parent, capture_output=True, check=False)
    return shown.stdout if shown.returncode == 0 else None


def write_bytes(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path(__file__).resolve().parents[2] / "docs/report")
    parser.add_argument("--statements", type=Path)
    parser.add_argument("--universe", type=Path)
    parser.add_argument("--tickers", type=Path, help="the SEC's existing ticker directory from this run")
    parser.add_argument("--mops", type=Path, help="existing t163sb04 page cache")
    parser.add_argument("--industry-store", type=Path, default=Path(__file__).resolve().parents[2] / ".cache/us-class-eps.json")
    parser.add_argument("--market", choices=("TW", "US", "all"), default="all")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--snapshot", type=Path, help="save pre-import US row values; no network")
    parser.add_argument("--previous-snapshot", type=Path, help="pre-import US row snapshot; required by scheduled publication")
    args = parser.parse_args(argv)
    root, folder = args.report, args.statements or args.report/"financials"
    if args.snapshot:
        snapshots = {}
        for path in sorted(folder.glob("*.json")):
            doc = read(path)
            if isinstance(doc, dict) and doc.get("market") == "US" and doc.get("symbol") == path.stem:
                snapshots[path.stem] = strict.snapshot(doc)
        args.snapshot.write_text(json.dumps(snapshots, separators=(",", ":")))
        return
    prior = read(args.previous_snapshot) if args.previous_snapshot else None
    if args.previous_snapshot and (not args.previous_snapshot.is_file() or not isinstance(prior, dict)):
        raise ValueError("pre-import gross review snapshot unavailable")
    industries = industry_map(read(args.universe or root/"universe.json"))
    mops = read(args.mops or root/"fundamentals/tw-mops-backfill.json").get("pages", {})
    from_frames = read(root/"fundamentals/us-sec.json")
    fields = from_frames.get("fields", [])
    ciks = {}
    if "cik" in fields and "symbol" in fields:
        ciks = {r[fields.index("symbol")]: r[fields.index("cik")] for r in from_frames.get("rows", [])}
    if args.tickers:
        ciks.update(sec_client.parse_ticker_map(read(args.tickers)))
    formats = mops_formats(mops) if args.market != "US" else {}
    sics = read(args.industry_store).get("industrySic", {}) if args.market != "TW" else {}
    archive = sec_client.facts_archive(os.environ) if args.market != "TW" else None
    rows, changes = [], 0
    try:
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            doc = read(path)
            if doc.get("version") != 1 or doc.get("market") not in ("TW", "US") or doc.get("symbol") != path.stem:
                continue
            if args.market not in ("all", doc["market"]):
                continue
            cik = ciks.get(path.stem)
            sic = (sics.get(str(cik).lstrip("0")) or [None, None])[1]
            try:
                industry = industries.get(path.stem, "")
                seen = datetime.now(timezone.utc).date().isoformat()
                incoming = strict.snapshot(doc)
                report, changed = review(doc, industry, cik, archive, mops, seen, sic, formats.get(path.stem))
                if doc["market"] == "US":
                    if doc.get("grossProfitNotApplicable"):
                        for block in (doc, *(doc.get("earlier") or ())):
                            if not isinstance(block, dict):
                                continue
                            for kind in ("annual", "quarterly"):
                                if (block.get(kind) or {}).pop("grossInput", None) is not None:
                                    changed = True
                    else:
                        # The review above has settled what it can prove and blanked what it cannot. This one adds
                        # the same-filing identities it does not know, and never takes one of its answers back.
                        more, again = strict.review(doc, cik, archive, seen,
                                                    (prior or {}).get(path.stem), prior is not None, incoming=incoming)
                        report, changed = report + more, changed or again
                    if (doc.get("quality") or {}).get("duplicatePeriodReview"):
                        # That gate ran earlier today. Remove only observations whose old
                        # value the final review just changed, not unresolved peer cells.
                        from review_duplicate_periods import unresolved
                        changed = unresolved(doc, []) or changed
                more, touched = bridge.apply(doc, cik, archive, mops, seen, official_mops)
                report, changed = report + more, changed or touched
                if doc["market"] == "US" and prior is not None:
                    strict.assert_publishable(doc, prior.get(path.stem))
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
                # Publication waits for this step: one unusual file keeps its figures, the other companies go on.
                if prior is not None and doc.get("market") == "US":
                    # Tonight's figures of this company are not published unchecked, and the other companies do not
                    # wait for it: its file goes back to the published version.
                    published = published_version(path)
                    if published is None:
                        path.unlink()
                    else:
                        write_bytes(path, published)
                    print(f"::warning::{path.stem}: gross profit not reviewed ({type(error).__name__}: {error}); "
                          f"{'new file left out' if published is None else 'published version kept'}")
                    continue
                print(f"::warning::{path.stem}: gross profit not reviewed ({type(error).__name__}); file kept")
                continue
            rows.extend(report)
            changes += changed
            if changed and args.apply:
                write_atomic(str(path), doc)
    finally:
        if archive:
            archive.members.close()
    if args.csv and rows:
        with args.csv.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(f"Gross-profit review: {changes} files; {dict(Counter(r['category'] for r in rows))}")


if __name__ == "__main__":
    main()
