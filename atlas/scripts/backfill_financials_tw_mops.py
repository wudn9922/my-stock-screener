"""Fill missing Taiwan income statement cells from final MOPS t163sb04 reports."""

import argparse
from collections import Counter, defaultdict
from datetime import date
import gzip
import json
from pathlib import Path
import random
import time

import build_financials as fin
import build_financials_tw_finmind as fm
import build_fundamentals_tw as tw
from build_valuation_us import write_atomic

SOURCE = "mops"
MARKETS = (*tw.LISTED_TYPEKS, tw.HISTORY_TYPEK)
STATE_FILE = "fundamentals/tw-mops-backfill.json"
MAX_REQUESTS = 20
MAX_ERROR_PERCENT = 5
SAMPLES = {"2237", "2633", "4569", "6467", "6921", "1240"}
FINANCIAL_SAMPLES = {"2801", "2881", "2882", "6005", "2832"}
COMPARABLE_FIELDS = ("revenue", "netIncome")


class ValidationError(ValueError):
    """A complete response or planned write failed validation."""


class RequestLimit(tw.MopsBudgetExceeded):
    """The current batch has exhausted its POST allowance."""


class PacedRequests:
    """Count actual POSTs, including alternate hosts, within the batch deadline."""

    def __init__(self, http, limit, deadline, sleep, clock):
        self.http, self.limit, self.sleep, self.calls = http, limit, sleep, 0
        self.deadline, self.clock = deadline, clock

    def post(self, url, data, headers, timeout):
        if self.calls >= self.limit:
            raise RequestLimit("request limit reached")
        delay = tw.MOPS_DELAY + random.random() * tw.MOPS_JITTER if self.calls else 0
        if self.clock() + delay >= self.deadline:
            raise tw.MopsBudgetExceeded("time budget")
        if delay:
            self.sleep(delay)
        timeout = min(timeout, self.deadline - self.clock())
        if timeout <= 0:
            raise tw.MopsBudgetExceeded("time budget")
        self.calls += 1
        return self.http.post(url, data, headers, timeout=timeout)


def statement_format(header, roles):
    names = tuple(tw.normalise(cell) for cell in header)
    if any("保險" in name or "稅前純益" in name for name in names) and "營業費用" in names:
        return "保險業"
    if "利息淨收益" in names:
        return "銀行業" if roles["kind"] != 1 else "金控業"
    return {1: "淨收益格式", 2: "證券業", 3: "異業"}.get(roles["kind"], "一般業")


def parse_income_page(text, minimum):
    """Parse the published income statement amounts in NT$ thousand and count each table's issuers."""
    tables, codes = tw.mops_company_tables(text, minimum)
    entries, formats = {}, Counter()
    for header, rows in tables:
        try:
            roles = tw.column_map(header)
        except tw.MopsFormatError:
            continue
        fmt = statement_format(header, roles)
        lines = {}
        for index, label in enumerate(header):
            for field, rank in fm.hits_of("pl", "", label):
                if field not in lines or rank < lines[field][0]:
                    lines[field] = (rank, index, tw.normalise(label))
        for row in rows:
            if len(row) < len(header):
                continue
            parsed = tw.entry_from(row, roles)
            if parsed is None:
                continue
            code, (revenue, _, income, kind) = parsed
            values = {field: [tw.compact(value), label] for field, (_, index, label) in lines.items()
                      if (value := tw.number(row[index])) is not None}
            if revenue is not None:
                values["revenue"] = [revenue, tw.REVENUE_KINDS[kind]]
            if income is not None:
                values["netIncome"] = [income, tw.normalise(header[roles["ni"]])]
            if values and code not in entries:
                formats[fmt] += 1
                entries[code] = values
    return {"entries": entries, "companies": len(codes), "formats": dict(formats),
            "unparsed": len(codes) - len(entries)}


def publishable_periods(pages):
    """Use final YTD statements and consecutive same-market YTD pairs for single quarters."""
    by_code = defaultdict(lambda: {"annual": {}, "quarterly": {}})
    for key, market in sorted(pages, key=lambda item: (item[0], MARKETS.index(item[1]))):
        year, quarter = tw.parse_season(key)
        previous = pages.get((tw.season_key(year, quarter - 1), market), {})
        end = tw.quarter_end(year, quarter).isoformat()
        for code, values in pages[key, market].items():
            company = by_code[code]
            if quarter == 4:
                company["annual"].setdefault(end, {
                    field: amount * 1000 for field, (amount, _) in values.items()
                })
            if quarter == 1:
                single = {field: amount * 1000 for field, (amount, _) in values.items()}
            else:
                before = previous.get(code, {})
                single = {field: (amount - before[field][0]) * 1000
                          for field, (amount, label) in values.items()
                          if field in before and before[field][1] == label}
            if single.get("revenue", 0) < 0 and values["revenue"][1] not in tw.REVENUE_KINDS[1:3] + tw.REVENUE_KINDS[4:]:
                single.pop("revenue")
            if single:
                company["quarterly"].setdefault(end, single)
    return by_code


