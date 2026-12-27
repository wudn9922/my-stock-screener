"""Old quarters already looked up by hand in the original SEC documents.

One pass over every hole of 2011-2026 (2026-12-27) asked for the filings the scheduled lane would
need months for. filed_quarter_receipts.json keeps what that pass proved, one row per quarter with the
document it was read from, and the holes for which the filings prove nothing, so that the scheduled
lane spends its requests on new holes only. A receipt fills a hole; it never changes a stored cell.

method "printed-quarter": the company prints the fourth quarter itself, in the 10-K's quarterly table
or in its results release. Accepted only when the printed amount equals the original 10-K's year minus
the original 10-Q's nine months (or minus the three stored quarters) on the stored concept.
"""

import json
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import build_financials as fin
import filed_quarter_queue as queue
import filed_quarter_recovery as recovery
import filed_quarter_sources as src
from sec_history_heal import insert_row


@lru_cache
def ledger():
    return json.loads(Path(__file__).with_name("filed_quarter_receipts.json").read_text())


def by_symbol(rows):
    out = {}
    for row in rows:
        out.setdefault(row["symbol"], []).append(row)
    return out


def eps_basis(document, day):
    """[end, diluted EPS] of the two stored quarters around a day: another split basis changes them."""
    series = document["quarterly"]
    ends, column = series["end"], (series.get("values") or {}).get("epsDiluted") or []
    before = [i for i, end in enumerate(ends) if end < day][-1:]
    after = [i for i, end in enumerate(ends) if end > day][:1]
    return [[ends[i], column[i] if i < len(column) else None] for i in before + after]


def apply(document, rows, cik):
    """Insert the proven quarters whose hole is still open → their ends."""
    filled = []
    for row in sorted(rows, key=lambda r: r["end"]):
        if row["receipt"]["cik"] != int(cik):
            continue            # the ticker belongs to another company now
        hole = next(((a, b) for a, b in recovery.holes(document) if a[1] < row["end"] < b[1]), None)
        if hole is None or (row["fy"], row["fq"]) not in recovery.labels(*hole):
            continue
        if min(src.days(hole[0][1], row["end"]), src.days(row["end"], hole[1][1])) < recovery.MIN_Q:
            continue
        values = {name: value for name, value in row["values"].items()
                  if not fin.refuted(document, "quarterly", row["end"], name, value)}
        if row.get("epsBasis") != eps_basis(document, row["end"]):
            values = {name: value for name, value in values.items() if name not in fin.PER_SHARE_FIELDS}
        if not {"revenue", "netIncome"} & values.keys():
            continue
        insert_row(document, "quarterly", {"end": row["end"], "values": values,
                                           "extra": {recovery.RECEIPT: row["receipt"]}},
                   {"fy": row["fy"], "fq": row["fq"]})
        filled.append(row["end"])
    return filled


def close_gaps(entry, document):
    """The published gap list no longer names a hole that a receipt closed."""
    if not isinstance(entry, dict):
        return
    still = {queue.interval(a, b) for a, b in recovery.holes(document)}
    groups = {code: [t for t in targets if not (t.startswith("q:") and "/" in t) or t in still]
              for code, targets in (entry.get("gaps") or {}).items()}
    entry["gaps"] = {code: targets for code, targets in groups.items() if targets}


def already_checked(rechecks, token, signature, today):
    """A hole this pass asked for in vain waits its turn like the ones the scheduled lane checked itself."""
    book = ledger()
    reason = book["checked"].get(token)
    until = src.day(book["checkedOn"]) + timedelta(days=queue.HISTORICAL_RECHECK_DAYS)
    if reason and token not in rechecks and today < until:
        rechecks[token] = [signature, until.isoformat(), reason]
