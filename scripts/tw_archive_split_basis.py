"""TW corporate-action proofs over daily rows; never changes retained CSVs."""

from datetime import date
import math
import re

SYMBOL = re.compile(r"[0-9][A-Z0-9]{3,5}\.TW(?:O)?")
EVENT_STATUS = "split-factor"
EVENT_REASON = "kline-archive/tw-official-split-factor"
TOLERANCE = .02
STABILITY_SESSIONS = 10
OHLC = (1, 2, 3, 4)
WITNESS_TOLERANCE = .0001


def number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def positive(value):
    return (n := number(value)) is not None and n > 0


def day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def near(value, ref, tolerance=TOLERANCE):
    return positive(value) and positive(ref) and abs(float(value) / float(ref) - 1) < tolerance


def factor_for(before, after):
    if not positive(before) or not positive(after):
        return None
    jump = float(after) / float(before)
    if not math.isfinite(jump) or jump <= 0:
        return None
    big = max(jump, 1 / jump)
    n = round(big)
    if 2 <= n <= 50 and near(big, n):
        return n if jump > 1 else 1 / n
    return None


def traded(row):
    return len(row) >= 6 and positive(row[4]) and positive(row[5])


def flat_placeholder(row):
    return len(row) >= 6 and number(row[5]) == 0 and len({number(row[i]) for i in OHLC}) == 1 and positive(row[4])


def sustained(rows, start, old_close, factor):
    after = [float(row[4]) for row in rows[start:] if traded(row)][:STABILITY_SESSIONS]
    # A temporary excursion (including bad rows during a suspension) is not a split.
    return len(after) == STABILITY_SESSIONS and all(
        (value / old_close > 1.5 if factor > 1 else old_close / value > 1.5) for value in after
    )


def scan(rows):
    """Near-integer discontinuities followed by ten *traded* rows away from the old level."""
    for idx in range(1, len(rows)):
        previous, current = rows[idx - 1:idx + 1]
        factor = factor_for(previous[4], current[4])
        if factor is not None and sustained(rows, idx, float(previous[4]), factor):
            yield idx, factor


def proof(rows, idx, observed_factor, notice):
    """Match exact issuer event or a zero-volume flat transition inside a declared suspension."""
    resume, halt = notice["resume"], notice.get("suspendFrom")
    share_ratio = number(notice.get("shareRatio"))
    if not positive(share_ratio) or not near(observed_factor, 1 / share_ratio):
        return None
    factor = factor_for(share_ratio, 1)
    if factor is None:
        return None
    jump = rows[idx][0]
    if jump != resume and not (halt and halt <= jump < resume):
        return None
    post_index = next((i for i, r in enumerate(rows) if r[0] == resume and traded(r)), None)
    if post_index is None:
        return None
    pre_index = next((i for i in range(idx - 1, -1, -1) if traded(rows[i])), None)
    if pre_index is None or not day(resume) or not day(rows[pre_index][0]):
        return None
    pre = rows[pre_index]
    if (halt and pre[0] >= halt) or (day(resume) - day(pre[0])).days > 20:
        return None
    # A dated halt can contain old- and new-basis synthetic bars, but never a
    # real trade. Without a dated halt, do not infer that any intermediate bars were suspend placeholders.
    between = rows[pre_index + 1:post_index]
    if any(not halt or row[0] < halt or not flat_placeholder(row) for row in between):
        return None
    old, new = float(pre[4]), float(rows[post_index][4])
    if not near(rows[idx - 1][4], old) or not near(new, old * factor, .20):
        return None
    if any(not near(r[4], old if r[0] < jump else old * factor) for r in between):
        return None
    if not sustained(rows, post_index, old, factor):
        return None
    return {"effectiveDate": resume, "preDate": pre[0], "preClose": old, "postClose": new,
            "throughDate": rows[idx - 1][0], "priceFactor": factor}


def valid_factor(value):
    if not isinstance(value, dict):
        return False
    pre, through, end = (day(value.get(k)) for k in ("preDate", "throughDate", "effectiveDate"))
    factor, before, after = (number(value.get(k)) for k in ("priceFactor", "preClose", "postClose"))
    return bool(pre and through and end and pre <= through < end and 0 < (end - pre).days <= 20
                and factor == factor_for(1, factor) and factor is not None
                and positive(before) and near(after, before * factor, .20))


def factors_of(journal):
    """Use the same verified proof shape for all projections.

    The scanner re-derives each confirmed split from the current archive and
    appends a new event only when that proof changed, so the latest event for
    a (symbol, effectiveDate) supersedes earlier ones. Treating the pair as a
    permanent conflict would leave the split unadjusted forever: the journal is
    append-only and an identical re-proof is deduplicated. apply_rows still
    requires both witness closes to match before scaling any history.
    """
    groups = {}
    for record in journal.get("events", ()):
        value = record.get("new")
        symbol = record.get("symbol", "")
        if (record.get("status") == EVENT_STATUS and record.get("reason") == EVENT_REASON
                and isinstance(symbol, str) and SYMBOL.fullmatch(symbol) and valid_factor(value)
                and record.get("date") == value["effectiveDate"]):
            groups[(symbol, record["date"])] = value
    result = {}
    for (symbol, _), factor in sorted(groups.items()):
        if factor is not None:
            result.setdefault(symbol, []).append(factor)
    return result


def apply_rows(rows, factors, *, analysis_placeholders=False, witness_rows=()):
    """Scale only proved raw history; extra evidence never becomes an output row."""
    if not factors:
        return rows
    by_day = {row[0]: row for row in witness_rows}
    by_day.update((row[0], row) for row in rows)
    chosen = []
    for f in factors:
        before, after = by_day.get(f["preDate"]), by_day.get(f["effectiveDate"])
        if (before is not None and after is not None and traded(before) and traded(after)
                and near(before[4], f["preClose"], WITNESS_TOLERANCE)
                and near(after[4], f["postClose"], WITNESS_TOLERANCE)):
            chosen.append(f)
    if not chosen:
        return rows
    result = []
    for row in rows:
        scale = math.prod(f["priceFactor"] for f in chosen if row[0] <= f["throughDate"] or (
            analysis_placeholders and f["throughDate"] < row[0] < f["effectiveDate"]
            and flat_placeholder(row) and near(row[4], f["preClose"], WITNESS_TOLERANCE)
            and not near(row[4], f["preClose"] * f["priceFactor"], WITNESS_TOLERANCE)
        ))
        if scale == 1:
            result.append(row)
            continue
        # Convert both OHLC and share units; turnover stays unchanged and
        # unknown volume (a blank) does not become a zero.
        volume = number(row[5])
        result.append((row[0], *(float(row[i]) * scale for i in OHLC),
                       volume / scale if volume is not None else row[5]))
    return result
