"""Collect official Taiwan monthly sales (source amounts in thousands of TWD).
Only the current report and its explicitly supplied comparison amounts are
known on cold start. Missing months are not invented.
"""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

try:
    from .output_guard import OutputRejected, finite, require, retain_keys, unique_keys
except ImportError:
    from output_guard import OutputRejected, finite, require, retain_keys, unique_keys

SOURCES = {
    "TW": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
    "TWO": "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O",
}
LABEL = "TW monthly revenue"
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
SYMBOL = re.compile(r"^\d{4,6}[A-Z]?\.(TW|TWO)$")
ANCHORS = {"2330.TW", "2317.TW"}
OUTPUT = Path("docs/report/tw-monthly-revenue.json")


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
    raw = str(value).strip().replace(",", "") if value is not None else ""
    if optional and raw in {"", "-", "--", "不適用", "N/A"}:
        return None
    require(re.fullmatch(r"\d+", raw), LABEL, f"invalid revenue amount {value!r}")
    number = int(raw) * 1000
    require(number <= 9_007_199_254_740_991, LABEL, "amount exceeds safe integer")
    return number


def parse_source(rows, suffix):
    require(isinstance(rows, list) and rows, LABEL, f"{suffix} empty or invalid response")
    result = {}
    months = set()
    for row in rows:
        require(isinstance(row, dict), LABEL, f"{suffix} invalid row")
        code = str(row.get("公司代號", "")).strip()
        symbol = f"{code}.{suffix}"
        require(SYMBOL.fullmatch(symbol), LABEL, f"invalid company {symbol!r}")
        require(symbol not in result, LABEL, f"duplicate company {symbol}")
        month = official_month(row.get("資料年月"))
        months.add(month)
        result[symbol] = {
            "month": month,
            "revenue": amount(row.get("營業收入-當月營收")),
            "priorMonthRevenue": amount(row.get("營業收入-上月營收"), optional=True),
            "priorYearRevenue": amount(row.get("營業收入-去年當月營收"), optional=True),
            "reported": True,
        }
    require(len(months) == 1, LABEL, f"{suffix} mixed report months")
    return months.pop(), result


def growth(current, prior):
    if current is None or prior is None or prior == 0:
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
            require(month <= as_of and finite(row.get("revenue")) and row["revenue"] >= 0
                    and isinstance(row.get("reported"), bool), LABEL, "invalid previous revenue")
            for key in ("priorMonthRevenue", "priorYearRevenue"):
                value = row.get(key)
                require(value is None or (finite(value) and value >= 0), LABEL, "invalid comparison")
            history[month] = dict(row)
        items[symbol] = history
    return as_of, items


def build(sources, previous=None, *, now=None):
    old_month, items = read_previous(previous)
    parsed = {suffix: parse_source(sources.get(suffix), suffix) for suffix in SOURCES}
    months = {month for month, _ in parsed.values()}
    require(len(months) == 1, LABEL, "TWSE and TPEx report months differ")
    as_of = months.pop()
    now = now or datetime.now(timezone.utc)
    require(as_of <= now.strftime("%Y-%m") and (old_month is None or as_of >= old_month),
            LABEL, "future or regressed report month")
    for suffix, (_, rows) in parsed.items():
        prior = {symbol for symbol, history in items.items()
                 if symbol.endswith("." + suffix) and old_month in history
                 and history[old_month]["reported"]}
        retain_keys(rows, prior, f"{LABEL} {suffix}", min_share=.85, anchors=ANCHORS)
        known_anchors = {symbol for symbol in ANCHORS if symbol.endswith("." + suffix) and items.get(symbol)}
        require(not (known_anchors - rows.keys()), LABEL, "previous anchor missing")
        for symbol, row in rows.items():
            history = items.setdefault(symbol, {})
            history[as_of] = row
            for key, offset in (("priorMonthRevenue", -1), ("priorYearRevenue", -12)):
                value = row[key]
                month = month_offset(as_of, offset)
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
            output[symbol] = {"rows": rows, "yoy3": yoy3}
    return {"version": 1, "unit": "TWD", "asOf": as_of,
            "generatedAt": now.isoformat(), "items": output}


def run(output=OUTPUT, fetch=None):
    def request(url):
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        return response.json()

    fetch = fetch or request
    previous = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    candidate = build({suffix: fetch(url) for suffix, url in SOURCES.items()}, previous)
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
