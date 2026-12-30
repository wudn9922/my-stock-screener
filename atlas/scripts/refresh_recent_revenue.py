"""Offline inventory and fill of the latest four domestic-US quarterly revenue cells.

Reads only SEC inputs that the financials job already has. --inventory-only
requires no SEC dataset; --audit writes optional per-quarter decisions locally.
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from zipfile import BadZipFile

from build_valuation_us import write_atomic
from recent_quarter_revenue import PENDING, REASON_CODES, apply as fill, prior_sales, targets
from recent_tw_insurance import load_receipts
from recent_revenue_faces import read_store
from sec_legacy_total_sales import cell
from refresh_sec_eps_gaps import eligible
from sec_client import FactsArchive, parse_ticker_map

ROOT = Path(__file__).resolve().parents[2]


def inventory(directory):
    """Only keep paths/indices, not financial histories, in memory."""
    result = []
    for path in sorted(directory.glob("*.json")):
        if path.stem == "index" or path.stem.endswith((".TW", ".TWO")):
            continue
        doc = json.loads(path.read_bytes())
        if doc.get("symbol") != path.stem or doc.get("market") != "US":
            continue
        indices = targets(doc)
        if indices:
            result.append((prior_sales(doc), path, len(indices), eligible(doc, path.stem)))
    return sorted(result, key=lambda it: (not it[0], it[1].stem))


def run(directory, bulk=None, mapping=None, *, apply=False, audit=None, statement_faces=None):
    candidates = inventory(directory)
    receipts = load_receipts()["usa"]
    stats = {"beforeCompanies": len(candidates), "priorSalesCompanies": sum(prior for prior, _, _, _ in candidates),
             "beforeQuarters": sum(n for _, _, n, _ in candidates),
             "eligibleDomesticUSDCompanies": sum(ok for _, _, _, ok in candidates),
             "eligibleDomesticUSDBlankQuarters": sum(n for _, _, n, ok in candidates if ok),
             "eligibleDomesticUSDPriorSales": sum(prior and ok for prior, _, _, ok in candidates)}
    if bulk is None or mapping is None:
        return stats
    faces = read_store(statement_faces)
    methods, reasons = Counter(), Counter()
    touched, filled, remaining, eligible_remaining = 0, 0, 0, 0
    ledger = {}
    for priority, path, total, ok in candidates:
        if not ok:
            reasons["外國申報、非美元或股數口徑待查；不套本國公司規則"] += total
            remaining += 1
            continue
        doc = json.loads(path.read_bytes())
        cik = mapping.get(path.stem)
        facts = bulk.company_facts(cik) if cik else None
        reviewed = [*receipts.get(path.stem, ()), *faces.get(str(int(cik)), ())] if cik else []
        changed, decisions = fill(doc, cik, facts, reviewed)
        if not decisions:
            reasons["來源未核實或資料受保護"] += len(targets(doc))
        for end, proof, why in decisions:
            if proof:
                methods[proof["method"]] += 1
                filled += 1
            else:
                reasons[why] += 1
            if audit is not None:
                print(json.dumps({"symbol": path.stem, "priorSales": priority, "end": end,
                                  "proof": proof, "held": why}, ensure_ascii=False), file=audit)
        residual = targets(doc)
        if residual:
            remaining += 1
            eligible_remaining += 1
            q = doc["quarterly"]
            pending = q.get(PENDING) or []
            group = {q["end"][i]: REASON_CODES[pending[i]] for i in residual
                     if i < len(pending) and pending[i] in REASON_CODES}
            if group:
                ledger[path.stem] = group
        if changed:
            touched += 1
            if apply:
                write_atomic(str(path), doc)
    index_path = directory / "index.json"
    if apply and index_path.is_file():
        index = json.loads(index_path.read_bytes())
        if isinstance(index, dict) and ledger != index.get("recentRevenueGaps", {}):
            index["recentRevenueGaps"] = ledger
            write_atomic(str(index_path), index)
    return {**stats, "remainingCompanies": remaining, "remainingQuarters": stats["beforeQuarters"]-filled,
            "remainingEligibleDomesticUSDCompanies": eligible_remaining,
            "remainingEligibleDomesticUSDQuarters": stats["eligibleDomesticUSDBlankQuarters"]-filled,
            "filledQuarters": filled, "changedFilesIncludingGapReasons": touched,
            "methods": dict(methods), "heldReasons": dict(reasons)}


def taiwan_q4_inventory(directory, evidence, year):
    """Return each missing Q4 income statement, retaining filing status separate from listing status."""
    season = f"{year}Q4"
    end = f"{year}-12-31"
    result = {}
    for path in sorted(directory.glob("*.T*")):
        if path.suffix != ".json" or not path.stem.endswith((".TW", ".TWO")):
            continue
        doc = json.loads(path.read_bytes())
        if doc.get("market") != "TW":
            continue
        q = doc.get("quarterly") or {}
        ends = q.get("end") or []
        # No history touching or spanning the investigated quarter: not a known gap.
        if not ends or end < min(ends) or end > max(ends):
            continue
        code = path.stem.split(".")[0]
        values = q.get("values") or {}
        i = ends.index(end) if end in ends else None
        if i is not None and any(cell(values, f, i) is not None for f in ("revenue", "netIncome", "epsBasic", "epsDiluted")):
            continue
        annual = evidence.filed(code, season)
        nine = evidence.filed(code, f"{year}Q3")
        if annual is True and nine is False:
            reason = "有年報、完整名冊無前九月；不能用全年減上半年"
        elif annual is True and nine is True:
            reason = "有年報及前九月：待核對同一範圍與版本，不推算 EPS"
        elif annual is False:
            reason = "上市、上櫃及興櫃該年最終名冊均無此公司；不推定公司未公告其他文件"
        else:
            reason = "公告名冊未涵蓋；未確認，不判定未申報"
        result[code] = reason
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, default=os.environ.get("SEC_FACTS_ARCHIVE"))
    p.add_argument("--tickers", type=Path, default=os.environ.get("ATLAS_GROSS_TICKER_FILE"))
    p.add_argument("--dir", type=Path, default=ROOT/"docs/report/financials")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--inventory-only", action="store_true")
    p.add_argument("--taiwan-q4", type=int, help="offline whole-market Taiwan Q4 statement-gap inventory")
    p.add_argument("--audit", type=Path)
    p.add_argument("--class-store", type=Path, default=ROOT/".cache/us-class-eps.json",
                   help="same existing SEC class EPS store; custom income-statement totals if already available")
    args = p.parse_args()
    if args.taiwan_q4:
        from datetime import date
        from tw_statement_gaps import Evidence
        file = args.dir.parent / "fundamentals/tw.json"
        evidence = Evidence(json.loads(file.read_bytes()), {}, {"fetch": {}}, date.today())
        print(json.dumps(taiwan_q4_inventory(args.dir, evidence, args.taiwan_q4), ensure_ascii=False))
        return
    if args.inventory_only:
        print(json.dumps(run(args.dir), ensure_ascii=False))
        return
    if not all(f and f.is_file() for f in (args.archive, args.tickers)):
        print("本輪沒有完整 SEC 離線原檔及代號表；保留舊值，不補抓。")
        return
    out = None
    bulk = None
    try:
        bulk = FactsArchive(args.archive)
        mapping = parse_ticker_map(json.loads(args.tickers.read_bytes()))
        out = args.audit.open("w", encoding="utf-8") if args.audit else None
        try:
            faces = json.loads(args.class_store.read_bytes()) if args.class_store.is_file() else {}
        except (OSError, ValueError):
            faces = {}  # Optional face cache unavailable; keep ordinary validated companyfacts path.
        print(json.dumps(run(args.dir, bulk, mapping, apply=args.apply, audit=out, statement_faces=faces),
                         ensure_ascii=False))
    except BadZipFile:
        print("SEC 離線原檔不可讀，本次未核實的缺值維持空白。")
    finally:
        if out:
            out.close()
        if bulk is not None:
            bulk.members.close()


if __name__ == "__main__":
    main()
