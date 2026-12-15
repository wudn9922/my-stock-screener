"""Null-only EPS from individually checked, signed issuer reports; no network.

The regular FinMind financials build may materialize these fixed receipts, but
does not use them to infer other quarters. For an isolated, local replay run
this module with --financials DIR and --apply-to NEW_DIR.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import build_financials as fin
from build_valuation_us import write_atomic
from preview_tw_historical_eps import REVIEWS as ORIGINAL_REVIEWS

SOURCE = "Taiwan issuer consolidated filing"
FIELD_SOURCE = "issuer"
OBSERVED = date(2026, 12, 15)


@dataclass(frozen=True)
class Filing:
    url: str
    sha256: str | None
    page: int
    column: int
    values: tuple[float, ...]


@dataclass(frozen=True)
class Receipt:
    end: str
    asset_anchor: int
    issuer: str
    original: Filing
    comparative: Filing
    fields: tuple[str, ...] = ("epsBasic", "epsDiluted")

    @property
    def start(self):
        end = date.fromisoformat(self.end)
        return end.replace(month=end.month - 2, day=1).isoformat()


def from_original(symbol, end, fields):
    review = ORIGINAL_REVIEWS[symbol]
    return Receipt(end, review.assets, review.current.issuer, *(
        Filing(report.href, report.digest, review.page, column, (float(report.eps),) * len(fields))
        for column, report in enumerate((review.current, review.comparative), 1)
    ), fields)


RECEIPTS = {
    # Same holding-company share basis in current and subsequent statements.
    "3715.TW": from_original("3715.TW", "2022-09-30", ("epsBasic", "epsDiluted")),
    "3716.TW": from_original("3716.TW", "2024-09-30", ("epsBasic", "epsDiluted")),
    "6835.TW": Receipt(
        "2022-06-30", 2_737_602_000, "圓裕企業股份有限公司",
        Filing("https://www.cmi.com.tw/download/111%E5%B9%B4-%E7%AC%AC%E4%BA%8C%E5%AD%A3%E5%90%88%E4%BD%B5%E8%B2%A1%E5%A0%B1/?wpdmdl=5471",
               "8ee5c5153eef78c17032b39be1200dd53a959eddb4224e3dec6bbb697c6fa9ce", 5, 1, (1.15, 1.15)),
        Filing("https://www.cmi.com.tw/download/112%E5%B9%B4-%E7%AC%AC%E4%BA%8C%E5%AD%A3%E5%90%88%E4%BD%B5%E8%B2%A1%E5%A0%B1/?wpdmdl=5916",
               "d7eaae25e6007735b95fd59f800c08cdb3da034b93b03042a19cc87e703e0cce", 5, 2, (1.15, 1.15)),
    ),
    # Both signed filings give 9750=.85 / 9850=.83 for Apr–Jun 2024 and
    # identify code 7717. Both balance sheets pin June assets at NTD 791,283,000.
    # The issuer PDFs were reviewed in the indexed document renderer; no binary
    # hash is asserted where the raw host did not serve the PDF to this runner.
    "7717.TWO": Receipt(
        "2024-06-30", 791_283_000, "英屬開曼群島商萊德光電股份有限公司",
        Filing("https://file.lightel-ky.com/FinancialStatements/Group2024Q2.pdf", None, 12, 1, (.85, .83)),
        Filing("https://file.lightel-ky.com/FinancialStatements/Group2025Q2.pdf", None, 12, 2, (.85, .83)),
    ),
}
FIELDS = ("epsBasic", "epsDiluted")


def at(series, field, i):
    return series["values"].get(field, [None] * len(series["end"]))[i]


def position(document, symbol, receipt):
    if (document.get("symbol") != symbol or document.get("market") != "TW" or document.get("currency") != "TWD"
            or document.get("fyEndMonth") != 12 or document.get("foreignReporter") is not False):
        raise ValueError("issuer or fiscal basis mismatch")
    if (document.get("split", {}).get("adjusted") is not False
            or any(document.get(key, {}).get("events") != [] for key in
                   ("split", "twSplits", "capitalReductions", "stockDividends"))):
        raise ValueError("unreviewed share basis")
    if {"currency-changed", "quarterly-ytd-suspected"}.intersection(document.get("quality", {}).get("issues", [])):
        raise ValueError("financial basis is flagged")
    fin.read_sections(document)
    row = document["quarterly"]
    ends = row["end"]
    if ends != sorted(set(ends)) or receipt.end not in ends[:-1]:
        raise ValueError("exact existing historical period required")
    i = ends.index(receipt.end)
    year, quarter = fin.fiscal_quarter(receipt.end, 12)
    labels = list(zip(row["fy"], row["fq"], strict=True))
    if (labels[i] != (year, quarter) or labels.count((year, quarter)) != 1 or row["src"][i] != "finmind"
            or at(row, "totalAssets", i) != receipt.asset_anchor
            or any(at(row, key, i) is not None for key in ("revenue", "netIncome"))):
        raise ValueError("period or issuer asset anchor changed")
    for name in ("fieldSrc", "epsQuality"):
        if name in row and (len(row[name]) != len(ends) or any(x is not None and not isinstance(x, dict) for x in row[name])):
            raise ValueError("unreadable field provenance")
    return row, i


def merge_source(row, i, field, value, first_usable):
    length = len(row["end"])
    row["values"].setdefault(field, [None] * length)[i] = value
    source = row.setdefault("fieldSrc", [None] * length)
    source[i] = {**(source[i] or {}), field: FIELD_SOURCE}
    quality = row.setdefault("epsQuality", [None] * length)
    quality[i] = {**(quality[i] or {}), field + "Filed": first_usable}


def materialize(document, symbol, now):
    """Return a changed document or the unchanged input plus an audit reason."""
    try:
        receipt = RECEIPTS[symbol]
        if now.tzinfo is None:
            raise ValueError("clock must include a zone")
        observed = now.astimezone(timezone.utc).date()
        if observed < OBSERVED or receipt.original.values != receipt.comparative.values:
            raise ValueError("evidence not available")
        row, i = position(document, symbol, receipt)
        if any(at(row, key, i) is not None for key in FIELDS):
            return document, "existing_eps"
        # A late-known blank would otherwise disappear from the last-4 selection.
        # Restrict this opt-in to rows with no EPS in its preceding four slots:
        # hiding this *old* blank then cannot reveal an earlier usable TTM.
        if any(at(row, key, prev) is not None for prev in range(max(0, i - 4), i) for key in FIELDS):
            raise ValueError("earlier EPS window no longer matches")
        audited = document.get("sourceCorrections", [])
        if any(x["period"] == "quarterly" and x["end"] == receipt.end and x["field"] in FIELDS for x in audited):
            raise ValueError("prior EPS correction")
        for name in ("epsQuality", "fieldSrc"):
            provenance = (row.get(name, [None] * len(row["end"]))[i] or {})
            if any(key.startswith(FIELDS) for key in provenance):
                raise ValueError("prior EPS provenance")
        usable = (observed + timedelta(days=1)).isoformat()
        result = deepcopy(document)
        official = result["quarterly"]
        for field, value in zip(receipt.fields, receipt.original.values, strict=True):
            merge_source(official, i, field, value, usable)
            result.setdefault("sourceCorrections", []).append(dict(
                period="quarterly", start=receipt.start, end=receipt.end, field=field,
                old=None, new=value, source=SOURCE, seenAt=now.isoformat(), firstUsable=usable,
                issuer=receipt.issuer, symbol=symbol, scope="consolidated-single-quarter",
                unit="TWD/ordinary-share", concept="9750" if field == "epsBasic" else "9850",
                filings=[{**asdict(filing), "values": list(filing.values)}
                         for filing in (receipt.original, receipt.comparative)],
            ))
        fin.read_sections(result)
        return result, "filled"
    except (KeyError, ValueError, TypeError, IndexError) as error:
        return document, str(error)


def preserve(previous, candidate, symbol):
    """Keep exact prior issuer-receipt EPS and its availability on FinMind refresh."""
    receipt = RECEIPTS.get(symbol)
    if receipt is None or previous is None:
        return
    try:
        old, i0 = position(previous, symbol, receipt)
        new, i = position(candidate, symbol, receipt)
    except (KeyError, ValueError, TypeError, IndexError):
        return
    reviewed = previous.get("sourceCorrections", [])
    for field, value in zip(receipt.fields, receipt.original.values, strict=True):
        # Null-only: a value FinMind now supplies for this cell is never replaced.
        if at(new, field, i) is not None:
            continue
        if at(old, field, i0) != value or (old.get("fieldSrc", [None] * len(old["end"]))[i0] or {}).get(field) != FIELD_SOURCE:
            continue
        prior = (old.get("epsQuality", [None] * len(old["end"]))[i0] or {}).get(field + "Filed")
        if not prior or not any(x.get("period") == "quarterly" and x.get("end") == receipt.end
                               and x.get("field") == field and x.get("source") == SOURCE and x.get("old") is None
                               and x.get("new") == value and x.get("symbol") == symbol
                               and x.get("firstUsable") == prior for x in reviewed):
            continue
        merge_source(new, i, field, value, prior)


def replay(financials, now, allowed=None):
    for symbol in RECEIPTS:
        if allowed is not None and symbol not in allowed:
            continue
        status, document = fin.load_document(str(financials / (symbol + ".json")), symbol)
        if status != "ok":
            yield symbol, None, status
            continue
        candidate, reason = materialize(document, symbol, now)
        yield symbol, candidate if reason == "filled" else None, reason


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--financials", type=Path, required=True)
    p.add_argument("--apply-to", type=Path)
    p.add_argument("--reports", type=Path, help="verify all available SHA-256 pins of mounted SYMBOL-original/comparative.pdf")
    args = p.parse_args()
    if args.reports:
        for symbol, entry in RECEIPTS.items():
            for key, filing in (("original", entry.original), ("comparative", entry.comparative)):
                if filing.sha256 is not None and hashlib.sha256((args.reports / f"{symbol}-{key}.pdf").read_bytes()).hexdigest() != filing.sha256:
                    p.error(f"{symbol}: reviewed {key} PDF changed")
    now = datetime.now(timezone.utc)
    results = list(replay(args.financials, now))
    if args.apply_to:
        out = args.apply_to.resolve()
        checkout = Path(__file__).resolve().parents[2]
        if out.exists() or checkout in out.parents or args.financials.resolve() in out.parents:
            p.error("--apply-to must be a new directory outside both checkout and source")
        with TemporaryDirectory(dir=out.parent) as stage:
            work = Path(stage) / "financials"
            work.mkdir()
            for symbol, candidate, _ in results:
                if candidate is not None:
                    write_atomic(str(work / (symbol + ".json")), candidate)
            # A normal concurrent invocation can't replace a populated destination.
            work.rename(out)
    status = {symbol: reason for symbol, _, reason in results}
    print(json.dumps({"staged": args.apply_to is not None, "results": status}, ensure_ascii=False))


if __name__ == "__main__":
    main()
