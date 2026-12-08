"""Read-only US daily-source revision gate. No publisher, file or network access.

Caller must bind the raw unadjusted Yahoo quote OHLCV and split evidence to
the same validated symbol/1d response, and supply independently derived
completed exchange sessions, not dates inferred from either price series.
"""
import math
from datetime import date
from decimal import Decimal, InvalidOperation

if __package__:
    from .universe_sources import US_SYMBOL
else:  # direct CLI from scripts/
    from universe_sources import US_SYMBOL

FIELDS = ("open", "high", "low", "close", "volume")
ARCHIVE_QUANTUM = Decimal(".0001")  # permanent CSV precision, not an exchange tick


class BadEvidence(ValueError):
    pass


def _day(value):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise BadEvidence("invalid-date")


def _days(values, *, ordered):
    if not isinstance(values, (tuple, list, set, frozenset)) or (ordered and isinstance(values, (set, frozenset))):
        raise BadEvidence("invalid-days")
    result = [_day(value) for value in values]
    if len(result) != len(set(result)) or (ordered and result != sorted(result)):
        raise BadEvidence("invalid-days")
    return result


def _rows(rows, label):
    result = {}
    last = ""
    try:
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != 6:
                raise BadEvidence(f"invalid-{label}-row")
            day = _day(row[0])
            if day <= last:
                raise BadEvidence(f"invalid-{label}-order")
            last = day
            values = tuple(Decimal(str(v)) for v in row[1:])
            if not all(v.is_finite() and math.isfinite(float(v)) for v in values):
                raise BadEvidence(f"invalid-{label}-row")
            o, h, low, c, volume = values
            if round(float(low), 4) <= 0 or not low <= min(o, c) <= max(o, c) <= h:
                raise BadEvidence(f"invalid-{label}-ohlc")
            if volume < 0 or volume != volume.to_integral_value():
                raise BadEvidence(f"invalid-{label}-volume")
            result[day] = values
    except (InvalidOperation, TypeError, OverflowError) as exc:
        raise BadEvidence(f"invalid-{label}-row") from exc
    if not result:
        raise BadEvidence(f"empty-{label}")
    return result


def _close_noise(archived, tick):
    # Yahoo quote prices may have traversed IEEE-754 single precision, then
    # permanent archives round to 4 decimals. This is NOT a price-change budget:
    # a genuine one-cent change at $100 fails even if the venue tick is $0.01.
    exponent = math.frexp(float(archived))[1]
    single_ulp = Decimal(str(math.ldexp(1., max(-149, exponent - 24))))
    return min(tick, ARCHIVE_QUANTUM / 2 + single_ulp)


