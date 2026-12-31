"""Join point-in-time SEC terms to daily K-line references only in memory."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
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


def split_basis(symbol, frame):
    """Only new/old share ratios. Never use adjusted closes or cash actions.

    A K-line producer can supply its split events directly. Archived CSV
    consumers use the system's local per-symbol share-unit ledger.
    """
    try:
        if frame.attrs.get("splitBasisUnknown"):
            return None
        if "splitEvents" in frame.attrs:
            events = frame.attrs["splitEvents"]
        else:
            path = Path(__file__).resolve().parents[1] / "docs/report/financials" / (symbol + ".json")
            doc = json.loads(path.read_bytes())
            if doc["symbol"] != symbol or doc["market"] != "US" or doc["currency"] != "USD":
                return None
            if doc["split"].get("unconfirmed") or doc["split"].get("pending"):
                return None
            events = doc["split"]["events"]
        if not isinstance(events, (list, tuple)):
            return None
        ratios = {}
        for event in events:
            day = date.fromisoformat(event[0])
            if len(event) not in (2, 3):
                return None
            values = [Decimal(str(v)) for v in event[1:]]
            if not all(n.is_finite() and n > 0 for n in values):
                return None
            ratio = values[0] / (values[1] if len(values) == 2 else ONE)
            if day in ratios:
                return None
            ratios[day] = ratio
        return ratios
    except (OSError, ValueError, TypeError, IndexError, KeyError, ArithmeticError):
        return None


def kline_reference(symbol, frame, through=None):
    """An ephemeral lookup on the unmodified daily bars in this calculation."""
    if (
        frame is None
        or frame.empty
        or not {"Close", "Volume"}.issubset(frame)
        or not US_SYMBOL.fullmatch(symbol)
    ):
        return None
    splits = split_basis(symbol, frame)
    closes = {}
    for i, stamp in enumerate(frame.index):
        day = (stamp.tz_convert(NY) if stamp.tzinfo else stamp).date()
        try:
            value = Decimal(str(frame["Close"].iloc[i]))
            volume = Decimal(str(frame["Volume"].iloc[i]))
            if not value.is_finite() or value <= 0 or not volume.is_finite() or volume <= 0:
                value = None
        except (InvalidOperation, ValueError, TypeError):
            value = None
        closes[day] = None if day in closes else value
    # A sliced historical frame can still be expressed in today's split units.
    last = max(through or max(closes), max(closes))

    def lookup(ex, *, requirements=()):
        prev = calendar().previous_session(ex.isoformat()).date()
        before = closes.get(prev)
        if not before or ex > last:
            return None, "missing-prior-close"
        if splits is None or ex in splits:
            return None, "unverified-split-basis"
        for day, prior, reported in requirements:
            try:
                day = date.fromisoformat(day)
                prior, reported = Decimal(prior), Decimal(reported)
                if not day < ex or day not in splits or splits[day] * reported != prior:
                    return None, "unverified-split-basis"
            except (ArithmeticError, TypeError, ValueError):
                return None, "unverified-split-basis"
        for day, ratio in splits.items():
            if ex < day:
                if day > last or not calendar().is_session(day.isoformat()):
                    return None, "unverified-split-basis"
                before *= ratio
        return before, None

    return lookup


def decisions(events, reference):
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
        split_requirements = [
            (e["splitEffective"], e.get("preSplitAmount"), e["amount"])
            for e, _ in group if e.get("splitEffective")
        ]
        before, reason = reference(ex, requirements=split_requirements) if reference else (None, "missing-prior-close")
        if reason:
            yield ex, None, amount, reason
            continue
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


def timeline(doc, *, symbol_only=None, frame=None, through=None):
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
        if symbol_only is not None and symbol != symbol_only:
            continue
        reference = kline_reference(symbol, frame, through) if symbol == symbol_only else None
        events, previous = [], {}
        for at, batch in groupby(sorted(rows, key=lambda x: x[0]), key=lambda x: x[0]):
            # Older pilots could contain SEC price snippets. Neither they nor
            # any persisted reference price may determine a factor.
            events.extend(row for _, row in batch if "price" not in row)
            current = {ex: (f, amount, why) for ex, f, amount, why in decisions(events, reference)}
            for ex in sorted(set(current) | set(previous)):
                if current.get(ex) != previous.get(ex):
                    yield symbol, ex, at, *current.get(ex, (ONE, None, "superseded"))
            previous = current
