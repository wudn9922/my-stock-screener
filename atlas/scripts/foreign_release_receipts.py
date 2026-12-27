"""Older quarters of foreign companies already read from their own announcements (6-K).

One pass over every incomplete year of the 538 quarterly reporters (2026-12-27) with fill_foreign_release_quarters, which
would have needed weeks for it. foreign_release_receipts.json keeps the four quarters of each proven year, with what proved
them, and why the other years could not be proven, so that the scheduled step spends its requests on new years.

An answer holds only while the stored annual figures it was proven with are the same (the mark "of"): after a restatement,
or a change of the rules, the step reads the announcements itself.
"""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache
def book():
    return json.loads(Path(__file__).with_name("foreign_release_receipts.json").read_text(encoding="utf-8"))


def proven(symbol, mark_of):
    """{year end: (proof, [(quarter end, revenue, net income, printed)])} as foreign_release_quarters.quarters returns it."""
    return {end: (proof, [tuple(quarter) for quarter in quarters])
            for end, (of, proof, quarters) in book()["filled"].get(symbol, {}).items() if mark_of(end) == of}


def refused(symbol, end, mark):
    """The ledger entry of a year this pass asked for in vain, or None."""
    why, of = book()["refused"].get(symbol, {}).get(end) or (None, None)
    return {"on": book()["checkedOn"], "why": why, "of": of} if why and of == mark else None