def evaluate_revision(symbol, archived, fresh, *, split_days, completed_sessions, tick=None,
                      tail_splits_only=False, one_tick_policy=False, capture_deltas=False):
    """Classify one blocked symbol; receipt is a preview, never applied.

    Completed sessions cover the full retained span through the last settled
    session at the snapshot time. Earlier source history is not a replacement.
    Split days must include *all* splits returned for that same covered span;
    None denotes missing evidence, while an empty collection means none found.
    tick is an optional verified USD price increment. Without one, the archive
    quantum gives a stricter cap. These defaults reproduce the first dry run.
    In the second read-only experiment, A ignores splits on/before the archive tip;
    B uses the archived close on EACH date to choose a USD tick and accepts a
    one-tick close difference, inclusive. O/H/L bounds stay exactly as before.
    Neither alters archive rows.
    """
    report = {"symbol": symbol, "status": "hold", "reason": None, "changedDays": None,
                  "maxDifference": None, "appendCount": 0, "receipt": None}

    def hold(reason):
        report["reason"] = reason
        return report

    if not isinstance(symbol, str) or not US_SYMBOL.fullmatch(symbol):
        return hold("not-us-equity")
    try:
        tick = ARCHIVE_QUANTUM if tick is None else Decimal(str(tick))
        if not tick.is_finite() or not 0 < tick <= Decimal(".01"):
            return hold("invalid-tick")
        old, src = _rows(archived, "archive"), _rows(fresh, "source")
        first, tip = min(old), max(old)
        if completed_sessions is None:
            return hold("missing-session-evidence")
        expected = _days(completed_sessions, ordered=True)
        if not expected or first not in expected:
            return hold("session-coverage-incomplete")
        end = expected[-1]
        calendar_days = {d for d in expected if d >= first}
        comparable = sorted(old.keys() & src.keys())
        maxima = [Decimal(0)] * len(FIELDS)
        counts = [0] * len(FIELDS)
        changed = 0
        witnesses = {}
        close_mismatch = ohl_mismatch = False
        for day in comparable:
            before, after = old[day], src[day]
            delta = tuple(abs(a - b) for a, b in zip(before, after, strict=True))
            # Count actual changes to stored bars, not Yahoo float32 tails that
            # serialize to identical 4-decimal OHLC in kline_archive.normalize.
            stored_delta = tuple(
                abs(Decimal(f"{float(a):.4f}") - Decimal(f"{float(b):.4f}"))
                for a, b in zip(before[:4], after[:4], strict=True)
            ) + (delta[4],)
            for i, amount in enumerate(stored_delta):
                maxima[i] = max(maxima[i], amount)
                counts[i] += int(amount != 0)
            changed += int(any(stored_delta))
            row_tick = Decimal(".01") if before[3] >= 1 else Decimal(".0001")
            close_limit = row_tick if one_tick_policy else _close_noise(before[3], tick)
            close_mismatch |= delta[3] > close_limit
            ohl_mismatch |= any(delta[i] > max(tick, before[i] * Decimal(".01")) for i in range(3))
            if capture_deltas:
                for i, field in enumerate(FIELDS[:4]):
                    ticks = delta[i] / row_tick
                    if field not in witnesses or ticks > witnesses[field][0]:
                        # Maximize in ticks, not dollars; ties stay on the earliest date.
                        witnesses[field] = (ticks, {"date": day, "archivedUsd": float(before[i]),
                            "sourceUsd": float(after[i]), "archivedCloseUsd": float(before[3]),
                            "tickUsd": float(row_tick), "absoluteDeltaUsd": float(delta[i]),
                            "ticks": float(ticks)})
        if comparable:
            report.update(changedDays=changed, comparedDays=len(comparable),
                          maxDifference={k: int(v) if k == "volume" else float(v)
                                         for k, v in zip(FIELDS, maxima, strict=True)},
                          changedByField=dict(zip(FIELDS, counts, strict=True)))
        if capture_deltas and witnesses:
            report["maxTicksWitness"] = {field: witness for field, (_, witness) in witnesses.items()}
        if split_days is None:
            return hold("missing-split-evidence")
        splits = sorted(d for d in _days(split_days, ordered=False) if first <= d <= max(tip, max(src), end))
        if capture_deltas:
            report.update(archiveLastDate=tip, splitDaysInOverlap=[d for d in splits if d <= tip],
                          splitDaysAfterArchive=[d for d in splits if d > tip])
        if any(not tail_splits_only or d > tip for d in splits):
            return hold("split-in-range")
        if old.keys() - src.keys():
            return hold("source-missing-retained-session")
        if tip not in calendar_days or old.keys() - calendar_days:
            return hold("archive-session-mismatch")
        if {d for d in calendar_days if d <= tip} != old.keys():
            return hold("archive-session-gap")
        if {d for d in src if d >= first} - calendar_days:
            return hold("source-outside-completed-sessions")
        tail = sorted(d for d in src if d > tip)
        if set(tail) != {d for d in calendar_days if d > tip}:
            return hold("tail-session-gap")
        if close_mismatch:
            return hold("close-mismatch")
        if ohl_mismatch:
            return hold("ohl-outside-tolerance")
        if not tail:
            return hold("no-completed-new-sessions")
        report.update(status="would-append", reason="source-minor-revision", appendCount=len(tail))
        report["receipt"] = {
            "kind": "us-source-revision-preview", "symbol": symbol,
            "preservedFrom": first, "preservedThrough": tip, "appendFrom": tail[0],
            "appendThrough": tail[-1], "appendCount": len(tail),
            "changedDays": changed, "maxDifference": report["maxDifference"].copy(),
            "changedByField": report["changedByField"].copy(),
        }
        return report
    except BadEvidence as exc:
        return hold(str(exc))
    except (InvalidOperation, OverflowError):
        return hold("unrepresentable-number")
