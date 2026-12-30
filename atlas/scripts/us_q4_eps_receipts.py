"""Fourth-quarter EPS already read by hand from the companies' own releases.

One pass over every empty (and doubtful) fourth quarter of 2011-2026 (2026-12-27) with fill_us_q4_eps, which would have
needed weeks for it. us_q4_eps_receipts.json keeps its answers: the values with the release they were read from, and why
the others could not be proven, so that the scheduled step spends its requests on new quarters.

An answer holds only while the stored figures it was compared with are the same (the mark "of"): after a restatement, a
split or a change of the rules the step asks the release itself.
"""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache
def book():
    return json.loads(Path(__file__).with_name("us_q4_eps_receipts.json").read_text(encoding="utf-8"))


def filled(symbol, end, mark):
    """What the release of a quarter said, as answer() of fill_us_q4_eps returns it, or None."""
    row = book()["filled"].get(symbol, {}).get(end)
    return row["found"] if row and row["of"] == mark else None


def refused(symbol, end, mark):
    """The ledger entry of a quarter this pass asked for in vain, or None."""
    why, of = book()["refused"].get(symbol, {}).get(end) or (None, None)
    return {"on": book()["checkedOn"], "why": why, "of": of} if why and of == mark else None
