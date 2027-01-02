"""Dry-run the foreign annual EPS proof against a statement-pack. Never downloads or publishes."""
import argparse
import csv
import gzip
import json
import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import annual_eps_components as parts
import build_valuation_us as valuation
from foreign_annual_eps_gaps import at, cells, gap_fill, valid_date
from foreign_filed_eps import TAGS, review, review_originals

ROOT = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(path.read_text()) if path and path.is_file() else {}


def issuers(path):
    with gzip.open(path, "rt") as f:
        for line in f:
            r = json.loads(line)
            raw = {"cik": int(r["cik"]), "facts": {}}
            for std, concepts in r["facts"].items():
                raw["facts"][std] = {c: {"units": {unit: [dict(zip(
                    ("start", "end", "val", "accn", "form", "filed", "fy", "fp"), row, strict=True)) for row in rows]
                    for unit, rows in units.items()}} for c, units in concepts.items()}
            yield r["symbol"], raw


def published(doc, path, record, quote, rates):
    if not record or not quote or not quote.get("price"):
        return None
    (path / (doc["symbol"].replace(".", "-") + ".json")).write_text(json.dumps(doc))
    items = {doc["symbol"]: dict(record)}
    valuation.apply_newer_annuals(items, {doc["symbol"]: quote}, str(path), rates)
    eps = items[doc["symbol"]].get("epsAnnual")
    return round(quote["price"] / eps, 4) if eps and eps > 0 else None


def held_columns(facts, doc, day):
    """Auditable examples of *why* a claim was held, not evidence to override a failed check."""
    by_end = defaultdict(list)
    groups = cells(facts["facts"],doc["currency"],valid_date(day),TAGS)
    for (acc, form, std, filed, start, end), v in sorted(groups.items(),key=lambda kv:kv[0][3],reverse=True):
        if len(by_end[end]) >= 3:
            continue
        proof = {"accn":acc, "form":form,"standard":std,"filed":filed,"currency":doc["currency"],"start":start,
                 "url":f"https://www.sec.gov/Archives/edgar/data/{facts['cik']}/{acc.replace('-','')}/{acc}-index.htm",
                 "reported":{k:sorted(v[k]) for k in ("epsDiluted","joint","basic") if v.get(k)},
                 "numerators":{k:sorted(v[k]) for k in ("total","income","commonBasic","commonDiluted") if v.get(k)},
                 "weighted":{k:sorted(v[k]) for k in ("basicShares","dilutedShares",*parts.BOTH_SHARES) if v.get(k)}}
        n, sh = parts.one(v,"commonDiluted"), parts.one(v,"dilutedShares")
        if n is None:
            n = parts.one(v,"commonBasic")
        if n is not None and sh and sh>0:
            proof["commonPerWeightedDiluted"] = n/sh
        proof["evidenceFlags"] = []
        if v.get("total") and v.get("income") and v["total"] != v["income"]:
            proof["evidenceFlags"].append("consolidated-differs-from-owners")
        if v.get("commonBasic") and v.get("income") and v["commonBasic"] != v["income"]:
            proof["evidenceFlags"].append("common-numerator-differs-from-parent")
        if v.get("commonDiluted") and v.get("commonBasic") and v["commonDiluted"] != v["commonBasic"]:
            proof["evidenceFlags"].append("diluted-numerator-differs-from-basic")
        if any(start < d <= day for d,_ in (doc.get("split") or {}).get("events") or []):
            proof["evidenceFlags"].append("share-basis-change-in-interval")
        by_end[end].append(proof)
    return by_end


