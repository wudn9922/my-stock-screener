"""Collect official Taiwan monthly sales (source amounts in thousands of TWD).
Only the current report and its explicitly supplied comparison amounts are
known on cold start. Missing months are not invented.
"""
import argparse
import csv
from io import StringIO
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

try:
    from .output_guard import OutputRejected, require, retain_keys, unique_keys
except ImportError:
    from output_guard import OutputRejected, require, retain_keys, unique_keys

SOURCES = {
    "TW": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
    "TWO": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O",
}
MOPS_MARKETS = {"TW": "sii", "TWO": "otc"}
MOPS_BASE = "https://mopsov.twse.com.tw/nas/t21"
TAIPEI = ZoneInfo("Asia/Taipei")
MOPS_INTERVAL_SECONDS = 10
REQUEST_TIMEOUT_SECONDS = 45
LABEL = "TW monthly revenue"
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
SYMBOL = re.compile(r"^\d{4,6}[A-Z]?\.(TW|TWO)$")
ANCHORS = {"2330.TW", "2317.TW"}
OUTPUT = Path("docs/report/tw-monthly-revenue.json")
MAX_SAFE_INTEGER = 9_007_199_254_740_991
SOURCE_AMOUNTS = {
    "revenue": "營業收入-當月營收",
    "priorMonthRevenue": "營業收入-上月營收",
    "priorYearRevenue": "營業收入-去年當月營收",
}


def month_offset(month, delta):
    require(isinstance(month, str) and MONTH.fullmatch(month), LABEL, f"invalid month {month!r}")
    year, m = map(int, month.split("-"))
    y, n = divmod(year * 12 + m - 1 + delta, 12)
    return f"{y:04d}-{n + 1:02d}"


def official_month(value):
    raw = str(value).strip()
    require(re.fullmatch(r"\d{5}|\d{6}", raw), LABEL, f"invalid ROC month {raw!r}")
    month = f"{int(raw[:-2]) + 1911:04d}-{raw[-2:]}"
    return month_offset(month, 0)


def mops_url(suffix, month):
    year, number = map(int, month.split("-"))
    market = MOPS_MARKETS[suffix]
    return f"{MOPS_BASE}/{market}/t21sc03_{year - 1911}_{number}.csv"


class MopsBlocked(ValueError):
    """The official site refused access; don't retry or try other boards this run."""


def parse_mops_csv(body, suffix, month):
    """An official board export has the revenue month on every issuer's CSV row."""
    if b"FOR SECURITY REASONS" in body.upper():
        raise MopsBlocked("MOPS refused access")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("cp950")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    required = {"資料年月", "公司代號", *SOURCE_AMOUNTS.values()}
    header = reader.fieldnames or []
    require(required <= set(header) and len(set(header)) == len(header), LABEL, "invalid MOPS CSV header")
    rows = list(reader)
    if not rows:
        return {}
    require(all(None not in row and None not in row.values() and official_month(row["資料年月"]) == month
                for row in rows), LABEL,
            f"{suffix} MOPS CSV does not match {month}")
    codes = [f"{row['公司代號'].strip()}.{suffix}" for row in rows]
    require(all(SYMBOL.fullmatch(symbol) for symbol in codes), LABEL, "invalid MOPS company symbol")
    unique_keys(codes, LABEL)
    missing = {"", "-", "--", "---", "—", "不適用", "N/A", "尚未申報", "尚未公布"}
    rows = [row for row in rows if row[SOURCE_AMOUNTS["revenue"]].strip() not in missing]
    if not rows:
        return {}
    for row in rows:
        for key in ("priorMonthRevenue", "priorYearRevenue"):
            column = SOURCE_AMOUNTS[key]
            if row[column].strip() in missing:
                row[column] = ""  # No comparison does not invalidate the filed current month.
    parsed = parse_source(rows, suffix, as_of=month)[month]
    return {symbol: {**row, "source": "MOPS"} for symbol, row in parsed.items()}


