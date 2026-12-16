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
import tw_eps_comparisons as comparisons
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

    period = "quarterly"
    concepts = ("9750", "9850")

    @property
    def start(self):
        end = date.fromisoformat(self.end)
        return end.replace(month=end.month - 2, day=1).isoformat()


def from_original(symbol, end):
    review = ORIGINAL_REVIEWS[symbol]
    return Receipt(end, review.assets, review.current.issuer, *(
        Filing(report.href, report.digest, review.page, column, (float(report.eps),) * 2)
        for column, report in enumerate((review.current, review.comparative), 1)
    ))


RECEIPTS = {
    # Same holding-company share basis in current and subsequent statements.
    "3715.TW": from_original("3715.TW", "2022-09-30"),
    "3716.TW": from_original("3716.TW", "2024-09-30"),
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
    row = document[receipt.period]
    ends = row["end"]
    if ends != sorted(set(ends)) or receipt.end not in ends[:-1]:
        raise ValueError("exact existing historical period required")
    i = ends.index(receipt.end)
    year, quarter = fin.fiscal_quarter(receipt.end, 12)
    if len(row["fy"]) != len(ends):
        raise ValueError("misaligned fiscal periods")
    if receipt.period == "quarterly":
        labels = list(zip(row["fy"], row["fq"], strict=True))
        label = (year, quarter)
        expected_pl = (None, None)
    else:
        labels, label = row["fy"], year
        # Only the reviewed initial FY, with both published P&L anchors.
        # An older annual value must never surface through a late fill.
        if i != 0 or not receipt.annual_revenue:
            raise ValueError("unreviewed annual period")
        expected_pl = (receipt.annual_revenue, receipt.original.profit_thousands[0] * 1000)
    if (labels[i] != label or labels.count(label) != 1 or row["src"][i] != "finmind"
            or at(row, "totalAssets", i) != receipt.asset_anchor
            or (at(row, "revenue", i), at(row, "netIncome", i)) != expected_pl):
        raise ValueError("period or issuer asset anchor changed")
    for name in ("fieldSrc", "epsQuality"):
        if name in row and (not isinstance(row[name], list) or len(row[name]) != len(ends)
                            or any(x is not None and not isinstance(x, dict) for x in row[name])):
            raise ValueError("unreadable field provenance")
    return row, i


def merge_source(row, i, field, value, first_usable):
    length = len(row["end"])
    row["values"].setdefault(field, [None] * length)[i] = value
    source = row.setdefault("fieldSrc", [None] * length)
    source[i] = {**(source[i] or {}), field: FIELD_SOURCE}
    quality = row.setdefault("epsQuality", [None] * length)
    quality[i] = {**(quality[i] or {}), field + "Filed": first_usable}


def entries(symbol):
    if symbol in RECEIPTS:
        yield RECEIPTS[symbol]
    yield from (pair for pair in comparisons.PAIRS if pair.symbol == symbol)


def eligible(document, symbol, receipt, now):
    if now.tzinfo is None:
        raise ValueError("clock must include a zone")
    observed = now.astimezone(timezone.utc).date()
    if isinstance(receipt, comparisons.Pair):
        receipt.validate()
        if receipt.symbol != symbol or now < comparisons.OBSERVED:
            raise ValueError("comparison not available")
    if observed < OBSERVED or receipt.original.values != receipt.comparative.values:
        raise ValueError("evidence not available")
    row, i = position(document, symbol, receipt)
    # write_section omits all-null columns. Match the Atlas reader and the
    # existing writer, but require the target row and an explicit basic slot.
    if isinstance(receipt, comparisons.Pair) and "epsBasic" not in row["values"]:
        raise ValueError("missing basic EPS column")
    if any(at(row, key, i) is not None for key in FIELDS):
        raise ValueError("existing_eps")
    if isinstance(receipt, comparisons.Pair):
        following = receipt.comparative.report_end
        if following not in row["end"] or at(row, "epsBasic", row["end"].index(following)) is None:
            raise ValueError("missing following period")
    # Evaluate the previous four slots against the unmodified input file.
    if any(at(row, key, prev) is not None for prev in range(max(0, i - 4), i) for key in FIELDS):
        raise ValueError("earlier EPS window no longer matches")
    audited = document.get("sourceCorrections", [])
    if any(x["period"] == receipt.period and x["end"] == receipt.end and x["field"] in FIELDS for x in audited):
        raise ValueError("prior EPS correction")
    for name in ("epsQuality", "fieldSrc"):
        provenance = row.get(name, [None] * len(row["end"]))[i] or {}
        if any(key.startswith(FIELDS) for key in provenance):
            raise ValueError("prior EPS provenance")
    return i


def correction(symbol, receipt, field, value, now, usable):
    pair = isinstance(receipt, comparisons.Pair)
    filings = [item.record() if pair else {**asdict(item), "values": list(item.values)}
               for item in (receipt.original, receipt.comparative)]
    result = dict(
        period=receipt.period, start=receipt.start, end=receipt.end, field=field,
        old=None, new=value, source=SOURCE, seenAt=now.isoformat(), firstUsable=usable,
        issuer=receipt.issuer, symbol=symbol,
        scope="consolidated-annual" if receipt.period == "annual" else "consolidated-single-quarter",
        unit="TWD/ordinary-share", concept=receipt.concepts[FIELDS.index(field)], filings=filings,
    )
    if pair and symbol == "3715.TW":
        result["commonControl"] = "6251 定穎電子 → 3715 定穎投控 1:1 (2022-08-25)"
    return result


def batch(document, symbol, now, receipts):
    """Validate each period on one snapshot, then stage one copy per symbol."""
    result, reasons = document, {}
    targets = set()
    for receipt in receipts:
        key = getattr(receipt, "label", symbol)
        target = receipt.period, receipt.end
        if target in targets or key in reasons:
            raise ValueError("duplicate reviewed period")
        targets.add(target)
        try:
            i = eligible(document, symbol, receipt, now)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as error:
            reasons[key] = str(error)
            continue
        if result is document:
            result = deepcopy(document)
        usable = (now.astimezone(timezone.utc).date() + timedelta(days=1)).isoformat()
        for field, value in zip(FIELDS, receipt.original.values, strict=True):
            merge_source(result[receipt.period], i, field, value, usable)
            result.setdefault("sourceCorrections", []).append(correction(symbol, receipt, field, value, now, usable))
        reasons[key] = "filled"
    if result is not document:
        fin.read_sections(result)
    return result, reasons


def materialize(document, symbol, now):
    candidate, reasons = batch(document, symbol, now, entries(symbol))
    if candidate is not document:
        return candidate, "filled"
    return document, next(iter(reasons.values()), "unreviewed symbol")


def preserve(previous, candidate, symbol):
    """Keep verified values and their original time gates on FinMind refresh."""
    if previous is not None:
        for receipt in entries(symbol):
            preserve_entry(previous, candidate, symbol, receipt)


def matches(record, receipt, symbol, field, value, prior):
    if not isinstance(record, dict) or record.get("period") != receipt.period or record.get("field") != field:
        return False
    try:
        seen = datetime.fromisoformat(record["seenAt"])
        if seen.tzinfo is None or prior != (seen.astimezone(timezone.utc).date() + timedelta(days=1)).isoformat():
            return False
        if isinstance(receipt, comparisons.Pair) and seen < comparisons.OBSERVED:
            return False
        return record == correction(symbol, receipt, field, value, seen, prior)
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


def preserve_entry(previous, candidate, symbol, receipt):
    try:
        old, i0 = position(previous, symbol, receipt)
        new, i = position(candidate, symbol, receipt)
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        return
    reviewed = previous.get("sourceCorrections", [])
    for field, value in zip(FIELDS, receipt.original.values, strict=True):
        # Null-only: a value FinMind now supplies for this cell is never replaced.
        # write_stock may already have carried a missing provider field
        # forward, without the accompanying epsQuality date.
        retained = (new.get("fieldSrc", [None] * len(new["end"]))[i] or {}).get(field) == FIELD_SOURCE
        if at(new, field, i) is not None and not (retained and at(new, field, i) == value):
            continue
        if at(old, field, i0) != value or (old.get("fieldSrc", [None] * len(old["end"]))[i0] or {}).get(field) != FIELD_SOURCE:
            continue
        prior = (old.get("epsQuality", [None] * len(old["end"]))[i0] or {}).get(field + "Filed")
        if not prior or not any(matches(x, receipt, symbol, field, value, prior) for x in reviewed):
            continue
        merge_source(new, i, field, value, prior)


def replay(financials, now, allowed=None, details=None):
    for symbol in sorted(set(RECEIPTS) | {pair.symbol for pair in comparisons.PAIRS}):
        if allowed is not None and symbol not in allowed:
            continue
        status, document = fin.load_document(str(financials / (symbol + ".json")), symbol)
        if status != "ok":
            if details is not None:
                for receipt in entries(symbol):
                    details[getattr(receipt, "label", symbol)] = status
            yield symbol, None, status
            continue
        candidate, reasons = batch(document, symbol, now, entries(symbol))
        if details is not None:
            details.update(reasons)
        changed = candidate is not document
        yield symbol, candidate if changed else None, "filled" if changed else next(iter(reasons.values()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--financials", type=Path, required=True)
    p.add_argument("--apply-to", type=Path)
    p.add_argument("--reports", type=Path, help="verify all available SHA-256 pins of mounted SYMBOL-original/comparative.pdf")
    p.add_argument("--comparison-reports", type=Path, help="verify both PDFs per comparison as SYMBOL-report_end.pdf")
    args = p.parse_args()
    if args.comparison_reports:
        for pair in comparisons.PAIRS:
            pair.validate(args.comparison_reports)
    if args.reports:
        for symbol, entry in RECEIPTS.items():
            for key, filing in (("original", entry.original), ("comparative", entry.comparative)):
                if filing.sha256 is not None and hashlib.sha256((args.reports / f"{symbol}-{key}.pdf").read_bytes()).hexdigest() != filing.sha256:
                    p.error(f"{symbol}: reviewed {key} PDF changed")
    now = datetime.now(timezone.utc)
    details = {}
    results = list(replay(args.financials, now, details=details))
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
    print(json.dumps({"staged": args.apply_to is not None, "results": status, "periods": details,
                      "changedCells": 2 * list(details.values()).count("filled")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
