"""Compare Yahoo daily quote bars on their canonical archive grid; never rewrite overlaps."""
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import math
from struct import pack, unpack

from scripts.universe_sources import US_SYMBOL

FIELDS = ("open", "high", "low", "close", "volume")
KIND = "us-source-minor-revision-v1"
UNITS = {**dict.fromkeys(FIELDS[:4], "USD"), "volume": "shares"}
CENT = Decimal(".01")
# The existing overlap policy already treats a relative move beyond 0.5% as
# possible repricing. Half a cent alone would not protect low-priced stocks.
CENT_ROUND_LIMIT = Decimal(".005")
MILL = Decimal(".001")


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("invalid-date")
    return value


class CloseMismatch(ValueError):
    """The exact violating row, not the largest change in another OHLC field."""
    def __init__(self, witness):
        super().__init__("close-mismatch")
        self.witness = witness


class InvalidRevisionRow(ValueError):
    """A row rejection with a value-free diagnostic; preserve the existing hold code."""

    def __init__(self, label, row, day, field, category, *, reason=None):
        super().__init__(reason or f"invalid-{label}-row")
        self.detail = {"scope": label, "row": row, "field": field, "category": category}
        if day is not None:
            self.detail["date"] = day


def _number(value):
    if value is None or value == "":
        return None, "missing"
    try:
        number = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return None, "non-numeric"
    if not number.is_finite():
        return None, "nonfinite"
    return number, None


def _normalization_failure(row):
    # Explanation only, after the archive writer has already rejected the row.
    values = []
    for field, raw in zip(FIELDS[:4], row[1:5], strict=True):
        value, category = _number(raw)
        if category is not None:
            return field, category
        if value <= 0:
            return field, "nonpositive"
        values.append(value)
    for field, value in zip(FIELDS[:4], values, strict=True):
        if not math.isfinite(float(value)):
            return field, "outside-finite-range"
    o, h, low, c = values
    if low > min(o, c):
        return "low", "ohlc-bounds"
    if h < max(o, c):
        return "high", "ohlc-bounds"
    for field, value in zip(FIELDS[:4], values, strict=True):
        if round(float(value), 4) <= 0:
            return field, "nonpositive-on-storage-grid"
    # Volume already passed integer/domain checks; a finite value can still
    # exceed the Decimal precision of the writer's integer quantization.
    return "volume", "storage-conversion"


def _canonical(rows, label):
    from scripts.kline_archive import normalize

    bars = {}
    for index, r in enumerate(rows, 1):
        if not isinstance(r, (list, tuple)) or len(r) != 6:
            raise InvalidRevisionRow(label, index, None, "row", "row-shape")
        try:
            day = _day(r[0])
        except ValueError as exc:
            raise InvalidRevisionRow(label, index, None, "date", "malformed-date") from exc
        if day in bars:
            raise InvalidRevisionRow(label, index, day, "date", "duplicate-session")
        if bars and day <= next(reversed(bars)):
            raise InvalidRevisionRow(label, index, day, "date", "out-of-order-session")
        v, category = _number(r[5])
        if category is None and v != v.to_integral_value():
            category = "fractional"
        if category is None and v < 0:
            category = "negative"
        if category is not None:
            raise InvalidRevisionRow(label, index, day, "volume", category)
        # Use the archive writer's exact raw OHLC validation and rounding.
        try:
            bars[day] = normalize(r)
        except (ArithmeticError, ValueError, TypeError, IndexError) as exc:
            field, category = _normalization_failure(r)
            raise InvalidRevisionRow(label, index, day, field, category) from exc
    if not bars:
        raise ValueError(f"empty-{label}")
    return bars


def _hash(rows):
    from scripts.kline_archive import csv_text

    return sha256(csv_text(rows).encode("utf-8")).hexdigest()


def minor_overlap(archived, fresh):
    """Only a current, complete, small-close OHLCV discrepancy is a minor revision.

    Both mappings hold canonical archive rows, keyed by exchange date. History,
    enrollment and transport state are deliberately not inputs.
    """
    from scripts.universe_cache import PRICE_TOLERANCE

    limit = Decimal(str(PRICE_TOLERANCE))
    changed = False
    for day, old in archived.items():
        new = fresh.get(day)
        if new is None:
            return False
        base = Decimal(old[4])
        if abs(Decimal(new[4]) - base) > base * limit:
            return False
        changed |= old != new
    return changed


def close_disagrees(base, source, *, recent):
    diff = abs(source - base)
    tick = Decimal(".01") if base >= 1 else Decimal(".0001")
    rounded = (recent and base < 1 and source % Decimal(".001") == 0
               and diff <= min(Decimal(".0005"), base * Decimal(".005")))
    return diff > tick and not rounded


