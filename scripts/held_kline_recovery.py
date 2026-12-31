"""Evidence for bounded recovery of an already blocked daily archive."""
from datetime import datetime, timedelta

from scripts import market_sessions, us_revision_evidence as rev

LIMIT = {"US": 20, "TW": 10}
MAX_REWRITE = 750
MAX_SPLITS = 2
ATTEMPT = "archiveTailReviewAt"
SPLIT = "archiveSplitObservation"


def quality_recheck(entry, session, quote):
    """Only a completed snapshot newer than our last attempt; never clear retryAfter."""
    from datetime import date
    from scripts.market_holds import revision_detail

    if (quote.get("date") != session or revision_detail(entry) not in
            {"close-mismatch", "invalid-row", "history-gap", "legacy-ohl"}):
        return False
    try:
        day = date.fromisoformat(session)
        last = entry.get(ATTEMPT)
        return not last or datetime.fromisoformat(last).astimezone(rev.NY).date() < day
    except (TypeError, ValueError):
        return False


def taiwan_tail(symbol, retained, packet, accepted, now, closed):
    if not packet or packet["meta"]["symbol"] != symbol or any(
            d > retained[-1][0] for d in packet["splitDays"]):
        raise ValueError("missing or ambiguous Taiwan source")
    window = retained[-rev.ANCHORS:]
    if len(window) != rev.ANCHORS:
        raise ValueError("short overlap")
    first, tip = window[0][0], window[-1][0]
    last = market_sessions.latest_completed_session("tw", now, settle_minutes=15)
    days = sorted(d for d in market_sessions.exchange_sessions("tw", first, last)
                  if first <= d <= last and d not in closed)
    rows = rev.policy._canonical([r for r in packet["rows"] if first <= r[0] <= last], "source")
    if (list(rows) != days or list(rows.values()) != [r for r in accepted if r[0] >= first]
            or [r[:5] for d, r in rows.items() if d <= tip] != [r[:5] for r in window]):
        raise ValueError("Taiwan overlap or session mismatch")
    tail = [r for d, r in rows.items() if d > tip]
    rev.check_transition(retained, tail)
    return tail


def split_observation(symbol, retained, packet, events, accepted, now, entry):
    """Require two matching observations a day apart plus a ratio across every retained bar."""
    if not packet or packet["meta"]["symbol"] != symbol or not rev.ANCHORS <= len(retained) <= MAX_REWRITE:
        return None
    first, tip = retained[0][0], retained[-1][0]
    changes = [e for e in events if e[0] > tip]
    if len(changes) != 1 or [d for d in packet["splitDays"] if d > tip] != [changes[0][0]]:
        return None
    day = changes[0][0]
    sessions = rev.completed(first, now)
    if day not in sessions or not 0 < len(sessions) - len(retained) <= rev.MAX_TAIL:
        return None
    rows = rev.policy._canonical([r for r in packet["rows"] if first <= r[0] <= sessions[-1]], "source")
    if list(rows.values()) != [r for r in accepted if r[0] >= first]:
        return None
    evidence = split_evidence(symbol, retained, list(rows.values()), changes[0], now)
    if not evidence:
        return None
    prior = entry.get(SPLIT) or {}
    if prior.get("evidence") == evidence:
        seen = datetime.fromisoformat(prior["seen"])
        if now - seen >= timedelta(days=1):
            return {**evidence, "firstSeen": seen.isoformat()}
    else:
        entry[SPLIT] = {"seen": now.isoformat(), "evidence": evidence}
    return None


def split_evidence(symbol, retained, incoming, event, now):
    """Recompute the same evidence on collection and against the publisher's actual prefix."""
    day, new, old = event
    if (not rev.ANCHORS <= len(retained) <= MAX_REWRITE
            or not all(type(value) is int and 0 < value <= 1_000_000 for value in (new, old))):
        return None
    sessions = rev.completed(retained[0][0], now)
    if (day <= retained[-1][0] or day not in sessions or not 0 < len(sessions) - len(retained) <= rev.MAX_TAIL
            or [r[0] for r in incoming] != sessions or [r[0] for r in retained] != sessions[:len(retained)]):
        return None
    rows = {r[0]: r for r in incoming}
    factor = old / new
    if .7 <= factor <= 1.3:
        return None
    for row in retained:
        scaled = rows[row[0]]
        if (not row[5] or not scaled[5] or abs(int(scaled[5]) - int(row[5]) / factor) > 1
                or any(abs(float(scaled[i]) / (float(row[i]) * factor) - 1) > .005 for i in range(1, 5))):
            return None
    # The first post-split open must be on the same basis as the adjusted prior close.
    previous = rows[sessions[sessions.index(day) - 1]]
    if abs(float(rows[day][1]) / float(previous[4]) - 1) > .15:
        return None
    return {"symbol": symbol, "day": day, "new": new, "old": old,
            "before": rev.policy._hash(retained), "after": rev.policy._hash(incoming[:len(retained)])}
