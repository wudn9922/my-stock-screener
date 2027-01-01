"""Read-only foreign EPS replay. Never fetch or write report data. See --help for offline inputs."""
import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import date
import json
from itertools import zip_longest
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build_growth
import build_valuation_us as valuation
import foreign_filed_eps as eps
from foreign_annual_eps_gaps import RULE as ANNUAL_GAP_RULE
from foreign_eps_receipts import CONTRACTS


def read(path, default=None):
    return json.loads(path.read_text()) if path and path.is_file() else default


def annual_pe(value, price):
    return None if not value or value <= 0 or not price or price <= 0 else round(price / value, 4)


def run(report, day, archive=None, covers=None, valuation_file=None, universe_file=None, fx=None):
    tickers = read(report / "fundamentals/us-market-progress.json")["tickerMap"]
    store = (read(covers, {}) or {}).get("issuers", {})
    quotes, valuations = {}, (read(valuation_file, {}) or {}).get("items", {})
    market = read(universe_file, {}) or {}
    for row in market.get("markets", {}).get("US", {}).get("rows", []):
        q = dict(zip(market["fields"], row, strict=False))
        quotes[q["symbol"]] = {"priceDate": q.get("asOf"), "price": q.get("close")}
    totals, reasons, entries, effects = Counter(), Counter(), [], []
    for file in sorted((report / "financials").glob("*.json")):
        d = read(file)
        if d.get("market") != "US" or not d.get("foreignReporter"):
            continue
        key = d["symbol"]
        cik = tickers.get(key)
        totals["issuers"] += 1
        cols = d.get("annual", {}).get("values", {}).get("epsDiluted") or [None]*len(d["annual"]["end"])
        missing = sum(v is None for v in cols)
        totals["annualMissingBefore"] += missing
        if not any(x is not None for x in cols) and cols:
            totals["allAnnualDilutedBlankBefore"] += 1
        facts = None
        if archive and cik:
            try:
                facts = json.loads(archive.read(f"CIK{int(cik):010d}.json"))
            except KeyError:
                pass
        seen = store.get(str(int(cik)), {}).get("foreignEps", {}) if cik else {}
        terms = {acc: recs[key] for acc, recs in seen.items() if key in recs}
        annual_holds = {}
        updated, why = eps.review(d, facts, cik or "", terms, day, annual_holds=annual_holds)
        after = updated or d
        again, _ = eps.review(after, facts, cik or "", terms, day)
        if again:
            raise AssertionError("second pass changed " + key)
        contracts = CONTRACTS.get(key)
        src = eps.url(cik, contracts.accession, contracts.exhibit) if contracts and cik else None
        old = d.get("adrRatio", {})
        new = after.get("adrRatio", {})
        changes = [r for r in after.get("quality", {}).get("revisions", ()) if r.get("kind") == eps.KIND
                   and r not in d.get("quality", {}).get("revisions", ())]
        gap_only = [r for r in changes if (r.get("filedEps") or {}).get("rule") == ANNUAL_GAP_RULE]
        totals["annualGapRuleFilled"] += len(gap_only)
        totals["annualGapRuleIssuers"] += int(bool(gap_only))
        if changes:
            totals["correctedIssuers"] += 1
            totals["correctedCells"] += len(changes)
        totals["metadataOrCellChanges"] += int(bool(updated))
        totals["newEpsFilled"] += sum(r["old"] is None and r["field"] in eps.NAMES for r in changes)
        after_col = after["annual"]["values"].get("epsDiluted") or [None]*len(after["annual"]["end"])
        totals["annualMissingAfter"] += sum(v is None for v in after_col)
        if not any(v is not None for v in after_col) and after_col:
            totals["allAnnualDilutedBlankAfter"] += 1
        reasons.update(why.keys())
        entries.append({"symbol": key, "ratioBefore": old.get("epsFactor"), "ratioAfter": new.get("epsFactor"),
                        "proof": src or next((eps.original(cik, k) for k in terms), None),
                        "held": dict(why), "annualEpsHoldsByEnd": annual_holds, "annualEpsBlankBefore": missing,
                        "annualEpsBlankAfter": sum(v is None for v in after_col), "changes": changes})
        original, quote = valuations.get(key, {}), quotes.get(key, {})
        decision = valuation.foreign_filed_annual(after, original, quote, {"USD": 1., **(fx or {})})
        if updated or decision and decision.get("epsAnnual") != original.get("epsAnnual"):
            b, a = [build_growth.build_row(key, doc, date.fromisoformat(day)) for doc in (d, after)]
            growth = {freq: [(i, x, y) for i, (x, y) in enumerate(zip_longest((b or [None]*8)[index] or (),
                        (a or [None]*8)[index] or ())) if x != y]
                      for freq, index in (("quarter", 5), ("annual", 7))}
            old_eps = original.get("epsAnnual")
            new_eps = decision.get("epsAnnual") if decision else old_eps
            effects.append({"symbol": key, "annualPeBefore": annual_pe(old_eps, quote.get("price")),
                            "annualPeAfter": annual_pe(new_eps, quote.get("price")),
                            "oldEpsUsd": old_eps, "newEpsUsd": new_eps, "decision": decision, "growth": growth,
                            "oldGrowthEnd": (b or [None]*5)[3:5], "newGrowthEnd": (a or [None]*5)[3:5]})
    return {"date": day, "archiveUsed": bool(archive), "totals": dict(totals), "heldIssuers": dict(reasons),
            "secondPassChanges": 0, "issuers": entries, "impacts": effects}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, default=ROOT / "docs/report")
    p.add_argument("--as-of", required=True, type=date.fromisoformat)
    p.add_argument("--archive", type=Path, help="Existing SEC_FACTS_ARCHIVE standard companyfacts.zip (no download)")
    p.add_argument("--covers", type=Path, default=ROOT / ".cache/us-cap-covers.json",
                   help="Existing SEC cover receipts (optional; never fetched)")
    p.add_argument("--valuation", type=Path)
    p.add_argument("--universe", type=Path)
    p.add_argument("--fx", type=Path, help="Optional observation, units of reporting currency per USD.")
    a = p.parse_args()
    with zipfile.ZipFile(a.archive) if a.archive else nullcontext() as archive:
        print(json.dumps(run(a.report, a.as_of.isoformat(), archive, a.covers, a.valuation, a.universe,
                             read(a.fx)), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