def is_cent_rounding(base, source, raw_close):
    """Prove the exact cent value (or its Yahoo float32 encoding), not just proximity."""
    return (
        source > 0 and source != base
        and source == base.quantize(CENT, rounding=ROUND_HALF_UP)
        and abs(source - base) <= base * CENT_ROUND_LIMIT
        and float(raw_close) in (float(source), unpack(">f", pack(">f", float(source)))[0])
    )


def is_mill_rounding(base, source, raw_close):
    """Yahoo also settles low-priced closes on a three-decimal grid (0.9312 → 0.9310).

    The archived fourth decimal is itself rounded, so an exact half may have gone either way.
    """
    return (
        source > 0 and source != base
        and source % MILL == 0
        and abs(source - base) <= min(MILL / 2, base * CENT_ROUND_LIMIT)
        and float(raw_close) in (float(source), unpack(">f", pack(">f", float(source)))[0])
    )


def check_legacy_closes(archived, packet):
    """Without an exact old witness, do not ignore a conflict in the received overlap."""
    if not isinstance(packet, dict):
        raise ValueError("source-identity-mismatch")
    rows = _canonical([r for r in packet["rows"] if isinstance(r, (list, tuple)) and r and r[0] in archived], "source")
    for day, source in rows.items():
        prior = archived[day][4]
        if close_disagrees(Decimal(prior), Decimal(source[4]), recent=True):
            raise CloseMismatch({"date": day, "archive": prior, "yahoo": source[4]})


def rejected_close_resolved(witness, archived, packet):
    """A shorter replay must never forget a known disputed date.

    Judge the archive's current row by the rule every other retained close passes. A stricter
    one here would hold the stock for good once Yahoo settles on its three-decimal grid.
    """
    if not isinstance(witness, dict) or not isinstance(witness.get("date"), str):
        return False
    day = witness["date"]
    if day not in archived or not isinstance(packet, dict):
        return False
    try:
        # Use only the named Yahoo transport, not a repaired/merged frame.
        fresh = _canonical([r for r in packet["rows"] if isinstance(r, (list, tuple)) and r and r[0] == day],
                           "source")
        return not close_disagrees(Decimal(archived[day][4]), Decimal(fresh[day][4]), recent=True)
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return False


