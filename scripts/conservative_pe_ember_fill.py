"""Owner-run manual fill on OpenRouter's free meta/muse-ember-1.1:free route.

Order: first missing reports, then (optionally) reports written by a Qwen
provider, oldest first. Uses only OPENROUTER_API_KEY with zero-price routing
and a usage.cost == 0 receipt check; never touches Gemini/Groq/Cloudflare keys
or the shared daily ledger. Stops at the first quota/rate-limit refusal. A
failed replacement keeps the existing report.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time

import requests

from scripts import build_conservative_pe as pe

QWEN_PROVIDERS = frozenset({"groq-qwen", "cloudflare-qwen"})
MAX_CALLS = 50  # OpenRouter :free daily ceiling for accounts under 10 credits; pinned row cap.
# An instant HTTP 429 while the account still has free requests left is shared
# upstream capacity, not our daily quota: wait and retry the same stock.
RATE_LIMIT_WAITS = (60, 120, 240, 300, 300)
# Highest cap the pinned route accepts; 8192 cut off about one in five ember answers.
MAX_OUTPUT_TOKENS = 16384
REASONING_EFFORT = "max"  # Owner's choice (2026-12-15); the daily route sets none.


def is_qwen(report):
    return report.get("provider") in QWEN_PROVIDERS or "qwen" in str(report.get("model") or "").lower()


def read_report(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def plan(selected, output, *, replace_qwen, has_segments=lambda company: False):
    missing, qwen = [], []
    for symbol, company in selected.items():
        path = output / (symbol + ".json")
        if not path.is_file():
            missing.append(company)
            continue
        report = read_report(path)
        if replace_qwen and report is not None and is_qwen(report):
            qwen.append((str(report.get("generatedAt") or ""), symbol, company))
    # Stocks with filing segments give the model the most evidence; try them first.
    missing.sort(key=lambda company: (not has_segments(company), company["symbol"]))
    qwen.sort(key=lambda row: row[:2])
    return missing, [row[2] for row in qwen]


def fill_row(max_calls):
    # Let OpenRouter try the model's other free endpoint when one is rate-limited upstream,
    # and leave room for longer answers (the cap covers reasoning and visible output).
    return dict(pe.openrouter_provider(), daily_limit=max_calls, free_fallbacks=True,
                max_output_tokens=MAX_OUTPUT_TOKENS, reasoning_effort=REASONING_EFFORT)


def free_requests_left(session, key):
    """Informational only: OpenRouter GET /key free-model counter, or None."""
    try:
        response = session.get(pe.openrouter_provider()["base_url"] + "/key",
                               headers={"Authorization": "Bearer " + key}, timeout=10, allow_redirects=False)
        quota = response.json()["data"]["free_model_daily_requests"]
        remaining, limit = quota["remaining"], quota["limit"]
        if type(remaining) is int and type(limit) is int:
            return remaining, limit
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    return None


def limit_reason(session, key):
    """One tiny request after an HTTP 429 to log OpenRouter's own short reason.

    A 429 is not counted against free requests. Only the error code, provider
    name and a key-redacted, length-capped message are printed.
    """
    row = pe.openrouter_provider()
    body = {"model": row["model"], "messages": [{"role": "user", "content": "Reply with {}"}],
            "max_tokens": 16, "provider": {"allow_fallbacks": True,
                                           "max_price": {"prompt": 0, "completion": 0, "request": 0}}}
    try:
        response = session.post(row["base_url"] + "/chat/completions", json=body, timeout=30,
                                headers={"Authorization": "Bearer " + key}, allow_redirects=False)
    except requests.RequestException:
        return "connection"
    if response.status_code == 200:
        return "http-200 (route answered a short request)"
    try:
        error = response.json()["error"]
        message = str(error.get("message", ""))
        metadata = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
        extra = str(metadata.get("raw", ""))
        provider = str(metadata.get("provider_name", "-"))
    except (ValueError, KeyError, TypeError, AttributeError):
        message, extra, provider = "", "", "-"
    text = " ".join((message + " | " + extra).replace(key, "[key]").split())[:240]
    return f"http-{response.status_code} provider={provider[:40]} message={text or '-'}"


def run(chosen, output, session, sec, providers, current=pe.now, *, quota_left=lambda: None, sleep=time.sleep,
        explain=None, rss_stop=None):
    """chosen: list of (kind, company). Returns per-kind counters and result rows."""
    counts = {kind: dict(written=0, skipped=0, failed=0) for kind in ("missing", "qwen")}
    rows = []
    stop_reason = "list finished"
    route = next(iter(providers.rows))
    streak = 0
    news_down = 0  # consecutive "RSS unavailable"; rss_stop of them ends the run instead of walking the whole list
    explained = False
    queue = list(chosen)
    while queue:
        kind, company = queue[0]
        symbol = company["symbol"]
        try:
            if not providers.available(wait=True):
                stop_reason = "free route unavailable (quota, rate limit or rejected response)"
                break
        except pe.StopRun:
            stop_reason = "run time limit"
            break
        stamp = current()
        stop = False
        limited_before = providers.failures.get(route, {}).get("http-429", 0)
        try:
            public, news, segments = pe.evidence_for(company, session, sec, stamp)
            path = output / (public["symbol"] + ".json")
            answer = providers.analyze(public, news, segments)
            pe.write_report(path, public, answer, current())
            status, reason = "written", "Report written"
        except pe.UnresolvedEvidence as error:
            status, reason = "skipped", pe.stock_failure_reason(error)
        except (pe.Skipped, pe.StopRun) as error:
            status, reason = "skipped", pe.stock_failure_reason(error)
            stop = isinstance(error, pe.StopRun)
        except (pe.Invalid, pe.Transient, requests.RequestException, KeyError, TypeError, ValueError) as error:
            status, reason = "failed", pe.stock_failure_reason(error)
            stop = isinstance(error, pe.Exhausted) or (isinstance(error, pe.UpstreamFailure) and error.exhausted)
        except pe.ET.ParseError:
            status, reason = "failed", "RSS unavailable"
        limited = status == "failed" and providers.failures.get(route, {}).get("http-429", 0) > limited_before
        if limited:
            if not explained and explain is not None:
                explained = True
                print(f"rate_limit_reason {explain()}", flush=True)
            left = quota_left()
            wait = RATE_LIMIT_WAITS[streak] if streak < len(RATE_LIMIT_WAITS) else None
            print(f"rate_limited symbol={pe.normalize(symbol) or '-'} free_left={'unknown' if left is None else left[0]} "
                  f"wait={wait if wait is not None else 'none'}", flush=True)
            if (wait is not None and left is not None and left[0] > 0
                    and providers.deadline - providers.clock() >= wait + pe.MIN_REMAINING):
                streak += 1
                sleep(wait)
                providers.disabled.discard(route)
                providers.cooling.pop(route, None)
                continue  # Same stock again; the failed attempt is not counted as a result.
            stop, reason = True, "Rate limit (HTTP 429)" + (
                "; no free requests left today" if left is not None and left[0] == 0 else "; upstream still busy")
        elif status == "written":
            streak = 0
        news_down = news_down + 1 if reason == "RSS unavailable" else 0
        if rss_stop is not None and news_down >= rss_stop:
            stop = True
        queue.pop(0)
        counts[kind][status] += 1
        rows.append((kind, symbol, status, reason))
        print(f"stock_result kind={kind} symbol={pe.normalize(symbol) or '-'} status={status} reason={reason}", flush=True)
        if stop:
            stop_reason = f"News feed unavailable ({news_down} stocks in a row)" if (
                rss_stop is not None and news_down >= rss_stop) else reason
            break
    return counts, rows, stop_reason


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--selector", required=True)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--replace-qwen", action="store_true")
    args = parser.parse_args(argv)
    env = os.environ
    key = env.get("OPENROUTER_API_KEY", "").strip()
    if env.get("EMBER_FILL_CONFIRMED") != "1" or not key:
        raise pe.Invalid("Owner confirmation and OPENROUTER_API_KEY required")
    if not 1 <= args.max_calls <= MAX_CALLS:
        raise pe.Invalid("max calls must be 1-50")
    job_started = int(env.get("EMBER_FILL_JOB_STARTED") or time.time())
    deadline = time.monotonic() + min(pe.RUN_SECONDS, max(0, 55 * 60 - (time.time() - job_started)))
    current = pe.now()
    selected = pe.select_public(args.selector, current)
    sec = pe.SecSegments()
    session = requests.Session()
    before = free_requests_left(session, key)
    row = fill_row(args.max_calls)
    # Private in-memory accounting: the shared daily ledger is not read or written.
    providers = pe.Providers(session, {"OPENROUTER_API_KEY": key}, state=pe.empty_budget(current),
                             config=[row], deadline=deadline, current=pe.now)
    pe.OUTPUT.mkdir(parents=True, exist_ok=True)
    missing, qwen = plan(selected, pe.OUTPUT, replace_qwen=args.replace_qwen,
                         has_segments=lambda company: company["market"] == "US" and bool(sec.segments(company, current.date())))
    if before is not None and before[0] == 0:
        chosen = []
        stop_reason = "no free requests left today"
        counts = {kind: dict(written=0, skipped=0, failed=0) for kind in ("missing", "qwen")}
        rows = []
    else:
        chosen = [("missing", company) for company in missing] + [("qwen", company) for company in qwen]
        counts, rows, stop_reason = run(chosen, pe.OUTPUT, pe.NewsPacer(session), sec, providers,
                                        quota_left=lambda: free_requests_left(session, key),
                                        explain=lambda: limit_reason(session, key))
    after = free_requests_left(session, key)
    remaining_missing = sum(not (pe.OUTPUT / (symbol + ".json")).is_file() for symbol in selected)
    remaining_qwen = sum(1 for symbol in selected
                         if (report := read_report(pe.OUTPUT / (symbol + ".json"))) is not None and is_qwen(report))
    def quota(value):
        return "unknown" if value is None else f"{value[0]}/{value[1]}"
    content = ("## Conservative PE ember fill (OpenRouter free)\n"
               f"Model: {row['model']} | reasoning: {row['reasoning_effort']} | output cap: {row['max_output_tokens']} | requests this run: {providers.used.get(row['id'], 0)}/{args.max_calls} | "
               f"retries: {providers.retries.get(row['id'], 0)} | free requests left before/after: {quota(before)} / {quota(after)}\n\n"
               f"Stopped: {stop_reason}\n\n"
               f"Missing: planned {len(missing)} | filled {counts['missing']['written']} | skipped {counts['missing']['skipped']} | "
               f"failed {counts['missing']['failed']} | still missing {remaining_missing}\n\n"
               f"Qwen: planned {len(qwen)} | replaced {counts['qwen']['written']} | skipped {counts['qwen']['skipped']} | "
               f"failed {counts['qwen']['failed']} | still Qwen {remaining_qwen}\n\n"
               "| Kind | Symbol | Status | Reason |\n|---|---|---|---|\n")
    content += "".join(f"| {kind} | {pe.normalize(symbol) or '-'} | {status} | {reason} |\n" for kind, symbol, status, reason in rows)
    pe.summary(env, content + "\n" + pe.provider_failure_summary(providers))
    if output := env.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            written = counts["missing"]["written"] + counts["qwen"]["written"]
            stream.write(f"publish_reports={'true' if written else 'false'}\n")


if __name__ == "__main__":
    try:
        main()
    except pe.Invalid as error:
        safe = str(error) in ("Owner confirmation and OPENROUTER_API_KEY required", "max calls must be 1-50")
        raise SystemExit(f"Ember fill stopped: {error if safe else 'unavailable'}") from None
    except (pe.Transient, requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("Ember fill stopped: unavailable; no sensitive error details logged") from None
