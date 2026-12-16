"""Reviewed quarterly disclosures. Each layout is bound to a specific EDGAR table.

Dates, units, columns and labels were checked against the original filing. A
different grid needs review even if the same EPS appears somewhere else.
"""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

import build_financials as fin
from refresh_sec_eps_gaps import eligible
from review_historical_q4 import Filing, check_row, grid_id, one, releases, require
from review_historical_sec_rows import FIELDS

K = "10-K"
Q = "10-Q"
EX = "8-K Item 2.02 EX-99.1"
EPS = ("epsBasic", "epsDiluted")
CIKS = {"ACRE": 1529377, "QTRX": 1503274, "FLGT": 1674930, "HXL": 717605, "ACNT": 95953}


class Layout(NamedTuple):
    filing: Filing
    form: str
    # Ordered quarterly ends only. The remaining columns are annual or YTD.
    ends: tuple[str, ...]
    width: int
    rows: tuple[int, ...]  # FIELDS order. A repeated row explicitly says basic AND diluted.
    money: int = 1000
    shares: int = 1000
    annual: int | None = None  # first annual column, if present
    decimals: int = 0  # displayed precision of income and shares in the table units


class Pair(NamedTuple):
    symbol: str
    end: str
    original: Layout
    comparator: Layout

    kind = "quarterly"

    @property
    def cik(self):
        return CIKS[self.symbol]


def read_column(html, layout, end):
    """Return direct quarterly amounts and, separately, any annual cross-check."""
    require(layout.ends.count(end) == 1 and len(layout.rows) in (4, 6), "no reviewed quarter column")
    if layout.annual is not None:
        require(layout.annual >= len(layout.ends), "annual column overlaps quarter")
    i = layout.ends.index(end)
    table = one((t for t in releases.tables_of(html)
                 if len(t) > max(layout.rows) and grid_id([t]) == layout.filing.grid), "reviewed statement")
    # Some iXBRL spacer cells contain U+200B. Authenticate before normalizing.
    rows = []
    for number in layout.rows:
        cells = [c.replace("\u200b", "") for c in table[number]]
        # The ACNT consolidated sales total has no label, below the two segments.
        if not rows and layout.filing.name.startswith("synl-"):
            cells.insert(0, "Net sales")
        _, amounts = releases.row_of(cells)
        require(len(amounts) == layout.width, "wrong statement width")
        rows.append(amounts)

    def column(index):
        result = {}
        for field, row in zip(FIELDS[:len(rows)], rows, strict=True):
            value = row[index]
            require(fin.finite_number(value) is not None, "missing statement cell")
            if field in EPS:
                require(abs(value) < 1000, "unexpected EPS magnitude")
                result[field] = value
            else:
                scaled = Decimal(str(value)) * (layout.shares if field.endswith("Shares") else layout.money)
                require(scaled == int(scaled), "fractional amount")
                result[field] = int(scaled)
        return result

    annual = None
    if layout.annual is not None:
        annual = column(layout.annual + i if layout.form == EX else layout.annual)
    return column(i), annual


def reconcile(source, layout):
    """Reject a half-cent tie or a rounding interval spanning a half-cent boundary."""
    require(0 < source["basicShares"] <= source["dilutedShares"], "common share basis")
    half_unit = Decimal("0.5").scaleb(-layout.decimals)
    for field, shares in zip(EPS, ("basicShares", "dilutedShares"), strict=True):
        reported = Decimal(str(source[field]))
        for direction in (-1, 1):
            income = Decimal(source["netIncome"]) + half_unit * layout.money * direction
            for side in (-1, 1):
                count = Decimal(source[shares]) + half_unit * layout.shares * side
                require(count > 0 and abs(income / count - reported) < Decimal("0.005"),
                        "ambiguous EPS rounding or share basis")


def continuous(series, i, shares):
    # Require both nearest SEC counts within a factor of 1.10, skipping only a blank Q4.
    for step in (-1, 1):
        for distance in (1, 2):
            j = i + step * distance
            require(0 <= j < len(series["end"]) and series["src"][j] == "sec", "missing share neighbour")
            a, b = sorted((j, j - step))
            require(80 <= (date.fromisoformat(series["end"][b]) - date.fromisoformat(series["end"][a])).days <= 100
                    and series["fq"][b] == series["fq"][a] % 4 + 1
                    and series["fy"][b] == series["fy"][a] + (series["fq"][a] == 4), "fiscal discontinuity")
            other = series["values"]["dilutedShares"][j]
            if distance == 1 and series["fq"][j] == 4 and other is None:
                continue
            require(fin.finite_number(other) and other > 0 and 10 * max(other, shares) <= 11 * min(other, shares),
                    "discontinuous diluted shares")
            break


