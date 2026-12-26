"""Owner-run manual fill on OrcaRouter / Zro free models (Tencent HY4 Preview, DeepSeek V4.1 Flash).

compare can also ask OpenRouter's zero-price ':free' models, to test one before it writes any report.

compare: for a few Qwen-made reports (oldest first), ask every chosen route for
the same stock and save each answer, the existing Qwen report and the prompt
under --out for a blind side-by-side review. Nothing is published.

fill: like the ember fill, write missing reports, then replace Qwen-made
reports oldest first, on ONE chosen route. A failed replacement keeps the old
report. Only the route's own key is used; the shared daily ledger is not read
or written, and any reported charge or unexpected model stops the route.
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal
import os
from pathlib import Path
import re
import subprocess
import time

import requests

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_catalog as catalog
from scripts import conservative_pe_ember_fill as ember
from scripts import conservative_pe_replacement as policy
from scripts import conservative_pe_sec_releases as sec_releases

ORCA_1214_ROUTE = "orca-v41-1214"
ORCA_PRICING_URL = "https://api.orcarouter.ai/api/pricing"
DEFAULT_COMPARE_ROUTES = f"{ORCA_1214_ROUTE},orca-v41"
SCHEDULED_MAX_CALLS = 10
ROUTES = {
    ORCA_1214_ROUTE: (pe.ORCA_SECRET, pe.ORCA_1214_FREE_MODEL),
    "orca-hy4": (pe.ORCA_SECRET, "tencent/hy4-preview-free"),
    "orca-v41": (pe.ORCA_SECRET, "deepseek/deepseek-v4.1-flash-free"),
    "zro-v41": (pe.ZRO_SECRET, pe.ZRO_MODEL),
}
OPENROUTER_SECRET = "OPENROUTER_API_KEY"
# Compare only. These routes are separate from the report-publishing registry.
SANDBASE_COMPARE = "sandbase-v41-1214"
COMPARE_ROUTES = {
    SANDBASE_COMPARE: (pe.SANDBASE_SECRET, pe.SANDBASE_1214_MODEL),
    "or-nemotron": (OPENROUTER_SECRET, "nvidia/nemotron-3-ultra-550b-a55b:free"),
    "or-particle": (OPENROUTER_SECRET, "particle-ai/particle-1:free"),
    "or-flint": (OPENROUTER_SECRET, "recursive/flint-v1.1:free"),
}
KNOWN = ROUTES | COMPARE_ROUTES
# Owner's choice (2026-12-15): max reasoning, up to 300 s per answer. 16000 tokens cut off a Max answer on
# half a year of evidence (2026-12-21), so the cap covering reasoning and output is doubled.
MAX_OUTPUT_TOKENS = 32000
TIMEOUT_SECONDS = 300
REASONING_EFFORT = "max"
MAX_CALLS = 50  # Keep the existing Atlas cap, independent of an upstream alias's allowance.
MAX_COMPARE = 6
RATE_LIMIT_WAITS = (65, 125)  # Fallback when the route gives no Retry-After.
RSS_STOP = 3  # an hourly run must not walk every stock against a news feed that refuses us
MAX_WAIT = 600  # OrcaRouter's free tier asked for about nine minutes after one long answer.


def openrouter_free(names, read=catalog.read_catalog):
    """{route: whether its free endpoint has a JSON mode} for the names listed at exactly zero price now."""
    wanted = {model: name for name, (secret, model) in COMPARE_ROUTES.items()
              if name in names and secret == OPENROUTER_SECRET}
    if not wanted:
        return {}
    try:
        rows = read()[1]
    except catalog.Unavailable:
        rows = []
    ready = {}
    for row in rows:
        name = wanted.get(row.get("id")) if isinstance(row, dict) else None
        prices = row.get("pricing") if name else None
        if (isinstance(prices, dict) and {"prompt", "completion"} <= prices.keys()
                and all(_zero_catalog_price(value) for key, value in prices.items() if key != "discount")):
            ready[name] = "response_format" in (row.get("supported_parameters") or ())
    for name in wanted.values():
        print(f"openrouter_free route={name} listed={str(name in ready).lower()} "
              f"json_mode={str(ready.get(name, False)).lower()}", flush=True)
    return ready


def route_effort(name, book=None):
    if name in COMPARE_ROUTES:
        return "model default"
    if name != ORCA_1214_ROUTE:
        return REASONING_EFFORT
    entry = (book if book is not None else policy.load()).routes.get(name)
    if (entry is None or entry.model != pe.ORCA_1214_FREE_MODEL or entry.version != "1214"
            or entry.reasoning_param != "reasoning_effort" or entry.fixed_level):
        raise pe.Invalid("Route registry does not match the pinned route")
    return entry.levels[0].effort


def scheduled_route(names, mode, max_calls):
    # The external delivery job still sends orca-hy4. Only delivery translates
    # the alias; an explicit owner-only manual HY4 request is unchanged.
    if mode != "fill" or names not in (["orca-hy4"], [ORCA_1214_ROUTE]) or not 1 <= max_calls <= SCHEDULED_MAX_CALLS:
        raise pe.Invalid("Invalid scheduled free fill")
    return [ORCA_1214_ROUTE]


def _zero_catalog_price(value):
    if type(value) is Decimal:
        return value.is_finite() and value == 0
    if type(value) in (int, float):
        return value == 0
    return isinstance(value, str) and re.fullmatch(r"0+(?:\.0+)?", value) is not None


def require_pinned_1214_free(session):
    # Anonymous official pricing catalog; quota_type=1 is per request.
    # A similarly named model or even ambiguous/partially reported prices are
    # not enough to call the route. Never use an authenticated catalog fallback.
    matching = []
    try:
        response = session.get(ORCA_PRICING_URL, timeout=15, allow_redirects=False)
        if response.status_code == 200:
            rows = response.json(parse_float=Decimal, object_pairs_hook=pe.orca_1214_json_object).get("data")
            if isinstance(rows, list):
                matching = [row for row in rows if isinstance(row, dict)
                            and row.get("model_name") == pe.ORCA_1214_FREE_MODEL]
    except (requests.RequestException, ValueError, AttributeError):
        pass
    row = matching[0] if len(matching) == 1 else {}
    prices = {key for key in row if key.endswith(("_ratio", "_price"))}
    if (row.get("is_free_tier") is not True or type(row.get("quota_type")) is not int or row["quota_type"] != 1
            or row.get("free_base_model") != pe.ORCA_1214_FREE_MODEL.removesuffix("-free")
            or not {"model_price", "model_ratio", "completion_ratio"} <= prices
            or not all(_zero_catalog_price(row[k]) for k in prices)):
        raise pe.Invalid("Exact OrcaRouter 1214 zero-price catalog unavailable")


def route_row(name, daily_limit, *, book=None, sandbase_model=None):
    secret, model = KNOWN[name]
    if secret == pe.SANDBASE_SECRET:
        return pe.aa_sandbase_provider(sandbase_model, daily_limit, effort=None)  # Keep the manual comparison at model default.
    if name in COMPARE_ROUTES:
        return dict(pe.aa_openrouter_provider(model, daily_limit),
                    max_output_tokens=MAX_OUTPUT_TOKENS, timeout_seconds=TIMEOUT_SECONDS)
    row = pe.aa_orcarouter_provider(model, daily_limit) if secret == pe.ORCA_SECRET else pe.aa_zro_provider(daily_limit)
    return dict(row, max_output_tokens=MAX_OUTPUT_TOKENS, timeout_seconds=TIMEOUT_SECONDS,
                reasoning_effort=route_effort(name, book))


def make_providers(session, env, name, daily_limit, deadline, current=pe.now, *, book=None, json_mode=True,
                   sandbase_model=None, **options):
    secret = KNOWN[name][0]
    row = route_row(name, daily_limit, book=book, sandbase_model=sandbase_model)
    if secret == OPENROUTER_SECRET and not json_mode:
        row["json_mode"] = False
    return pe.Providers(session, {secret: env[secret]}, state=pe.empty_budget(current()),
                        config=[row], deadline=deadline, current=current, **options)


def upstream_wait(providers, route, fallback):
    """Seconds to wait before asking again, or None when the route's own wait is too long."""
    hint = providers.retry_hint.get(route)
    wait = max(fallback, int(hint) + 5) if hint is not None else fallback
    if wait > MAX_WAIT or providers.deadline - providers.clock() < wait + pe.MIN_REMAINING:
        return None
    return wait


