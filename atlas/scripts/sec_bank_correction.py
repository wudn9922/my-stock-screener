"""Bank revenue that SEC proves to be a fee line only (offline, no request).

Many banks tag no total, or tag their fees with a revenue concept: GBCI's 29 million next to 330 million of net interest
and noninterest income. Where one filing states both lines for the exact period (sec_bank_revenue), their sum shows it:

- fee-line: the tagged revenue is less than half of the sum, or it is the contract-with-customer revenue, which leaves
  interest out by definition, and clearly short of the sum.
- definition: in a bank whose series holds more such lines than such sums, the sum is the revenue of every period, so that no growth
  compares two definitions; a tagged total that is something else (gross of interest expense) gives way to it.
- unproven: a revenue of such a series without both lines goes too, for the same reason.

judge() decides for the extraction (sec_parse), so no later run adds such a period, and for the stored file
(repair_document): the sum takes the place of the old value, or the cell stays empty where sec_bank_revenue.fits says
that its neighbours have another definition. Every old value stays in quality.revisions.
"""
from copy import deepcopy

import build_financials as fin
import sec_bank_revenue as bank

FEES = {"RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax"}
FEE_SHARE = 0.9             # contract revenue nearer to the sum than this is the total under another tag
FEWEST = 0.25               # one stray line among other totals does not redefine them (PEBK)
KIND = "bank-revenue"
KINDS = ("annual", "quarterly")


def fee_line(value, total, tags):
    return total is not None and total > 0 and (value < total / 2 or bool(tags) and FEES.issuperset(tags) and value < FEE_SHARE * total)


def judge(cells):
    """
    {key: (tagged revenue, sum of the two lines or None, its concepts)} → {key: why it is not the bank's revenue}.
    """
    lines = {key: "fee-line" for key, cell in cells.items() if fee_line(*cell)}
    agree = [key for key, (value, total, _) in cells.items()
             if total is not None and fin.relative_change(value, total) <= fin.RESTATE_TOLERANCE]
    if not lines or len(agree) > len(lines) or len(lines) < FEWEST * len(cells):
        return lines
    return {**{key: "unproven" if total is None else "definition" for key, (_, total, _) in cells.items() if key not in agree},
            **lines}


def strip(sections, concepts, sums):
    """Take such revenue out of an extraction, in place → {(kind, end): (value, concepts)}."""
    cells = {(kind, row["end"]): (row["values"]["revenue"], sums[kind].get(row["end"]), concepts[kind, row["end"]].get("revenue"))
             for kind in KINDS for row in sections[kind] if row["values"].get("revenue") is not None}
    wrong = judge(cells)
    for kind in KINDS:
        for row in sections[kind]:
            if (kind, row["end"]) in wrong:
                del row["values"]["revenue"]
                concepts[kind, row["end"]].pop("revenue", None)
    return {key: (cells[key][0], cells[key][2]) for key in wrong}


def repair_document(document, parsed, seen):
    """→ the stored file with the bank's whole revenue instead of a fee line, or None. parsed: sec_parse.extract_periods."""
    sums = parsed.bank_revenue
    if not any(sums.values()):
        return None
    stored = fin.read_sections(document)
    sections = {kind: stored[kind] for kind in KINDS}
    cells, rows = {}, {}
    for kind in KINDS:
        for i, row in enumerate(sections[kind]):
            value, end = row["values"].get("revenue"), row["extra"].get("secEnd") or row["end"]
            if value is None or bank.computed(row):
                continue
            taken = parsed.bank_lines.get((kind, end))
            tags = taken[1] if taken and taken[0] == value else None
            cells[kind, i], rows[kind, i] = (value, sums[kind].get(end), tags), row
    wrong = judge(cells)
    if not wrong:
        return None
    for key in wrong:
        value, total, _ = cells[key]
        if total is not None and total > 0:
            rows[key]["values"]["revenue"], rows[key]["extra"][bank.COLUMN] = total, bank.CONCEPT
        else:
            del rows[key]["values"]["revenue"]
    ours = {id(rows[key]) for key in wrong}
    before = [row for kind in KINDS for row in sections[kind] if bank.computed(row) and id(row) not in ours]
    bank.settle(sections, sums, fin.MISMATCH_TOLERANCE)     # a neighbour a few percent off is another version, not definition
    if any(not bank.computed(row) for row in before):       # filled earlier, on evidence of their own
        return None
    result = deepcopy(document)
    for kind in KINDS:
        series, count = result[kind], len(sections[kind])
        filed = {row["end"]: row for row in getattr(parsed, kind)}
        for (_, i), why in sorted((key, why) for key, why in wrong.items() if key[0] == kind):
            row, (value, *_) = rows[kind, i], cells[kind, i]
            new = row["values"].get("revenue")
            i = series["end"].index(row["end"])
            series["values"]["revenue"][i] = new
            if new is not None:
                series.setdefault(bank.COLUMN, [None] * count)[i] = bank.CONCEPT
                if kind == "quarterly" and (filed.get(row["extra"].get("secEnd") or row["end"]) or row)["extra"].get("derived"):
                    series.setdefault("derived", [None] * count)[i] = 1
                if row["src"] != "sec":
                    series.setdefault("fieldSrc", [None] * count)[i] = {**(row["extra"].get("fieldSrc") or {}), "revenue": "sec"}
            result.setdefault("quality", {}).setdefault("revisions", []).append(
                {"kind": KIND, "period": kind, "end": row["end"], "field": "revenue", "old": value, "new": new,
                 "seen": seen, "why": why})
    known = result.setdefault("secConcepts", {})
    gone = {tag for value, tags in parsed.bank_lines.values() for tag in tags or ()}
    left = any(row["values"].get("revenue") is not None and not bank.computed(row) for kind in KINDS for row in sections[kind])
    known["revenue"] = sorted({*(tag for tag in known.get("revenue") or () if left or tag not in gone), bank.CONCEPT})
    return result
