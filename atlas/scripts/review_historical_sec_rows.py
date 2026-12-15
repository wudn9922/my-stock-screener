"""Issuer-level total EPS read from reviewed SEC statement tables, not from lookalike XBRL tags."""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

import build_financials as fin
from review_historical_q4 import Filing, check_row, grid_id, one, releases, require
from refresh_sec_eps_gaps import eligible


class Statement(NamedTuple):
    filing: Filing
    year_row: int
    column: int
    value_rows: tuple[int, int, int, int, int, int]


class Review(NamedTuple):
    cik: int
    kind: str
    fq: int | None
    start: str
    end: str
    diluted_shares: int
    original: Statement
    comparator: Statement


# Revenue, attributable net income, EPS basic/diluted, weighted shares basic/diluted.
# Source fingerprints refer to the actual rendered consolidated statement, not a digest of selected EPS cells.
# Company Facts can omit FEIM's issuer extension or label these FLGT/LFST values "continuing";
# neither behavior warrants a general concept substitution. The filed tables report total EPS here.
REVIEWS = {
    ("FEIM", "2023-01-31"): Review(39020, "quarterly", 3, "2022-11-01", "2023-01-31", 9349198,
        Statement(Filing("0001185185-23-000229", "2023-03-17", "freqelec20230131_10q.htm",
                        "e02a39a95f0a3bd33831602b8d40026f8870907f476ea56c2399f8d2f48aebce"),
                  1, 0, (3, 16, 19, 19, 22, 22)),
        Statement(Filing("0001185185-24-000269", "2024-03-18", "freqelec20240131_10q.htm",
                        "7d580bbb7d24a8d0af6df90b3641377f200b475b0e08351dcbe2146768093fe6"),
                  1, 1, (3, 16, 19, 19, 22, 22))),
    ("FLGT", "2022-09-30"): Review(1674930, "quarterly", 3, "2022-07-01", "2022-09-30", 30867000,
        Statement(Filing("0000950170-22-022661", "2022-11-07", "flgt-20220930.htm",
                        "147be115d0efe395be6a07af1a9e9e3bfe16234a2df1c679c2d221f0bc4afbb9"),
                  2, 0, (3, 21, 24, 25, 28, 29)),
        Statement(Filing("0000950170-23-058512", "2023-11-03", "flgt-20230930.htm",
                        "d898104dba0b5df8384791b2f6db327c3e13731f329ff0bed47398cfaf2de1bd"),
                  2, 1, (3, 19, 22, 23, 26, 27))),
    ("FLGT", "2019-12-31"): Review(1674930, "annual", None, "2019-01-01", "2019-12-31", 18709000,
        Statement(Filing("0001564590-20-010617", "2020-03-13", "flgt-10k_20191231.htm",
                        "01e603f9fb232fac8065d302a6662eb83e4cd42bd970c0e9f4585d5bc4ba1be9"),
                  1, 0, (2, 16, 19, 20, 23, 24)),
        Statement(Filing("0001564590-21-011526", "2021-03-08", "flgt-10k_20201231.htm",
                        "71cc754cf1678c00fc6be65cf1fb5ceb6b752db9b8667e70c19d2f4cc98a551e"),
                  1, 1, (2, 17, 20, 21, 24, 25))),
    ("LFST", "2025-09-30"): Review(1845257, "quarterly", 3, "2025-07-01", "2025-09-30", 388895000,
        Statement(Filing("0001193125-25-269712", "2025-11-06", "lfst-20250930.htm",
                        "e374b1ca7ed6196436a51d32d37386125adc13a1faea63cd1eeaf738c44744c1"),
                  2, 0, (3, 18, 20, 21, 23, 24)),
        Statement(Filing("0001193125-26-449746", "2026-11-05", "lfst-20260930.htm",
                        "004f0481cf06a9e397dcee3327be52a6b336a98309e5a8c965280e8bdb1857e2"),
                  2, 1, (3, 18, 20, 21, 23, 24))),
}

FIELDS = ("revenue", "netIncome", "epsBasic", "epsDiluted", "basicShares", "dilutedShares")


