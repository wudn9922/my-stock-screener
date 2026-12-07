"""The reviewed AAPL FY2026 Q4 disclosure; not a general 8-K eligibility rule."""
from copy import deepcopy
from datetime import date

SYMBOL = "AAPL"
ACTUAL_END = "2026-09-26"
STORED_ENDS = (ACTUAL_END, "2026-09-30")
FILED = "2026-11-02"
DILUTED_EPS = 2.10
EPS_FIELD = "epsDiluted"
RECEIPT = {
    "method": "8-K EX-99.1",
    "accession": "0000320193-26-000024",
    "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019326000024/a8-kex991q4202609262026.htm",
    "filingDate": FILED,
    "periodEnd": ACTUAL_END,
    "field": EPS_FIELD,
    "value": DILUTED_EPS,
    # The normal direct exhibit gate is unchanged: no independent later release yet.
    "grade": "C",
}
GRADE = {EPS_FIELD: "C", "epsDilutedFiled": FILED, "epsDilutedSource": "SEC 8-K EX-99.1"}


def _read_column(section, name, count):
    column = section.get(name, [None] * count)
    return column if isinstance(column, list) and len(column) == count else None


def _known_row(doc):
    if not isinstance(doc, dict) or doc.get("symbol") != SYMBOL:
        return None
    section = doc.get("quarterly")
    if not isinstance(section, dict) or not isinstance(section.get("end"), list):
        return None
    ends = section["end"]
    years, quarters, sources = (_read_column(section, name, len(ends)) for name in ("fy", "fq", "src"))
    if years is None or quarters is None or sources is None:
        return None
    rows = [i for i, end in enumerate(ends)
            if end in STORED_ENDS or (years[i] == 2026 and quarters[i] == 4)]
    if len(rows) != 1:
        return None
    i = rows[0]
    if ends[i] not in STORED_ENDS or (years[i], quarters[i]) != (2026, 4):
        return None
    return i, ends[i], len(ends), sources[i] or "yahoo"


def with_reviewed_aapl_eps(doc, today):
    """Return an updated copy or None. Never alter a non-null or unproven EPS."""
    row = _known_row(doc)
    if (row is None or today < FILED or doc.get("market") != "US" or doc.get("currency") != "USD"
            or doc.get("foreignReporter") is True):
        return None
    i, end, count, source = row
    if source != "yahoo":
        return None
    section = doc["quarterly"]
    values = section.get("values")
    split = doc.get("split")
    receipts = doc.get("q4EpsSources", {})
    if (not isinstance(values, dict) or not isinstance(split, dict) or not isinstance(split.get("events"), list)
            or not isinstance(receipts, dict) or any(key in receipts for key in STORED_ENDS)):
        return None
    # The 8-K is on its as-published share basis. Do not guess a conversion for a later split.
    for event in split["events"]:
        if not isinstance(event, list) or len(event) != 2 or not isinstance(event[0], str):
            return None
        try:
            event_day = date.fromisoformat(event[0]).isoformat()
        except ValueError:
            return None
        if event_day > ACTUAL_END:
            return None
    eps, revenue, net = (_read_column(values, name, count) for name in (EPS_FIELD, "revenue", "netIncome"))
    dates, grades, field_sources = (_read_column(section, name, count)
                                    for name in ("secEnd", "epsQuality", "fieldSrc"))
    if any(column is None for column in (eps, revenue, net, dates, grades, field_sources)):
        return None
    if (eps[i] is not None or revenue[i] != 114_477_000_000 or net[i] != 30_711_000_000
            or dates[i] not in (None, ACTUAL_END)):
        return None
    current_grade, current_sources = grades[i] or {}, field_sources[i] or {}
    if (not isinstance(current_grade, dict) or not isinstance(current_sources, dict)
            or any(k in current_grade for k in GRADE) or EPS_FIELD in current_sources):
        return None

    out = deepcopy(doc)
    quarter = out["quarterly"]
    quarter["values"][EPS_FIELD] = list(eps)
    quarter["values"][EPS_FIELD][i] = DILUTED_EPS
    quarter["epsQuality"] = list(grades)
    quarter["epsQuality"][i] = {**current_grade, **GRADE}
    quarter["fieldSrc"] = list(field_sources)
    quarter["fieldSrc"][i] = {**current_sources, EPS_FIELD: "sec"}
    quarter["secEnd"] = list(dates)
    quarter["secEnd"][i] = ACTUAL_END
    out.setdefault("q4EpsSources", {})[end] = {**RECEIPT, "addedPeriodEnd": dates[i] is None}
    return out


def without_reviewed_aapl_eps(doc):
    """Remove only our reversible overlay before merging fresh provider data."""
    row = _known_row(doc)
    if row is None or not isinstance(doc.get("q4EpsSources"), dict):
        return doc
    i, end, count, source = row
    receipt = doc["q4EpsSources"].get(end)
    if not isinstance(receipt, dict) or any(receipt.get(k) != value for k, value in RECEIPT.items()):
        return doc

    out = deepcopy(doc)
    quarter = out["quarterly"]
    grades, field_sources = (_read_column(quarter, name, count) for name in ("epsQuality", "fieldSrc"))
    own_grade = grades and isinstance(grades[i], dict) and all(grades[i].get(k) == v for k, v in GRADE.items())
    own_source = field_sources and isinstance(field_sources[i], dict) and field_sources[i].get(EPS_FIELD) == "sec"
    # If a different writer has already supplied an EPS or grade/source, preserve its value.
    values = quarter.get("values")
    eps = _read_column(values, EPS_FIELD, count) if isinstance(values, dict) else None
    if source == "yahoo" and own_grade and own_source and eps is not None and eps[i] == DILUTED_EPS:
        quarter["values"][EPS_FIELD][i] = None
    if own_grade:
        grades[i] = {k: v for k, v in grades[i].items() if k not in GRADE} or None
    if own_source and own_grade:
        field_sources[i] = {k: v for k, v in field_sources[i].items() if k != EPS_FIELD} or None
    dates = _read_column(quarter, "secEnd", count)
    if (source == "yahoo" and own_source and own_grade and receipt.get("addedPeriodEnd") is True
            and dates and dates[i] == ACTUAL_END):
        dates[i] = None
    for field in ("secEnd", "epsQuality", "fieldSrc"):
        column = quarter.get(field)
        if isinstance(column, list) and not any(column):
            quarter.pop(field)
    del out["q4EpsSources"][end]
    if not out["q4EpsSources"]:
        del out["q4EpsSources"]
    return out