def evaluate_final(symbol, archived, fresh, *, split_days, completed_sessions,
                   exact_overlap=False, recent=False, safe_tail=False):
    """A final-rule preview receipt is returned only for complete, contiguous US evidence."""
    out = dict(symbol=symbol, status="hold", reason=None, changedDays=None, comparedDays=0,
               maxDifference=None, appendCount=0, receipt=None)

    def hold(reason):
        out["reason"] = reason
        return out

    if not isinstance(symbol, str) or not US_SYMBOL.fullmatch(symbol):
        return hold("not-us-equity")
    try:
        if safe_tail:
            fresh = list(fresh)
        old, src = _canonical(archived, "archive"), _canonical(fresh, "source")
        raw_closes = {r[0]: r[4] for r in fresh} if safe_tail else {}
        first, tip = min(old), max(old)
        if not isinstance(completed_sessions, (tuple, list)) or not completed_sessions:
            return hold("missing-session-evidence")
        expected = [_day(d) for d in completed_sessions]
        if expected != sorted(set(expected)) or first not in expected:
            return hold("session-coverage-incomplete")
        end = expected[-1]
        expected = {d for d in expected if first <= d}
        common = sorted(old.keys() & src.keys())
        maxima = [Decimal(0)] * 5
        tick_witness, dollar_witness, counts = {}, {}, Counter()
        changed = 0
        max_close_ratio = Decimal(0)
        close_bad = ohl_bad = mill = False
        for d in common:
            a = list(map(Decimal, old[d][1:]))
            b = list(map(Decimal, src[d][1:]))
            diffs = [abs(x-y) for x,y in zip(a,b,strict=True)]
            changed += int(any(diffs))
            # Report the price grid for this archived day; never derive it from revised rows.
            close_tick = Decimal(".01") if a[3] >= 1 else Decimal(".0001")
            if safe_tail:
                agrees = a[3] == b[3] or is_cent_rounding(a[3], b[3], raw_closes[d])
                if not agrees and is_mill_rounding(a[3], b[3], raw_closes[d]):
                    agrees = mill = True
                max_close_ratio = max(max_close_ratio, diffs[3] / a[3])
            else:
                # The pre-existing tick/three-decimal checks are unchanged.
                agrees = not close_disagrees(a[3], b[3], recent=recent)
            if not agrees and not close_bad:
                out["closeWitness"] = {"date": d, "archive": str(a[3]), "yahoo": str(b[3])}
                close_bad = True
            # Per-field tick floor: for p>=1, 1% already covers $.01. This is
            # algebraically identical to the pre-existing max($.0001,p*1%) limit,
            # even when open/low < $1 on a date whose archived close is >= $1.
            ohl_bad |= any(diffs[i] > max(Decimal(".01") if a[i] >= 1 else Decimal(".0001"),
                                           a[i] * Decimal(".01")) for i in range(3))
            for i, field in enumerate(FIELDS):
                amount = diffs[i]
                maxima[i] = max(maxima[i], amount)
                counts[field] += int(amount != 0)
                if field == "volume":
                    continue
                ticks = amount / close_tick
                witness = dict(date=d, archivedUsd=float(a[i]), sourceUsd=float(b[i]),
                               archivedCloseUsd=float(a[3]), tickUsd=float(close_tick),
                               absoluteDeltaUsd=float(amount), ticks=float(ticks))
                if field not in tick_witness or ticks > tick_witness[field][0]:
                    tick_witness[field] = (ticks, witness)
                if field not in dollar_witness or amount > dollar_witness[field][0]:
                    dollar_witness[field] = (amount, witness)
        if common:
            out.update(changedDays=changed, comparedDays=len(common),
                       changedByField=dict(counts),
                       maxDifference={k:int(x) if k == "volume" else float(x)
                                      for k,x in zip(FIELDS,maxima,strict=True)},
                       maxTicksWitness={k:v[1] for k,v in tick_witness.items()},
                       maxUsdWitness={k:v[1] for k,v in dollar_witness.items()})
        if not isinstance(split_days, (list, tuple, set, frozenset)):
            return hold("missing-split-evidence")
        splits = {_day(d) for d in split_days}
        if any(d > tip if safe_tail else tip < d <= max(end, max(src)) for d in splits):
            return hold("split-in-range")
        if old.keys() - src.keys():
            return hold("source-missing-retained-session")
        if old.keys() - expected:
            return hold("archive-session-mismatch")
        if {d for d in expected if d <= tip} != old.keys():
            return hold("archive-session-gap")
        if {d for d in src if d >= first} - expected:
            return hold("source-outside-completed-sessions")
        tail = [d for d in src if d > tip]
        if set(tail) != {d for d in expected if d > tip}:
            return hold("tail-session-gap")
        if safe_tail:
            # A split already present in retained history is not a new split:
            # the two sides must still agree exactly, not merely after rounding.
            preceding = dict(zip(common[1:], common[:-1], strict=True))
            if any(first <= d <= tip and (
                d not in preceding or d not in old or old[d][4] != src[d][4]
                or old[preceding[d]][4] != src[preceding[d]][4]
            ) for d in splits):
                return hold("split-in-range")
        if close_bad:
            return hold("close-mismatch")
        if recent and ohl_bad:
            return hold("ohl-outside-tolerance")
        # Yahoo later revises US open/high/low (often thin-volume prints) while every
        # retained close stays within one tick. As with Taiwan volume-only revisions,
        # that is not a price adjustment: the archived rows stay exactly as they are
        # and only the completed new sessions are appended. The receipt records it.
        if not tail:
            return hold("no-completed-new-sessions")
        if exact_overlap:
            if changed:
                return hold("retained-overlap-not-identical")
        elif safe_tail:
            if not any(counts[k] for k in FIELDS[:4]):
                return hold("not-a-current-minor-revision")
        elif not (recent and not changed) and not minor_overlap(old, src):
            return hold("not-a-current-minor-revision")
        receipt = {k:out[k] for k in ("symbol", "changedDays", "comparedDays","changedByField",
                                         "maxDifference", "maxUsdWitness", "maxTicksWitness")}
        receipt.update(ohlBeyondMinor=ohl_bad, kind=KIND, preservedFrom=first, preservedThrough=tip, appendFrom=tail[0],
                       appendThrough=tail[-1], appendCount=len(tail), archiveSha256=_hash(old.values()),
                       tailSha256=_hash([src[d] for d in tail]), units=UNITS.copy())
        if safe_tail:
            receipt.update(closeMatch="mill-rounded" if mill else "cent-rounded" if counts["close"] else "exact",
                           maxRelativeCloseDifference=float(max_close_ratio))
        out.update(status="would-append", reason="source-minor-revision", appendCount=len(tail), receipt=receipt)
        return out
    except InvalidRevisionRow as exc:
        out["invalidRow"] = exc.detail
        return hold(str(exc))
    except (ArithmeticError, ValueError, TypeError, IndexError) as exc:
        valid = {"invalid-source-row", "invalid-archive-row", "empty-source", "empty-archive", "invalid-date"}
        return hold(str(exc) if str(exc) in valid else "invalid-evidence")