def replay(candidates, packed, docs, day, covers=None, prices=None, valuations=None, rates=None):
    by_symbol = defaultdict(dict)
    with candidates.open(newline="") as f:
        for r in csv.DictReader(f):
            by_symbol[r["symbol"]][r["fiscalEnd"]] = r["whatSecHolds"]
    ticker_map = read(docs.parent/"fundamentals/us-market-progress.json").get("tickerMap", {})
    cover_cache = read(covers).get("issuers", {})
    tape = read(prices)
    quotes = {}
    for row in tape.get("markets", {}).get("US", {}).get("rows", []):
        q = dict(zip(tape["fields"], row, strict=False))
        quotes[q["symbol"]] = {"price": q.get("close"), "priceDate": q.get("asOf")}
    vals = read(valuations).get("items", {})
    fx = {"USD": 1, **read(rates)}
    files, stream = set(), issuers(packed)
    rows, changes, impacts, second = [], [], [], 0

    def company(sym, facts, tmp):
        nonlocal second
        items = by_symbol.get(sym, {})
        if not items:
            return
        doc = read(docs / f"{sym}.json")
        reason, new, held, columns = None, None, {}, {}
        if not doc or doc.get("market") != "US" or not doc.get("foreignReporter"):
            reason = "outside-foreign-US-statements-or-no-file"
        elif not facts:
            reason = "issuer-absent-from-provided-local-facts"
        elif str(ticker_map.get(sym) or "").lstrip("0") != str(facts["cik"]).lstrip("0"):
            reason = "cik-not-independently-matched-to-stored-symbol"
        else:
            cik = str(facts["cik"])
            terms = {k: v[sym] for k, v in cover_cache.get(cik, {}).get("foreignEps", {}).items() if sym in v}
            original_doc = doc
            upstream, _ = review_originals(doc, facts, cik, terms, day)
            doc = upstream or doc  # exactly the order of the production review; unrelated pre-existing fixes are not ours
            columns = held_columns(facts,doc,day)
            new, held = gap_fill(doc, facts, cik, terms, day, TAGS)
            again, _ = review(new or doc, facts, cik, terms, day)
            second += int(bool(again))
            if again:
                raise ValueError("second pass changed: " + sym)
            if new:
                changes.extend(dict(symbol=sym, **r) for r in new["quality"]["revisions"]
                               if r not in doc.get("quality", {}).get("revisions", []))
            if prices and valuations and sym in quotes and sym in vals:
                before = published(doc, tmp, vals[sym], quotes[sym], fx)
                after = published(new or doc, tmp, vals[sym], quotes[sym], fx) if new else before
                impacts.append({"symbol": sym, "before": before, "after": after})
                if before is not None and after is None:
                    raise ValueError("existing annual PE became blank: " + sym)
        for end, clue in items.items():
            record = {"symbol": sym, "end": end, "hint": clue}
            dates = doc.get("annual", {}).get("end", [])
            if reason:
                record["reason"] = reason
            elif end not in dates:
                record["reason"] = "not-a-current-annual-period"
            else:
                i = dates.index(end)
                record["before"] = at(doc["annual"]["values"].get("epsDiluted"), i)
                record["after"] = at((new or doc)["annual"]["values"].get("epsDiluted"), i)
                if record["before"] is not None:
                    original_idx = original_doc["annual"]["end"].index(end)
                    record["reason"] = ("already-covered-by-upstream-original-review"
                                        if at(original_doc["annual"]["values"].get("epsDiluted"),original_idx) is None
                                        else "already-nonblank")
                elif record["after"] is None:
                    record["reason"] = held.get(end, "no-matching-local-filing")
                else:
                    proof = next(x for x in reversed(changes) if x["symbol"] == sym and x["end"] == end and x["field"] == "epsDiluted")
                    record["proof"] = proof.get("filedEps") or proof["estimatedEps"]
                    record["reason"] = "filled:" + record["proof"]["method"]
            if "proof" not in record and columns.get(end):
                record["filingExamples"] = columns[end]
            rows.append(record)
    protected_pe = {}
    protected_values = {}
    with TemporaryDirectory() as tmp:
        for sym, facts in stream:
            if sym in files:
                raise ValueError("duplicate company in pack: " + sym)
            files.add(sym)
            company(sym, facts, Path(tmp))
        for sym in by_symbol.keys() - files:
            company(sym, None, Path(tmp))
        for sym in ("BTI","ENB","SPOT","TD","RY"):
            doc = read(docs/f"{sym}.json")
            p = next((x for x in impacts if x["symbol"] == sym),None)
            if p is None and doc and sym in quotes and sym in vals:
                value = published(doc,Path(tmp),vals[sym],quotes[sym],fx)
                p = {"symbol":sym,"before":value,"after":value}
            protected_pe[sym] = p
            if p and p["before"] != p["after"]:
                raise ValueError("protected PE changed: "+sym)
        for sym in ["TSM", "BABA", "SHEL", "TS", "TEO", "TGS", "CP", "CNQ", "CM", "NVO", "HDB", "SMFG", "CNI"]:
            protected_values[sym] = len([r for r in changes if r["symbol"]==sym and r["old"] is not None])
            if protected_values[sym]:
                raise ValueError("nonblank protected cell changed: "+sym)
    counts = defaultdict(Counter)
    for r in rows:
        outcome = ("filled" if r["reason"].startswith("filled:") else
                   "upstream" if r["reason"].startswith("already-") else "held")
        counts[r["hint"]][outcome] += 1
    proven = [r for r in rows if "proof" in r]
    sample = random.Random(20270102).sample(sorted(proven, key=lambda r:(r["symbol"],r["end"])), min(30,len(proven)))
    holds = [r for r in rows if "proof" not in r]
    if len(sample) < 30:
        sample.extend(random.Random(20270102).sample(sorted(holds, key=lambda r:(r["symbol"],r["end"])), min(30-len(sample),len(holds))))
    ranking = sorted((r for r in impacts if r["before"] is not None or r["after"] is not None),
                     key=lambda r: (-abs((r["after"] or 0)-(r["before"] or 0)),r["symbol"]))
    return {"asOf":day, "candidates":len(rows), "companies":len(by_symbol), "byClue":dict(counts),
            "reasons":dict(Counter(r["reason"] for r in rows)), "secondPassChanges":second, "changed":changes,
            "sample30":sample, "topPe30":ranking[:30], "peChanges":[r for r in ranking if r["before"] != r["after"]],
            "peCompared":len(impacts),"protectedPe":protected_pe,"existingProtectedCellsChanged":protected_values,"allCells":rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pack",type=Path,required=True)
    p.add_argument("--financials",type=Path,default=ROOT/"docs/report/financials")
    p.add_argument("--as-of",type=date.fromisoformat,required=True)
    for key in ("covers","valuation","universe","fx"):
        p.add_argument("--"+key,type=Path)
    a = p.parse_args()
    print(json.dumps(replay(a.pack/"2-foreign-annual-eps-blank.csv", a.pack/"2-sec-facts.jsonl.gz",a.financials,
                            a.as_of.isoformat(),a.covers,a.universe,a.valuation,a.fx), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
