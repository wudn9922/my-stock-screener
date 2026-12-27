"""Prioritise new SEC holes, then spend spare requests on the finite historical queue."""

from datetime import timedelta

import filed_quarter_sources as src

# A checked, unchanged filing set should not consume all 16 requests every day.
RECENT_RECHECK_DAYS = 14
HISTORICAL_RECHECK_DAYS = 90


def due(ledger, key, signature, today):
    note = ledger.get(key)
    return not (isinstance(note, list) and len(note) == 2 and note[0] == signature
                and src.day(note[1]) and today < src.day(note[1]))


def checked(ledger, key, signature, today, historical):
    wait = HISTORICAL_RECHECK_DAYS if historical else RECENT_RECHECK_DAYS
    ledger[key] = [signature, (today + timedelta(days=wait)).isoformat()]


def interval(a, b):
    return f"q:{a[0]}/{b[0]}"


def signature(holes, scope=()):
    """A changed date / actual SEC end / FY / FQ always gets a fresh turn."""
    return [list(a + b) for a, b in holes] + [list(r) for r in scope]
