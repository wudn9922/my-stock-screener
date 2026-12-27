"""Prioritise new SEC holes, then spend spare requests on the finite historical queue."""

from datetime import timedelta

import filed_quarter_sources as src

# A checked, unchanged filing set should not consume all 16 requests every day.
RECENT_RECHECK_DAYS = 14
HISTORICAL_RECHECK_DAYS = 90


def due(ledger, key, signature, today):
    note = ledger.get(key)
    return not (isinstance(note, list) and len(note) in (2, 3) and note[0] == signature
                and src.day(note[1]) and today < src.day(note[1]))


def checked(ledger, key, signature, today, historical, reason=None):
    wait = HISTORICAL_RECHECK_DAYS if historical else RECENT_RECHECK_DAYS
    ledger[key] = [signature, (today + timedelta(days=wait)).isoformat(), *([reason] if reason else [])]


def interval(a, b):
    return f"q:{a[0]}/{b[0]}"


def signature(holes, scope=()):
    """A changed date / actual SEC end / FY / FQ always gets a fresh turn."""
    return [list(a + b) for a, b in holes] + [list(r) for r in scope]

def restore_reason(entry, target, note):
    """The earlier companyfacts rotation can rebuild the gap ledger without the original filing receipt."""
    if not isinstance(entry, dict) or not isinstance(note, list) or len(note) != 3:
        return
    code = note[2]
    if code not in ("pre-listing", "predecessor", "calendar-change", "year-recast", "conflict",
                    "unproven", "no-filed-period", "filing-list-pending"):
        return
    groups = {k: [t for t in ts if t != target] for k, ts in (entry.get("gaps") or {}).items()}
    groups.setdefault(code, []).append(target)
    entry["gaps"] = {k: sorted(set(ts)) for k, ts in groups.items() if ts}
