"""Owner-run manual fill on OpenRouter's free meta/muse-ember-1.1:free route.

Order (each report in one tier only, oldest first within a tier):
1. missing reports (stocks with filing segments first);
2. reports written by a Qwen provider (--replace-qwen);
3. reports written by a model whose Artificial Analysis index is at most
   LOW_AA_MAX, per the dated snapshot in config/conservative-pe-aa-snapshot.json
   (--replace-low-aa); a model missing from the snapshot is never in this tier;
4. every other report (--replace-stale), except reports ember itself wrote.
Uses only OPENROUTER_API_KEY with zero-price routing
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
from scripts import conservative_pe_aa as aa

KINDS = ("missing", "qwen", "low-aa", "stale")
AA_SNAPSHOT = pe.ROOT / "config/conservative-pe-aa-snapshot.json"
# Ember scores 41 (snapshot of 2026-12-15); replace only models at least 9 points below it.
LOW_AA_MAX = 32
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


def is_ember(report):
    return aa.normalize(report.get("model")) == aa.normalize(pe.openrouter_provider()["model"])


def load_aa_snapshot(path=AA_SNAPSHOT):
    """(asOf, {model id: AA index}) from the dated snapshot file; raises pe.Invalid when malformed."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        as_of, source, scores = raw["asOf"], raw["source"], raw["scores"]
    except (OSError, ValueError, KeyError, TypeError):
        raise pe.Invalid("Invalid AA snapshot") from None
    if (not isinstance(as_of, str) or not pe.date(as_of) or not isinstance(source, str) or not source.strip()
            or not isinstance(scores, dict) or not scores
            or not all(isinstance(k, str) and k and type(v) in (int, float) and 0 <= v <= 100 for k, v in scores.items())):
        raise pe.Invalid("Invalid AA snapshot")
    return as_of, dict(scores)


def aa_index(report, scores):
    """AA index of the model that wrote a report, or None when the snapshot does not list it.

    An exact model id wins; otherwise the normalized name (vendor prefix, ':free' and date
    suffixes removed). When several listed ids share that name, the HIGHEST score is used, so
    an uncertain match never pulls a report into the low-AA tier.
    """
    model = report.get("model")
    if not isinstance(model, str) or not model or report.get("modelEffort") == aa.UNVERIFIED_MODELSCOPE_EFFORT:
        return None
    if model in scores:
        return scores[model]
    key = aa.normalize(model)
    matches = [value for name, value in scores.items() if key and aa.normalize(name) == key]
    return max(matches) if matches else None


def tier(report, scores):
    """Which replacement tier an existing report belongs to, or None (ember's own reports)."""
    if report is not None and is_qwen(report):
        return "qwen"
    if report is not None and is_ember(report):
        return None  # Never spend the free quota rewriting ember's own reports.
    value = aa_index(report, scores) if report is not None else None
    return "low-aa" if value is not None and value <= LOW_AA_MAX else "stale"


def plan_tiers(selected, output, *, replace_qwen, replace_low_aa=False, replace_stale=False,
               has_segments=lambda company: False, scores=None):
    """{kind: [company, ...]} for KINDS. A report sits in exactly one tier; a disabled tier stays empty."""
    enabled = {"qwen": replace_qwen, "low-aa": replace_low_aa, "stale": replace_stale}
    tiers = {kind: [] for kind in KINDS}
    for symbol, company in selected.items():
        path = output / (symbol + ".json")
        if not path.is_file():
            tiers["missing"].append(company)
            continue
        report = read_report(path)
        kind = tier(report, scores or {})
        if kind is not None and enabled[kind]:
            # An unreadable report or one without a time sorts as the oldest.
            stamp = str(report.get("generatedAt") or "") if report is not None else ""
            tiers[kind].append((stamp, symbol, company))
    # Stocks with filing segments give the model the most evidence; try them first.
    tiers["missing"].sort(key=lambda company: (not has_segments(company), company["symbol"]))
    for kind in enabled:
        tiers[kind] = [row[2] for row in sorted(tiers[kind], key=lambda row: row[:2])]
    return tiers


def plan(selected, output, *, replace_qwen, has_segments=lambda company: False):
    """(missing, qwen) only; the hourly free fill relies on this exact order."""
    tiers = plan_tiers(selected, output, replace_qwen=replace_qwen, has_segments=has_segments)
    return tiers["missing"], tiers["qwen"]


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
    counts = {kind: dict(written=0, skipped=0, failed=0) for kind in KINDS}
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


