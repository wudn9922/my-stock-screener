"""Point-in-time US cash evidence. No quotes, user data or corporate-action feeds."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from itertools import groupby
import re
from zoneinfo import ZoneInfo

from breakout_alert.cash_dividend_basis import ONE, cash_factor

NY = ZoneInfo("America/New_York")
US_SYMBOL = re.compile(r"[A-Z]{1,5}(?:-[A-Z])?")
SOURCE = "SEC-EDGAR"


@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars

    return exchange_calendars.get_calendar("XNYS")


@lru_cache(maxsize=2048)
def close(day):
    return calendar().session_close(day.isoformat()).to_pydatetime()


@lru_cache(maxsize=2048)
def normal_ex(record):
    """FINRA 11140(b)(1), archived versions 348829, 1815116 and current."""
    if record < date(2010, 12, 15):
        raise ValueError("unsupported settlement regime")
    cal = calendar()
    session = cal.date_to_session(record.isoformat(), direction="previous")
    for _ in range(int(record < date(2024, 5, 28)) + int(record < date(2017, 9, 5))):
        session = cal.previous_session(session)
    return session.date()


def after_payment(pay):
    cal = calendar()
    previous = cal.date_to_session(pay.isoformat(), direction="previous")
    return cal.next_session(previous).date()


def terms(event):
    """Return a candidate boundary even when the rule cannot be confirmed."""
    record, pay, explicit = (
        date.fromisoformat(event[k]) if event[k] else None for k in ("record", "pay", "directEx")
    )
    if not record:
        return None, "missing-record"
    try:
        normal = normal_ex(record)
    except ValueError:
        return None, "unknown-calendar"
    ex = explicit or normal
    if not calendar().is_session(ex.isoformat()):
        return normal, "invalid-ex-session"
    if event.get("problem"):
        return ex, event["problem"]
    if not pay or pay < record or not event["amount"] or Decimal(event["amount"]) <= 0:
        return ex, "incomplete-terms"
    if event["currency"] != "USD" or not event["matched"]:
        return ex, "currency-or-class"
    if not explicit and datetime.fromisoformat(event["accepted"]).astimezone(NY).date() >= normal:
        return ex, "late-notice"
    if explicit and explicit != normal and explicit != after_payment(pay):
        return ex, "conflicting-ex-date"
    return ex, None


def resolve(events):
    """Keep original receipts. A later amendment replaces only its unique target."""
    active = {}
    for e in sorted(events, key=lambda v: (v["accepted"], v["accession"])):
        if not e["matched"]:
            continue
        key = (e["record"], e["kind"])
        if e["action"] != "declare":
            refs = set(e["references"])
            targets = [
                k
                for k, old in active.items()
                if refs.intersection((old["record"], old["pay"], old["accession"]))
            ]
            if not targets and (not refs or e["action"] == "revise" and e["form"].endswith("/A")):
                targets = [k for k, old in active.items() if (old["pay"] or "") >= e["accepted"][:10]]
            if len(targets) > 1 and e["kind"] != "regular":
                targets = [k for k in targets if k[1] == e["kind"]]
            if len(targets) > 1:
                for k in targets:
                    active[k] = dict(active[k], problem="ambiguous-revision")
                continue
            if targets:
                old = active.pop(targets[0])
                if e["action"] == "cancel":
                    continue
                if not e["record"] or not e["amount"] or not e["pay"]:
                    active[targets[0]] = dict(old, problem="awaiting-revised-terms")
                    continue
            elif e["action"] == "cancel":
                continue
        if not e["record"] and not e["directEx"]:
            continue
        old = active.get(key)
        if old:
            if all(e[f] == old[f] for f in ("amount", "pay", "currency", "directEx")):
                continue
            e = dict(e, problem="conflicting-terms")
        active[key] = e
    return active.values()


def decisions(events, prices):
    grouped = defaultdict(list)
    for e in resolve(events):
        ex, reason = terms(e)
        if ex:
            grouped[ex].append((e, reason))
    for ex, group in grouped.items():
        problems = [reason for _, reason in group if reason]
        if problems:
            yield ex, None, None, problems[0]
            continue
        amount = sum(Decimal(e["amount"]) for e, _ in group)
        # A filing can announce both a regular and a supplemental dividend.
        # Evaluate the *combined* distribution against the exact prior session.
        prev = calendar().previous_session(ex.isoformat()).date().isoformat()
        values = {Decimal(p["price"]) for p in prices if p["session"] == prev}
        if len(values) != 1:
            yield ex, None, amount, "no-unique-sec-close"
            continue
        before = values.pop()
        large = 4 * amount >= before
        if large and not all(
            e["directEx"] and after_payment(date.fromisoformat(e["pay"])) == ex for e, _ in group
        ):
            yield ex, None, amount, "large-without-direct-ex"
            continue
        if not large and any(normal_ex(date.fromisoformat(e["record"])) != ex for e, _ in group):
            yield ex, None, amount, "exceptional-date"
            continue
        factor = cash_factor(before, amount)
        yield ex, factor, amount, "verified" if factor else "invalid-cash"


def timeline(doc):
    """Recompute on receipt, including backfilled filings, never before knowledge."""
    if doc["version"] != 1 or doc["source"] != SOURCE:
        raise ValueError("invalid US evidence")
    issuers = defaultdict(list)
    identities = {}
    for row in doc["receipts"]:
        accepted, known = (datetime.fromisoformat(row[k]) for k in ("accepted", "knownAt"))
        if (
            not US_SYMBOL.fullmatch(row["symbol"])
            or not re.fullmatch(r"\d{10}-\d\d-\d{6}", row["accession"])
            or not row["excerpt"]
            or known.utcoffset() is None
            or accepted > known
        ):
            raise ValueError("invalid SEC receipt")
        if row["form"] not in ("8-K", "8-K/A", "6-K", "6-K/A") or not re.fullmatch(r"\d{10}", row["cik"]):
            raise ValueError("invalid filing identity")
        if identities.setdefault(row["symbol"], row["cik"]) != row["cik"]:
            raise ValueError("mismatched SEC issuer")
        issuers[row["symbol"]].append((known, row))
    for symbol, rows in issuers.items():
        events, prices, previous = [], [], {}
        for at, batch in groupby(sorted(rows, key=lambda x: x[0]), key=lambda x: x[0]):
            for _, row in batch:
                if "price" in row:
                    session = date.fromisoformat(row["session"])
                    if calendar().is_session(session.isoformat()) and close(session) <= datetime.fromisoformat(
                        row["accepted"]
                    ):
                        prices.append(row)
                else:
                    events.append(row)
            current = {ex: (f, amount, why) for ex, f, amount, why in decisions(events, prices)}
            for ex in sorted(set(current) | set(previous)):
                if current.get(ex) != previous.get(ex):
                    yield symbol, ex, at, *current.get(ex, (ONE, None, "superseded"))
            previous = current
