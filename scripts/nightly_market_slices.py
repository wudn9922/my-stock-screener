"""Publish run-pinned Taiwan breadth and RS, plus a verified breakout warning when available."""

import json
import re
import sys
from argparse import ArgumentParser
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from scripts.scheduled_workflow_guard import github_request
from scripts.status_refresh_gate import timestamp

TAIPEI = timezone(timedelta(hours=8))
BASENAME = "nightly-market-inputs"
WARNING_NAME = "breakout-warning.json"
INPUT_NAMES = ("breadth.json", WARNING_NAME, "universe.json")
MAX_BYTES = 8 * 1024 * 1024
SYMBOL = re.compile(r"[0-9]{4,6}\.(?:TW|TWO)")
UNIVERSE = "Full-Market Universe"
UNIVERSE_WORKFLOW = ".github/workflows/universe-full.yml"
UPSTREAM_CHECK = "Check that the upstream attempt published"
PRODUCER_STEPS = (
    "Publish owned outputs to generated and durable records to main",
    "Pin the public nightly Taiwan inputs to this universe attempt",
    "Transfer the exact nightly market inputs",
)


def nightly_day(started):
    local = timestamp(started).astimezone(TAIPEI)
    # A delayed follow-up created after midnight belongs to the evening
    # window that opened before it, not the not-yet-traded new session.
    # Do not absorb morning runs or bridge a weekend/holiday to an old day:
    # inputs still need the exact attempt, matching date and >=90% coverage.
    clock = local.time()
    day = local.date()
    if clock < time(8):
        day -= timedelta(days=1)
    elif clock < time(16):
        return None
    return day.isoformat() if day.weekday() < 5 else None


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
    run = bounded_run(event, repository, name=UNIVERSE, path=UNIVERSE_WORKFLOW)
    if run.get("event") != "workflow_run":
        return None
    return nightly_day(run.get("created_at"))


def action_rows(fetch, path, kind, **query):
    # Both requests are bounded: there are only a few exact-attempt jobs
    # and the artifact list is filtered by its full run-and-attempt name.
    # An incomplete/oversized response cannot establish negative evidence.
    data = fetch(f"{path}?{urlencode(query | {'per_page': 100})}")
    if not isinstance(data, dict):
        raise ValueError(f"Invalid Actions {kind} listing")
    count, rows = data.get("total_count"), data.get(kind)
    if (type(count) is not int or not 0 <= count <= 100 or not isinstance(rows, list)
            or len(rows) != count or not all(isinstance(row, dict) for row in rows)):
        raise ValueError(f"Incomplete Actions {kind} listing")
    return rows


def completed_step(job, name):
    matching = [s for s in job.get("steps") or () if s.get("name") == name]
    return (len(matching) == 1 and matching[0].get("status") == "completed"
            and matching[0].get("conclusion") == "success")


def upstream_artifact(event, repository, fetch):
    if not resolve_day(event, repository):
        raise ValueError("No eligible universe workflow window for the artifact check")
    event_run = event["workflow_run"]
    run_id, attempt = event_run["id"], event_run["run_attempt"]
    run_path = f"actions/runs/{run_id}"
    attempt_path = f"{run_path}/attempts/{attempt}"
    exact = bounded_run({"action": "completed", "workflow_run": fetch(attempt_path)}, repository,
                        name=UNIVERSE, path=UNIVERSE_WORKFLOW)
    head = event_run.get("head_sha")
    if (not isinstance(head, str) or not re.fullmatch(r"[a-f0-9]{40}", head)
            or (exact["id"], exact["run_attempt"], exact.get("event"), exact.get("head_sha"))
            != (run_id, attempt, "workflow_run", head)):
        raise ValueError("Actions did not return the requested universe run and attempt")

    jobs = {}
    for job in action_rows(fetch, f"{attempt_path}/jobs", "jobs"):
        name = job.get("name")
        if (not isinstance(name, str) or name in jobs or job.get("status") != "completed"
                or job.get("run_id") != run_id or job.get("head_sha") != head
                or job.get("run_attempt", attempt) != attempt):
            raise ValueError("Invalid or mismatched jobs for the universe attempt")
        jobs[name] = job

    guard = jobs.get("upstream / check", {})
    if guard.get("conclusion") != "success" or not completed_step(guard, UPSTREAM_CHECK):
        raise ValueError("Missing successful publication guard for the universe attempt")
    build = jobs.get("build", {})
    name = f"{BASENAME}-{run_id}-{attempt}"
    guard_only = all(jobs.get(job, {}).get("conclusion") == "skipped"
                     for job in ("delivery-slot", "build", "archive"))
    if not guard_only and (build.get("conclusion") != "success"
                           or not all(completed_step(build, step) for step in PRODUCER_STEPS)):
        raise ValueError("Universe build did not verify publication, staging and transfer")

    artifacts = action_rows(fetch, f"{run_path}/artifacts", "artifacts", name=name)
    if guard_only and not artifacts:
        print(f"Universe run {run_id} attempt {attempt}: daily publication guard ran; "
              "the build and archive were skipped and no nightly inputs were expected.")
        return None
    if not guard_only and len(artifacts) == 1:
        artifact = artifacts[0]
        source_run = artifact.get("workflow_run") or {}
        artifact_id = artifact.get("id")
        if (artifact.get("name") == name and artifact.get("expired") is False
                and source_run.get("id") == run_id and source_run.get("head_sha") == head
                and source_run.get("head_branch") == "main"
                and type(artifact_id) is int and artifact_id > 0):
            print(f"Universe run {run_id} attempt {attempt}: verified nightly input artifact {artifact_id}.")
            return artifact_id
    raise ValueError(f"Expected exact verified nightly artifact for universe run {run_id} attempt {attempt}: {name}")


