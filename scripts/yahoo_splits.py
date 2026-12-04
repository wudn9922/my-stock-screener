"""Split metadata and conservative basis reconciliation for Yahoo v8 US candles.

Yahoo daily prices normally already account for splits, unlike dividends. Some
transitions still contain pre-event prices in old units. A Yahoo event alone is
not a mandate to multiply; act only when the raw close/open discontinuity agrees
with the explicitly reported ratio and normalization restores continuity.
"""
from fractions import Fraction
import math
import re


def _integer(value):
    if type(value) is int and 0 < value <= 1_000_000:
        return value
    if type(value) is float and math.isfinite(value) and value.is_integer():
        return _integer(int(value))
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,5}|1000000", value):
        return int(value)
    return None


def parse_events(container, day_for):
    """One exact new/old share ratio per exchange-local day; conflicts are not proof."""
    if not isinstance(container, dict):
        return []
    dates = {}
    for event in container.values():
        if not isinstance(event, dict) or type(event.get("date")) is not int:
            continue
        try:
            day = day_for(event["date"])
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        raw = event.get("splitRatio")
        text = re.fullmatch(r"([1-9][0-9]{0,6})[:/]([1-9][0-9]{0,6})", raw) if isinstance(raw, str) else None
        a, b = _integer(event.get("numerator")), _integer(event.get("denominator"))
        alternatives = None
        if text:
            x, y = map(_integer, text.groups())
            if x and y:
                alternatives = Fraction(x, y)
        if a and b:
            ratio = Fraction(a, b)
            if raw is not None and alternatives != ratio:
                dates.setdefault(day, set()).add(None)
                continue
        elif "numerator" not in event and "denominator" not in event and alternatives is not None:
            ratio = alternatives
        else:
            dates.setdefault(day, set()).add(None)
            continue
        dates.setdefault(day, set()).add(ratio)
    result = []
    for day, ratios in sorted(dates.items()):
        if len(ratios) == 1:
            ratio = next(iter(ratios))
            if ratio not in (None, 1):
                result.append((day, ratio.numerator, ratio.denominator))
    return result


def _positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def reassess_rows(rows, events):
    """Return prices on one basis plus events whose transformation was proved."""
    if not events or len(rows) < 2:
        return rows, []
    positions = {row[0]: i for i, row in enumerate(rows)}
    accepted = []
    raw = rows
    for event in sorted(events, reverse=True):
        day, new_shares, old_shares = event
        i = positions.get(day, 0)
        if i == 0:
            continue  # no supported transition inside the returned history
        prior_close, new_open = rows[i - 1][4], rows[i][1]
        if not _positive(prior_close) or not _positive(new_open):
            continue
        before = new_open / prior_close
        factor = old_shares / new_shares
        # Never adjust moderate moves that can also be on the source's normal
        # basis. A proved old basis needs an open gap >=30% and a residual <=15%.
        if not math.isfinite(before) or 0.7 <= before <= 1.3 or abs(before / factor - 1) > .15:
            continue
        translated = []
        for day0, o, h, low, close, volume in rows[:i]:
            prices = [value * factor if _positive(value) else value for value in (o, h, low, close)]
            if any(value is not None and not math.isfinite(value) for value in prices):
                break
            # The event plus prices establish price basis, not whether Yahoo's
            # volume is reported in old or new shares. Preserve true zeros and
            # leave other affected volume unknown rather than guessing a factor.
            translated.append((day0, *prices, 0 if volume == 0 else None))
        else:
            rows = translated + rows[i:]
            accepted.append(event)
    return (rows if accepted else raw), sorted(accepted)
