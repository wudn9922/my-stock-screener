"""Read-only replay of the US part of a specific archive warning cohort.

Run as a module; neither the archive writer nor any publishing code is invoked.
Yahoo quote OHLC and split dates must come from the SAME daily chart response.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.universe_sources import US_SYMBOL
from scripts.us_archive_source_revision import evaluate_revision
from scripts.us_revision_append import evaluate_final

NY = ZoneInfo("America/New_York")
RUN = 47978253236
JOB = 147181118546
ARCHIVE = "81180884253ba44a303345c92b1bfdddc59dd9fd"
# Use the original run's completed session, not newer bars from later reruns.
AS_OF = datetime(2026, 12, 8, 3, 46, 5, tzinfo=UTC)
ROSTER = Path(__file__).with_name("fixtures") / "us_revision_cohort_47978253236.txt"
COHORT_DIGEST = "704991ffbbf2f7c1c77a56a78e2dd9300a406c0667bfddc2592bfd075dc45979"
PRICE_FIELDS = ("open", "high", "low", "close", "volume")
MAX_BYTES = 8 * 1024 * 1024
SPACING = 10
BUDGET = 75 * 60


class Unavailable(Exception):
    """Only machine-defined codes can reach the report."""
    def __init__(self, reason, *, stop=False):
        super().__init__(reason)
        self.reason = reason
        self.stop = stop


def cohort():
    raw = ROSTER.read_bytes()
    if hashlib.sha256(raw).hexdigest() != COHORT_DIGEST:
        raise ValueError("pinned run roster hash mismatch")
    lines = raw.decode("ascii").splitlines()
    if len(lines) != 259 or lines != sorted(set(lines)):
        raise ValueError("expected the original run's complete set of 259 warnings")
    if sum(bool(US_SYMBOL.fullmatch(s)) for s in lines) != 255 or any(
        not (US_SYMBOL.fullmatch(s) or re.fullmatch(r"[0-9]{4}\.(TW|TWO)", s)) for s in lines
    ):
        raise ValueError("run cohort market mismatch")
    return lines


def archived_rows(root, symbol):
    try:
        directory = root / "us" / symbol
        idx = json.loads((root / "index" / "us" / (symbol + ".json")).read_bytes())
        if (idx["symbol"], idx["market"], idx["version"]) != (symbol, "us", 1):
            raise ValueError
        years = idx["years"]
        if not years or {p.stem for p in directory.glob("*.csv")} != set(years):
            raise ValueError
        rows = []
        for year, desc in sorted(years.items()):
            if not re.fullmatch(r"[0-9]{4}", year):
                raise ValueError
            raw = (directory / (year + ".csv")).read_bytes()
            if hashlib.sha256(raw).hexdigest() != desc["sha256"] or len(raw) != desc["csvBytes"]:
                raise ValueError
            reader = csv.reader(io.StringIO(raw.decode("utf-8")))
            if next(reader, []) != ["Date", "Open", "High", "Low", "Close", "Volume"]:
                raise ValueError
            part = list(reader)
            if (not part or (len(part), part[0][0], part[-1][0]) !=
                    (desc["rows"], desc["firstDate"], desc["lastDate"])
                    or any(len(row) != 6 or row[0][:4] != year for row in part)):
                raise ValueError
            rows.extend(part)
        return rows
    except (KeyError, IndexError, OSError, ValueError, TypeError, AttributeError) as exc:
        raise Unavailable("archive-index-or-hash-invalid") from exc


@lru_cache(maxsize=8)
def session_grid(start_year):
    import exchange_calendars as xcals

    lo = date(start_year, 1, 1).isoformat()
    hi = (AS_OF.date() + timedelta(days=1)).isoformat()
    cal = xcals.get_calendar("XNYS", start=lo, end=hi)
    return tuple(label.strftime("%Y-%m-%d") for label, close in cal.schedule["close"].items()
                 if close.to_pydatetime() + timedelta(minutes=15) <= AS_OF)


def chart_evidence(payload, symbol):
    def day(ts):
        if type(ts) is not int or ts <= 0:
            raise ValueError
        return datetime.fromtimestamp(ts, NY).date().isoformat()

    try:
        chart = payload["chart"]
        if chart["error"] is not None or len(chart["result"]) != 1:
            raise ValueError
        result = chart["result"][0]
        meta = result["meta"]
        if (meta["symbol"], meta["exchangeTimezoneName"], meta["currency"], meta["dataGranularity"],
            meta["instrumentType"]) != (symbol, "America/New_York", "USD", "1d", "EQUITY"):
            raise Unavailable("yahoo-identity-or-basis-mismatch")
        timestamps = result["timestamp"]
        if not isinstance(timestamps, list) or not timestamps:
            raise ValueError
        quotes = result["indicators"]["quote"]
        if len(quotes) != 1 or any(not isinstance(quotes[0][k], list)
                                   or len(quotes[0][k]) != len(timestamps) for k in PRICE_FIELDS):
            raise ValueError
        rows = [[day(ts), *(quotes[0][k][i] for k in PRICE_FIELDS)] for i, ts in enumerate(timestamps)]
        # Yahoo omits events entirely on a successful events=splits query when none exist.
        # A malformed event must never look like a valid empty set; ratio isn't needed to hold.
        events = result.get("events", {})
        splits = events.get("splits", {})
        if not isinstance(splits, dict):
            raise TypeError
        split_days = {day(record["date"]) for record in splits.values()}
        return rows, sorted(split_days)
    except (AttributeError, KeyError, IndexError, ValueError, TypeError, OverflowError, OSError) as exc:
        raise Unavailable("invalid-yahoo-chart-or-split-evidence") from exc


class PublicChart:
    def __init__(self):
        import requests
        self.http = requests.Session()

    def __call__(self, symbol, first, end):
        import requests
        lo = datetime.combine(date.fromisoformat(first), day_time.min, NY)
        hi = datetime.combine(date.fromisoformat(end) + timedelta(days=1), day_time.min, NY)
        try:
            with self.http.get(
                "https://query1.finance.yahoo.com/v8/finance/chart/" + symbol,
                params={"interval": "1d", "period1": int(lo.timestamp()), "period2": int(hi.timestamp()), "events": "splits"},
                headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=False, stream=True, timeout=(5, 20),
            ) as r:
                if r.status_code != 200:
                    raise Unavailable(f"yahoo-http-{r.status_code}", stop=r.status_code in {401, 403, 429})
                data = bytearray()
                for chunk in r.iter_content(65536):
                    if len(data) + len(chunk) > MAX_BYTES:
                        raise Unavailable("oversize-yahoo-chart")
                    data.extend(chunk)
                return json.loads(data)
        except requests.RequestException as exc:
            raise Unavailable("yahoo-transport-error") from exc
        except ValueError as exc:
            raise Unavailable("invalid-yahoo-json") from exc


SCENARIOS = {"baseline": (False, False), "A": (True, False), "B": (False, True), "AB": (True, True)}
NEW_CATEGORIES = ("A-only", "B-only", "either-alone", "both-required")
UNIT_MAP = {**{name: "USD" for name in PRICE_FIELDS[:4]}, "volume": "shares"}


def compare_rules(symbol, archived, fresh, *, split_days, completed_sessions):
    """All four counterfactuals use the same archived/fresh objects, event list and calendar."""
    cases = {key: evaluate_revision(symbol, archived, fresh, split_days=split_days,
                                    completed_sessions=completed_sessions, tail_splits_only=a,
                                    one_tick_policy=b, capture_deltas=key == "AB")
             for key, (a, b) in SCENARIOS.items()}
    result = cases["AB"]
    result["cases"] = {key: {"status": value["status"], "reason": value["reason"]}
                       for key, value in cases.items()}
    result["attribution"] = attribution(result["cases"])
    return result


def attribution(cases):
    yes = {key: row["status"] == "would-append" for key, row in cases.items()}
    if yes["baseline"]:
        if not all(yes.values()):
            raise ValueError("monotone replay unexpectedly made an eligible symbol ineligible")
        return "already-eligible"
    if not yes["AB"]:
        if yes["A"] or yes["B"]:
            raise ValueError("combined replay unexpectedly made an eligible symbol ineligible")
        return "still-held"
    return {(True, False): "A-only", (False, True): "B-only", (True, True): "either-alone",
            (False, False): "both-required"}[yes["A"], yes["B"]]


def comparison_summary(rows):
    ordered = sorted((row for row in rows if "cases" in row), key=lambda row: row["symbol"])
    examples = {}
    for category in NEW_CATEGORIES:
        examples[category] = [
            {key: row[key] for key in ("symbol", "cases", "archiveLastDate", "splitDaysInOverlap",
                                       "splitDaysAfterArchive", "changedDays", "maxTicksWitness")}
            for row in ordered if row["attribution"] == category][:3]
    return {
        "rules": {"baseline": "first replay policy on today's same response",
                  "A": "only consider splits after archive tip",
                  "B": "inclusive 1 tick close only; original O/H/L bounds unchanged",
                  "AB": "both A and B"},
        "units": {"maxDifference": UNIT_MAP, "maxTicksWitness.ticks": "raw USD difference / tick from that date's archived close (diagnostic, not an O/H/L limit)",
                  "maxTicksWitness.*Usd": "USD", "changedDays": "days at 4-decimal archive precision"},
        "measured": len(ordered),
        "caseCounts": {case: {status: sum(r["cases"][case]["status"] == status for r in ordered)
                              for status in ("would-append", "hold")} for case in SCENARIOS},
        "attributionCounts": {cat: sum(r["attribution"] == cat for r in ordered)
                              for cat in ("already-eligible", *NEW_CATEGORIES, "still-held")},
        "examplesUpToThreePerNewCategory": examples,
    }


def run(symbols, root, fetch, *, clock=time.monotonic, sleep=time.sleep, read=archived_rows, grid=session_grid):
    results, stopped, first, previous, requests_sent = [], None, clock(), None, 0
    for symbol in symbols:
        row = {"symbol": symbol, "status": "unmeasured", "reason": None}
        if not US_SYMBOL.fullmatch(symbol):
            row.update(status="out-of-scope", reason="not-us-equity")
        elif stopped is not None:
            row["reason"] = "not-requested:" + stopped
        else:
            try:
                old = read(root, symbol)
                first_day = old[0][0]
                expected = [d for d in grid(int(first_day[:4])) if d >= first_day]
                if not expected or expected[0] != first_day:
                    raise Unavailable("session-reference-unavailable")
                wait = 0 if previous is None else max(0, SPACING - (clock() - previous))
                if clock() + wait + 25 > first + BUDGET:
                    raise Unavailable("diagnostic-time-budget", stop=True)
                if wait:
                    sleep(wait)
                previous = clock()
                requests_sent += 1
                raw = fetch(symbol, first_day, expected[-1])
                fresh, splits = chart_evidence(raw, symbol)
                row = compare_rules(symbol, old, fresh, split_days=splits, completed_sessions=expected)
                row["finalPolicy"] = evaluate_final(symbol, old, fresh, split_days=splits, completed_sessions=expected)
            except Unavailable as exc:
                row["reason"] = exc.reason
                if exc.stop:
                    stopped = exc.reason
        results.append(row)
    final = [r.get("finalPolicy", r) for r in results]
    return {"primaryPolicy": "finalPolicySummary: canonical archive OHLC + Decimal; raw AB retained as comparison",
            "finalPolicySummary": {
                "counts": dict(Counter(r["status"] for r in final)),
                "byReason": dict(Counter(r["reason"] for r in final)),
                "newVsRawAB": [r["symbol"] for r in results if r["status"] == "hold"
                               and r["finalPolicy"]["status"] == "would-append"],
                "heldVsRawAB": [r["symbol"] for r in results if r["status"] == "would-append"
                                and r["finalPolicy"]["status"] == "hold"],
                "unmeasured": sum(r["status"] == "unmeasured" for r in final),
                "units": {"maxDifference": UNIT_MAP, "maxTicksWitness": "ticks of archived close per date",
                          "maxUsdWitness": "USD; date can differ from maxTicksWitness"}},
            "sourceRun": RUN, "sourceJob": JOB, "archiveCommit": ARCHIVE, "asOf": AS_OF.isoformat(),
            "cohortSha256": COHORT_DIGEST, "measuredAt": datetime.now(UTC).isoformat(),
            "yahooRequests": requests_sent, "stopReason": stopped, "counts": dict(Counter(x["status"] for x in results)),
            "byReason": {s: dict(Counter(x["reason"] for x in results if x["status"] == s))
                         for s in sorted({x["status"] for x in results})}, "results": results,
            "distributions": distributions(results), "comparison": comparison_summary(results)}


def distributions(rows):
    def stats(data):
        data = sorted(data)
        if not data:
            return {"n": 0}
        return {"n": len(data), "min": data[0], "p50": data[math.ceil(.5 * len(data)) - 1],
                "p90": data[math.ceil(.9 * len(data)) - 1], "p95": data[math.ceil(.95 * len(data)) - 1],
                "max": data[-1]}
    compared = [r for r in rows if r.get("maxDifference") is not None]
    return {"changedDays": stats([r["changedDays"] for r in compared]),
            "maxRawDifferenceInTicks": {k: stats([r["maxTicksWitness"][k]["ticks"] for r in compared])
                                        for k in PRICE_FIELDS[:4]},
            "maxDifference": {k: stats([r["maxDifference"][k] for r in compared]) for k in PRICE_FIELDS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--paths", action="store_true", help="print immutable cohort sparse checkout patterns")
    args = parser.parse_args()
    symbols = cohort()
    if args.paths:
        for symbol in symbols:
            if US_SYMBOL.fullmatch(symbol):
                print(f"/index/us/{symbol}.json\n/us/{symbol}/")
        return
    if not args.archive or not args.report:
        parser.error("--archive and --report required")
    if args.report.resolve().is_relative_to(args.archive.resolve()):
        parser.error("diagnostic artifact must be outside the archive")
    result = run(symbols, args.archive, PublicChart())
    result["complete"] = result["counts"].get("unmeasured", 0) == 0
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = json.dumps({k: v for k, v in result.items() if k != "results"}, ensure_ascii=False, indent=2)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write("### Archive revision preview (no writes)\n\n```json\n" + summary + "\n```\n")
    if not result["complete"]:
        print(f"::warning::{result['counts']['unmeasured']} US symbols unmeasured; see artifact. Do not use for acceptance.")


if __name__ == "__main__":
    main()
