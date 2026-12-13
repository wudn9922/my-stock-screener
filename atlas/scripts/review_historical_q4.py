"""Offline, reviewed *historical SEC* gaps only. Never publish or update the source.

Supply --financials DIR, --tickers SEC company_tickers_exchange.json, and
--exhibits DIR containing the raw EDGAR EX-99.1 files named <accession>.htm.
Default: report only. --apply-to NEW_DIR stages copies outside the checkout.
"""
import argparse
from copy import deepcopy
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

import backfill_q4_eps_8k as releases
import build_financials as fin
from refresh_sec_eps_gaps import eligible


class Filing(NamedTuple):
    accession: str
    filed: str
    name: str
    grid: str

    def receipt(self, cik):
        base = releases.ARCHIVE_URL.format(cik=cik, folder=self.accession.replace("-", ""))
        return {"accession": self.accession, "filingDate": self.filed, "url": base + self.name}


class Review(NamedTuple):
    cik: int
    start: str
    end: str
    unit: int
    original: Filing
    comparator: Filing


# Two independent issuer-level GAAP columns, never a tracker/class allocation.
# Each pair names the original quarter and the next annual release's comparison.
REVIEWS = {
    "AMD": Review(2488, "2022-09-25", "2022-12-31", 1_000_000,
                  Filing("0000002488-23-000007", "2023-01-31", "q42022991final.htm",
                         "9c4444d5dccf5ec0a7b0ae602766da582e40a7543c303248b1ad250c4f637ea8"),
                  Filing("0000002488-24-000009", "2024-01-30", "q42023991final.htm",
                         "7c131a0a2e87426c37bc9b9426a498eef937bb7e676d5b6e372781ef41b43444")),
    "ENPH": Review(1463101, "2022-10-01", "2022-12-31", 1_000,
                   Filing("0001463101-23-000015", "2023-02-07", "a2022q4exx991pressrelease.htm",
                         "1e4a1d8c53f974371fd947e147a56c40110a0a0882e6b96d28649f8049ec1776"),
                   Filing("0001463101-24-000013", "2024-02-06", "a2023q4exx991pressrelease.htm",
                         "b5de4bc1631e306b7757a5120ea96f8bfbb68a86f3fe2cc65c886428695e3e8a")),
    "AA": Review(1675149, "2024-10-01", "2024-12-31", 1_000_000,
                 Filing("0000950170-25-007765", "2025-01-22", "aa-ex99_1.htm",
                         "91c7983d76b5ed5e70c61dc6bc703cb7dfcb12b243838e1f666635c6f4896a46"),
                 Filing("0001193125-26-019438", "2026-01-22", "aa-ex99_1.htm",
                         "edf7b0f2ed7722014820bf9674469d11508a5c6d5c74bbf940ca550e9897398d")),
}

FIELDS = ("revenue", "netIncome", "epsBasic", "epsDiluted")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def one(items, label):
    matches = list(items)
    require(len(matches) == 1, "missing or ambiguous " + label)
    return matches[0]


def grid_id(tables):
    # Authenticate both reviewed inputs, not just filenames or matching numbers.
    # EDGAR adds volatile scripts outside the tables. Pin their text and column layout only.
    data = json.dumps([(t, t.spans) for t in tables]).encode()
    return hashlib.sha256(data).hexdigest()


def reported(html, symbol, comparative):
    """Only the two reviewed statement layouts. No inferred EPS or scale search."""
    review = REVIEWS[symbol]
    tables = releases.tables_of(html)
    filing = review.comparator if comparative else review.original
    require(grid_id(tables) == filing.grid, "unreviewed table grid")
    target = "December31," + review.end[:4]
    separate = symbol == "AA"

    def column(annual):
        if separate:
            heading = ["Year Ended" if annual else "Quarter Ended"]
            dates = 2 if annual else 3
            revenue = "Sales"
        else:
            heading = ["Three Months Ended", "Year Ended"]
            dates = 4 if symbol == "AMD" and not comparative else 5
            revenue = "Net revenue" if symbol == "AMD" else "Net revenues"
        table = one((t for t in tables if len(t) >= 4 and list(filter(None, t[1])) == heading
                     and releases.row_of(t[3])[0] == revenue), "consolidated statement")
        headers = [c.replace(" ", "") for c in table[2] if c]
        position = (2 if comparative else 0)  # Q4 vs the prior Q4 in the next year's release
        if annual:
            position = dates - (1 if comparative else 2)
        require(len(headers) == dates and headers[position] == target, "wrong period column")
        rows = [releases.row_of(c) for c in table if any(c)]
        labels = [label for label, _ in rows]

        def row(label):
            return one((i for i, v in enumerate(labels) if v == label), label)

        if separate:
            net = "Net income" if comparative else "Net income (loss)"
            net_index = row(net.upper() + " ATTRIBUTABLE TO ALCOA CORPORATION")
            h = row("EARNINGS PER SHARE ATTRIBUTABLE TO ALCOA CORPORATION COMMON SHAREHOLDERS(1):")
            require(labels[h+1:h+6] == ["Basic:", net, "Average number of common shares", "Diluted:", net],
                    "not common shareholders' total EPS")
            basic, diluted = h + 2, h + 5
        else:
            net_index = row("Net income")
            h = row("Earnings per share" if symbol == "AMD" else "Net income per share:")
            require(labels[h+1:h+3] == ["Basic", "Diluted"], "not total EPS")
            basic, diluted = h + 1, h + 2
        columns = [rows[i][1] for i in (row(revenue), net_index, basic, diluted)]
        require(all(len(values) == dates and values[position] is not None for values in columns),
                "missing statement cell")
        sales, net_income, basic, diluted = (values[position] for values in columns)
        require(all(0 < abs(v) < 1000 for v in (basic, diluted)),
                "unreviewed EPS magnitude")
        return sales * review.unit, net_income * review.unit, basic, diluted

    return column(False), column(True)


