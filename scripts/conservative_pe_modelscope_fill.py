"""Owner-dispatched fill using only native ModelScope community inference.

Order: missing reports first, then (with --replace-qwen) reports a Qwen provider
wrote, oldest first. No other existing report is ever replaced."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

import requests

from scripts import build_conservative_pe as pe
from scripts.conservative_pe_ember_fill import is_qwen, read_report
from scripts.conservative_pe_modelscope import BASE, BLOCKED_UNTIL, DAILY, EFFORT, ROUTE, SECRET, TARGET, hold_until, receipt_matches

LEDGER_OWNER = "conservativePeModelscopeBudget"
LEDGER = pe.ROOT / ".cache/conservative-pe-modelscope-budget.json"
MAX_CANDIDATES = 30
TIMEOUT = 180
MAX_OUTPUT_TOKENS = 8192
MIN_INTERVAL = 30
RUN_SECONDS = 35 * 60


class RouteStopped(Exception):
    """Native-only stop reason, without provider body, URL or secrets."""


def utc_day(current):
    return current.astimezone(dt.timezone.utc).date().isoformat()


def read_ledger(path, current):
    day = utc_day(current)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"day": day, "attempted": [], BLOCKED_UNTIL: 0}
    if (not isinstance(state, dict) or set(state) != {"day", "attempted", BLOCKED_UNTIL}
            or not pe.date(state["day"]) or state["day"] > day
            or type(state[BLOCKED_UNTIL]) is not int or state[BLOCKED_UNTIL] < 0
            or not isinstance(state["attempted"], list) or len(state["attempted"]) > DAILY
            or not all(isinstance(s, str) and pe.normalize(s) == s for s in state["attempted"])
            or len(set(state["attempted"])) != len(state["attempted"])):
        raise pe.Invalid("Invalid ModelScope reservation ledger")
    if state["day"] != day:
        return {**state, "day": day, "attempted": []}  # Retry-After survives a UTC rollover.
    return state


def publish_ledger(state, path=LEDGER):
    path.parent.mkdir(parents=True, exist_ok=True)
    pe.write_json(path, state)
    subprocess.run([sys.executable, pe.ROOT / "scripts/generated_branch.py", "publish", LEDGER_OWNER],
                   cwd=pe.ROOT, check=True, timeout=90)


def stop_route(state, current, response, publish, reason):
    hint = pe.retry_seconds(response.headers.get("Retry-After"), current) if response is not None else None
    state[BLOCKED_UNTIL] = hold_until(current, hint)
    publish(state)
    if hint is not None:
        reason += f"; Retry-After {int(hint)}s"
    raise RouteStopped(reason)


def call(session, token, prompt, state, publish, current):
    response = None
    try:
        response = session.post(
            BASE + "/chat/completions",
            headers={"Authorization": "Bearer " + token},
            json={"model": TARGET, "messages": [{"role": "user", "content": prompt}],
                  "max_tokens": MAX_OUTPUT_TOKENS},
            timeout=TIMEOUT, allow_redirects=False,
        )
    except requests.RequestException:
        stop_route(state, current(), None, publish, "ModelScope transport unavailable")
    if response.status_code != 200:
        stop_route(state, current(), response, publish, f"ModelScope HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        stop_route(state, current(), response, publish, "ModelScope invalid response")
    if not receipt_matches(payload):
        stop_route(state, current(), response, publish, "ModelScope response model, access or cost unverified")
    try:
        choice = payload["choices"][0]
        raw = choice["message"]["content"]
        if choice.get("finish_reason") != "stop" or not isinstance(raw, str):
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        stop_route(state, current(), response, publish, "ModelScope incomplete response")
    return re.sub(r"\A\s*<think>[\s\S]*?</think>\s*", "", raw, count=1)


def absent(path):
    return not (path.exists() or path.is_symlink())


def qwen_report(path):
    """A regular report file that a Qwen provider wrote; checked again right before each write."""
    if path.is_symlink() or not path.is_file():
        return None
    report = read_report(path)
    return report if report is not None and is_qwen(report) else None


def eligible(kind, path):
    return absent(path) if kind == "missing" else qwen_report(path) is not None


def missing(selected, reports, state, sec, stamp):
    def has_segments(company):
        return company["market"] == "US" and bool(sec.segments(company, stamp.date()))

    chosen = [row for symbol, row in selected.items() if symbol not in state["attempted"]
              and absent(reports / (symbol + ".json"))]
    return sorted(chosen, key=lambda row: (not has_segments(row), row["symbol"]))[:MAX_CANDIDATES]


def qwen(selected, reports, state):
    """Qwen-written reports, oldest generatedAt first (ties by symbol)."""
    rows = []
    for symbol, row in selected.items():
        report = None if symbol in state["attempted"] else qwen_report(reports / (symbol + ".json"))
        if report is not None:
            rows.append((str(report.get("generatedAt") or ""), symbol, row))
    return [row for _, _, row in sorted(rows, key=lambda item: item[:2])][:MAX_CANDIDATES]


def candidates(selected, reports, state, sec, stamp, *, replace_qwen):
    chosen = [("missing", row) for row in missing(selected, reports, state, sec, stamp)]
    if replace_qwen:
        chosen += [("qwen", row) for row in qwen(selected, reports, state)]
    return chosen


def fill(chosen, reports, state, publish, session, news_session, sec, token, max_calls, deadline,
         *, current=pe.now, clock=time.monotonic, sleep=time.sleep, counts):
    if not 1 <= max_calls <= DAILY:
        raise pe.Invalid("ModelScope request count out of range")
    earliest = clock()
    for kind, company in chosen:
        stamp = current()
        if stamp.timestamp() < state[BLOCKED_UNTIL]:
            return "ModelScope remains paused"
        if utc_day(stamp) != state["day"] or clock() + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS >= deadline:
            return "UTC day or run deadline reached"
        if counts["sent"] >= max_calls or len(state["attempted"]) >= DAILY:
            return "Atlas attempt cap reached"
        symbol = company["symbol"]
        path = reports / (symbol + ".json")
        if symbol in state["attempted"] or not eligible(kind, path):
            continue
        try:
            public, news, segments = pe.evidence_for(company, news_session, sec, stamp)
            prompt, sources, included = pe.build_prompt(public, news, segments)
        except (pe.Invalid, pe.Skipped, pe.Transient, requests.RequestException, KeyError, TypeError,
                ValueError, pe.ET.ParseError):
            counts["skipped"] += 1
            continue
        wait = max(0, earliest - clock())
        if clock() + wait + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS >= deadline:
            return "Run deadline reached"
        if wait:
            sleep(wait)
        if utc_day(current()) != state["day"] or clock() + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS >= deadline:
            return "UTC day or run deadline reached"
        if not eligible(kind, path):
            continue
        state["attempted"].append(symbol)
        publish(state)  # Durable reservation first. Errors and cancellations never refund.
        if utc_day(current()) != state["day"] or clock() + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS >= deadline:
            return "Reserved attempt retained; UTC day or run deadline reached"
        counts["sent"] += 1
        earliest = clock() + MIN_INTERVAL
        try:
            raw = call(session, token, prompt, state, publish, current)
        except RouteStopped as exc:
            counts["stopped"] += 1
            return str(exc)
        try:
            answer = pe.validate_answer(raw, sources, included)
        except pe.ProviderInvalid:
            counts["failed"] += 1
            continue
        # Another route may have written or replaced this report meanwhile; never overwrite it.
        if not eligible(kind, path):
            counts["skipped"] += 1
            continue
        pe.write_report(path, public, dict(answer, provider=ROUTE, model=TARGET, modelEffort=EFFORT), current())
        counts["written" if kind == "missing" else "replaced"] += 1
    return "Eligible unpublished reports checked"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--selector", required=True)
    parser.add_argument("--max-calls", type=int, default=DAILY)
    parser.add_argument("--replace-qwen", action="store_true",
                        help="after missing reports, replace Qwen-written reports, oldest first")
    args = parser.parse_args(argv)
    token = os.environ.get(SECRET, "").strip()
    if (os.environ.get("MODELSCOPE_FILL_CONFIRMED") != "1"
            or os.environ.get("GENERATED_BRANCH_MODE") != "1" or not token):
        raise pe.Invalid("Owner confirmation, generated storage and an existing ModelScope token are required")
    if not 1 <= args.max_calls <= DAILY:
        raise pe.Invalid("ModelScope request count out of range")
    started = int(os.environ.get("MODELSCOPE_FILL_JOB_STARTED") or time.time())
    deadline = time.monotonic() + min(RUN_SECONDS, max(0, 55 * 60 - (time.time() - started)))
    stamp = pe.now()
    state = read_ledger(LEDGER, stamp)
    counts = dict(sent=0, written=0, replaced=0, skipped=0, failed=0, stopped=0)
    reason = "ModelScope remains paused or today's Atlas attempt cap is reached"
    try:
        if (stamp.timestamp() >= state[BLOCKED_UNTIL] and len(state["attempted"]) < DAILY
                and time.monotonic() + TIMEOUT + pe.REQUEST_CLEANUP_SECONDS < deadline):
            selected = pe.select_public(args.selector, stamp)
            sec = pe.SecSegments()
            chosen = candidates(selected, pe.OUTPUT, state, sec, stamp, replace_qwen=args.replace_qwen)
            pe.OUTPUT.mkdir(parents=True, exist_ok=True)
            with requests.Session() as session, requests.Session() as news:
                reason = fill(chosen, pe.OUTPUT, state, publish_ledger, session, pe.NewsPacer(news), sec,
                              token, args.max_calls, deadline, counts=counts)
    finally:
        if path := os.environ.get("GITHUB_OUTPUT"):
            with open(path, "a", encoding="utf-8") as out:
                out.write(f"publish_reports={'true' if counts['written'] or counts['replaced'] else 'false'}\n")
    pe.summary(os.environ,
               "## Conservative PE ModelScope one-off fill\n\n"
               f"Route: {ROUTE} | model: {TARGET} | effort: {EFFORT} (no AA rating)\n\n"
               f"Atlas UTC reservations: {len(state['attempted'])}/{DAILY} (not ModelScope allowance)\n\n"
               f"Requests this run: {counts['sent']}/{args.max_calls} | new reports: {counts['written']} | "
               f"Qwen replaced: {counts['replaced']} ({'on' if args.replace_qwen else 'off'}) | "
               f"skipped: {counts['skipped']} | invalid answers: {counts['failed']}\n\nStopped: {reason}\n")


if __name__ == "__main__":
    try:
        main()
    except (pe.Invalid, pe.Transient, requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("ModelScope fill stopped: confirmation, storage, or public inputs unavailable") from None
