"""Read-only, manually reviewed TW basic EPS preview. No download, file write or publisher.

Pass --financials DIR (existing financials), --registry t187ap03_L.json,
--cache tw-finmind.json and --reports DIR with the four issuer PDFs named
3715-2022Q3.pdf, 3715-2023Q3.pdf, 3716-2024Q3.pdf and 3716-2025Q3.pdf.
The PDF pins bind the inspected cells to the exact originals; a changed PDF,
even at the same URL, requires review. Nothing here infers EPS by subtraction.
"""
import argparse
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path

import build_financials as fin
import build_fundamentals_tw_finmind as fm

# Date both reports were actually retrieved from each issuer. NOT the filing
# date. Use the next whole day as the earliest usable day for date-only charts.
OBSERVED = date(2026, 12, 13)


@dataclass(frozen=True)
class Report:
    issuer: str
    approved: str
    href: str
    digest: str
    eps: str


@dataclass(frozen=True)
class Review:
    business_id: str
    listed: str
    conversion: str
    page: int
    share_note_page: int
    assets: int
    parent_thousands: int
    shares_thousands: int
    ytd_eps: str
    current: Report
    comparative: Report


# Both are common-control reorganizations. The consolidated income statement
# explicitly covers July–September on the holding company's ordinary-share
# basis in *both* reports (first numeric column, then second). Never apply
# another conversion or treat 9-month FinMind revenue / profit as Q3.
REVIEWS = {
    "3715.TW": Review(
        "90302792", "20220825", "定穎電子 1:1", 7, 45, 20511931000, 121994, 277541, "1.66",
        Report("定穎投資控股股份有限公司", "2022-11-03",
               "https://www.dynaholding.com/file/%E4%B8%AD%E6%96%87%E8%B2%A1%E5%A0%B12022Q3.pdf",
               "3eff83cf829749b71b9f47db564e69e70a48a6140fa81ad770e50ddf89f5a3dc", "0.44"),
        Report("定穎投資控股股份有限公司", "2023-11-03",
               "https://www.dynaholding.com/file/2024/7-1.%E5%AE%9A%E7%A9%8E%E6%8A%95%E6%8E%A7-"
               "112%E5%B9%B4%E7%AC%AC%E4%B8%89%E5%AD%A3%E5%90%88%E4%BD%B5%E8%B2%A1%E5%A0%B1.pdf",
               "049d7ac1da9719a286887e989d277bd276f7b4e27f5873962ae57abe469961f1", "0.44")),
    # The 2025 report's cover and note 1 explicitly link the old and new names.
    "3716.TW": Review(
        "00227087", "20240902", "中國化學製藥 1:0.5", 10, 42, 12525171000, 73514, 148627, "1.75",
        Report("中化投資控股股份有限公司", "2024-11-08",
               "https://www.cenra.com/uploads/images/Invester/financial-report/consolidated/2024Q3-CENRA.pdf",
               "7558fd13f7c966e026c7fdc50add8b4382a40598f2cd8fdef37b1dacd911624c", "0.49"),
        Report("中化控股股份有限公司", "2025-11-11",
               "https://www.cenra-pharma.com/uploads/images/Invester/financial-report/consolidated/2025Q3.pdf",
               "c9491f46d2d543f2bcc04407e275f80d812147fe46bcc1a6b6890cbf21009c34", "0.49")),
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect_cache(cache):
    for key, expected in (("dataset", fm.DATASET), ("source", fm.SOURCE), ("fields", fm.FIELDS), ("units", fm.UNITS)):
        require(cache.get(key) == expected, "FinMind " + key)
    axis = cache["seasons"]
    require(isinstance(axis, list) and axis == sorted(set(axis)), "FinMind season axis")
    return fm.load_store(cache)


def preview(symbol, document, registry, store, reports, now):
    """Return a proposed copy and one field receipt. Reject ambiguous identity,
    unreviewed periods and changed evidence. Inputs are never mutated."""
    require(symbol in REVIEWS, "unreviewed symbol")
    r = REVIEWS[symbol]
    code = symbol.split(".")[0]
    fy = int(r.listed[:4])
    start, end = f"{fy}-07-01", f"{fy}-09-30"
    require(now.tzinfo is not None, "missing clock offset")
    now = now.astimezone(timezone.utc)
    require(now.date() >= OBSERVED, "evidence not yet observed")
    rows = [row for row in registry if row["公司代號"] == code]
    require(len(rows) == 1 and rows[0]["營利事業統一編號"] == r.business_id
            and rows[0]["公司名稱"] == r.comparative.issuer
            and rows[0]["成立日期"] == rows[0]["上市日期"] == r.listed, "issuer identity")
    fin.read_sections(document)
    require(document["symbol"] == symbol and document["market"] == "TW" and document["currency"] == "TWD"
            and document["foreignReporter"] is False and document["fyEndMonth"] == 12, "report identity")
    require(document["split"]["adjusted"] is False and all(
        document[key]["events"] == [] for key in ("split", "twSplits", "capitalReductions", "stockDividends")
    ), "unreviewed share basis")
    q = document["quarterly"]
    ends = q["end"]
    require(ends == sorted(set(ends)) and end in ends and end < ends[-1], "historical end")
    require(all(len(q[key]) == len(ends) for key in ("fy", "fq", "src"))
            and list(zip(q["fy"], q["fq"], strict=True)).count((fy, 3)) == 1, "ambiguous fiscal period")
    require(not {"currency-changed", "quarterly-ytd-suspected"}.intersection(document["quality"]["issues"]),
            "report under review")
    i = ends.index(end)
    require(q["fy"][i] == fy and q["fq"][i] == 3 and q["src"][i] == fm.SRC
            and q["values"]["totalAssets"][i] == r.assets, "quarter or balance sheet mismatch")
    old = q["values"]["epsBasic"][i]
    if old is not None:
        require(Decimal(str(old)) == Decimal(r.current.eps), "existing EPS differs")
        return document, None
    require(not any(c["period"] == "quarterly" and c["end"] == end and c["field"] == "epsBasic"
                    for c in document.get("sourceCorrections", [])), "prior correction")
    require(all(q["values"][key][i] is None for key in ("revenue", "netIncome")), "changed P&L scope")
    for key in ("epsQuality", "fieldSrc"):
        if key in q:
            require(len(q[key]) == len(ends) and (q[key][i] is None or isinstance(q[key][i], dict))
                    and not {"epsBasic", "epsBasicFiled"}.intersection(q[key][i] or {}), "prior provenance")
    facts = []
    for offset, report in enumerate((r.current, r.comparative)):
        filename = f"{code}-{fy + offset}Q3.pdf"
        require(hashlib.sha256((reports / filename).read_bytes()).hexdigest() == report.digest,
                "unreviewed issuer PDF: " + filename)
        facts.append(dict(issuer=report.issuer, boardApproved=report.approved, href=report.href,
                          page=r.page, column=offset + 1, eps=report.eps))
    require(end < r.current.approved < r.comparative.approved < OBSERVED.isoformat(), "publication order")
    fetch = date.fromisoformat(store["fetch"][code][0])
    require(date.fromisoformat(r.comparative.approved) < fetch <= now.date(), "cache observation")
    periods = store["data"][code]
    require(f"{fy}Q2" not in periods and f"{fy}Q3" in periods, "FinMind quarter coverage changed")
    raw = periods[f"{fy}Q3"][fm.FIELD_AT["eps"]]
    # Independent check of consolidated basic EPS, not a substitute for row 9750.
    check = (Decimal(r.parent_thousands) / r.shares_thousands).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    require(raw is not None and Decimal(str(raw)) == check == Decimal(r.current.eps) == Decimal(r.comparative.eps)
            and check != Decimal(r.ytd_eps), "quarterly EPS not corroborated")
    # This column is the date-only availability guard in peRiver. No claim
    # about the earlier statutory filing time or a historical as-of grade.
    usable = (now.date() + timedelta(days=1)).isoformat()
    receipt = dict(period="quarterly", start=start, end=end, field="epsBasic", old=None, new=raw,
                   symbol=symbol, businessId=r.business_id, source="FinMind", cacheObserved=fetch.isoformat(),
                   seenAt=now.isoformat(), firstUsable=usable, pdfObserved=OBSERVED.isoformat(),
                   concept="9750", scope="consolidated-quarter", unit="TWD/ordinary-share",
                   commonControl=r.conversion, shareNotePage=r.share_note_page,
                   weightedOrdinaryShares=r.shares_thousands * 1000, reports=facts)
    candidate = deepcopy(document)
    block = candidate["quarterly"]
    block["values"]["epsBasic"][i] = raw
    for key, field, value in (("fieldSrc", "epsBasic", fm.SRC), ("epsQuality", "epsBasicFiled", usable)):
        column = block.setdefault(key, [None] * len(ends))
        column[i] = {**(column[i] or {}), field: value}
    candidate.setdefault("sourceCorrections", []).append(receipt)
    return candidate, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("financials", "registry", "cache", "reports"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    registry = json.loads(args.registry.read_bytes())
    store = inspect_cache(json.loads(args.cache.read_bytes()))
    now = datetime.now(timezone.utc)
    results = []
    for symbol in REVIEWS:
        document = json.loads((args.financials / (symbol + ".json")).read_bytes())
        candidate, receipt = preview(symbol, document, registry, store, args.reports, now)
        fin.read_sections(candidate)
        results.append({"symbol": symbol, "proposal": receipt})
    print(json.dumps({"dryRun": True, "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