def pinned_429_wait(providers, route):
    if route in providers.orca_1214_final_rate_limit:
        return None
    return upstream_wait(providers, route, RATE_LIMIT_WAITS[0])


def free_left(providers, route):
    """ember.run's quota_left: (0, 1) once the upstream asks for a wait longer than this run can give."""
    hint = providers.retry_hint.get(route)
    return (0 if hint is not None and upstream_wait(providers, route, 0) is None else 1, 1)


def stop_text(stop_reason, providers, route):
    hint = providers.retry_hint.get(route)
    if hint is not None and stop_reason.endswith("; no free requests left today"):
        return f"Rate limit (HTTP 429); upstream asks to wait {int(hint)}s"
    return stop_reason


def qwen_reports(selected, output):
    """Compare mode's test cases: stocks whose report a Qwen provider wrote, oldest first."""
    rows = []
    for symbol, company in selected.items():
        path = output / (symbol + ".json")
        report = None if path.is_symlink() else ember.read_report(path)
        if report is not None and ember.is_qwen(report):
            rows.append((str(report.get("generatedAt") or ""), symbol, company))
    return [row[2] for row in sorted(rows, key=lambda row: row[:2])]


def evidence_failure(error):
    """A safe reason for a stock without evidence: fixed codes and exception class names only, never messages."""
    if isinstance(error, (pe.Invalid, pe.Skipped)):
        return pe.stock_failure_reason(error)
    if isinstance(error, pe.RssUnavailable) and re.fullmatch(r"rss-(?:http-[0-9]{3}|timeout)", str(error)):
        return f"evidence unavailable ({error})"
    return f"evidence unavailable ({type(error).__name__})"