LABELS = {"missing": ("Missing", "filled", "still missing"), "qwen": ("Qwen", "replaced", "still Qwen"),
          "low-aa": ("Low AA", "replaced", "still low AA"), "stale": ("Stale", "replaced", "still stale")}


def remaining(selected, output, scores):
    """Per-kind count of stocks still in each tier after the run (every tier counted, enabled or not)."""
    left = dict.fromkeys(KINDS, 0)
    for symbol in selected:
        path = output / (symbol + ".json")
        kind = "missing" if not path.is_file() else tier(read_report(path), scores)
        if kind is not None:
            left[kind] += 1
    return left


def category_summary(tiers, counts, left):
    """One summary line per kind: planned / replaced / skipped / failed / still left."""
    lines = []
    for kind in KINDS:
        title, done, rest = LABELS[kind]
        c = counts[kind]
        lines.append(f"{title}: planned {len(tiers[kind])} | {done} {c['written']} | skipped {c['skipped']} | "
                     f"failed {c['failed']} | {rest} {left[kind]}\n\n")
    return "".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--selector", required=True)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--replace-qwen", action="store_true")
    parser.add_argument("--replace-low-aa", action="store_true",
                        help=f"then replace reports by models with AA index <= {LOW_AA_MAX}, oldest first")
    parser.add_argument("--replace-stale", action="store_true",
                        help="then replace every other report except ember's own, oldest first")
    args = parser.parse_args(argv)
    env = os.environ
    key = env.get("OPENROUTER_API_KEY", "").strip()
    if env.get("EMBER_FILL_CONFIRMED") != "1" or not key:
        raise pe.Invalid("Owner confirmation and OPENROUTER_API_KEY required")
    if not 1 <= args.max_calls <= MAX_CALLS:
        raise pe.Invalid("max calls must be 1-50")
    as_of, scores = load_aa_snapshot()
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
    tiers = plan_tiers(selected, pe.OUTPUT, replace_qwen=args.replace_qwen, replace_low_aa=args.replace_low_aa,
                       replace_stale=args.replace_stale, scores=scores,
                       has_segments=lambda company: company["market"] == "US" and bool(sec.segments(company, current.date())))
    print("plan " + " ".join(f"{kind}={len(tiers[kind])}" for kind in KINDS), flush=True)
    if before is not None and before[0] == 0:
        stop_reason = "no free requests left today"
        counts = {kind: dict(written=0, skipped=0, failed=0) for kind in KINDS}
        rows = []
    else:
        chosen = [(kind, company) for kind in KINDS for company in tiers[kind]]
        counts, rows, stop_reason = run(chosen, pe.OUTPUT, pe.NewsPacer(session), sec, providers,
                                        quota_left=lambda: free_requests_left(session, key),
                                        explain=lambda: limit_reason(session, key))
    after = free_requests_left(session, key)
    for kind in KINDS:
        c = counts[kind]
        print(f"category_result kind={kind} planned={len(tiers[kind])} replaced={c['written']} "
              f"skipped={c['skipped']} failed={c['failed']}", flush=True)
    enabled = ", ".join(kind for kind, on in (("missing", True), ("qwen", args.replace_qwen),
                                              ("low-aa", args.replace_low_aa), ("stale", args.replace_stale)) if on)

    def quota(value):
        return "unknown" if value is None else f"{value[0]}/{value[1]}"
    content = ("## Conservative PE ember fill (OpenRouter free)\n"
               f"Model: {row['model']} | reasoning: {row['reasoning_effort']} | output cap: {row['max_output_tokens']} | requests this run: {providers.used.get(row['id'], 0)}/{args.max_calls} | "
               f"retries: {providers.retries.get(row['id'], 0)} | free requests left before/after: {quota(before)} / {quota(after)}\n\n"
               f"Order: {enabled} | low AA = AA index <= {LOW_AA_MAX} (snapshot {as_of}, config/conservative-pe-aa-snapshot.json); "
               "ember's own reports are never replaced\n\n"
               f"Stopped: {stop_reason}\n\n"
               + category_summary(tiers, counts, remaining(selected, pe.OUTPUT, scores))
               + "| Kind | Symbol | Status | Reason |\n|---|---|---|---|\n")
    content += "".join(f"| {kind} | {pe.normalize(symbol) or '-'} | {status} | {reason} |\n" for kind, symbol, status, reason in rows)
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
                              "Invalid AA snapshot")
        raise SystemExit(f"Ember fill stopped: {error if safe else 'unavailable'}") from None
    except (pe.Transient, requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("Ember fill stopped: unavailable; no sensitive error details logged") from None