def issuer(doc, symbol, tickers):
    require(eligible(doc, symbol) and doc.get("foreignReporter") is False and doc.get("fyEndMonth") == 12
            and doc.get("split") == {"adjusted": False, "events": []}, "unverified issuer or split basis")
    require(tickers["fields"] == ["cik", "name", "ticker", "exchange"]
            and one((r[0] for r in tickers["data"] if r[2] == symbol), "ticker") == CIKS[symbol], "issuer mismatch")


def candidate(doc, pair, tickers, exhibits, today):
    issuer(doc, pair.symbol, tickers)
    end = pair.end
    year, fq = int(end[:4]), int(end[5:7]) // 3
    start = date(year, fq * 3 - 2, 1)
    first, second = pair.original, pair.comparator
    require(first.filing.accession != second.filing.accession and first.filing.grid != second.filing.grid,
            "same filing or table")
    require(end < first.filing.filed < second.filing.filed <= today, "confirmation filing not available")
    forms = first.form, second.form
    require(forms in ((K, K), (EX, K), (EX, EX)) if fq == 4 else forms == (Q, Q), "wrong filing type")
    if forms == (Q, Q):
        require(first.ends[0] == end and second.ends[1] == end, "not original and comparative columns")
    stored = fin.read_sections(doc)
    series = doc["quarterly"]
    i = check_row(series, year, end, fq)
    values = series["values"]
    require(i > 0 and series["end"][i - 1] == (start - timedelta(days=1)).isoformat(), "wrong quarter start")
    require(all(values[k][i] is None for k in EPS), "existing EPS")
    require(not any(end in (doc.get(k) or {}) for k in ("q4EpsSources", "secQ4EpsFacts", "epsOverrides"))
            and not any(r["end"] == end for r in stored["revisions"]), "existing receipt or revision")

    source, annual = read_column(exhibits[first.filing.accession], first, end)
    confirmation, comparison = read_column(exhibits[second.filing.accession], second, end)
    require(all(source[k] == v for k, v in confirmation.items()), "conflicting filings")
    require(all(values[k][i] == source[k] for k in ("revenue", "netIncome")), "stored revenue or net income differs")
    reconcile(source, first)
    continuous(series, i, source["dilutedShares"])
    shares = values["dilutedShares"][i]
    if fq == 4:
        require(shares is None and annual, "unexpected Q4 shares or missing annual")
        # ACRE's quarterly note has the same four statement amounts, but
        # no share counts or annual column. Both are cross-checked separately.
        if forms == (EX, K):
            require(set(confirmation) == set(FIELDS[:4]) and comparison is None, "unexpected note layout")
        else:
            require(source == confirmation and annual == comparison, "share or annual conflict")
        j = check_row(doc["annual"], year, end)
        require(all(doc["annual"]["values"][k][j] == annual[k] for k in (*FIELDS[:4], "dilutedShares")),
                "stored annual statement differs")
    else:
        require(source == confirmation and shares == source["dilutedShares"], "quarter share mismatch")

    result = deepcopy(doc)
    out = result["quarterly"]
    filed = second.filing.filed
    for k in EPS:
        out["values"][k][i] = source[k]
    out.setdefault("epsQuality", [None] * len(series["end"]))[i] = {
        "epsBasic": "A", "epsDiluted": "A", "epsBasicFiled": filed, "epsDilutedFiled": filed}
    out.setdefault("epsFiling", [None] * len(series["end"]))[i] = {
        **first.filing.receipt(pair.cik), "method": first.form,
        "confirmedBy": {**second.filing.receipt(pair.cik), "method": second.form},
        "scope": "historical-sec-quarter-note" if fq == 4 else "historical-sec-statement",
        "grade": "A", "market": "US", "currency": "USD", "symbol": pair.symbol, "cik": f"{pair.cik:010d}",
        "reportedEnd": end, "start": start.isoformat(), "reported": source}
    fin.read_sections(result)
    return result


# Fixed review list, never ticker discovery. The 10-K notes read Q4 alongside
# Total Year (QTRX) or in the second fiscal-year block (ACRE). For ACRE
# the release supplies the weighted shares and full-year cross-check.
QTRX19 = Layout(
    Filing("0001558370-20-002676", "2020-03-13", "qtrx-20191231x10k.htm",
           "57959abe6f2191dfaf6a2de5aef02a957f25ce9ab50014d442f35fd2c464650e"),
    K, ('2019-03-31', '2019-06-30', '2019-09-30', '2019-12-31'), 5, (5, 19, 20, 20, 21, 21), 1000, 1, 4)
