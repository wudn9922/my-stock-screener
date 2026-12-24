"""Losses per share filed as positive numbers (offline, no request).

Some filers tag a loss per share without its minus sign (TMC 2025: +0.83 next to a net loss of 319 million), which turns
a loss into earnings and gives the stock a P/E. Only a proven case changes: net income is a loss, EPS equals that loss ÷
diluted shares in size, and pretax income is not a profit. Any other opposite sign (minority interest, preferred
dividends, no share count) stays as filed and stays listed by financial_basis_review.py.
"""
from copy import deepcopy
from datetime import date, timedelta

FIELDS = ("epsDiluted", "epsBasic")
SAME_SIZE = 0.03            # the per-share rule used elsewhere (refresh_sec_eps_gaps.FILL_TOLERANCE)
ROUNDING = 0.0051
SAME_END_DAYS = 10


def filed_without_sign(values):
    """The EPS fields that hold the size of this period's loss per share as a positive number."""
    income, shares, pretax = (values.get(name) for name in ("netIncome", "dilutedShares", "pretaxIncome"))
    if income is None or income >= 0 or not shares or shares <= 0 or (pretax or 0) > 0:
        return []
    loss = -income / shares
    return [name for name in FIELDS
            if (values.get(name) or 0) > 0 and abs(values[name] - loss) <= max(ROUNDING, SAME_SIZE * loss)]


def correct_loss_signs(annual, quarterly):
    """
    Put the minus sign back, in place, and compute the fourth quarters derived from such values again
    (annual − Q1..Q3). Periods are dicts with end, values and derived. → [(period, field, old value)]
    """
    changed = []

    def put(period, name, value):
        changed.append((period, name, period["values"][name]))
        period["values"][name] = value

    for period in (*annual, *quarterly):
        for name in filed_without_sign(period["values"]):
            put(period, name, -period["values"][name])
    touched = {(id(period), name) for period, name, _ in changed}
    days = {id(period): date.fromisoformat(period["end"]) for period in (*annual, *quarterly)}
    for year in annual:
        end = days[id(year)]
        fourth = next((q for q in quarterly if abs((days[id(q)] - end).days) <= SAME_END_DAYS), None)
        before = [q for q in quarterly if timedelta(60) < end - days[id(q)] < timedelta(300)]
        if fourth is None or not fourth.get("derived") or len(before) != 3:
            continue
        income = fourth["values"].get("netIncome")
        for name in FIELDS:
            old, parts = fourth["values"].get(name), [p["values"].get(name) for p in (year, *before)]
            if old is None or None in parts or (id(fourth), name) in touched \
                    or not any((id(p), name) in touched for p in (year, *before)) \
                    or any(value > 0 > (p["values"].get("netIncome") or 0) for p, value in zip((year, *before), parts, strict=True)):
                continue        # confirmed by its own share count, or a piece whose sign is still unproven
            new = round(parts[0] - sum(parts[1:]), 4) + 0.0
            if new != old and income and (new < 0) == (income < 0):
                put(fourth, name, new)
    return changed


def repair_document(document, seen):
    """→ the stored US file with the proven signs, or None. The old values stay in quality.revisions (the list is
    capped, so basic EPS is left out where it changed exactly like diluted EPS)."""
    if document.get("market") != "US":
        return None
    result = deepcopy(document)
    sections = {}
    for kind in ("annual", "quarterly"):
        block = result.get(kind) or {}
        columns, derived, filings = block.get("values") or {}, block.get("derived") or [], block.get("epsFiling") or []
        sections[kind] = [{
            "end": end, "kind": kind, "i": i,
            "derived": i < len(derived) and derived[i] and not (i < len(filings) and filings[i])
            and end not in (result.get("q4EpsSources") or {}),
            "values": {name: column[i] for name, column in columns.items() if i < len(column)},
        } for i, end in enumerate(block.get("end") or [])]
    changed = correct_loss_signs(**sections)
    if not changed:
        return None
    revisions = result.setdefault("quality", {}).setdefault("revisions", [])
    diluted = {(period["kind"], period["i"]): old for period, name, old in changed if name == "epsDiluted"}
    for period, name, old in changed:
        new = period["values"][name]
        result[period["kind"]]["values"][name][period["i"]] = new
        if name == "epsBasic" and diluted.get((period["kind"], period["i"])) == old and period["values"]["epsDiluted"] == new:
            continue
        revisions.append({"kind": "sign-corrected", "period": period["kind"], "end": period["end"], "field": name,
                          "old": old, "new": new, "seen": seen})
    return result