def read_inputs(directory, include_warning):
    return {name: read_json(directory / name) if include_warning or name != WARNING_NAME else None
            for name in INPUT_NAMES}


def stage(event, repository, run_id, attempt, report, target, *, include_warning=True):
    upstream = bounded_run(event, repository, name="Daily Stock Screener", path=".github/workflows/schedule.yml")
    day = nightly_day(upstream.get("created_at"))
    if not day or known_taiwan_holiday(report, day):
        return False
    docs = read_inputs(report, include_warning)
    # A retained TW row can have the same date as a second attempt; date
    # equality alone would quietly mix cohorts. Validate before any staging.
    validate_taiwan(*docs.values(), day)
    # Artifact contains public source files only, with the exact originating
    # universe run/attempt. No checkout, filesystem cache or credentials.
    for name, doc in docs.items():
        if doc is not None:
            write_json(target / name, doc)
    write_json(target / "inputs.json", {
        "version": 1, "runId": run_id, "attempt": attempt, "asOf": day,
        "dailyRunId": upstream["id"], "includesBreakoutWarning": include_warning,
    })
    return True


def rank_rows(document, day):
    from report_metrics import RS_SCORE_FIELD, assign_rs_rank
    rows = document["markets"]["TW"]
    fields = document["fields"]
    if rows["scope"] != "full" or rows["asOf"] != day or rows["benchmark"] != "^TWII":
        raise ValueError("RS inputs were not a current Taiwan full-market calculation")
    from scripts.indicator_liquidity import validate_coverage
    listed = rows["counts"]["listed"]
    cohort = rows.get("rsLiquidity")
    rank_col = fields.index("rsRank") if "rsLiquidity" in rows else None
    symbol_col, asof_col, score_col = (fields.index(field) for field in ("symbol", "asOf", RS_SCORE_FIELD))
    eligible = []
    seen = set()
    for row in rows["rows"]:
        symbol = row[symbol_col]
        if row[asof_col] == day and isinstance(symbol, str) and SYMBOL.fullmatch(symbol):
            if symbol in seen:
                raise ValueError("Duplicated current Taiwan RS symbol")
            seen.add(symbol)
            if rank_col is not None:
                rank = row[rank_col]
                if rank is None:
                    continue
                if type(rank) is not int or not 1 <= rank <= 99:
                    raise ValueError("Invalid current Taiwan liquidity rank")
            eligible.append({"symbol": symbol, RS_SCORE_FIELD: row[score_col]})
    # Use the same score distribution, tie rule, and 1–99 cap as the
    # established daily ranking engine; do not include yesterday's rows.
    assign_rs_rank(eligible, RS_SCORE_FIELD)
    ranks = {row["symbol"]: row["rsRank"] for row in eligible if row["rsRank"] is not None}
    denominator = (validate_coverage(cohort, listed, "tw", day, len(ranks))
                   if rank_col is not None else listed)
    if not denominator or not .90 * denominator <= len(ranks) <= denominator:
        raise ValueError("Incomplete current Taiwan RS cohort")
    return {"benchmark": rows["benchmark"], "ranks": ranks}