QTRX20 = Layout(
    Filing("0001558370-21-002469", "2021-03-05", "tmb-20201231x10k.htm",
           "f7aba1458a357d539ec7ecf04828da441b46ea38941d3d1ce0c769f92087062d"),
    K, ('2019-03-31', '2019-06-30', '2019-09-30', '2019-12-31'), 5, (5, 20, 21, 21, 22, 22), 1000, 1, 4)
# Item 2.02: acreq4-188k.htm
ACRE18 = Layout(
    Filing("0001529377-19-000008", "2019-02-21", "q4-18exhibit991.htm",
           "d98dead81da511dc2baef208ba0cba20e0c0ff5176a51e8ca0d916d824e1a3eb"),
    EX, ('2018-12-31',), 2, (6, 15, 17, 17, 19, 20), 1000, 1, 1)
ACRE19 = Layout(
    Filing("0001529377-20-000021", "2020-02-20", "acreq4-1910k.htm",
           "b1fb89d9702f2a8b86e9cc139f427f1efb94975c72c61bdf0953253c504b26b8"),
    K, ('2018-03-31', '2018-06-30', '2018-09-30', '2018-12-31'), 4, (10, 11, 12, 12))

# Three months only. Column two in the successor is the comparison, never YTD.
FLGT18Q3 = Layout(
    Filing("0001564590-18-028969", "2018-11-09", "flgt-10q_20180930.htm",
           "4405e3c82bd197a9d9429f94d3a119dac4830102e9aaf9dc944767738ee220ed"),
    Q, ('2018-09-30', '2017-09-30'), 4, (2, 16, 19, 20, 23, 24))
FLGT19Q1 = Layout(
    Filing("0001564590-19-018477", "2019-05-10", "flgt-10q_20190331.htm",
           "97eb85263d9c4eaf0dee82d8c00198dbb779b87186b65f2d57df428a663688ff"),
    Q, ('2019-03-31', '2018-03-31'), 2, (2, 16, 19, 20, 23, 24))
FLGT19Q2 = Layout(
    Filing("0001564590-19-031337", "2019-08-12", "flgt-10q_20190630.htm",
           "afc5e1860ad2ac4379893bde8582ac9c96a13a83fa55e9d7f257f008718ed540"),
    Q, ('2019-06-30', '2018-06-30'), 4, (2, 16, 19, 20, 23, 24))
FLGT19Q3 = Layout(
    Filing("0001564590-19-041962", "2019-11-08", "flgt-10q_20190930.htm",
           "34cd3d0315da6733f86a7daa5427e3cbd06db98d141a31038b50204124ec176c"),
    Q, ('2019-09-30', '2018-09-30'), 4, (2, 16, 19, 20, 23, 24))
FLGT20Q1 = Layout(
    Filing("0001564590-20-021956", "2020-05-06", "flgt-10q_20200331.htm",
           "814f59c6181c3259c82293c384261e65f71442bb9a2d669ee45f1850697d3aff"),
    Q, ('2020-03-31', '2019-03-31'), 2, (2, 16, 19, 20, 23, 24))
FLGT20Q2 = Layout(
    Filing("0001564590-20-036179", "2020-08-05", "flgt-10q_20200630.htm",
           "977e7b3b4b403f502121f5014a775ada30625310b0f0113c3ca01e9122558c3a"),
    Q, ('2020-06-30', '2019-06-30'), 4, (2, 16, 19, 20, 23, 24))
FLGT20Q3 = Layout(
    Filing("0001564590-20-052530", "2020-11-09", "flgt-10q_20200930.htm",
           "25b80aa5f39e3c2f156e17a40d1bff41031f92b1241e7ce4ee40176436a576f3"),
    Q, ('2020-09-30', '2019-09-30'), 4, (2, 17, 20, 21, 24, 25))
FLGT21Q2 = Layout(
    Filing("0001564590-21-042834", "2021-08-10", "flgt-10q_20210630.htm",
           "c090163923bdc1aa99701c0fe688b0a42eaa6a75419a73993f3b45f5c1432cb5"),
    Q, ('2021-06-30', '2020-06-30'), 4, (2, 19, 22, 23, 26, 27))

REVIEWS = {(p.symbol, p.end): p for p in (
    Pair("ACRE", "2018-12-31", ACRE18, ACRE19),
    Pair("QTRX", "2019-12-31", QTRX19, QTRX20),
    Pair("FLGT", "2018-09-30", FLGT18Q3, FLGT19Q3),
    Pair("FLGT", "2019-03-31", FLGT19Q1, FLGT20Q1),
    Pair("FLGT", "2019-06-30", FLGT19Q2, FLGT20Q2),
    Pair("FLGT", "2020-06-30", FLGT20Q2, FLGT21Q2),
)}
