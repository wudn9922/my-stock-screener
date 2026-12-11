"""Fill missing Taiwan income statement cells from final MOPS t163sb04 reports."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import random
import shutil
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
CORRECTIONS_FILE = "tw-financial-sector-corrections.json"
TRANSACTION_DIR = ".tw-mops-backfill-transaction"
MAX_REJECTIONS = 3
# Taiwan UTC+8: 00:00 inclusive to 08:00 exclusive is 16:00–24:00 UTC.
BACKFILL_START_UTC_HOUR = 16
BACKFILL_END_UTC_HOUR = 24
BACKFILL_COOLDOWN = 120.0
BACKFILL_COOLDOWN_JITTER = 60.0
BACKFILL_DELAY = 15.0
BACKFILL_JITTER = 5.0


def window_remaining_seconds(now):
    """Seconds left in the UTC window, zero outside it (including the 08:00 Taiwan boundary)."""
    utc = now.astimezone(timezone.utc)
    if not BACKFILL_START_UTC_HOUR <= utc.hour < BACKFILL_END_UTC_HOUR:
        return 0.0
    end = utc.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=BACKFILL_END_UTC_HOUR)
    return (end - utc).total_seconds()


class ValidationError(ValueError):
    """A complete response or planned write failed validation."""


class RequestLimit(tw.MopsBudgetExceeded):
    """The current batch has exhausted its POST allowance."""


class PacedRequests:
    """Count actual POSTs, including alternate hosts, within the batch deadline."""

    def __init__(self, http, limit, deadline, sleep, clock):
        self.http, self.limit, self.sleep, self.calls = http, limit, sleep, 0
        self.deadline, self.clock = deadline, clock
        self.retry_waited = False

    def wait(self, seconds):
        if self.calls >= self.limit:
            raise RequestLimit("request limit reached")
        if self.clock() + seconds >= self.deadline:
            raise tw.MopsBudgetExceeded("time budget or Taiwan 08:00 cutoff")
        if seconds:
            self.sleep(seconds)

    def wait_for_retry(self):
        self.wait(tw.BLOCK_WAIT)
        # BLOCK_WAIT already exceeds the ordinary POST interval.
        self.retry_waited = True

    def post(self, url, data, headers, timeout):
        delay = BACKFILL_DELAY + random.random() * BACKFILL_JITTER if self.calls and not self.retry_waited else 0
        self.wait(delay)
        self.retry_waited = False
        timeout = min(timeout, self.deadline - self.clock())
        if timeout <= 0:
            raise tw.MopsBudgetExceeded("time budget")
        self.calls += 1
        return self.http.post(url, data, headers, timeout=timeout)


def statement_format(header):
    names = tuple(tw.normalise(cell) for cell in header)
    if any("保險" in name or "稅前純益" in name for name in names) and "營業費用" in names:
        return "保險業"
    if "淨收益" in names:
        return "金控業"
    if "利息淨收益" in names:
        return "銀行業"
    if "收益" in names:
        return "證券業"
    if "收入" in names:
        return "異業"
    return "一般業"


def parse_income_page(text, minimum):
    """Parse amounts in NT$ thousand and account for every issuer row by layout."""
    tables, codes = tw.mops_company_tables(text, minimum)
    entries, formats = {}, defaultdict(Counter)
    for header, rows in tables:
        layout = statement_format(header)
        stats = formats[layout]
        code_column = next(i for i, cell in enumerate(header) if tw.normalise(cell) == "公司代號")
        try:
            roles = tw.column_map(header)
        except tw.MopsFormatError:
            roles = None
        lines = {}
        for index, label in enumerate(header):
            for field, rank in fm.hits_of("pl", "", label):
                if field not in lines or rank < lines[field][0]:
                    lines[field] = (rank, index, tw.normalise(label))
        for row in rows:
            identifier = tw.normalise(row[code_column]) if code_column < len(row) else ""
            # Skip repeated column headers and decorative rows.
            if identifier in ("公司代號", "合計", "總計") or (not identifier and not any(row)):
                continue
            stats["rows"] += 1
            parsed = tw.entry_from(row, roles) if roles is not None and len(row) >= len(header) else None
            if parsed is None:
                continue
            code, (revenue, _, income, kind) = parsed
            values = {field: [tw.compact(value), label] for field, (_, index, label) in lines.items()
                      if (value := tw.number(row[index])) is not None}
            if revenue is not None:
                values["revenue"] = [revenue, tw.REVENUE_KINDS[kind]]
            if income is not None:
                values["netIncome"] = [income, tw.normalise(header[tw.income_column(row, roles)])]
            if values:
                stats["parsed"] += 1
                entries.setdefault(code, values)
    breakdown = {}
    for layout, stats in formats.items():
        total, parsed = stats["rows"], stats["parsed"]
        missed = total - parsed
        breakdown[layout] = {"rows": total, "parsed": parsed, "failed": missed,
                             "failure_pct": round(100 * missed / total, 4) if total else 0}
    return {"entries": entries, "companies": len(codes),
            "formats": {layout: stats["parsed"] for layout, stats in breakdown.items()},
            "format_rows": breakdown, "unparsed": sum(stats["failed"] for stats in breakdown.values())}


def publishable_periods(pages, only=None):
    """Use final YTD statements and consecutive same-market YTD pairs for single quarters."""
    by_code = defaultdict(lambda: {"annual": {}, "quarterly": {}})
    for key, market in sorted(pages if only is None else (only,), key=lambda item: (item[0], MARKETS.index(item[1]))):
        year, quarter = tw.parse_season(key)
        previous = pages.get((tw.season_key(year, quarter - 1), market)) or {}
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
                    if field_src.get(field, period["src"]) == fm.SRC:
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
            # Underspecified historical labels still fall back to the computed fiscal period.
            labels = dict(zip(ends, zip(original.get("fy", []), fiscal_quarters, strict=False), strict=False))
            for period in periods:
                period["fy"], period["fq"] = labels.get(period["end"], fin.fiscal_quarter(period["end"], 12))
            result[kind] = fin.write_section(periods, extras, kind == "quarterly")
            # Existing all-null columns are meaningful to some financial records.
            for field in original.get("values", {}):
                result[kind]["values"].setdefault(field, [None] * len(periods))
    return result, changes, counts


def plan_updates(report_dir, pages, samples=False, log=print, *, preview=None, only=None, protected=(), table_stats=None):
    proposals = publishable_periods(pages, only)
    protected = set(protected)
    correction_conflicts = []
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
            for end, values in periods.items():
                fills[kind].update(values.keys())
                correction_conflicts.extend([path.stem, kind, end, field] for field in values
                                            if (path.stem, kind, end, field) in protected)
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
    compared = sum(row["compared"] for row in stats.values())
    disagreed = sum(row["over_2pct"] for row in stats.values())
    summary = {"finmind_comparison": stats, "finmind_compared": compared, "finmind_over_2pct": disagreed,
               "finmind_over_2pct_rate": round(100 * disagreed / compared, 4) if compared else None,
               "filled_cells": fills, "fill_count": sum(sum(fields.values()) for fields in fills.values()),
               "sample_fills": examples if samples else {}, "financial_samples": finance,
               "files_with_fills": len(projections), "protected_cells": correction_conflicts}
    if table_stats is not None:
        table_stats.update(summary)
    log(json.dumps(summary | ({"season": only[0], "market": only[1]} if only else {}), ensure_ascii=False, sort_keys=True))
    if disagreed * 100 > MAX_ERROR_PERCENT * compared:
        raise ValidationError("more than 5% of comparable FinMind cells differ by over 2%")
    if correction_conflicts:
        raise ValidationError(f"would edit financial-sector correction cells: {correction_conflicts}")
    if samples and (len(finance) != len(FINANCIAL_SAMPLES) or any(
        row["existing_values_changed"] or not row["source_corrections_preserved"] or not row["quality_preserved"]
        for row in finance.values()
    )):
        raise ValidationError("the five existing financial-format files did not pass the correction check")
    return projections


def page_statistics(page, key, market, log):
    layouts = page["format_rows"]
    count, missed = page["companies"], page["unparsed"]
    total = sum(stats["rows"] for stats in layouts.values())
    summary = {"season": key, "market": market, "companies": count, "formats": page["formats"],
               "format_rows": layouts, "rows": total, "parsed": total - missed, "unparsed": missed,
               "parse_failure_pct": round(100 * missed / total, 4) if total else 0}
    log(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return summary


def check_formats(summary):
    invalid = [layout for layout, stats in summary["format_rows"].items() if (
        stats["failed"] > 1 if stats["rows"] < 20 else
        stats["failed"] * 100 > MAX_ERROR_PERCENT * stats["rows"]
    )]
    if invalid:
        raise ValidationError(f"parse failures exceeded the per-format limit: {', '.join(invalid)}")


def fetch_page(http, store, key, market, *, today=None, deadline=None, clock=time.monotonic):
    return tw.fetch_mops(http, key, market, store, parse=parse_income_page, today=today, deadline=deadline, clock=clock)


def requests_due(today):
    for year in range(tw.FIRST_IFRS_YEAR, today.year + 1):
        for q in (1, 2, 3, 4):
            if today >= tw.final_date(year, q):
                yield from ((tw.season_key(year, q), market) for market in MARKETS
                            if market != tw.HISTORY_TYPEK or year >= tw.FIRST_ROTC_YEAR)


def corrected_cells(report_dir):
    receipt = json.loads((report_dir / CORRECTIONS_FILE).read_text(encoding="utf-8"))
    if receipt.get("version") != 1 or not isinstance(receipt.get("changes"), list):
        raise ValidationError("unreadable financial-sector corrections receipt")
    cells = set()
    try:
        for batch in [receipt, *receipt.get("previousRuns", [])]:
            for change in batch.get("changes", []):
                cells.add((change["symbol"], change["period"], change["end"], change["field"]))
    except (AttributeError, KeyError, TypeError) as error:
        raise ValidationError("unreadable financial-sector correction cells") from error
    return cells


def read_state(path):
    if not path.exists():
        return {}, {}, set()
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["version"] != 1 or not isinstance(state["pages"], dict):
        raise ValidationError("unreadable MOPS backfill state")
    pages = {tuple(label.split(":")): page for label, page in state["pages"].items()}
    return pages, dict(state.get("rejections", {})), set(state.get("first_writes", []))


def state_document(pages, rejections, first_writes):
    return {"version": 1, "pages": {":".join(key): page for key, page in pages.items()},
            "rejections": rejections, "first_writes": sorted(first_writes)}


def recover_transaction(report_dir):
    """Roll back an interrupted table installation before continuing."""
    journal = report_dir / TRANSACTION_DIR
    if not journal.exists():
        return
    if (journal / "prepared").exists():
        for saved in (journal / "before").rglob("*.json"):
            target = report_dir / saved.relative_to(journal / "before")
            staging = journal / "restore"
            shutil.copyfile(saved, staging)
            os.replace(staging, target)
        if (journal / "new-checkpoint").exists():
            (report_dir / STATE_FILE).unlink(missing_ok=True)
        (journal / "prepared").unlink()
    shutil.rmtree(journal)


def commit_table(report_dir, updates, checkpoint):
    """Stage the entire table; install the checkpoint last and roll back interrupted installations."""
    state_path = report_dir / STATE_FILE
    if not updates:
        write_atomic(str(state_path), checkpoint)
        return
    journal = report_dir / TRANSACTION_DIR
    journal.mkdir()
    documents = {**updates, state_path: checkpoint}
    try:
        for path, document in documents.items():
            relative = path.relative_to(report_dir)
            if path.exists():
                before = journal / "before" / relative
                before.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, before)
            else:
                if path != state_path:
                    raise ValidationError(f"{relative}: financial record was removed during planning")
                (journal / "new-checkpoint").touch()
            write_atomic(str(journal / "after" / relative), document)
        (journal / "prepared").touch()
        for path in documents:
            os.replace(journal / "after" / path.relative_to(report_dir), path)
        (journal / "prepared").unlink()
    except BaseException:
        recover_transaction(report_dir)
        raise
    shutil.rmtree(journal)


def run(report_dir, limit, today=None, http=None, sleep=time.sleep, log=print, *,
        clock=time.monotonic, now=None, official_mops_requests=0):
    now = now if now is not None else datetime.now(timezone.utc)
    remaining = window_remaining_seconds(now)
    if remaining <= 0:
        log(f"MOPS backfill skipped: outside Taiwan 00:00–07:59 (UTC {now.astimezone(timezone.utc):%Y-%m-%d %H:%M:%S})")
        return 0
    deadline = clock() + min(tw.DEFAULT_BUDGET_SECONDS, remaining)
    today = today or now.astimezone(timezone.utc).date()
    recover_transaction(report_dir)
    state_path = report_dir / STATE_FILE
    pages, rejections, first_writes = read_state(state_path)
    due = []
    for request in requests_due(today):
        label = ":".join(request)
        if rejections.get(label, 0) >= MAX_REJECTIONS:
            log(f"::warning::MOPS {label}: held for manual review after {MAX_REJECTIONS} rejected runs")
        elif request not in pages:
            due.append(request)
    if not due:
        log("MOPS backfill: no final reports due")
        return 0
    protected = corrected_cells(report_dir)
    store = tw.load_store(json.loads((report_dir / "fundamentals/tw.json").read_text(encoding="utf-8")))
    client = PacedRequests(http or tw.Http(), limit, deadline, sleep, clock)
    accepted = 0
    if official_mops_requests > 0:
        delay = BACKFILL_COOLDOWN + random.random() * BACKFILL_COOLDOWN_JITTER
        try:
            log(f"MOPS backfill: cooling down {delay:.1f}s after {official_mops_requests} official MOPS POST(s)")
            client.wait(delay)
        except tw.MopsBudgetExceeded as error:
            log(f"MOPS backfill skipped: insufficient budget for cooldown ({error})")
            return 0
    for key, market in due:
        if client.calls >= limit:
            break
        request = (key, market)
        label = ":".join(request)
        try:
            try:
                page = fetch_page(client, store, key, market, today=today, deadline=deadline, clock=clock)
            except tw.MopsBudgetExceeded:
                raise
            except tw.MopsTransportError as error:
                log(f"MOPS backfill {key} {market}: {error}; waiting {tw.BLOCK_WAIT:.0f}s before one retry")
                client.wait_for_retry()
                page = fetch_page(client, store, key, market, today=today, deadline=deadline, clock=clock)
            stats = page_statistics(page, key, market, log)
            staged = pages | {request: page["entries"]}
            updates = plan_updates(report_dir, staged, log=log, only=request, protected=protected, table_stats=stats)
            check_formats(stats)
        except tw.MopsTransportError as error:
            log(f"::warning::MOPS backfill stopped at {key} {market}: {error}")
            break
        except (ValidationError, tw.MopsFormatError) as error:
            rejections[label] = rejections.get(label, 0) + 1
            write_atomic(str(state_path), state_document(pages, rejections, first_writes))
            log(f"::error::MOPS {key} {market} rejected (run {rejections[label]}/{MAX_REJECTIONS}): {error}")
            return 1
        year, _ = tw.parse_season(key)
        year_requests = {(tw.season_key(year, q), m) for q in (1, 2, 3, 4) for m in MARKETS}
        if year_requests <= staged.keys():
            staged.update(dict.fromkeys(year_requests))
        rejections.pop(label, None)
        first = bool(updates) and market in tw.LISTED_TYPEKS and market not in first_writes
        if first:
            first_writes.add(market)
        commit_table(report_dir, updates, state_document(staged, rejections, first_writes))
        pages = staged
        accepted += 1
        if first:
            log(f"MOPS backfill first {market} write: {key} {market} " + json.dumps(stats, ensure_ascii=False, sort_keys=True))
    log(f"MOPS backfill: {client.calls} requests, {accepted} tables accepted, {len(due) - accepted} tables remaining")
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
        check_formats(page_statistics(page, key, market, log))
        pages[key, market] = page["entries"]
    protected = corrected_cells(report_dir)
    preview = plan_updates(report_dir, pages, samples=True, log=log, protected=protected)
    repeat = plan_updates(report_dir, pages, preview=preview, log=lambda _: None, protected=protected)
    log(json.dumps({"second_pass_files_with_fills": len(repeat)}))
    if repeat:
        raise ValidationError("replaying the reports proposed additional fills")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", default=Path(tw.REPO_ROOT) / "docs/report", type=Path)
    parser.add_argument("--limit", default=MAX_REQUESTS, choices=range(1, MAX_REQUESTS + 1), type=int)
    parser.add_argument("--official-mops-requests", default=0, type=int,
                        help="actual POST count from the preceding official MOPS step (cool down if positive)")
    parser.add_argument("--verify", nargs="+", type=fixture_arg, metavar="SEASON:MARKET:PATH",
                        help="replay final .html.gz fixtures offline and report without writing")
    args = parser.parse_args(argv)
    if args.official_mops_requests < 0:
        parser.error('--official-mops-requests must be non-negative')
    try:
        if args.verify:
            return verify(args.report_dir, args.verify)
        return run(args.report_dir, args.limit, official_mops_requests=args.official_mops_requests)
    except (ValidationError, tw.MopsFormatError, tw.StoreError, OSError, EOFError) as error:
        print(f"::error::{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