def pinned_warning(source, day, run_id, attempt):
    meta = read_json(source / "inputs.json")
    if (meta.get("version"), meta.get("runId"), meta.get("attempt"), meta.get("asOf")) != (1, run_id, attempt, day):
        raise ValueError("The nightly inputs do not belong to this workflow attempt and session")
    # Older artifacts always pinned all three inputs. A missing file is not
    # permission to drop a required check; omission must be explicit.
    included = meta.get("includesBreakoutWarning", True)
    if type(included) is not bool or included != (source / WARNING_NAME).is_file():
        raise ValueError("The warning input does not match the pinned manifest")
    return included


def snapshot(source, day, run_id, attempt, now, include_warning):
    breadth, warning, universe = read_inputs(source, include_warning).values()
    for document in (breadth, warning) if include_warning else (breadth,):
        built_at = timestamp(document.get("generatedAt"))
        if built_at.astimezone(TAIPEI).date().isoformat() < day or built_at > now:
            raise ValueError("Stale or future nightly input build time")
    tw_breadth, tw_warning, ranks = validate_taiwan(breadth, warning, universe, day)
    return {"version": 1, "asOf": day, "generatedAt": now.isoformat(),
            "upstream": {"runId": run_id, "attempt": attempt},
            "breadth": {**breadth, "markets": {"tw": tw_breadth}},
            "breakoutWarning": {**warning, "markets": {"tw": tw_warning}} if include_warning else None,
            "rs": ranks}


def validate_taiwan(breadth, warning, universe, day):
    from scripts.indicator_liquidity import coverage_universe
    tw_breadth = breadth["markets"]["tw"]
    breadth_count = coverage_universe(tw_breadth, tw_breadth["universeCount"], "tw",
                                      evaluated=tw_breadth["segments"]["all"]["count"])
    if (any(item.get("update", {}).get("status", "updated") != "updated"
            for item in (tw_breadth, universe["markets"]["TW"]))
            or tw_breadth["asOf"] != day or tw_breadth.get("scope") != "full"
            or tw_breadth["segments"]["all"]["count"] < .9 * breadth_count
            or not breadth_count or tw_breadth["history"]["dates"][-1] != day):
        raise ValueError("Breadth and universe inputs do not cover the complete Taiwan session")
    tw_warning = None
    if warning is not None:
        tw_warning = warning["markets"]["tw"]
        warning_count = coverage_universe(tw_warning, tw_warning["stocks"], "tw")
        evaluated = tw_warning["liquidity"]["evaluated"] if "liquidity" in tw_warning else tw_warning["evaluated"]
        if (tw_warning.get("update", {}).get("status", "updated") != "updated" or tw_warning["asOf"] != day
                or not warning_count or not .9 * warning_count <= evaluated <= warning_count
                or tw_warning["closes"][-1]["date"] != day):
            raise ValueError("Breakout warning does not cover the complete Taiwan session")
    return tw_breadth, tw_warning, rank_rows(universe, day)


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
    include_warning = pinned_warning(source, day, run["id"], run["run_attempt"])
    active = tuple(read_inputs(report, include_warning).values())
    markets = ("tw", "tw", "TW")
    active_dates = [data.get("markets", {}).get(market, {}).get("asOf")
                    for data, market in zip(active, markets, strict=True) if data is not None]
    if any(isinstance(date, str) and date > day for date in active_dates):
        return False
    if any(date != day for date in active_dates):
        raise ValueError("The nightly inputs are not active in the published generated source")
    result = snapshot(source, day, run["id"], run["run_attempt"], now, include_warning)
    if (active[0]["markets"]["tw"] != result["breadth"]["markets"]["tw"]
            or (include_warning and active[1]["markets"]["tw"] != result["breakoutWarning"]["markets"]["tw"])
            or rank_rows(active[2], day) != result["rs"]):
        # Concurrent same-date corrections to canonical inputs take
        # precedence; don't resurrect earlier values of the same date.
        return False
    write_json(output, result)
    return True


def main():
    import os

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["eligible", "session", "upstream", "stage", "publish"])
    parser.add_argument("--source", type=Path, default=Path(BASENAME))
    parser.add_argument("--report-dir", type=Path, default=Path("docs/report"))
    parser.add_argument("--warning-outcome", choices=["success", "failure", "skipped", "cancelled"], default="success",
                        help="stage only: omit the warning slice if its producer did not succeed")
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
    elif args.mode == "upstream":
        fetch = github_request(repository, os.environ.get("GH_TOKEN"))
        artifact_id = upstream_artifact(event, repository, fetch)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"artifact_id={artifact_id or ''}\n")
        return
    elif args.mode == "stage":
        key = "staged"
        ready = stage(event, repository, int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"]),
                      args.report_dir, args.source, include_warning=args.warning_outcome == "success")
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
