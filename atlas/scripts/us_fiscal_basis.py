"""Select defensible fiscal periods for US comparisons without editing the source history."""
from collections import defaultdict
from datetime import date, timedelta


def day(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def alignment_month(s):
    return (s - timedelta(days=7)).month


def row_actual_end(row):
    return (row.get("extra") or {}).get("secEnd") or row.get("end")


def confirmed_annual_ends(rows):
    return sorted([value for r in rows if r.get("src") == "sec" or (r.get("extra") or {}).get("secEnd")
                   if (value := day(row_actual_end(r)))])


# A transition report can establish the new year-end without being a regular
# 350–380-day income statement. Keep that evidence separate from annual EPS.
# FERG 10-KT covers August 1–December 31, 2025, and explicitly defines FY2026
# as the twelve months ending December 31, 2026.
FILED_TRANSITIONS = {
    "FERG": {
        "form": "10-KT", "cik": "0002011641", "accession": "0002011641-26-000006",
        "filed": "2026-02-27", "start": "2025-08-01", "end": "2025-12-31", "firstFullYearEnd": "2026-12-31",
    },
}


def fiscal_transition(symbol, as_of):
    receipt = FILED_TRANSITIONS.get(symbol)
    if receipt and as_of and receipt["filed"] <= as_of:
        return dict(receipt)
    return None


def authoritative_fy_end_month(rows, transition=None):
    ends = confirmed_annual_ends(rows)
    if transition and (not ends or ends[-1] <= day(transition["end"])):
        return day(transition["firstFullYearEnd"]).month
    return alignment_month(ends[-1]) if ends else None


def _at(series, name, i):
    values = series.get(name) or []
    return values[i] if i < len(values) else None


def _rows(block, quarterly):
    for i, end in enumerate(block.get("end") or []):
        receipt = _at(block, "epsFiling", i) or {}
        period = day(_at(block, "secEnd", i) or end)
        if period is None:
            continue
        start = day(receipt.get("start")) if isinstance(receipt, dict) else None
        duration = (period - start).days + 1 if start is not None else None
        fy, fq = _at(block, "fy", i), _at(block, "fq", i)
        evidence = _at(block, "src", i) == "sec" or bool(_at(block, "secEnd", i))
        value_fields = block.get("values") or {}
        revenue = _at(value_fields, "revenue", i)
        income = _at(value_fields, "netIncome", i)
        yield i, period, fy, fq if quarterly else None, evidence, duration, revenue, income


def select_statement_periods(document, kind):
    """Return a copy without unsupported duplicate fiscal labels and cumulative quarters."""
    block = document.get(kind)
    if document.get("market") != "US" or not isinstance(block, dict):
        return block, set()
    quarterly = kind == "quarterly"
    annual = list(_rows(document.get("annual") or {}, False))
    annual_anchors = [r[1] for r in annual if r[4]]
    month = alignment_month(max(annual_anchors)) if annual_anchors else None
    stable_year_month = month is not None and sum(alignment_month(d) == month for d in annual_anchors) >= 2
    groups = defaultdict(list)
    rejected = set()
    for row in _rows(block, quarterly):
        i, period, fy, fq, evidence, duration, revenue, income = row
        if quarterly and duration is not None and not 75 <= duration <= 120:
            rejected.add(i)  # never treat a six/nine/twelve month flow as standalone Q EPS
        elif (not quarterly and stable_year_month and not evidence and revenue is None and income is None
              and alignment_month(period) != month):
            rejected.add(i)  # an isolated EPS row outside the documented annual period
        elif type(fy) is int and (not quarterly or type(fq) is int and fq in (1, 2, 3, 4)):
            groups[fy, fq].append(row)
    for (_, fq), choices in groups.items():
        if len(choices) < 2:
            continue
        official = [r for r in choices if r[4]]
        if len(official) == 1:
            recorded = official[0][1]
            rejected.update(r[0] for r in choices if not r[4] and abs((r[1] - recorded).days) <= 35)
        elif not official and quarterly and stable_year_month:
            assert month is not None
            expected = (month + 3 * fq - 1) % 12 + 1
            valid = [r for r in choices if alignment_month(r[1]) == expected and r[6] is not None and r[7] is not None]
            # No matching filing date in a duplicate batch: keep the raw
            # data, but don't let either member drive a comparison.
            rejected.update(r[0] for r in choices if len(valid) != 1 or r is not valid[0])
    effective = [_at(block, "secEnd", i) or end for i, end in enumerate(block["end"])]
    if not rejected and effective == block["end"]:
        return block, set()
    count = len(effective)
    def keep(column):
        return [v for i, v in enumerate(column) if i not in rejected] if isinstance(column, list) and len(column) == count else column
    result = {key: keep(column) for key, column in block.items()}
    result["end"] = keep(effective)
    result["values"] = {key: keep(column) for key, column in (block.get("values") or {}).items()}
    return result, {block["end"][i] for i in rejected}