def apply_periods(document, proposed):
    """Plan missing cell fills, retaining official cells, explicit corrections and provenance."""
    result, changes = dict(document), {}
    counts = {kind: Counter() for kind in ("annual", "quarterly")}
    corrected = {(row.get("period"), row.get("end"), row.get("field"))
                 for row in document.get("sourceCorrections") or () if isinstance(row, dict)}
    for kind, by_end in proposed.items():
        periods, extras = fin.read_section(document.get(kind))
        existing = {p["end"]: p for p in periods}
        for end, values in by_end.items():
            period = existing.get(end)
            if period is None:
                # Preserve a nearby legacy period rather than inserting a duplicate.
                if any(abs(fin.days_between(end, other)) <= fin.SAME_PERIOD_DAYS for other in existing):
                    continue
                period = fin.period(end, {}, SOURCE)
            for field, value in values.items():
                stored = period["values"].get(field)
                field_src = period["extra"].get("fieldSrc") or {}
                if stored is not None:
                    if field in COMPARABLE_FIELDS and field_src.get(field, period["src"]) == fm.SRC:
                        counts[kind]["compared"] += 1
                        counts[kind]["over_2pct"] += not fin.annual_basis_matches(stored, value)
                    continue
                if (kind, end, field) in corrected:
                    continue
                period["values"][field] = value
                if period["src"] != SOURCE:
                    period["extra"]["fieldSrc"] = {**field_src, field: SOURCE}
                changes.setdefault(kind, {}).setdefault(end, {})[field] = value
            if period["values"]:
                existing[end] = period
        if kind in changes:
            periods = [existing[end] for end in sorted(existing)]
            original = document.get(kind) or {}
            ends = original.get("end", [])
            fiscal_quarters = original.get("fq", []) if kind == "quarterly" else [None] * len(ends)
            labels = dict(zip(ends, zip(original.get("fy", []), fiscal_quarters)))
            for period in periods:
                period["fy"], period["fq"] = labels.get(period["end"], fin.fiscal_quarter(period["end"], 12))
            result[kind] = fin.write_section(periods, extras, kind == "quarterly")
            # Existing all-null columns are meaningful to some financial records.
            for field in original.get("values", {}):
                result[kind]["values"].setdefault(field, [None] * len(periods))
    return result, changes, counts


def plan_updates(report_dir, pages, samples=False, log=print, *, preview=None):
    proposals = publishable_periods(pages)
    projections = {}
    stats = {kind: Counter() for kind in ("annual", "quarterly")}
    fills = {kind: Counter() for kind in stats}
    examples = {symbol: {} for symbol in sorted(SAMPLES)}
    finance = {}
    for path in sorted((report_dir / "financials").glob("*.TW*.json")):
        code, _, suffix = path.stem.rpartition(".")
        if suffix not in ("TW", "TWO") or (code not in proposals and not (samples and code in FINANCIAL_SAMPLES)):
            continue
        if preview is not None and path in preview:
            status, current = "ok", preview[path]
        else:
            status, current = fin.load_document(path, path.stem)
        if status != "ok":
            raise ValidationError(f"{path.name}: {status} financial record")
        if current.get("market") != "TW" or current.get("currency") != "TWD":
            continue
        result, edits, counts = apply_periods(current, proposals.get(code, {}))
        for kind, counter in counts.items():
            stats[kind].update(counter)
        if edits:
            projections[path] = result
        for kind, periods in edits.items():
            for values in periods.values():
                fills[kind].update(values.keys())
        if samples and code in SAMPLES:
            examples.pop(code, None)
            examples[path.stem] = edits
        if samples and code in FINANCIAL_SAMPLES:
            differences = []
            for kind in ("annual", "quarterly"):
                old, _ = fin.read_section(current.get(kind))
                updated = {row["end"]: row["values"] for row in fin.read_section(result.get(kind))[0]}
                for row in old:
                    for field, value in row["values"].items():
                        new = updated.get(row["end"], {}).get(field)
                        if new != value:
                            differences.append([kind, row["end"], field, value, new])
            finance[path.stem] = {
                "null_to_value": edits, "existing_values_changed": differences,
                "source_corrections_preserved": current.get("sourceCorrections") == result.get("sourceCorrections"),
                "quality_preserved": current.get("quality") == result.get("quality"),
            }
    log(json.dumps({"finmind_comparison": stats, "filled_cells": fills,
                    "sample_fills": examples if samples else {}, "financial_samples": finance,
                    "files_with_fills": len(projections)}, ensure_ascii=False, sort_keys=True))
    if any(row["over_2pct"] * 20 > row["compared"] for row in stats.values()):
        raise ValidationError("more than 5% of comparable FinMind cells differ by over 2%")
    if samples and (len(finance) != len(FINANCIAL_SAMPLES) or any(
        row["existing_values_changed"] or not row["source_corrections_preserved"] or not row["quality_preserved"]
        for row in finance.values()
    )):
        raise ValidationError("the five existing financial-format files did not pass the correction check")
    return projections


