"""Owner-run manual fill on OpenRouter's free meta/muse-ember-1.1:free route.

Which reports: the shared policy in scripts/conservative_pe_replacement.py. Missing
reports first, then reports by a lower-scored model (--replace-lower-score) and
reports at least 25 days old (--replace-stale), mixed by score gap and age.
Uses only OPENROUTER_API_KEY with zero-price routing
and a usage.cost == 0 receipt check; never touches Gemini/Groq/Cloudflare keys
or the shared daily ledger. Stops at the first quota/rate-limit refusal. A
failed replacement keeps the existing report.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import time

import requests

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_aa as aa
from scripts import conservative_pe_replacement as policy

KINDS = policy.KINDS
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


read_report = policy.read_report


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
        explain=None, rss_stop=None, still=None, effort=None, lower=None, bounded_429_step=None,
        input_holds=None):
    """chosen: list of (kind, company). Returns per-kind counters and result rows.

    still(kind, path) -> bool is checked right before the model request and right before
    the write; a report that left its planned kind meanwhile is kept. effort is the
    reasoning effort the route sends, recorded as modelEffort on every written report.
    lower: (effort, still) of the route's next lower reasoning level, or None. After a
    request timeout the same stock is asked once more at that level, if its still() holds
    there. Only the pinned 1214 caller supplies a bounded_429_step wait (or None to stop)
    instead of the ordinary 429 retries. A step never bypasses the per-run budget.
    """
    counts = {kind: dict(written=0, skipped=0, failed=0) for kind in KINDS}
    rows = []
    stop_reason = "list finished"
    route = next(iter(providers.rows))
    streak = 0
    news_down = 0  # consecutive "RSS unavailable"; rss_stop of them ends the run instead of walking the whole list
    explained = False
    queue = list(chosen)
    row = providers.rows[route]
    top_effort = row.get("reasoning_effort")
    stepped = False  # The current stock is being retried at the lower level.
    tried_lower = False  # At most one step down per stock.
    while queue:
        kind, company = queue[0]
        symbol = company["symbol"]
        used_effort, check = (lower[0], lower[1]) if stepped else (effort, still)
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
        timeouts_before = providers.failures.get(route, {}).get("timeout", 0)
        posts_before = providers.used.get(route, 0) if bounded_429_step is not None else None
        path = None
        try:
            window = pe.evidence_window(output / (company["symbol"] + ".json"))
            public, news, segments = pe.public_evidence_with_hold(company, session, sec, stamp, input_holds,
                                                                  window=window)
            path = output / (public["symbol"] + ".json")
            pe.keep_published(path, public, news)
            if check is not None and not check(kind, path):
                raise pe.Skipped("Prior analysis retained")
            if stepped and bounded_429_step is not None:
                answer = providers.analyze(public, news, segments, one_post=True)
            else:
                answer = providers.analyze(public, news, segments)
            if used_effort and "modelEffort" not in answer:
                answer = dict(answer, modelEffort=used_effort)
            # Another route may have written or replaced this report meanwhile; never overwrite it.
            if check is not None and not check(kind, path):
                raise pe.Skipped("Prior analysis retained")
            pe.write_report(path, public, answer, current(), window=window,
                            news_read=not getattr(news, "unavailable", None))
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
        timed_out = status == "failed" and providers.failures.get(route, {}).get("timeout", 0) > timeouts_before
        if (not tried_lower and lower is not None and path is not None
                and (timed_out and not limited or limited and bounded_429_step is not None)
                and (posts_before is None or providers.used.get(route, 0) == posts_before + 1)
                and (lower[1] is None or lower[1](kind, path))):
            wait = bounded_429_step() if limited else 0
            if wait is not None and (bounded_429_step is None
                                     or pe.provider_available(providers.state, row, providers.current())):
                if wait:
                    sleep(wait)
                stepped = tried_lower = True
                row["reasoning_effort"] = lower[0]
                providers.disabled.discard(route)
                providers.cooling.pop(route, None)
                reason_tag = "rate_limit" if limited else "timeout"
                print(f"{reason_tag}_step_down symbol={pe.normalize(symbol) or '-'} effort={lower[0]}", flush=True)
                continue  # Same stock once more, under the same request cap.
        if stepped:
            stepped = False
            row["reasoning_effort"] = top_effort
        if limited:
            if not explained and explain is not None:
                explained = True
                print(f"rate_limit_reason {explain()}", flush=True)
            left = quota_left()
            wait = RATE_LIMIT_WAITS[streak] if streak < len(RATE_LIMIT_WAITS) else None
            print(f"rate_limited symbol={pe.normalize(symbol) or '-'} free_left={'unknown' if left is None else left[0]} "
                  f"wait={wait if wait is not None else 'none'}", flush=True)
            if (bounded_429_step is None and wait is not None and left is not None and left[0] > 0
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
        tried_lower = False
        counts[kind][status] += 1
        rows.append((kind, symbol, status, reason))
        print(f"stock_result kind={kind} symbol={pe.normalize(symbol) or '-'} status={status} reason={reason}", flush=True)
        if stop:
            stop_reason = f"News feed unavailable ({news_down} stocks in a row)" if (
                rss_stop is not None and news_down >= rss_stop) else reason
            break
    return counts, rows, stop_reason


def checker(level_route, book):
    return lambda kind, path: policy.still(kind, path, level_route, book, pe.now())


def registry_route(book, route_id, model, effort, current):
    """(route at its highest level, (lower effort, its re-check) or None) from the shared registry.

    Stops before any request when the registry disagrees with the pinned request or when a
    time-limited free model is past its freeUntil date."""
    entry = book.routes.get(route_id)
    if entry is None or entry.model != model or entry.levels[0].effort != effort:
        raise pe.Invalid("Route registry does not match the pinned route")
    if not policy.available(entry, current.date()):
        raise pe.Invalid("Free period of this route has ended")
    lower = policy.step_down(book, route_id)
    return policy.route(book, route_id), None if lower is None else (lower.effort, checker(lower, book))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--selector", required=True)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--replace-lower-score", action="store_true",
                        help="after missing reports, replace reports by models scoring below this route")
    parser.add_argument("--replace-stale", action="store_true",
                        help=f"also replace reports at least {policy.STALE_DAYS} days old, whatever their score")
    args = parser.parse_args(argv)
    env = os.environ
    key = env.get("OPENROUTER_API_KEY", "").strip()
    if env.get("EMBER_FILL_CONFIRMED") != "1" or not key:
        raise pe.Invalid("Owner confirmation and OPENROUTER_API_KEY required")
    if not 1 <= args.max_calls <= MAX_CALLS:
        raise pe.Invalid("max calls must be 1-50")
    book = policy.load()
    route, lower = registry_route(book, "ember", pe.openrouter_provider()["model"], REASONING_EFFORT, pe.now())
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
    flags = dict(lower=args.replace_lower_score, stale=args.replace_stale)
    chosen = policy.plan(selected, pe.OUTPUT, route, book, current, **flags,
                         has_segments=lambda company: company["market"] == "US" and bool(sec.segments(company, current.date())))
    total = policy.planned(chosen)
    print("plan " + " ".join(f"{kind}={total[kind]}" for kind in KINDS), flush=True)
    changes_from = len(pe.REPORT_CHANGES)
    if before is not None and before[0] == 0:
        stop_reason = "no free requests left today"
        counts = {kind: dict(written=0, skipped=0, failed=0) for kind in KINDS}
        rows = []
    else:
        counts, rows, stop_reason = run(chosen, pe.OUTPUT, pe.NewsPacer(session), sec, providers,
                                        quota_left=lambda: free_requests_left(session, key),
                                        explain=lambda: limit_reason(session, key), effort=REASONING_EFFORT,
                                        still=checker(route, book), lower=lower)
    after = free_requests_left(session, key)
    for kind in KINDS:
        c = counts[kind]
        print(f"category_result kind={kind} planned={total[kind]} replaced={c['written']} "
              f"skipped={c['skipped']} failed={c['failed']}", flush=True)

    def quota(value):
        return "unknown" if value is None else f"{value[0]}/{value[1]}"
    content = ("## Conservative PE ember fill (OpenRouter free)\n"
               f"Model: {row['model']} | reasoning: {row['reasoning_effort']} | output cap: {row['max_output_tokens']} | requests this run: {providers.used.get(row['id'], 0)}/{args.max_calls} | "
               f"retries: {providers.retries.get(row['id'], 0)} | free requests left before/after: {quota(before)} / {quota(after)}\n\n"
               + policy.policy_line(route, book, **flags)
               + f"Stopped: {stop_reason}\n\n"
               + policy.category_summary(chosen, counts, policy.remaining(selected, pe.OUTPUT, route, book, pe.now()))
               + "| Kind | Symbol | Status | Reason |\n|---|---|---|---|\n")
    content += "".join(f"| {kind} | {pe.normalize(symbol) or '-'} | {status} | {reason} |\n" for kind, symbol, status, reason in rows)
    content += "\n" + pe.report_change_summary(pe.REPORT_CHANGES[changes_from:])
    pe.summary(env, content + "\n" + pe.provider_failure_summary(providers) + "\n" + aa.ATTRIBUTION)
    if output := env.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            written = sum(counts[kind]["written"] for kind in KINDS)
            stream.write(f"publish_reports={'true' if written else 'false'}\n")


if __name__ == "__main__":
    try:
        main()
    except pe.Invalid as error:
        safe = str(error) in ("Owner confirmation and OPENROUTER_API_KEY required", "max calls must be 1-50",
                              "Invalid AA snapshot", "Invalid route registry",
                              "Route registry does not match the pinned route", "Free period of this route has ended")
        raise SystemExit(f"Ember fill stopped: {error if safe else 'unavailable'}") from None
    except (pe.Transient, requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("Ember fill stopped: unavailable; no sensitive error details logged") from None
