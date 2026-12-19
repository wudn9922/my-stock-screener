"""Collect official Taiwan monthly sales (source amounts in thousands of TWD).
Refresh current reports via OpenAPI and fill missing months from MOPS CSVs.
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import requests

try:
    from .monthly_revenue_outcome import ARTIFACT, OUTCOME, kept_receipt, utc_timestamp
    from .output_guard import OutputRejected, require, retain_keys, unique_keys
    from .tpex_retry import tpex_read, transient
except ImportError:
    from monthly_revenue_outcome import ARTIFACT, OUTCOME, kept_receipt, utc_timestamp
    from output_guard import OutputRejected, require, retain_keys, unique_keys
    from tpex_retry import tpex_read, transient

SOURCES = {
    "TW": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
    "TWO": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O",
}
LABEL = "TW monthly revenue"
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
SYMBOL = re.compile(r"^\d{4,6}[A-Z]?\.(TW|TWO)$")
ANCHORS = {"2330.TW", "2317.TW"}
OUTPUT = Path("docs/report") / ARTIFACT
MAX_SAFE_INTEGER = 9_007_199_254_740_991
TAIPEI = ZoneInfo("Asia/Taipei")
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


def fetch_mops(month, suffix):
    year, number = map(int, month.split("-"))
    market = {"TW": "sii", "TWO": "otc"}[suffix]
    response = requests.get("https://mopsov.twse.com.tw/server-java/FileDownLoad", params={
        "step": 9, "functionName": "show_file2", "filePath": f"/t21/{market}/",
        "fileName": f"t21sc03_{year - 1911}_{number}.csv",
    }, timeout=45)
    response.raise_for_status()
    return response.content


def historical_rows(content, month, suffix):
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), strict=True)
    require({"資料年月", "公司代號", *SOURCE_AMOUNTS.values()} <= set(reader.fieldnames or ()),
            LABEL, "unexpected MOPS CSV header")
    rows = []
    for row in reader:
        match = re.fullmatch(r"(\d{3})/(0?[1-9]|1[0-2])", row["資料年月"] or "")
        require(match and None not in row, LABEL, "invalid MOPS CSV row")
        row["資料年月"] = f"{match[1]}{int(match[2]):02d}"
        require(official_month(row["資料年月"]) == month, LABEL, "unexpected MOPS report month")
        rows.append(row)
    return parse_source(rows, suffix, as_of=month)[month]


def backfill(items, coverage, as_of, fetch_history, sleep):
    # Only actual reports count: current OpenAPI also supplies isolated comparison values.
    # Newest gaps first so the three-month YoY can recover even on a partial run.
    # Leave room for publication inside the shared fundamentals workflow.
    deadline = time.monotonic() + 540
    requested = False
    for offset in range(1, 24):
        month = month_offset(as_of, -offset)
        for suffix, market in coverage.items():
            reported = {s for s, history in items.items()
                        if s.endswith("." + suffix) and history.get(month, {}).get("reported")}
            anchors = ANCHORS & items.keys() if suffix == "TW" else set()
            minimum = .85 * market["expected"]
            if len(reported) >= minimum and anchors <= reported:
                continue
            if time.monotonic() + 8 + 45 > deadline:
                print(f"{LABEL}: backfill budget reached; resume at {suffix} {month} next run")
                return
            if requested:
                sleep(8)  # same spacing as the MOPS statements collector
            requested = True
            try:
                rows = historical_rows(fetch_history(month, suffix), month, suffix)
                require(len(rows) >= minimum and anchors <= rows.keys(), LABEL, "incomplete MOPS report")
            except (requests.RequestException, OutputRejected, ValueError, csv.Error) as exc:
                # Keep current OpenAPI data and any completed backfill. Resume on the next run.
                print(f"{LABEL}: backfill paused at {suffix} {month}: {exc}", file=sys.stderr)
                return
            for symbol, row in rows.items():
                if symbol in items and symbol not in reported:
                    items[symbol][month] = row


def build(sources, previous=None, *, now=None, fetch_history=None, sleep=time.sleep):
    old_month, items = read_previous(previous)
    as_of = max(month for suffix in SOURCES
                for month, _ in dated_rows(sources.get(suffix), suffix))
    now = now or datetime.now(timezone.utc)
    require(as_of <= now.strftime("%Y-%m") and (old_month is None or as_of >= old_month),
            LABEL, "future or regressed report month")
    parsed = {suffix: parse_source(sources.get(suffix), suffix, as_of=as_of) for suffix in SOURCES}
    coverage_by_market = {}
    for suffix, by_month in parsed.items():
        prior_by_month = {}
        for symbol, history in items.items():
            if symbol.endswith("." + suffix):
                for month, row in history.items():
                    if row["reported"]:
                        prior_by_month.setdefault(month, set()).add(symbol)
        latest = max(by_month)
        prior_latest = max(prior_by_month, default=None)
        require(prior_latest is None or latest >= prior_latest, LABEL, f"{suffix} regressed report month")
        # Old-month rows naturally disappear as the same companies report the new month.
        # Only compare the latest month in this market against that SAME month's prior reporters.
        retain_keys(by_month[latest], prior_by_month.get(latest, set()),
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
        reported = len(by_month.get(as_of, {}))
        expected = max(expected, reported)  # a growing cohort cannot exceed 100% coverage
        coverage_by_market[suffix] = {"month": as_of, "reported": reported, "expected": expected}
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
    if fetch_history is not None:
        backfill(items, coverage_by_market, as_of, fetch_history, sleep)
    start = month_offset(as_of, -23)
    output = {}
    for symbol, history in items.items():
        def prior(row, key, offset, *, history=history):
            # Prefer the published same-period comparison; fall back to actual history.
            value = row.get(key)
            return value if value is not None else history.get(month_offset(row["month"], offset), {}).get("revenue")

        for row in history.values():
            row["priorMonthRevenue"] = prior(row, "priorMonthRevenue", -1)
            row["priorYearRevenue"] = prior(row, "priorYearRevenue", -12)
            row["mom"] = growth(row["revenue"], row["priorMonthRevenue"])
            row["yoy"] = growth(row["revenue"], row["priorYearRevenue"])
            # Keep the source amount, but never rank a negative sale or a
            # change exceeding ±1,000% against a tiny base as ordinary growth.
            flags = []
            if row["revenue"] < 0:
                flags.append("negative-revenue")
            for key in ("mom", "yoy"):
                if row[key] is not None and abs(row[key]) > 1000:
                    flags.append(f"extreme-{key}")
                    row[key] = None
            if row["revenue"] < 0:
                row["yoy"] = None
            row.pop("flags", None)
            if flags:
                row["flags"] = flags
        rows = [history[month] for month in sorted(history) if start <= month <= as_of]
        recent = [history.get(month_offset(as_of, -i)) for i in range(3)]
        yoy3 = None
        if all(row is not None and not row.get("flags") and row["priorYearRevenue"] is not None
               and row["priorYearRevenue"] > 0 for row in recent):
            yoy3 = growth(sum(row["revenue"] for row in recent),
                          sum(row["priorYearRevenue"] for row in recent))
        if rows:
            output[symbol] = {"rows": rows, "yoy3": yoy3}
    coverage = {"month": as_of,
                "reported": sum(c["reported"] for c in coverage_by_market.values()),
                "expected": sum(c["expected"] for c in coverage_by_market.values())}
    return {"version": 1, "unit": "TWD", "asOf": as_of,
            "generatedAt": now.isoformat(), "coverage": coverage,
            "coverageByMarket": coverage_by_market, "items": output}


class TpexUnavailable(OutputRejected):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"{LABEL}: current TPEx OpenAPI unavailable ({reason}); no fresh output")


def tpex_requests_adapter(fetch, url):
    """Translate requests failures to the existing public-feed retry contract."""
    try:
        return fetch(url)
    except requests.Timeout:
        raise TimeoutError("TPEx OpenAPI read timed out") from None
    except requests.ConnectionError as exc:
        # Requests reports ordinary connection failures in its own class.
        # Do not accept subclasses such as SSL or proxy configuration errors.
        if type(exc) is not requests.ConnectionError:
            raise
        raise ConnectionError("TPEx OpenAPI connection interrupted") from None
    except requests.HTTPError as exc:
        # Response objects are false for HTTP errors, including 429 and 525.
        status = getattr(exc.response, "status_code", None)
        if not isinstance(status, int):
            raise
        raise HTTPError(url, status, "TPEx OpenAPI error", None, None) from None


def current_sources(fetch, wait):
    listed = fetch(SOURCES["TW"])
    try:
        otc = tpex_read(lambda url: tpex_requests_adapter(fetch, url), SOURCES["TWO"], wait=wait)
    except (OSError, requests.RequestException) as exc:
        if getattr(exc, "code", None) == 429 or transient(exc):
            # Unknown/malformed listed responses must not be hidden by a
            # simultaneous TPEx outage, even though no new bundle is written.
            parsed = parse_source(listed, "TW")
            require(ANCHORS <= parsed[max(parsed)].keys(), LABEL, "TW current snapshot missing anchors")
            reason = "tpex-rate-limit" if getattr(exc, "code", None) == 429 else "tpex-read-interrupted"
            raise TpexUnavailable(reason) from None
        detail = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
        raise OutputRejected(f"{LABEL}: current TPEx OpenAPI failed ({detail}); no fresh output") from None
    return {"TW": listed, "TWO": otc}


def can_keep(previous, checked):
    """A known recent snapshot must still have both verified market cohorts."""
    try:
        month, items = read_previous(previous)
        if month is None or utc_timestamp(previous["generatedAt"]) > checked:
            return False
        calendar_month = checked.astimezone(TAIPEI).strftime("%Y-%m")
        if month not in {month_offset(calendar_month, -1), month_offset(calendar_month, -2)}:
            return False
        for suffix in SOURCES:
            valid = sum(symbol.endswith("." + suffix) and history.get(month, {}).get("reported") is True
                        for symbol, history in items.items())
            part = previous["coverageByMarket"][suffix]
            expected, reported = part["expected"], part["reported"]
            if (part["month"] != month or type(expected) is not int or type(reported) is not int
                    or not 0 < reported <= expected or valid < reported
                    or 100 * reported < 85 * expected):
                return False
        return True
    except (KeyError, TypeError, ValueError, OutputRejected):
        return False


def atomic_json(output, document):
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".json.tmp")
    try:
        temp.write_text(json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
                        encoding="utf-8")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)


def run(output=OUTPUT, fetch=None, *, fetch_history=None, hold_output=None, now=None, wait=time.sleep):
    def request(url):
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        return response.json()

    def stamp():
        return now or datetime.now(timezone.utc)

    fetch = fetch or request
    prior_bytes = output.read_bytes() if output.exists() else None
    previous = json.loads(prior_bytes) if prior_bytes is not None else None
    try:
        sources = current_sources(fetch, wait)
    except TpexUnavailable as exc:
        checked = stamp()
        if (hold_output is None or hold_output.resolve() == output.resolve()
                or not can_keep(previous, checked) or prior_bytes != output.read_bytes()):
            raise
        atomic_json(hold_output, kept_receipt(prior_bytes, previous, checked, exc.reason))
        print(f"::warning::{LABEL}: TPEx unavailable; retained verified {previous['asOf']} "
              "(monthly revenue not published)")
        return None
    candidate = build(sources, previous, now=stamp(), fetch_history=fetch_history)
    atomic_json(output, candidate)
    # The shared workflow owns and publishes this file (if it exists). A new
    # artifact also invalidates any old hold via its recorded digest.
    return candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--keep-verified-previous", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.output, fetch_history=fetch_mops,
                     hold_output=args.output.with_name(OUTCOME) if args.keep_verified_previous else None)
        if actions_output := os.environ.get("GITHUB_OUTPUT"):
            with open(actions_output, "a", encoding="utf-8") as stream:
                stream.write("outcome=" + ("held" if result is None else "published") + "\n")
        if result is not None:
            print(f"Published {result['asOf']}: {len(result['items'])} companies")
    except (OutputRejected, requests.RequestException, ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