def check_row(series, year, end, fq=None):
    ends = series["end"]
    require(ends == sorted(set(ends)), "duplicate or unordered ends")
    index = one((i for i, y in enumerate(series["fy"]) if y == year
                 and (fq is None or series["fq"][i] == fq)), "fiscal label")
    require(len(series["fy"]) == len(ends) and (fq is None or len(series["fq"]) == len(ends)),
            "bad fiscal labels")
    require(ends[index] == end and series["src"][index] == "sec", "wrong fiscal end or source")
    for name, values in series.items():
        if name not in {"fy", "fq", "src", "end", "derived", "values"}:
            require(isinstance(values, list) and len(values) == len(ends) and values[index] is None,
                    "existing period metadata: " + name)
    return index


def candidate(doc, tickers, exhibits, today):
    """Return an independent candidate or None if already populated. Never modify inputs."""
    key = doc["symbol"]
    require(key in REVIEWS, "not reviewed")
    review = REVIEWS[key]
    end = review.end
    year = int(end[:4])
    require(tickers["fields"] == ["cik", "name", "ticker", "exchange"]
            and one((r[0] for r in tickers["data"] if r[2] == key), "ticker") == review.cik, "issuer mismatch")
    require(eligible(doc, key) and doc.get("foreignReporter") is False
            and doc.get("fyEndMonth") == 12 and doc.get("split") == {"adjusted": False, "events": []},
            "unverified issuer, currency or share basis")
    require(end < review.original.filed < review.comparator.filed <= today, "filing not available")
    stored = fin.read_sections(doc)
    q = doc["quarterly"]
    a = doc["annual"]
    if end in q["end"] and any(q["values"][f][q["end"].index(end)] is not None for f in FIELDS[2:]):
        return None
    require(not any(end in doc.get(k, {}) for k in ("q4EpsSources", "secQ4EpsFacts", "epsOverrides"))
            and not any(r["end"] == end for r in stored["revisions"]), "existing receipt or revision")
    i = check_row(q, year, end, 4)
    j = check_row(a, year, end)
    prev = (date.fromisoformat(review.start) - timedelta(days=1)).isoformat()
    require(check_row(q, year, prev, 3) == i - 1 and i + 1 < len(q["end"]), "not historical consecutive Q4")
    original = reported(exhibits[review.original.accession], key, False)
    confirmation = reported(exhibits[review.comparator.accession], key, True)
    require(original == confirmation, "conflicting filings")
    quarter, annual = original
    require(tuple(q["values"][k][i] for k in FIELDS[:2]) == quarter[:2]
            and tuple(a["values"][k][j] for k in FIELDS) == annual, "inconsistent SEC quarter or year")
    result = deepcopy(doc)
    first = review.original.receipt(review.cik)
    second = review.comparator.receipt(review.cik)
    releases.apply_fill(result, {end: dict(first, epsBasic=quarter[2], epsDiluted=quarter[3],
                                           verified={"status": "confirmed"})})
    # A grade requires BOTH releases. Never let historical consumers use it before the second.
    quality = result["quarterly"]["epsQuality"][i]
    quality.update(epsBasicFiled=review.comparator.filed, epsDilutedFiled=review.comparator.filed,
                   epsDilutedSource="SEC 8-K EX-99.1", epsDilutedEnd=end)
    result["q4EpsSources"][end].update(symbol=key, cik=f"{review.cik:010d}", start=review.start, reportedEnd=end,
                                      confirmedBy=second, scope="historical-sec-q4", currency="USD",
                                      reported=dict(zip(FIELDS, quarter, strict=True)))
    fin.read_sections(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--financials", type=Path, required=True)
    parser.add_argument("--tickers", type=Path, required=True)
    parser.add_argument("--exhibits", type=Path, required=True)
    parser.add_argument("--apply-to", type=Path, help="new local staging folder outside the repository")
    args = parser.parse_args()
    tickers = json.loads(args.tickers.read_text(encoding="utf-8"))
    copies = {}
    for symbol, review in REVIEWS.items():
        try:
            doc = json.loads((args.financials / (symbol + ".json")).read_text(encoding="utf-8"))
            require(doc["symbol"] == symbol, "symbol mismatch")
            exhibits = {f.accession: (args.exhibits / (f.accession + ".htm")).read_text(encoding="utf-8")
                        for f in (review.original, review.comparator)}
            result = candidate(doc, tickers, exhibits, date.today().isoformat())
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            parser.error(f"{symbol}: no candidate ({exc})")
        if result is None:
            print(symbol, "existing EPS; unchanged")
        else:
            copies[symbol] = result
            print(symbol, "candidate only", json.dumps(result["q4EpsSources"][review.end]))
    if args.apply_to:
        target = args.apply_to.resolve()
        if target.is_relative_to(Path(releases.REPO)) or target.is_relative_to(args.financials.resolve()):
            parser.error("staging must be outside both the checkout and the source")
        target.mkdir(exist_ok=False)
        for symbol, result in copies.items():
            fin.write_atomic(str(target / (symbol + ".json")), result)


if __name__ == "__main__":
    main()