def checked_entries(page, key, market, log):
    count, missed = page["companies"], page["unparsed"]
    log(json.dumps({"season": key, "market": market, "companies": count, "formats": page["formats"],
                    "unparsed": missed, "parse_failure_pct": round(100 * missed / count, 4) if count else 0},
                   ensure_ascii=False, sort_keys=True))
    if missed * 100 > MAX_ERROR_PERCENT * count:
        raise ValidationError(f"{key} {market}: more than {MAX_ERROR_PERCENT}% parse failures")
    return page["entries"]


def fetch_page(http, store, key, market, log, *, today=None, deadline=None, clock=time.monotonic):
    page = tw.fetch_mops(http, key, market, store, parse=parse_income_page, today=today, deadline=deadline, clock=clock)
    return checked_entries(page, key, market, log)


def requests_due(today):
    for year in range(tw.FIRST_ANNUAL_YEAR, today.year + 1):
        for q in (1, 2, 3, 4):
            if today >= tw.final_date(year, q):
                yield from ((tw.season_key(year, q), market) for market in MARKETS)


def read_state(path):
    if not path.exists():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["version"] != 1 or not isinstance(state["pages"], dict):
        raise ValidationError("unreadable MOPS backfill state")
    return {(key, market): page for label, page in state["pages"].items() for key, market in [label.split(":")]}


def run(report_dir, limit, today=None, http=None, sleep=time.sleep, log=print, *, clock=time.monotonic):
    today = today or date.today()
    state_path = report_dir / STATE_FILE
    pages = read_state(state_path)
    previous = dict(pages)
    plan = list(requests_due(today))
    due = [request for request in plan if request not in pages]
    if not due:
        log("MOPS backfill: no final reports due")
        return 0
    store = tw.load_store(json.loads((report_dir / "fundamentals/tw.json").read_text(encoding="utf-8")))
    deadline = clock() + tw.DEFAULT_BUDGET_SECONDS
    client = PacedRequests(http or tw.Http(), limit, deadline, sleep, clock)
    for key, market in due:
        if client.calls >= limit:
            break
        try:
            pages[key, market] = fetch_page(client, store, key, market, log, today=today, deadline=deadline, clock=clock)
        except (tw.MopsTransportError, tw.MopsFormatError) as error:
            log(f"::warning::MOPS backfill stopped at {key} {market}: {error}")
            break
    fresh = set(pages) - set(previous)
    if fresh:
        # Revisit an affected year while its reports are still available for subtraction.
        years = {key[:4] for key, _ in fresh}
        affected = {request: page for request, page in pages.items() if request[0][:4] in years and page is not None}
        updates = plan_updates(report_dir, affected, log=log)
        for path, document in updates.items():
            write_atomic(str(path), document)
        for year in years:
            if all((tw.season_key(int(year), q), market) in pages for q in (1, 2, 3, 4) for market in MARKETS):
                # Older completed years only need their request receipts.
                pages.update({request: None for request in pages if request[0][:4] == year})
        write_atomic(str(state_path), {"version": 1, "pages": {":".join(key): page for key, page in pages.items()}})
    log(f"MOPS backfill: {client.calls} requests, {len(fresh)} tables accepted, {len(due) - len(fresh)} tables remaining")
    return 0


def fixture_arg(value):
    parts = value.split(":", 2)
    if len(parts) != 3 or not tw.parse_season(parts[0]) or parts[1] not in MARKETS or not parts[2]:
        raise argparse.ArgumentTypeError("expected SEASON:MARKET:PATH for a .html.gz fixture")
    return parts[0], parts[1], Path(parts[2])


def verify(report_dir, fixtures, log=print):
    """Replay gzip fixtures and dry-run the resulting changes twice without writing."""
    store = tw.load_store(json.loads((report_dir / "fundamentals/tw.json").read_text(encoding="utf-8")))
    pages = {}
    for key, market, path in fixtures:
        if (key, market) in pages or date.today() < tw.final_date(*tw.parse_season(key)):
            raise ValidationError(f"{key} {market}: verification requires distinct final reports")
        try:
            page = parse_income_page(tw.decode(gzip.decompress(path.read_bytes())), tw.minimum_mops_companies(store, market))
        except tw.MopsTransportError as error:
            raise ValidationError(f"{key} {market} {path}: {error}") from error
        pages[key, market] = checked_entries(page, key, market, log)
    preview = plan_updates(report_dir, pages, samples=True, log=log)
    repeat = plan_updates(report_dir, pages, preview=preview, log=lambda _: None)
    log(json.dumps({"second_pass_files_with_fills": len(repeat)}))
    if repeat:
        raise ValidationError("replaying the reports proposed additional fills")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", default=Path(tw.REPO_ROOT) / "docs/report", type=Path)
    parser.add_argument("--limit", default=MAX_REQUESTS, choices=range(1, MAX_REQUESTS + 1), type=int)
    parser.add_argument("--verify", nargs="+", type=fixture_arg, metavar="SEASON:MARKET:PATH",
                        help="replay final .html.gz fixtures offline and report without writing")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            return verify(args.report_dir, args.verify)
        return run(args.report_dir, args.limit)
    except (ValidationError, tw.MopsFormatError, tw.StoreError, OSError, EOFError) as error:
        print(f"::error::{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
