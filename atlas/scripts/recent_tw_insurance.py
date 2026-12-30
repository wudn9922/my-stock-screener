"""Read only the actual insurer's IFRS 17 insurance revenue, never its service result.

Original amounts/NI in the reviewed receipts are transcribed from the issuer's
same-period income statement. Amounts remain TWD; do not use the restated
comparative as a replacement for an older standard.
"""

import json
from pathlib import Path

from sec_legacy_total_sales import cell, number
from tw_annual_reconciliation import REPORT

INSURERS = {"2816", "2832", "2850", "2851", "2852"}
# Insurance revenue is another measure than the premium-based income of earlier
# years, so readers must not compare or chain the two (yearBasis.revenueScope).
SCOPE = "ifrs17-insurance"
RECEIPTS = Path(__file__).with_name("recent_revenue_receipts.json")


def load_receipts():
    return json.loads(RECEIPTS.read_text(encoding="utf-8"))


def mark_basis(quarterly):
    """Mark every quarter whose revenue is the documented 41101 amount, also ones filled by an earlier run."""
    ends = quarterly.get("end") or []
    proofs = quarterly.get("insuranceRevenueProof") or []
    old = quarterly.get("yearBasis")
    marks = [dict(m) if m else None for m in old] if isinstance(old, list) and len(old) == len(ends) else [None]*len(ends)
    for i, proof in enumerate(proofs[:len(ends)]):
        if (isinstance(proof, dict) and proof.get("basis") == "IFRS17" and proof.get("end") == ends[i]
                and proof.get("value") == cell(quarterly.get("values", {}), "revenue", i)):
            marks[i] = {**(marks[i] or {}), "revenueScope": SCOPE}
        elif (marks[i] or {}).get("revenueScope") == SCOPE:
            del marks[i]["revenueScope"]
            marks[i] = marks[i] or None
    if not any(marks):
        quarterly.pop("yearBasis", None)
        return old is not None
    quarterly["yearBasis"] = marks
    return marks != old


def fill(documents, read, today, receipts):
    held = {}
    touched = set()
    candidates = []
    for code in sorted(INSURERS & documents.keys()):
        _symbol, doc = documents[code]
        if doc.get("market") != "TW" or doc.get("currency") != "TWD":
            continue
        q = doc.get("quarterly") or {}
        n = len(q.get("end") or [])
        for i in sorted(range(n), key=q["end"].__getitem__)[-4:]:
            end = q["end"][i]
            if end < "2026-01-01" or end[5:] not in {"03-31", "06-30", "09-30", "12-31"}:
                continue
            if cell(q.get("values", {}), "revenue", i) is not None:
                continue
            if not number(cell(q.get("values", {}), "netIncome", i)):
                continue
            candidates.append((code, end, doc, q, i))
    # With a shared four-request budget rotate *unverified* candidates, so that
    # a permanently unavailable company or restated quarter cannot starve peers.
    if candidates:
        start = today.toordinal() % len(candidates)
        candidates = candidates[start:] + candidates[:start]
    for code, end, doc, q, i in candidates:
        year, quarter = int(end[:4]), int(end[5:7]) // 3
        key = f"{year}Q{quarter}"
        roc = year - 1911
        income = cell(q["values"], "netIncome", i)
        matches = [p for p in receipts.get(code, ()) if p["end"] == end and p["netIncome"] == income
                   and p["operatingIncome"] == cell(q["values"], "operatingIncome", i)]
        if not matches and read:
            try:
                periods = read(code, year, quarter, detailed="insurance")
                # MOPS can print either the quarter name or its exact start/end;
                # H1/9mo/FY and the prior-year comparative can never match.
                first = 3 * quarter - 2
                exact = f"{roc}年{first:02d}月01日至{roc}年{end[5:7]}月{end[8:]}日"
                labels = [label for label in (f"{roc}年第{quarter}季", exact) if label in periods]
                record, = [periods[label] for label in labels]
                label, = labels
                op = cell(q["values"], "operatingIncome", i)
                if (number(record["insuranceRevenue"]) and record["netIncome"] == income
                        and (op is None or record.get("operatingIncome") == op)):
                    matches = [{"end": end, "netIncome": income, "value": record["insuranceRevenue"],
                                "url": REPORT.replace("ajax_", ""), "reportId": record["reportId"],
                                "company": code, "rocYear": roc, "season": quarter, "column": label}]
            except (ValueError, KeyError, OSError):
                pass  # Explicit missing proof, not zero. No independent request/retry.
        refused = {r.get("old") for r in (doc.get("quality") or {}).get("revisions", [])
                   if r.get("period") == "quarterly" and r.get("end") == end and r.get("field") == "revenue"}
        amounts = {p["value"] for p in matches}
        if len(amounts) != 1 or amounts & refused:
            held[code, key, "revenue"] = "insurance-filing-unverified"
            continue
        n = len(q["end"])
        p = matches[0]
        q["values"].setdefault("revenue", [None]*n)[i] = p["value"]
        q.setdefault("fieldSrc", [None]*n)[i] = {**(cell(q, "fieldSrc", i) or {}), "revenue": "mops"}
        q.setdefault("insuranceRevenueProof", [None]*n)[i] = {**p, "line": "41101 保險收入",
                                                              "basis": "IFRS17", "currency": "TWD"}
        touched.add(code)
    for code in INSURERS & documents.keys():
        if mark_basis(documents[code][1].get("quarterly") or {}):
            touched.add(code)
    return touched, held