def amount(value, *, optional=False):
    raw = str(value).strip() if value is not None else ""
    if optional and raw in {"", "-", "--", "不適用", "N/A"}:
        return None
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", raw):
        raise ValueError(f"invalid revenue amount {value!r}")
    number = int(raw.replace(",", "")) * 1000
    if abs(number) > MAX_SAFE_INTEGER:
        raise ValueError("amount exceeds safe integer")
    return number


def safe_amount(value):
    return type(value) is int and abs(value) <= MAX_SAFE_INTEGER


def dated_rows(rows, suffix):
    require(isinstance(rows, list) and rows, LABEL, f"{suffix} empty or invalid response")
    result = []
    for row in rows:
        require(isinstance(row, dict), LABEL, f"{suffix} invalid row")
        result.append((official_month(row.get("資料年月")), row))
    return result


def parse_source(rows, suffix, *, as_of=None):
    dated = dated_rows(rows, suffix)
    latest = as_of or max(month for month, _ in dated)
    cutoff = month_offset(latest, -1)
    result = {}
    seen = {}
    malformed = {}
    ignored = 0
    for month, row in dated:
        if month < cutoff:
            ignored += 1
            continue
        code = str(row.get("公司代號", "")).strip()
        symbol = f"{code}.{suffix}"
        require(SYMBOL.fullmatch(symbol), LABEL, f"invalid company {symbol!r}")
        month_symbols = seen.setdefault(month, set())
        require(symbol not in month_symbols, LABEL, f"duplicate company {symbol} in {month}")
        month_symbols.add(symbol)
        entry = {"month": month, "reported": True}
        try:
            for key, column in SOURCE_AMOUNTS.items():
                entry[key] = amount(row.get(column), optional=key != "revenue")
        except ValueError as exc:
            detail = f"{symbol} {month} ({column}): {exc}"
            require(symbol not in ANCHORS, LABEL, f"invalid anchor {detail}")
            malformed.setdefault(month, []).append(detail)
            continue
        result.setdefault(month, {})[symbol] = entry
    print(f"{LABEL} {suffix}: ignored {ignored} rows older than {cutoff}")
    for month, failures in sorted(malformed.items()):
        total = len(seen[month])
        # Allow one isolated bad issuer in a small feed; large feeds get at most 1%, capped at five.
        limit = min(5, max(1, total // 100))
        require(result.get(month) and len(failures) <= limit, LABEL,
                f"{suffix} {month}: {len(failures)}/{total} malformed revenue rows "
                f"(limit {limit}; at least one valid row required): {'; '.join(failures[:5])}")
        print(f"{LABEL} {suffix}: excluding {len(failures)}/{total} malformed rows from {month} refresh: "
              f"{'; '.join(failures)}", file=sys.stderr)
    require(result, LABEL, f"{suffix} no valid rows in latest two months")
    return result


def growth(current, prior):
    if current is None or prior is None or prior <= 0:
        return None
    return round((current / prior - 1) * 100, 6)


def read_previous(previous):
    if previous is None:
        return None, {}
    require(isinstance(previous, dict) and previous.get("version") == 1
            and previous.get("unit") == "TWD" and isinstance(previous.get("items"), dict),
            LABEL, "invalid previous schema")
    as_of = month_offset(previous.get("asOf"), 0)
    items = {}
    for symbol, record in previous["items"].items():
        require(SYMBOL.fullmatch(symbol) and isinstance(record, dict)
                and isinstance(record.get("rows"), list), LABEL, "invalid previous symbol")
        rows = record["rows"]
        require(all(isinstance(row, dict) for row in rows), LABEL, "invalid previous rows")
        unique_keys([row.get("month") for row in rows], LABEL)
        history = {}
        for row in rows:
            month = month_offset(row["month"], 0)
            require(month <= as_of and safe_amount(row.get("revenue"))
                    and isinstance(row.get("reported"), bool), LABEL, "invalid previous revenue")
            for key in ("priorMonthRevenue", "priorYearRevenue"):
                value = row.get(key)
                require(value is None or safe_amount(value), LABEL, "invalid comparison")
            history[month] = dict(row)
        items[symbol] = history
    return as_of, items


def build(sources, previous=None, *, now=None, mops_by_market=None):
    old_month, items = read_previous(previous)
    official_as_of = max(month for suffix in SOURCES
                         for month, _ in dated_rows(sources.get(suffix), suffix))
    now = now or datetime.now(timezone.utc)
    local_month = now.astimezone(TAIPEI).strftime("%Y-%m")
    mops_month = month_offset(local_month, -1)
    early = mops_by_market or {}
    require(all(symbol.endswith("." + suffix) and row["month"] == mops_month and row["reported"]
                for suffix, reports in early.items() for symbol, row in reports.items()),
            LABEL, "unexpected MOPS issuer or period")
    retained_early_months = {month for history in items.values() for month, row in history.items()
                             if row["reported"] and row.get("source") == "MOPS"}
    if any(early.values()):
        retained_early_months.add(mops_month)
    as_of = max({official_as_of, *retained_early_months})
    require(as_of <= local_month and (old_month is None or as_of >= old_month),
            LABEL, "future or regressed report month")
    parsed = {suffix: parse_source(sources.get(suffix), suffix, as_of=official_as_of) for suffix in SOURCES}
    coverage_by_market = {}
    for suffix, by_month in parsed.items():
        prior_by_month = {}
        prior_openapi = {}
        for symbol, history in items.items():
            if symbol.endswith("." + suffix):
                for month, row in history.items():
                    if row["reported"]:
                        prior_by_month.setdefault(month, set()).add(symbol)
                        if row.get("source") != "MOPS":
                            prior_openapi.setdefault(month, set()).add(symbol)
        latest = max(by_month)
        prior_latest = max(prior_by_month, default=None)
        latest_openapi = max(prior_openapi, default=None)
        require(latest_openapi is None or latest >= latest_openapi, LABEL, f"{suffix} regressed report month")
        # Old-month rows naturally disappear as the same companies report the new month.
        # Only compare the latest month in this market against that SAME month's prior reporters.
        retain_keys(by_month[latest], prior_openapi.get(latest, set()),
                    f"{LABEL} {suffix} {latest}", min_share=.85, anchors=ANCHORS)
        prior_coverage = (previous or {}).get("coverageByMarket", {}).get(suffix, {})
        expected = prior_coverage.get("expected")
        if not isinstance(expected, int) or isinstance(expected, bool) or expected < 1:
            # Legacy snapshot: latest actual report cohort. Cold start has no known full baseline.
            expected = (len(prior_by_month[prior_latest]) if prior_latest else
                        len(set().union(*(set(rows) for rows in by_month.values()))))
        elif as_of != old_month:
            # Freeze the denominator through the reporting window; carry the last mature
            # cohort forward rather than using a newly started, incomplete month's count.
            old_count = len(prior_by_month.get(old_month, set()))
            if old_count >= .85 * expected:
                expected = old_count
        # The supplemental feed does not weaken the OpenAPI coverage gate and cannot
        # overwrite the market's official open-data value for the same issuer/month.
        for symbol, row in early.get(suffix, {}).items():
            if symbol not in by_month.get(mops_month, {}) and symbol not in prior_openapi.get(mops_month, set()):
                by_month.setdefault(mops_month, {})[symbol] = row
        reported = set(by_month.get(as_of, {}))
        reported.update(prior_by_month.get(as_of, set()) - prior_openapi.get(as_of, set()))
        coverage_by_market[suffix] = {"month": as_of, "reported": len(reported), "expected": expected}
        for report_month, rows in sorted(by_month.items()):
            for symbol, row in rows.items():
                history = items.setdefault(symbol, {})
                history[report_month] = row
                for key, offset in (("priorMonthRevenue", -1), ("priorYearRevenue", -12)):
                    value = row[key]
                    month = month_offset(report_month, offset)
                    if value is not None and (month not in history or not history[month]["reported"]):
                        history[month] = {"month": month, "revenue": value, "reported": False,
                                          "priorMonthRevenue": None, "priorYearRevenue": None}
    start = month_offset(as_of, -23)
    output = {}
    for symbol, history in items.items():
        def prior(row, key, offset):
            # Prefer the published same-period comparison; fall back to actual history.
            value = row.get(key)
            return value if value is not None else history.get(month_offset(row["month"], offset), {}).get("revenue")

        for row in history.values():
            row["priorMonthRevenue"] = prior(row, "priorMonthRevenue", -1)
            row["priorYearRevenue"] = prior(row, "priorYearRevenue", -12)
            row["mom"] = growth(row["revenue"], row["priorMonthRevenue"])
            row["yoy"] = growth(row["revenue"], row["priorYearRevenue"])
        rows = [history[month] for month in sorted(history) if start <= month <= as_of]
        recent = [history.get(month_offset(as_of, -i)) for i in range(3)]
        yoy3 = None
        if all(row is not None and row["priorYearRevenue"] is not None for row in recent):
            yoy3 = growth(sum(row["revenue"] for row in recent),
                          sum(row["priorYearRevenue"] for row in recent))
        if rows:
            # A comparison value is useful history, but it never proves that the
            # company made a filing for that month.
            latest_report = next((row["month"] for row in reversed(rows) if row["reported"]), None)
            output[symbol] = {"rows": rows, "yoy3": yoy3, "asOf": latest_report}
    coverage = {"month": as_of,
                "reported": sum(c["reported"] for c in coverage_by_market.values()),
                "expected": sum(c["expected"] for c in coverage_by_market.values())}
    return {"version": 1, "unit": "TWD", "asOf": as_of,
            "generatedAt": now.isoformat(), "coverage": coverage,
            "coverageByMarket": coverage_by_market, "items": output}


def request_mops(url):
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS, allow_redirects=False)
    if (response.is_redirect or response.status_code in (401, 403, 429)
            or b"FOR SECURITY REASONS" in response.content.upper()):
        raise MopsBlocked(f"MOPS refused access (HTTP {response.status_code})")
    response.raise_for_status()
    return response.content


def supplemental_mops(fetch, previous, now, sleep):
    """At most one public bulk file per board per Taipei day, for a single completed month."""
    local_day = now.astimezone(TAIPEI).date().isoformat()
    month = month_offset(local_day[:7], -1)
    stored = (previous or {}).get("mopsChecksByMarket", {})
    checks = {}
    reports = {}
    sent, blocked = False, False
    for suffix in MOPS_MARKETS:
        old = stored.get(suffix) if isinstance(stored, dict) else None
        if isinstance(old, dict) and old.get("day") == local_day and old.get("month") == month:
            checks[suffix] = old
            blocked |= old.get("status") == "blocked"
            continue
        status = "blocked" if blocked else "unavailable"
        if not blocked:
            if sent:
                sleep(MOPS_INTERVAL_SECONDS)
            sent = True
            try:
                reports[suffix] = parse_mops_csv(fetch(mops_url(suffix, month)), suffix, month)
                status = "reported" if reports[suffix] else "no-rows"
            except MopsBlocked as exc:
                print(f"::warning::{LABEL} {suffix} {month}: {exc}; retaining official/last confirmed figures")
                status = "blocked"
                blocked = True
            except (requests.RequestException, OutputRejected, ValueError, csv.Error, OSError) as exc:
                print(f"::warning::{LABEL} {suffix} {month}: {exc}; retaining official/last confirmed figures")
        checks[suffix] = {"day": local_day, "month": month, "status": status}
    return reports, checks


def run(output=OUTPUT, fetch=None, *, fetch_mops=None, now=None, sleep=time.sleep):
    def request(url):
        response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()

    if fetch is None:
        fetch = request
        fetch_mops = fetch_mops or request_mops
    now = now or datetime.now(timezone.utc)
    previous = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    sources = {suffix: fetch(url) for suffix, url in SOURCES.items()}
    supplements, checks = supplemental_mops(fetch_mops, previous, now, sleep) if fetch_mops else ({}, {})
    candidate = build(sources, previous, now=now, mops_by_market=supplements)
    if checks:
        candidate["mopsChecksByMarket"] = checks
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".json.tmp")
    try:
        temp.write_text(json.dumps(candidate, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
                        encoding="utf-8")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        result = run(args.output)
        print(f"Published {result['asOf']}: {len(result['items'])} companies")
    except (OutputRejected, requests.RequestException, ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
