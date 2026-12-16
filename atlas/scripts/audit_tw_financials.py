"""Offline Taiwan financial statement coverage audit; never modifies inputs."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
import math
from pathlib import Path
import re

import build_financials as fin
import build_fundamentals_tw as tw

PL = ("revenue", "costOfRevenue", "grossProfit", "operatingIncome",
      "operatingIncomeReported", "pretaxIncome", "taxProvision", "netIncome",
      "epsBasic", "epsDiluted", "nonOperating")
CORE_PL = ("revenue", "netIncome", "epsBasic")
BS = ("totalAssets", "equity", "cash", "totalDebt")
PROVENANCE_FIELDS = ("interestExpense", "dividendsPaid", "buybacks")
FIELDS = PL + BS + PROVENANCE_FIELDS + ("dilutedShares", "operatingCashFlow", "capex", "fcfYahoo")
SYMBOL = re.compile(r"^[A-Za-z0-9]+\.TW(O)?$")
# Same eligibility thresholds as build_fundamentals_tw.implied_shares and
# build_fundamentals_tw_finmind.stable_share_count.
IMPLIED_MIN_EPS = 0.1
SHARE_STABLE_MAX = 0.02


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def shares(row):
    eps, ni = row.get("epsBasic"), row.get("netIncome")
    if not number(eps) or not number(ni) or abs(eps) < IMPLIED_MIN_EPS or not ni or (ni > 0) != (eps > 0):
        return None
    return ni / eps


def read(path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def rows(block, quarterly):
    """Validate column alignment and decode the compact financials format."""
    if not isinstance(block, dict):
        raise ValueError("missing statement block")
    ends = block["end"]
    if not isinstance(ends, list) or ends != sorted(set(ends)):
        raise ValueError("invalid or duplicate period ends")
    n = len(ends)
    values = block["values"]
    if not isinstance(values, dict):
        raise ValueError("invalid values")
    # The original Yahoo-only schema omitted src (build_financials.read_section).
    sources = block.get("src")
    if sources is None:
        sources = ["yahoo"] * n
    for key, column in {**values, "fy": block["fy"], "src": sources,
                        **({"fq": block["fq"]} if quarterly else {}),
                        **({"fieldSrc": block["fieldSrc"]} if "fieldSrc" in block else {})}.items():
        if not isinstance(column, list) or len(column) != n:
            raise ValueError(f"misaligned {key}")
    result = {}
    for i, end in enumerate(ends):
        day = date.fromisoformat(end)
        year = block["fy"][i]
        q = block["fq"][i] if quarterly else 4
        if not isinstance(year, int) or q not in (1, 2, 3, 4):
            raise ValueError("invalid fiscal period")
        if day.year != year or (day.month - 1) // 3 + 1 != q:
            raise ValueError("date/fiscal period mismatch")
        row = {field: col[i] for field, col in values.items()}
        if any(v is not None and not number(v) for v in row.values()):
            raise ValueError("invalid numeric value")
        source = block.get("fieldSrc", [None] * n)[i] or {}
        if not isinstance(source, dict):
            raise ValueError("invalid fieldSrc")
        row["_source"] = sources[i]
        row["_fieldSrc"] = source
        key = (year, q) if quarterly else year
        if key in result:
            raise ValueError("duplicate fiscal period")
        result[key] = row
    return result


def official_rows(doc):
    if not isinstance(doc, dict) or doc.get("version") != 1:
        raise ValueError("invalid tw.json version")
    seasons, data = doc["seasons"], doc["data"]
    if not isinstance(seasons, list) or not isinstance(data, dict) or len(set(seasons)) != len(seasons):
        raise ValueError("invalid official seasons/data")
    result = {}
    for code, entries in data.items():
        if not isinstance(entries, list) or len(entries) > len(seasons):
            raise ValueError(f"misaligned official entries: {code}")
        # An issuer may have fewer entries than the shared seasons axis.
        for season, entry in zip(seasons, entries, strict=False):
            if not isinstance(season, str) or not re.fullmatch(r"\d{4}Q[1-4]", season):
                raise ValueError("invalid official season")
            if entry is not None:
                if not isinstance(entry, list) or len(entry) not in (3, 4):
                    raise ValueError(f"invalid official entry: {code} {season}")
                result.setdefault(code, {})[season] = entry
    return result


def mops_finmind_differences(report_dir, official_path):
    """Compare revenue and parent NI in saved final MOPS reports against FinMind cells in TWD."""
    store = tw.load_store(read(official_path))
    final_seasons = {
        key for key, fetch in store["fetch"].items()
        if (markets := [fetch[market] for market in tw.LISTED_TYPEKS if market in fetch])
        and all(market.get("final") is True for market in markets)
    }
    stats = {kind: {"compared": 0, "over_2pct": 0} for kind in ("annual", "quarterly")}
    for path in sorted((report_dir / "financials").glob("*.json")):
        if not SYMBOL.fullmatch(path.stem):
            continue
        code = path.stem.split(".")[0]
        ytd = {key: entry for key, entry in store["data"].get(code, {}).items()
               if key in final_seasons and not entry[3] & tw.FLAG_OPENAPI}
        if not ytd:
            continue
        document = read(path)
        if document.get("currency") != "TWD":
            continue
        for kind, totals in stats.items():
            quarterly = kind == "quarterly"
            for period, row in rows(document[kind], quarterly).items():
                year, quarter = period if quarterly else (period, 4)
                current = ytd.get(tw.season_key(year, quarter))
                if current is None:
                    continue
                revenue, _, income, _ = current
                if quarterly and quarter > 1:
                    previous = ytd.get(tw.season_key(year, quarter - 1))
                    if previous is None:
                        continue
                    revenue, _ = tw.single_quarter(current, previous)
                    income = income - previous[2] if income is not None and previous[2] is not None else None
                for field, value in (("revenue", revenue), ("netIncome", income)):
                    source = row["_fieldSrc"].get(field, row["_source"])
                    stored = row.get(field)
                    if source == "finmind" and stored is not None and value is not None:
                        totals["compared"] += 1
                        totals["over_2pct"] += not fin.annual_basis_matches(stored, value * 1000)
    return stats


def finmind_seasons(doc):
    """FinMind income-statement store → {code: {season}} of seasons that hold a value."""
    if not isinstance(doc, dict) or not isinstance(doc.get("seasons"), list) or not isinstance(doc.get("data"), dict):
        raise ValueError("invalid tw-finmind.json")
    seasons = doc["seasons"]
    return {code: {season for season, entry in zip(seasons, entries, strict=False) if entry is not None}
            for code, entries in doc["data"].items() if isinstance(entries, list)}


def backfill_pages(doc):
    """MOPS backfill state → ({season: {code}} or None when the page was not kept, last season fetched)."""
    pages = doc.get("pages") if isinstance(doc, dict) else None
    if not isinstance(pages, dict):
        raise ValueError("invalid tw-mops-backfill.json")
    result = {}
    for key, page in pages.items():
        season = key.split(":")[0]
        if not re.fullmatch(r"\d{4}Q[1-4]", season):
            raise ValueError(f"invalid backfill page: {key}")
        if page is None:
            result.setdefault(season, None)
        elif isinstance(page, dict):
            result[season] = (result.get(season) or set()) | set(page)
        else:
            raise ValueError(f"invalid backfill page: {key}")
    return result, max(result) if result else None


def mops_presence(code, season, pages, last, official, official_seasons):
    """Whether a company is in the MOPS summary table of a season: listed, absent, pending or not_kept."""
    if last is None:
        return "unknown"
    if season > last:
        return "pending"
    if season in official_seasons:
        return "listed" if season in official.get(code, {}) else "absent"
    codes = pages.get(season, "missing")
    if codes == "missing":
        return "unknown"
    if codes is None:
        return "not_kept"
    return "listed" if code in codes else "absent"


def previous_season(year, q):
    return f"{year}Q{q - 1}" if q > 1 else None


def gap_reason(code, year, q, finmind, pages, last, official, official_seasons):
    """Why a quarter with a balance sheet has no income statement, from the stored sources alone.

    pending_backfill: the MOPS backfill has not reached the season yet.
    cumulative_only: a source has this season's value but not the previous quarter's, so only a
        half-year or full-year total exists and no single quarter can be derived.
    not_in_sources: neither FinMind nor the MOPS summary table lists the company for the season.
    unexplained: a source lists both this and the previous quarter; worth a closer look.
    unknown: a source file or page needed to decide was not available.
    """
    season, prev = f"{year}Q{q}", previous_season(year, q)
    fm = finmind.get(code) if finmind is not None else None
    fm_now = None if fm is None else season in fm
    fm_prev = None if fm is None or prev is None else prev in fm
    mops_now = mops_presence(code, season, pages, last, official, official_seasons)
    mops_prev = mops_presence(code, prev, pages, last, official, official_seasons) if prev else None
    if mops_now == "pending":
        return "pending_backfill"
    if fm_now and prev and fm_prev is False:
        return "cumulative_only"
    if mops_now == "listed" and prev and mops_prev == "absent":
        return "cumulative_only"
    if (fm_now and (prev is None or fm_prev)) or (mops_now == "listed" and (prev is None or mops_prev == "listed")):
        return "unexplained"
    if fm_now is False and mops_now in ("absent", "not_kept"):
        return "not_in_sources"
    return "unknown"


def has(row, fields):
    return any(row.get(field) is not None for field in fields)


def gaps(keys):
    keys = sorted(set(keys))
    return sorted(set(range(keys[0], keys[-1] + 1)) - set(keys)) if keys else []


def comparison_review(root, candidates, now=None):
    """Intersect the reviewed sample with today's gaps. Readability records a
    manual inspection of the following report, never an inference from tw.json.
    Rejected observations are diagnostic only and cannot authorize a write.
    """
    from datetime import datetime, timezone
    import apply_tw_historical_eps as writer

    # Group by first failing check. Page numbers count from the PDF cover.
    holds = {
        "original_half_year_only": ("7794.TWO/2025Q2", "6835.TW/2021Q2"),  # pp.8,5
        "original_missing": ("6671.TW/2018Q1", "6598.TW/2019Q2", "6887.TW/2024Q3", "6924.TW/2024Q3",
                             "6924.TW/2021FY", "7827.TW/2022FY"),
        "continuing_operations_only": ("6671.TW/2018Q2", "6671.TW/2018Q3"),  # p.6
        "different_entity_usd": ("6933.TW/2023Q1",),  # AMAX Engineering vs group
        "diluted_shares_changed": ("6933.TW/2023Q2",),  # note p.34: 36,176 vs 36,286
        "note_disagrees": ("4581.TW/2019Q3",),  # pp.26,24: 19,048 / 30,000 vs printed .64
        "exchange_ratio_changed": ("3716.TW/2023Q3", "3716.TW/2023FY"),  # 1:0.5
    }
    unreadable = {
        "annual_not_q4": ("3715.TW/2021Q4", "3716.TW/2023Q4", "4581.TW/2018Q4"),
        "no_comparison_found": ("7827.TW/2025Q2", "6962.TW/2021FY"),
        "wrong_document": ("6887.TW/2021FY",),  # link labelled FY2022 serves governance rules
    }
    details = {}
    list(writer.replay(root / "financials", now or datetime.now(timezone.utc), details=details))
    reviewed = {key: (True, outcome) for key, outcome in details.items() if "/" in key}
    for readable, reasons in ((True, holds), (False, unreadable)):
        for reason, keys in reasons.items():
            for key in keys:
                if key in reviewed:
                    raise ValueError(f"duplicate comparison review: {key}")
                reviewed[key] = (readable, reason)
    result = {}
    for period, keys in candidates.items():
        sample = {key: reviewed[key] for key in sorted(keys & reviewed.keys())}
        rejected = {key: outcome for key, (_, outcome) in sample.items() if outcome != "filled"}
        result[period] = dict(candidates=len(keys), sampled=len(sample), unreviewed=len(keys) - len(sample),
                              readable=sum(readable for readable, _ in sample.values()),
                              eligible=sorted(sample.keys() - rejected.keys()),
                              rejected=dict(Counter(rejected.values())), holds=rejected)
    return result


def audit(report_dir, check=None, *, comparisons=False):
    root = Path(report_dir)
    errors, totals = [], Counter()
    examples = defaultdict(list)
    eps_by_year = defaultdict(Counter)
    annual_null = Counter()
    annual_periods_by_year = Counter()
    annual_null_explicit, annual_null_absent = Counter(), Counter()
    annual_null_by_year = defaultdict(Counter)
    coverage = {freq: {field: Counter() for field in PROVENANCE_FIELDS} for freq in ("annual", "quarterly")}
    details = {}

    def record(key, symbol, period=None):
        totals[key] += 1
        if len(examples[key]) < 15:
            examples[key].append(symbol if period is None else f"{symbol}:{period}")

    def load(path, parser):
        try:
            return parser(read(path))
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            errors.append(f"{path.name}: {exc}")
            return {}

    official = load(root / "fundamentals/tw.json", official_rows)
    # Seasons kept in tw.json (every Q4 since 2013 plus recent ones); the rest come from the backfill pages.
    official_seasons = {season for entries in official.values() for season in entries}
    # Optional sources for gap reasons; without them the reason is "unknown", never an error.
    finmind_path = root / "fundamentals/tw-finmind.json"
    finmind = load(finmind_path, finmind_seasons) if finmind_path.exists() else None
    backfill_path = root / "fundamentals/tw-mops-backfill.json"
    loaded = load(backfill_path, backfill_pages) if backfill_path.exists() else None
    pages, last_page = loaded if isinstance(loaded, tuple) else ({}, None)
    candidates = {"quarterly": set(), "annual": set()}
    gap_reasons, gap_reasons_by_year, gap_list = Counter(), defaultdict(Counter), []
    state = load(root / "fundamentals/tw-financials-finmind.json", lambda doc: doc["fetch"])
    if not isinstance(state, dict):
        errors.append("invalid FinMind fetch state")
        state = {}
    fetch_counts = Counter()
    for code, info in state.items():
        if not isinstance(info, list) or len(info) < 3 or info[2] not in ("ok", "empty"):
            errors.append(f"invalid FinMind state entry: {code}")
        else:
            fetch_counts[info[2]] += 1
    for path in sorted((root / "financials").glob("*.json")):
        symbol = path.stem
        if not SYMBOL.fullmatch(symbol):
            continue
        totals["files"] += 1
        code = symbol.split(".")[0]
        try:
            doc = read(path)
            if doc.get("symbol") != symbol:
                raise ValueError("symbol mismatch")
            annual = rows(doc["annual"], False)
            quarterly = rows(doc["quarterly"], True)
            issues = doc.get("quality", {}).get("issues", [])
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            errors.append(f"{symbol}: {exc}")
            continue
        if "financial-sector-format" in issues:
            record("financial_sector_files", symbol)
        fields = set(FIELDS)
        for row in list(annual.values()) + list(quarterly.values()):
            fields.update(k for k in row if not k.startswith("_"))
        q_years = {year for year, _ in quarterly}
        missing_pl = [(year, q) for (year, q), row in quarterly.items()
                      if has(row, BS) and not has(row, PL)]
        missing_core = [(year, q) for (year, q), row in quarterly.items()
                        if has(row, BS) and not has(row, CORE_PL)]
        if missing_core:
            record("bs_without_core_pl_files", symbol)
        for year, q in missing_core:
            record("bs_without_core_pl_quarters", symbol, f"{year}Q{q}")
        if missing_pl:
            record("bs_without_pl_files", symbol)
        for year, q in missing_pl:
            record("bs_without_pl_quarters", symbol, f"{year}Q{q}")
            year_pl = [p for p in range(1, 5) if has(quarterly.get((year, p), {}), PL)]
            year_bs = [p for p in range(1, 5) if has(quarterly.get((year, p), {}), BS)]
            if "financial-sector-format" in issues:
                record("bs_without_pl_financial_format", symbol, f"{year}Q{q}")
            if q in (2, 4) and not any(p in (1, 3) for p in year_bs):
                record("bs_without_pl_halfyear_pattern", symbol, f"{year}Q{q}")
            if not year_pl:
                record("bs_without_pl_whole_year_pattern", symbol, f"{year}Q{q}")
            reason = gap_reason(code, year, q, finmind, pages, last_page, official, official_seasons)
            route = "next_year_comparative" if has(quarterly.get((year + 1, q), {}), PL) else "none"
            if comparisons and route == "next_year_comparative":
                candidates["quarterly"].add(f"{symbol}/{year}Q{q}")
            gap_reasons[reason] += 1
            gap_reasons_by_year[str(year)][reason] += 1
            record("gap_route_" + route, symbol, f"{year}Q{q}")
            record("gap_reason_" + reason, symbol, f"{year}Q{q}")
            gap_list.append([symbol, f"{year}Q{q}", reason, route])
        for year in sorted(set(annual) | q_years):
            qr = {q: quarterly.get((year, q), {}) for q in range(1, 5)}
            if year not in annual:
                continue
            row = annual[year]
            totals["annual_periods"] += 1
            annual_periods_by_year[str(year)] += 1
            for field in fields:
                if row.get(field) is None:
                    annual_null[field] += 1
                    annual_null_by_year[str(year)][field] += 1
                    (annual_null_explicit if field in row else annual_null_absent)[field] += 1
            if row.get("revenue") is None and not all(qr[q].get("revenue") is not None for q in qr):
                record("annual_revenue_null_incomplete_quarters", symbol, year)
            if row.get("revenue") is None and not all((year, q) in quarterly for q in qr):
                record("annual_revenue_null_missing_quarter_periods", symbol, year)
            if row.get("epsBasic") is None:
                record("annual_eps_null", symbol, year)
                yearly = eps_by_year[str(year)]
                yearly["total"] += 1
                off = official.get(code, {}).get(f"{year}Q4", [None, None, None])[1]
                counts = [shares(qr[q]) for q in (1, 2, 3)]
                if off is not None:
                    reason = "official_available"
                else:
                    yearly["no_official_value"] += 1
                    if not all(qr[q].get("epsBasic") is not None for q in qr):
                        reason = "incomplete_quarters"
                    elif any(v is None for v in counts):
                        reason = "share_count_unavailable"
                    elif max(counts) / min(counts) - 1 >= SHARE_STABLE_MAX:
                        reason = "unstable_shares"
                    else:
                        reason = "other"
                yearly[reason] += 1
                if reason != "official_available":
                    record("eps_no_official_value", symbol, year)
                    # A later annual report shows this year as its comparative column.
                    if f"{year + 1}Q4" in official.get(code, {}):
                        record("eps_route_next_year_comparative", symbol, year)
                        if comparisons:
                            candidates["annual"].add(f"{symbol}/{year}FY")
                record("eps_reason_" + reason, symbol, year)
        ag = gaps(annual)
        qg = gaps(year * 4 + q - 1 for year, q in quarterly)
        if ag:
            record("annual_gap_files", symbol)
        if qg:
            record("quarterly_gap_files", symbol)
        for year in ag:
            record("annual_gap_periods", symbol, year)
        for idx in qg:
            record("quarterly_gap_periods", symbol, f"{idx // 4}Q{idx % 4 + 1}")
        # Entire calendar years with quarterly history on both sides but no
        # annual or quarterly period at all; do not count listing boundaries.
        full_gaps = set(ag) & {idx // 4 for idx in qg if idx % 4 == 0 and
                               all(idx + n in qg for n in (1, 2, 3))}
        if full_gaps:
            record("whole_year_gap_files", symbol)
        for year in sorted(full_gaps):
            record("whole_year_gap_periods", symbol, year)
        for freq, series in (("annual", annual), ("quarterly", quarterly)):
            for field in PROVENANCE_FIELDS:
                counts = coverage[freq][field]
                counts["files"] += 1
                populated = [row for row in series.values() if row.get(field) is not None]
                counts["periods"] += len(series)
                counts["populated"] += len(populated)
                if populated:
                    counts["files_with_value"] += 1
                origins = set()
                for row in populated:
                    explicit = row["_fieldSrc"].get(field)
                    if explicit:
                        origin = explicit
                    elif row["_source"] == "yahoo":
                        origin = "yahoo"
                    else:
                        # Old mixed-source records lack per-field provenance.
                        origin = "unattributed_" + str(row["_source"])
                    counts[origin] += 1
                    origins.add(origin)
                if field == "interestExpense":
                    for origin in origins:
                        counts[f"files_with_{origin}"] += 1
                if populated and all(row["_fieldSrc"].get(field, row["_source"]) == "yahoo" for row in populated):
                    counts["files_confirmed_yahoo_only"] += 1
        if check and code == check[0]:
            year = check[1]
            details[symbol] = {
                "year": year, "annual": annual.get(year),
                "quarters": {str(q): {"stored": quarterly.get((year, q)),
                                      "implied_shares": shares(quarterly.get((year, q), {})),
                                      "official_ytd": official.get(code, {}).get(f"{year}Q{q}")}
                             for q in range(1, 5)},
                "official_annual_eps": official.get(code, {}).get(f"{year}Q4", [None, None, None])[1],
                "finmind_state": state.get(code),
            }
    if not totals["files"]:
        errors.append("no Taiwan financial statement files")
    return {**({"comparison_review": comparison_review(root, candidates)} if comparisons else {}),
            "totals": dict(totals), "finmind_state": dict(fetch_counts),
            "eps_null_by_year": dict(sorted(eps_by_year.items())),
            "annual_periods_by_year": dict(sorted(annual_periods_by_year.items())),
            "annual_null": dict(annual_null), "annual_null_by_year": dict(sorted(annual_null_by_year.items())),
            "annual_null_explicit": dict(annual_null_explicit), "annual_null_absent": dict(annual_null_absent),
            "gap_reasons": dict(gap_reasons), "gap_reasons_by_year": dict(sorted(gap_reasons_by_year.items())),
            "gap_list": gap_list,
            "field_coverage": coverage, "examples": dict(examples),
            "check": details, "structural_errors": errors}


def check_arg(value):
    try:
        code, year = value.split(":")
        return code, int(year)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected CODE:YEAR") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path, default=Path("docs/report"))
    parser.add_argument("--json", type=Path, help="optional output file (default: stdout only)")
    parser.add_argument("--check", type=check_arg)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--comparison-review", action="store_true", help="count reviewed pairs among current routes")
    parser.add_argument("--gaps-json", type=Path,
                        help="optional file for every quarter with a balance sheet but no income statement: "
                             "[symbol, season, reason, route]")
    parser.add_argument("--mops-finmind", type=Path, metavar="TW_JSON",
                        help="compare final MOPS revenue and net income with FinMind using a saved tw.json")
    args = parser.parse_args(argv)
    if args.mops_finmind:
        stats = mops_finmind_differences(args.report_dir, args.mops_finmind)
        print(json.dumps(stats, sort_keys=True))
        failed = any(not row["compared"] or row["over_2pct"] * 20 > row["compared"] for row in stats.values())
        return int(failed)
    result = audit(args.report_dir, args.check, comparisons=args.comparison_review)
    gap_list = result.pop("gap_list")
    if args.gaps_json:
        args.gaps_json.write_text(json.dumps(gap_list, ensure_ascii=False) + "\n", encoding="utf-8")
    output = json.dumps(result, ensure_ascii=False, sort_keys=True)
    print(output)
    if args.json:
        args.json.write_text(output + "\n", encoding="utf-8")
    return int(args.strict and bool(result["structural_errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
