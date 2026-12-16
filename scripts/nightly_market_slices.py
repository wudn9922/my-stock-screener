"""Rebuild Taiwan RS from run-pinned scores and atomically publish three nightly outputs."""

from argparse import ArgumentParser
from datetime import datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
import sys

from scripts.status_refresh_gate import timestamp

TAIPEI = timezone(timedelta(hours=8))
BASENAME = "nightly-market-inputs"
INPUT_NAMES = ("breadth.json", "breakout-warning.json", "universe.json")
MAX_BYTES = 8 * 1024 * 1024
SYMBOL = re.compile(r"[0-9]{4,6}\.(?:TW|TWO)")


def nightly_day(started):
    local = timestamp(started).astimezone(TAIPEI)
    return local.date().isoformat() if local.weekday() < 5 and local.time() >= time(16) else None


def read_json(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > MAX_BYTES:
        raise ValueError(f"Invalid nightly market input: {path.name}")
    with path.open() as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid nightly market document: {path.name}")
    return data



def known_taiwan_holiday(report, day):
    """Use the published calendar only when it explicitly covers the session."""
    try:
        calendar = read_json(report / "market-calendar.json")
        market = calendar["markets"]["TW"]
        return (calendar["version"] == 1 and market["calendar"] == "XTAI"
                and calendar["validFrom"] <= day <= calendar["validTo"]
                and day in market["holidays"] and day not in market["sessions"])
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        # An unavailable calendar cannot silently waive a production refresh.
        return False


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    scratch.replace(path)


def bounded_run(event, repository, *, name, path):
    run = event.get("workflow_run") or {}
    if not (event.get("action") == "completed" and run.get("status") == "completed"
            and run.get("conclusion") == "success" and run.get("name") == name
            and run.get("path") == path and run.get("head_branch") == "main"
            and (run.get("repository") or {}).get("full_name") == repository
            and (run.get("head_repository") or {}).get("full_name") == repository
            and run.get("event") not in {"pull_request", "pull_request_target"}
            and type(run.get("id")) is int and run["id"] > 0
            and type(run.get("run_attempt")) is int and run["run_attempt"] > 0):
        raise ValueError("Unsupported upstream workflow run")
    return run


def resolve_day(event, repository):
    run = bounded_run(event, repository, name="Full-Market Universe", path=".github/workflows/universe-full.yml")
    if run.get("event") != "workflow_run":
        return None
    return nightly_day(run.get("created_at"))


def stage(event, repository, run_id, attempt, report, target):
    upstream = bounded_run(event, repository, name="Daily Stock Screener", path=".github/workflows/schedule.yml")
    day = nightly_day(upstream.get("created_at"))
    if not day or known_taiwan_holiday(report, day):
        return False
    docs = {name: read_json(report / name) for name in INPUT_NAMES}
    # Artifact contains public source files only, with the exact originating
    # universe run/attempt. No checkout, filesystem cache or credentials.
    for name, doc in docs.items():
        write_json(target / name, doc)
    write_json(target / "inputs.json", {
        "version": 1, "runId": run_id, "attempt": attempt, "asOf": day,
        "dailyRunId": upstream["id"],
    })
    return True


def rank_rows(document, day):
    from report_metrics import RS_SCORE_FIELD, assign_rs_rank
    rows = document["markets"]["TW"]
    fields = document["fields"]
    if rows["scope"] != "full" or rows["asOf"] != day or rows["benchmark"] != "^TWII":
        raise ValueError("RS inputs were not a current Taiwan full-market calculation")
    cohort = rows.get("rsLiquidity")
    rank_col = fields.index("rsRank") if cohort else None
    symbol_col, asof_col, score_col = (fields.index(field) for field in ("symbol", "asOf", RS_SCORE_FIELD))
    eligible = []
    seen = set()
    for row in rows["rows"]:
        symbol = row[symbol_col]
        if row[asof_col] == day and isinstance(symbol, str) and SYMBOL.fullmatch(symbol):
            if symbol in seen:
                raise ValueError("Duplicated current Taiwan RS symbol")
            seen.add(symbol)
            if rank_col is None or row[rank_col] is not None:
                eligible.append({"symbol": symbol, RS_SCORE_FIELD: row[score_col]})
    denominator = cohort["coverageUniverse"] if cohort else rows["counts"]["listed"]
    if len(eligible) < .90 * denominator or denominator <= 0:
        raise ValueError("Incomplete current Taiwan RS cohort")
    # Use the same score distribution, tie rule, and 1–99 cap as the
    # established daily ranking engine; do not include yesterday's rows.
    assign_rs_rank(eligible, RS_SCORE_FIELD)
    ranks = {row["symbol"]: row["rsRank"] for row in eligible if row["rsRank"] is not None}
    if not ranks:
        raise ValueError("No valid current Taiwan RS scores")
    return {"benchmark": rows["benchmark"], "ranks": ranks}


def snapshot(source, day, run_id, attempt, now):
    meta = read_json(source / "inputs.json")
    if (meta.get("version"), meta.get("runId"), meta.get("attempt"), meta.get("asOf")) != (1, run_id, attempt, day):
        raise ValueError("The nightly inputs do not belong to this workflow attempt and session")
    breadth, warning, universe = (read_json(source / name) for name in INPUT_NAMES)
    for document in (breadth, warning):
        built_at = timestamp(document.get("generatedAt"))
        if built_at.astimezone(TAIPEI).date().isoformat() < day or built_at > now:
            raise ValueError("Stale or future nightly input build time")
    from scripts.indicator_liquidity import coverage_universe
    tw_breadth = breadth["markets"]["tw"]
    breadth_count = coverage_universe(tw_breadth, tw_breadth["universeCount"])
    tw_warning = warning["markets"]["tw"]
    warning_cohort = tw_warning.get("liquidity")
    if (tw_breadth["asOf"] != day or tw_breadth.get("scope") != "full"
            or tw_breadth["segments"]["all"]["count"] < .9 * breadth_count
            or not breadth_count
            or tw_breadth["history"]["dates"][-1] != day
            or tw_warning["asOf"] != day or tw_warning["evaluated"] < .9 * tw_warning["stocks"]
            or not tw_warning["stocks"] or tw_warning["closes"][-1]["date"] != day
            or (warning_cohort and (warning_cohort["coverageUniverse"] <= 0
                                    or warning_cohort["evaluated"] < .9 * warning_cohort["coverageUniverse"]))):
        raise ValueError("Breadth and breakout sources do not both cover the complete Taiwan session")
    return {"version": 1, "asOf": day, "generatedAt": now.isoformat(),
            "upstream": {"runId": run_id, "attempt": attempt},
            "breadth": {**breadth, "markets": {"tw": tw_breadth}},
            "breakoutWarning": {**warning, "markets": {"tw": tw_warning}},
            "rs": rank_rows(universe, day)}


def deliver(source, output, event, repository, now, report):
    day = resolve_day(event, repository)
    if not day or known_taiwan_holiday(report, day):
        return False
    run = event["workflow_run"]
    # Skip historical reruns and published replacements. Newer normal
    # producers run concurrently, but have independent output paths.
    try:
        previous = read_json(output)
    except FileNotFoundError:
        previous = {}
    if previous.get("asOf", "") >= day:
        return False
    # Trust the exact artifact only while the currently active generated
    # inputs still describe that session. A newer universe wins unconditionally.
    active = [read_json(report / name) for name in INPUT_NAMES]
    markets = ("tw", "tw", "TW")
    active_dates = [data.get("markets", {}).get(market, {}).get("asOf")
                    for data, market in zip(active, markets, strict=True)]
    if any(isinstance(date, str) and date > day for date in active_dates):
        return False
    if active_dates != [day, day, day]:
        raise ValueError("The nightly inputs are not active in the published generated source")
    result = snapshot(source, day, run["id"], run["run_attempt"], now)
    if (active[0]["markets"]["tw"] != result["breadth"]["markets"]["tw"]
            or active[1]["markets"]["tw"] != result["breakoutWarning"]["markets"]["tw"]
            or rank_rows(active[2], day) != result["rs"]):
        # Concurrent same-date corrections to canonical inputs take
        # precedence; don't resurrect earlier values of the same date.
        return False
    write_json(output, result)
    return True


def main():
    import os

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["eligible", "session", "stage", "publish"])
    parser.add_argument("--source", type=Path, default=Path(BASENAME))
    parser.add_argument("--report-dir", type=Path, default=Path("docs/report"))
    args = parser.parse_args()
    event = read_json(os.environ["GITHUB_EVENT_PATH"])
    repository = os.environ["GITHUB_REPOSITORY"]
    if args.mode == "eligible":
        key, ready = "eligible", bool(resolve_day(event, repository))
    elif args.mode == "session":
        day = resolve_day(event, repository)
        key, ready = "open", bool(day and not known_taiwan_holiday(args.report_dir, day))
        if day and not ready:
            print(f"Taiwan market calendar lists {day} as a holiday. No publication due.")
    elif args.mode == "stage":
        key = "staged"
        ready = stage(event, repository, int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
                      args.report_dir, args.source)
    else:
        key = "ready"
        ready = deliver(args.source, args.report_dir / "nightly-market-slices.json", event, repository,
                        datetime.now(timezone.utc), args.report_dir)
        print("Nightly market indicators prepared for publication." if ready else "No newer eligible session.")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"{key}={str(ready).lower()}\n")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, IndexError, OSError, TypeError, ValueError) as error:
        sys.exit(f"Nightly market input rejected: {error}")