def reported(html, statement, end, size):
    table = one((t for t in releases.tables_of(html) if len(t) > max(statement.value_rows)
                 and releases.row_of(t[statement.value_rows[0]])[0] in ("Revenue", "Revenues", "TOTAL REVENUE")
                 and grid_id([t]) == statement.filing.grid), "reviewed total EPS statement")
    years = list(filter(None, table[statement.year_row]))
    require(len(years) == size and years[statement.column] == end[:4], "wrong fiscal column")
    rows = [releases.row_of(table[i])[1] for i in statement.value_rows]
    require(all(len(row) == size and fin.finite_number(row[statement.column]) is not None for row in rows), "missing statement cell")
    amounts = {name: values[statement.column] for name, values in zip(FIELDS, rows, strict=True)}
    for name in ("revenue", "netIncome", "basicShares", "dilutedShares"):
        amounts[name] *= 1_000
    require(all(abs(amounts[k]) < 1000 for k in ("epsBasic", "epsDiluted"))
            and amounts["basicShares"] > 0 and amounts["dilutedShares"] >= amounts["basicShares"],
            "unreviewed EPS magnitude or common share basis")
    # Only use this ratio as a check on an already-reported total EPS. It is never output.
    for eps, shares in (("epsBasic", "basicShares"), ("epsDiluted", "dilutedShares")):
        amount = Decimal(str(amounts["netIncome"])) / Decimal(str(amounts[shares]))
        require(abs(amount - Decimal(str(amounts[eps]))) <= Decimal("0.005"), "EPS does not reconcile to attributable income")
    return amounts


def candidate(doc, key, review, tickers, exhibits, today):
    """Prove the exact existing null cells; return a changed copy (never mutate the inputs)."""
    require(eligible(doc, key) and doc.get("foreignReporter") is False
            and doc.get("split") == {"adjusted": False, "events": []}, "unverified issuer or share basis")
    require(tickers["fields"] == ["cik", "name", "ticker", "exchange"]
            and one((r[0] for r in tickers["data"] if r[2] == key), "ticker") == review.cik, "issuer mismatch")
    end = review.end
    original, comparator = review.original.filing, review.comparator.filing
    require(end < original.filed < comparator.filed <= today, "confirmation filing not available")
    stored = fin.read_sections(doc)
    series = doc[review.kind]
    # Stop for source alignment/grade/override metadata or even a non-EPS revision in the reviewed statement.
    i = check_row(series, int(end[:4]), end, review.fq)
    require(0 < i < len(series["end"]) - 1
            and series["end"][i - 1] == (date.fromisoformat(review.start) - timedelta(days=1)).isoformat(),
            "not a historical consecutive reporting period")
    quarterly_receipt = review.kind == "quarterly" and any(
        end in (doc.get(k) or {}) for k in ("q4EpsSources", "secQ4EpsFacts"))
    require(not quarterly_receipt and end not in (doc.get("epsOverrides") or {})
            and not any(r["end"] == end and r["period"] == review.kind for r in stored["revisions"]),
            "existing period revision or receipt")
    values = series["values"]
    require(all(values[k][i] is None for k in ("epsBasic", "epsDiluted")), "EPS already populated")
    size = 2 if review.kind == "annual" else 4
    source = reported(exhibits[original.accession], review.original, end, size)
    require(source == reported(exhibits[comparator.accession], review.comparator, end, size), "conflicting filings")
    require(all(values[k][i] == source[k] for k in ("revenue", "netIncome")), "filing does not match stored statement")
    require(values["dilutedShares"][i] == review.diluted_shares
            and abs(source["dilutedShares"] - review.diluted_shares) < 500, "inconsistent common share basis")

    result = deepcopy(doc)
    out = result[review.kind]
    for k in ("epsBasic", "epsDiluted"):
        out["values"][k][i] = source[k]
    out.setdefault("epsQuality", [None] * len(series["end"]))[i] = {
        "epsBasic": "A", "epsDiluted": "A", "epsBasicFiled": comparator.filed, "epsDilutedFiled": comparator.filed}
    out.setdefault("epsFiling", [None] * len(series["end"]))[i] = {
        **original.receipt(review.cik), "confirmedBy": comparator.receipt(review.cik),
        "scope": "historical-sec-statement", "method": "10-K" if review.kind == "annual" else "10-Q",
        "grade": "A", "market": "US", "currency": "USD", "symbol": key, "cik": f"{review.cik:010d}",
        "reportedEnd": end, "start": review.start,
        "reported": {k: (review.diluted_shares if k == "dilutedShares" else source[k])
                     for k in FIELDS if k != "basicShares"}}
    fin.read_sections(result)
    return result