EVIDENCE_ONLY = "evidence"


def release_summary(symbol, cache=None):
    """What the cached SEC releases hold for one stock: dates, sizes and readers, no text."""
    cache = cache or sec_releases.CACHE
    rows = []
    for row in sec_releases.read_cache(cache, symbol):
        body = row.get("body") or ""
        rows.append(dict(accession=row["accession"], date=row["date"], url=row["url"], reader=row.get("reader", 1),
                         bodyChars=len(body), excerptChars=len(sec_releases.excerpt(body)) if body else 0))
    document = sec_releases.read_document(cache, symbol)
    legal = document.get("legal") if sec_releases.valid_legal(document.get("legal")) else None
    note = None
    if legal:
        # Each litigation paragraph's opening words, so a missing case can be told from a short excerpt.
        note = dict(accession=legal["accession"], form=legal["form"], date=legal["date"], bodyChars=len(legal["body"]),
                    paragraphs=[line[:160] for line in legal["body"].split("\n") if line][:40])
    return dict(symbol=symbol, historyReadOn=document.get("historyReadOn"), releases=rows, legal=note)


def compare(companies, output, out, session, sec, factories, current=pe.now, sleep=time.sleep, limit=None,
            *, pinned_lower=None, window=pe.REFRESH_DAYS):
    """factories: {route: Providers}. Returns rows of (symbol, route, status, reason).

    limit: stop after this many stocks had evidence; a stock without evidence makes way for the next one.
    window: days of evidence; owner-named stocks get a full half-year recheck."""
    rows = []
    used = 0
    for company in companies:
        if limit is not None and used >= limit:
            break
        symbol = company["symbol"]
        stamp = current()
        try:
            public, news, segments = pe.evidence_for(company, session, sec, stamp, window=window)
        except (pe.Invalid, pe.Skipped, pe.Transient, requests.RequestException, KeyError, TypeError,
                ValueError, pe.ET.ParseError) as error:
            # RSS outages raise Invalid; skip the stock instead of ending the whole comparison.
            reason = evidence_failure(error)
            rows.append((symbol, "-", "skipped", reason))
            print(f"compare_result route=- symbol={pe.normalize(symbol) or '-'} status=skipped reason={reason}", flush=True)
            continue
        safe = pe.normalize(public["symbol"]) or "-"
        (out / "evidence").mkdir(parents=True, exist_ok=True)
        (out / "qwen").mkdir(parents=True, exist_ok=True)
        try:
            # Save the input the first route reads, so the file matches what was sent.
            # With no route (evidence only) show the long input the OrcaRouter routes read.
            first = next(iter(factories.values()), None)
            prompt = pe.build_prompt(public, news, segments,
                                     next(iter(first.rows.values())) if first and first.rows
                                     else {"secret": pe.ORCA_SECRET})[0]
        except pe.Skipped as error:
            rows.append((symbol, "-", "skipped", pe.stock_failure_reason(error)))
            continue
        used += 1
        (out / "evidence" / (safe + ".txt")).write_text(prompt, encoding="utf-8")
        if public.get("market") == "US":
            (out / "sec-cache").mkdir(parents=True, exist_ok=True)
            (out / "sec-cache" / (safe + ".json")).write_text(json.dumps(release_summary(public["symbol"]), indent=1))
        old = output / (public["symbol"] + ".json")
        if old.is_file():
            (out / "qwen" / (safe + ".json")).write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
        for name, providers in factories.items():
            target = out / name
            target.mkdir(parents=True, exist_ok=True)
            started = time.monotonic()
            route = next(iter(providers.rows))
            pinned = name == ORCA_1214_ROUTE
            row = providers.rows[route]
            top_effort = row.get("reasoning_effort")
            if name == SANDBASE_COMPARE:
                waits = (None,)  # Providers already handles minute limits and persists the account hold in this run.
            else:
                waits = (0, None) if pinned else (*RATE_LIMIT_WAITS, None)
            for attempt, wait in enumerate(waits):
                limited_before = providers.failures.get(route, {}).get("http-429", 0)
                timeouts_before = providers.failures.get(route, {}).get("timeout", 0)
                posts_before = providers.used.get(route, 0) if pinned else None
                try:
                    if pinned and attempt:
                        answer = providers.analyze(public, news, segments, one_post=True)
                    else:
                        answer = providers.analyze(public, news, segments)
                    pe.write_report(target / (safe + ".json"), public, answer, current(), window=window,
                                    news_read=not getattr(news, "unavailable", None))
                    status, reason = "written", "Report written"
                except (pe.Skipped, pe.StopRun) as error:
                    status, reason = "skipped", pe.stock_failure_reason(error)
                except (pe.Invalid, pe.Transient, requests.RequestException, KeyError, TypeError, ValueError) as error:
                    status, reason = "failed", pe.stock_failure_reason(error)
                limited = providers.failures.get(route, {}).get("http-429", 0) > limited_before
                if pinned:
                    timed_out = providers.failures.get(route, {}).get("timeout", 0) > timeouts_before
                    if (attempt or pinned_lower is None or status != "failed" or not (limited or timed_out)
                            or providers.used.get(route, 0) != posts_before + 1
                            or not pe.provider_available(providers.state, row, providers.current())):
                        break
                    wait = pinned_429_wait(providers, route) if limited else 0
                else:
                    if not limited or wait is None:
                        break
                    # A per-minute limit, not a refusal: wait and ask again for the same stock.
                    wait = upstream_wait(providers, route, wait)
                if wait is None:
                    break
                print(f"rate_limited route={name} symbol={safe} wait={wait}", flush=True)
                if wait:
                    sleep(wait)
                providers.cooling.pop(route, None)
                providers.disabled.discard(route)
                if pinned:
                    row["reasoning_effort"] = pinned_lower
            if pinned:
                row["reasoning_effort"] = top_effort
            seconds = round(time.monotonic() - started)
            rows.append((symbol, name, status, f"{reason} ({seconds}s)"))
            print(f"compare_result route={name} symbol={safe} status={status} seconds={seconds} reason={reason}", flush=True)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--selector", required=True)
    parser.add_argument("--mode", choices=("compare", "fill"), required=True)
    parser.add_argument("--routes", default=DEFAULT_COMPARE_ROUTES)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--symbols", default="",
                        help="compare: owner-named stocks (e.g. ZTS,MMS,2330) instead of Qwen-made reports, "
                             "each read over half a year")
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS)
    parser.add_argument("--replace-lower-score", action="store_true",
                        help="fill: after missing reports, replace reports by models scoring below this route")
    parser.add_argument("--replace-stale", action="store_true",
                        help=f"fill: also replace reports at least {policy.STALE_DAYS} days old, whatever their score")
    parser.add_argument("--out", default="conservative-pe-compare")
    args = parser.parse_args(argv)
    env = os.environ
    names = [name.strip() for name in args.routes.split(",") if name.strip()]
    if env.get("FREE_FILL_DELIVERY") == "1":
        names = scheduled_route(names, args.mode, args.max_calls)
    evidence_only = names == [EVIDENCE_ONLY] and args.mode == "compare"
    if evidence_only:
        names = []  # no model request: the stocks' inputs and SEC cache summaries only
    elif env.get("FREE_FILL_CONFIRMED") != "1" or not names or any(
            name not in (KNOWN if args.mode == "compare" else ROUTES) for name in names):
        raise pe.Invalid("Owner confirmation and a known route required")
    if env.get("FREE_FILL_CONFIRMED") != "1":
        raise pe.Invalid("Owner confirmation and a known route required")
    if len(set(names)) != len(names) or any(not env.get(KNOWN[name][0], "").strip() for name in names):
        raise pe.Invalid("Owner confirmation and a known route required")
    if args.mode == "fill" and len(names) != 1:
        raise pe.Invalid("Fill uses exactly one route")
    named = pe.focus_symbols({"CONSERVATIVE_PE_FOCUS": args.symbols})
    if named and (args.mode != "compare" or len(named) > MAX_COMPARE):
        raise pe.Invalid("Request counts out of range")
    if not 1 <= args.max_calls <= MAX_CALLS or not 1 <= args.count <= MAX_COMPARE:
        raise pe.Invalid("Request counts out of range")
    job_started = int(env.get("FREE_FILL_JOB_STARTED") or time.time())
    deadline = time.monotonic() + min(pe.RUN_SECONDS, max(0, 55 * 60 - (time.time() - job_started)))
    current = pe.now()
    session = requests.Session()
    if ORCA_1214_ROUTE in names:
        require_pinned_1214_free(session)
    selected = pe.select_public(args.selector, current)
    sec = pe.SecSegments()
    pe.OUTPUT.mkdir(parents=True, exist_ok=True)
    has_segments = lambda company: company["market"] == "US" and bool(sec.segments(company, current.date()))  # noqa: E731
    if args.mode == "compare":
        window = pe.REFRESH_DAYS
        if named:
            found, unknown = pe.resolve_focus(named, selected)
            if unknown:
                print("Named stocks not eligible for analysis now:", ", ".join(unknown))
            qwen, window = [selected[symbol] for symbol in found], pe.FIRST_LOOKBACK_DAYS
            args.count = max(1, len(qwen))
        else:
            qwen = qwen_reports(selected, pe.OUTPUT)
            # Prefer stocks with filing segments, then keep the oldest-first order.
            qwen.sort(key=lambda company: not has_segments(company))
        book = policy.load() if ORCA_1214_ROUTE in names else None
        pinned_lower = None
        if book is not None:
            _, step = ember.registry_route(book, ORCA_1214_ROUTE, ROUTES[ORCA_1214_ROUTE][1],
                                          route_effort(ORCA_1214_ROUTE, book), current)
            pinned_lower = step[0] if step else None
        listed = openrouter_free(names)
        requested_sandbase = SANDBASE_COMPARE in names
        sandbase_model = None
        if requested_sandbase:
            sandbase_model = pe.sandbase_free_model(session, env[pe.SANDBASE_SECRET].strip())
        names = [name for name in names if name in ROUTES or name in listed
                 or name == SANDBASE_COMPARE and sandbase_model]
        if not names and not evidence_only:
            if requested_sandbase:
                raise pe.Invalid("No chosen SandBase free model is listed")
            raise pe.Invalid("No chosen free model is listed at zero price")
        # Room for one rewrite per stock, the same as the daily analysis asks for.
        factories = {name: make_providers(session, env, name, args.count * 2, deadline, book=book, polish=True,
                                          json_mode=listed.get(name, True), sandbase_model=sandbase_model) for name in names}
        out = Path(args.out)
        rows = compare(qwen, pe.OUTPUT, out, pe.NewsPacer(session), sec, factories, limit=args.count,
                       pinned_lower=pinned_lower, window=window)
        picks = []
        for name, providers in factories.items():
            row = next(iter(providers.rows.values()))
            picks.append(f"{name} = {row['model']} ({route_effort(name, book)}, {row['max_output_tokens']} tokens)")

        content = ("## Conservative PE free-model comparison (nothing published)\n"
                   f"Routes: {', '.join(picks)} | "
                   f"timeout: {TIMEOUT_SECONDS}s | evidence: {window} days\n\n"
                   "| Symbol | Route | Status | Reason |\n|---|---|---|---|\n")
        content += "".join(f"| {pe.normalize(s) or '-'} | {r} | {st} | {why} |\n" for s, r, st, why in rows)
        failures = "".join(f"### {n}\n\n" + pe.provider_failure_summary(p) + "\n" for n, p in factories.items())
        pe.summary(env, content + "\n" + failures)
        return
    name = names[0]
    book = policy.load()
    effort = route_effort(name, book)
    scored, lower = ember.registry_route(book, name, ROUTES[name][1], effort, current)
    providers = make_providers(session, env, name, args.max_calls, deadline, book=book)
    flags = dict(lower=args.replace_lower_score, stale=args.replace_stale)
    input_holds = pe.load_input_holds(current)
    deferred = {symbol: hold for symbol, company in selected.items()
                if (hold := input_holds.active(company, current.date(), sec))}
    eligible = {symbol: company for symbol, company in selected.items() if symbol not in deferred}
    chosen = policy.plan(eligible, pe.OUTPUT, scored, book, current, **flags, has_segments=has_segments)
    route = next(iter(providers.rows))

    def pause(seconds):
        # The ember loop picks a fallback; a longer upstream Retry-After wins (at most MAX_WAIT).
        time.sleep(upstream_wait(providers, route, seconds) or seconds)

    # Only the pinned 1214 route can step down after a 429, instead of repeating Max.
    # A long Retry-After or an explicit daily/access limit still stops the run.
    changes_from = len(pe.REPORT_CHANGES)
    counts, rows, stop_reason = ember.run(chosen, pe.OUTPUT, pe.NewsPacer(session), sec, providers,
                                          quota_left=lambda: free_left(providers, route), sleep=pause,
                                          rss_stop=RSS_STOP, effort=effort,
                                          still=ember.checker(scored, book), lower=lower,
                                          bounded_429_step=(lambda: pinned_429_wait(providers, route))
                                          if name == ORCA_1214_ROUTE else None,
                                          input_holds=input_holds)
    stop_reason = stop_text(stop_reason, providers, route)
    left = policy.remaining(selected, pe.OUTPUT, scored, book, pe.now())
    content = ("## Conservative PE free fill\n"
               f"Route: {name} | model: {ROUTES[name][1]} | reasoning: {effort} | output cap: {MAX_OUTPUT_TOKENS} | "
               f"timeout: {TIMEOUT_SECONDS}s | requests this run: {sum(providers.used.values())}/{args.max_calls}\n\n"
               + policy.policy_line(scored, book, **flags)
               + f"Stopped: {stop_reason}\n\n"
               + f"Public evidence recheck deferred for {len(deferred)} stocks (3 days at most).\n\n"
               + policy.category_summary(chosen, counts, left)
               + "| Kind | Symbol | Status | Reason |\n|---|---|---|---|\n")
    content += "".join(f"| {kind} | {pe.normalize(symbol) or '-'} | {status} | {reason} |\n"
                       for kind, symbol, status, reason in rows)
    content += "\n" + pe.report_change_summary(pe.REPORT_CHANGES[changes_from:])
    pe.summary(env, content + "\n" + pe.provider_failure_summary(providers))
    if output := env.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            written = sum(counts[kind]["written"] for kind in policy.KINDS)
            stream.write(f"publish_reports={'true' if written else 'false'}\n")


if __name__ == "__main__":
    try:
        main()
    except pe.Invalid as error:
        safe = str(error) in ("Owner confirmation and a known route required", "Fill uses exactly one route",
                              "Request counts out of range", "Invalid AA snapshot", "Invalid route registry",
                              "Route registry does not match the pinned route", "Free period of this route has ended",
                              "Invalid scheduled free fill", "No chosen free model is listed at zero price",
                              "Exact OrcaRouter 1214 zero-price catalog unavailable")
        raise SystemExit(f"Free fill stopped: {error if safe else 'unavailable'}") from None
    except (pe.Transient, requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("Free fill stopped: unavailable; no sensitive error details logged") from None
