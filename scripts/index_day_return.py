"""Guard the daily-report tail for the two international indices under review."""

import math

CHECK_REPEATED_INDEX_TAIL = {"^STOXX50E", "^BSESN"}


def finite_float(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def repeated_index_tail(frame, indices):
    if len(indices) != 2 or indices[0] >= indices[1] or not frame.index.is_unique:
        return False
    required = ("Open", "High", "Low", "Close")
    if any(key not in frame.columns for key in required):
        return False
    older, last = (frame.loc[index] for index in indices)
    candles = [(finite_float(older[key]), finite_float(last[key])) for key in required]
    volumes = finite_float(older.get("Volume")), finite_float(last.get("Volume"))
    return all(a is not None and a > 0 and a == b for a, b in candles) and volumes[0] == volumes[1]


def checked_index_tail_return(symbol, frame, close_series):
    if len(close_series) < 2:
        return None, None
    inspect_tail = symbol in CHECK_REPEATED_INDEX_TAIL
    if inspect_tail and repeated_index_tail(frame, close_series.index[-2:]):
        return None, "repeated-candle"
    close = finite_float(close_series.iloc[-1])
    previous = finite_float(close_series.iloc[-2])
    if not previous or close is None:
        return None, None
    change = (close / previous - 1) * 100
    # Keep enough precision to distinguish a small move from zero. Preserve
    # the historical report precision for every other symbol.
    return (change if inspect_tail and 0 < abs(change) < 0.01 else round(change, 2)), None
