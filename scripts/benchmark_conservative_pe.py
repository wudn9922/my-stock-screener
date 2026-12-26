"""Manual public-evidence comparison; python -m scripts.benchmark_conservative_pe plans offline.

One attempt per (route, effort, case). Use --cases 1 for discovery, then
--case-start 2 --cases 3 for viable settings in a fresh free quota window.
No model text, reasoning, stock reports or persistent budget writes.
"""
import argparse
import base64
import contextlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import requests

from scripts import build_conservative_pe as pe

# Route-specific documented OPTIONS, not measurements. The same model has
# different controls on different hosts. A changed model requires rechecking.
# https://console.groq.com/docs/reasoning
# https://developers.cloudflare.com/workers-ai/models/qwen3.8-27b/
# https://ai.google.dev/gemini-api/docs/thinking
LEVELS = {
    ("groq-qwen", "qwen/qwen3.8-27b"): ("none", "default", "low", "medium", "high"),
    ("cloudflare-qwen", "@cf/qwen/qwen3.8-27b"): ("low", "medium", "xhigh"),
    ("gemini-hydrogen", "gemini-4-hydrogen"): ("low", "medium", "high", "xhigh"),
    ("gemini-flash", "gemini-3.8-flash"): ("low", "medium", "high"),
}
ROUTER = "openrouter-free"
FIXED_COMPARISON = "sealed-review"
# Two disjoint blocks under the existing request ceiling. A single setting
# plus case-start/cases can resume a partial block without repeating wins.
MUSE_BLOCKS = {"lower": ("default", "minimal", "low", "medium"), "upper": ("high", "xhigh", "max")}
MUSE_SETTINGS = (*MUSE_BLOCKS, *MUSE_BLOCKS["lower"], *MUSE_BLOCKS["upper"], "max-16384")
# Fixed experimental cells: effort, paired cap(s), request timeout. They are
# neither production settings nor user-supplied overrides.
REVIEWED = {
    ("gemini-hydrogen", "gemini-4-hydrogen"): ("high", (8192, 16384), 60),
    ("gemini-flash", "gemini-3.8-flash"): ("medium", (8192,), 180),
    (ROUTER, "meta/muse-ember-1.1:free"): ("max", (8192, 16384), 60),
}
FIXED_PROFILES = {
    "reviewed": REVIEWED,
    "hydrogen-180": {("gemini-hydrogen", "gemini-4-hydrogen"): ("high", (8192, 16384), 180)},
}
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# Public SEC evidence only. Short descriptions below are paraphrases, not
# invented headlines. The controls intentionally include unsupported losses.
EDGAR = "https://www.sec.gov/Archives/edgar/data/"
CASES = ("NHC", "CBAN", "AME", "ORCL")


def sample(symbol):
    if symbol == "NHC":
        name, eps, end = "National HealthCare Corporation", 8.89, "2026-06-30"
        item = ("1047335/000143774926035417/ex_1038225.htm", "2026-11-06",
                "Q3 diluted EPS 0.85 vs 2.50; securities losses. Inpatient operating income rose from $30.210m to $41.808m.")
        filing = ("1047335/000143774926005910/nhc20251231_10k.htm", "2026-02-26",
                  "Inpatient services: USD 127751000 operating income; consolidated USD 128352000", 127751 / 128352)
        task = "Assess only whether this update supports quantifying inpatient operating losses against the June baseline."
    elif symbol == "CBAN":
        name, eps, end = "Colony Bankcorp", 1.65, "2026-06-30"
        item = None
        filing = ("711669/000071166926000007/cban-20251231.htm", "2026-03-13",
                  "Bank segment net income attributable to parent: USD 26304000; consolidated USD 28253000", 26304 / 28253)
        task = ("For this hypothetical stress only, assume a 10% reduction in bank segment net income, "
                "constant segment mix and no offsets. Quantify the resulting total earnings impact.")
    elif symbol == "AME":
        name, eps, end = "AMETEK", 7.09, "2026-09-30"
        item = ("1037868/000129993314000964/exhibit1.htm", "2014-06-20",
                "Historical announcement: AMETEK completed the Zygo acquisition for $19.25 a share in June 2014.")
        filing = ("1037868/000103786826000016/ame-20251231.htm", "2026-02-17",
                  "Electronic Instruments Group: USD 1447057000 operating income; consolidated USD 1910317000",
                  1447057 / 1910317)
        task = "As of December 2026 assess only whether this item evidences a new acquisition loss in 2026."
    else:
        name, eps, end = "Oracle Corporation", 6.38, "2026-08-31"
        item = ("1341439/000119312526277521/orcl-20260531.htm", "2026-06-22",
                "FY26: segment contribution margin excludes corporate overhead. No segment tax or net profit bridge supplied.")
        filing = (item[0], item[1], "Cloud and software contribution margin USD 34468000000; "
                  "consolidated operating income USD 20606000000", 1.0)
        task = "Assess only whether a 10% contribution decline can be converted directly to a post-tax loss ratio."
    annual = "2026-05-31" if symbol == "ORCL" else "2025-12-31"
    public = dict(symbol=symbol, market="US", companyName=name,
                  baseline=dict(eps=eps, basis="ttm", end=end, annualEnd=annual, currency="USD",
                                shareBasis="us-reported", adrRatio=None))
    news = [dict(url=EDGAR + item[0], date=item[1], title=item[2])] if item else []
    segments = dict(url=EDGAR + filing[0], date=filing[1], periodEnd=annual, facts={filing[2]: filing[3]})
    if symbol == "CBAN":
        segments.update(metric="net-income", riskFactors=[
            "Fluctuations in interest rates may impact net interest income and otherwise negatively impact our financial condition and results of operations."])
    if symbol == "ORCL":
        segments.update(metric="contribution-margin")
    from scripts.conservative_pe_control_contract import build_control_prompt
    prompt, sources, included = build_control_prompt(pe, public, news, segments)
    return task + "\n" + prompt, sources, included


def checks(raw, sources, segments, symbol):
    # Historical signed controls deliberately do not score the new report contract.
    from scripts.conservative_pe_control_contract import validate_control_answer
    validate_control_answer(pe, raw, sources, segments)
    answer = json.loads(raw)
    ratio = answer["affectedEarningsRatio"]
    if answer["confidence"] != "low":
        return "overconfident"
    if symbol == "CBAN":
        if ratio is None or abs(ratio - .1 * 26304 / 28253) > .0001:
            return "net-basis-miss"
    elif ratio is not None:
        return "unsupported-ratio"
    # This is a mechanical check only, not a claim of semantic correctness.
    cue = {"NHC": "證券|投資|住院", "CBAN": "淨利|淨收|稅後|淨收益|純益", "AME": "2014|歷史|舊聞",
           "ORCL": "稅|貢獻|口徑"}[symbol]
    return "control-pass" if re.search(cue, answer["concern"] + answer["evidence"]) else "needs-review"


def router_levels(session, model):
    # https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
    # No inference from the paid variant or from a generic 'reasoning' flag.
    try:
        result = session.get("https://openrouter.ai/api/v1/models", timeout=12, allow_redirects=False)
        if result.status_code != 200:
            return None
        entry = next(item for item in result.json()["data"] if item["id"] == model)
        for field in ("prompt", "completion", "request"):
            price = entry["pricing"].get(field, "0" if field == "request" else None)
            if isinstance(price, bool) or float(price) != 0:
                return None
        advertised = (entry.get("top_provider") or {}).get("max_completion_tokens")
        if advertised is not None and (type(advertised) is not int or advertised < 1):
            return None
        reasoning = entry.get("reasoning") or {}
        efforts = reasoning.get("supported_efforts", [])
        if not isinstance(efforts, list):
            return None
        levels = ("default", *(v for v in EFFORTS if v in efforts and not (v == "none" and reasoning.get("mandatory"))))
        return levels, advertised
    except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError, StopIteration):
        return None


def count(value):
    return value if type(value) is int and value >= 0 else None


def receipt(payload, row):
    """Only allow numeric usage, known enums and exact model match status through."""
    gemini = row["type"] == "gemini"
    model = payload.get("modelVersion" if gemini else "model")
    result = {"modelMatch": None if not isinstance(model, str) else model == row["model"]}
    if gemini:
        usage = payload.get("usageMetadata", {})
        visible = count(usage.get("candidatesTokenCount"))
        reasoning = count(usage.get("thoughtsTokenCount"))
        output = visible + reasoning if visible is not None and reasoning is not None else None
        finish = payload["candidates"][0].get("finishReason")
        observed = payload.get("thinkingLevel")
    else:
        usage = payload.get("usage", {})
        output = count(usage.get("completion_tokens"))
        details = usage.get("completion_tokens_details") or {}
        reasoning = count(details.get("reasoning_tokens"))
        visible = output - reasoning if reasoning is not None and output is not None and output >= reasoning else None
        finish = payload["choices"][0].get("finish_reason")
        observed = payload.get("reasoning_effort")
    level = observed.lower() if isinstance(observed, str) else None
    result.update(reportedEffort=level if level in EFFORTS else None, reasoningTokens=reasoning,
                  visibleTokens=visible, outputTokens=output, finish=pe.incomplete_reason(finish).split(":")[1])
    return result


def router_auth(session, key):
    # Distinguish the optional request counter from limit_remaining (credits).
    # Never serialize the body (it can contain the key label and usage history).
    if not key.strip():
        return "not-configured", None, None
    try:
        res = session.get("https://openrouter.ai/api/v1/key", headers={"Authorization": "Bearer " + key},
                          timeout=12, allow_redirects=False)
        if res.status_code == 200:
            data = res.json()["data"]
            free = data.get("is_free_tier")
            counter = data.get("free_model_daily_requests")
            remaining = count(counter.get("remaining")) if isinstance(counter, dict) else None
            return "authenticated", free if type(free) is bool else None, remaining
        if res.status_code in (401, 403, 429):
            return f"http-{res.status_code}", None, None
    except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
        pass
    return "unavailable", None, None


class Meter:
    """Observe a single native request without copying credentials or answer text into results."""
    def __init__(self, session):
        self.session = session
        self.calls = 0

    def get(self, url, **kwargs):
        # The reviewed route rechecks account limits immediately before POST.
        return self.session.get(url, **kwargs)

    def post(self, url, **kwargs):
        self.calls += 1
        self.result["timeout"] = round(kwargs["timeout"], 2)
        response = self.session.post(url, **kwargs)
        self.result["http"] = response.status_code
        try:
            payload = response.json()
            if response.status_code == 200:
                self.result.update(receipt(payload, self.row))
                if self.result.get("profile") == FIXED_COMPARISON:
                    self.result["completeFinal"] = complete_final(response, payload, self.row)
                    effort = payload.get("thinkingLevel" if self.row["type"] == "gemini" else "reasoning_effort")
                    if effort is not None and self.result["reportedEffort"] is None:
                        self.result["effortMismatch"] = True
            elif response.status_code in (400, 422):
                error = payload.get("error", {})
                if re.search("reasoning|thinking", str(error.get("param", "")) + str(error.get("message", "")), re.I):
                    self.result["effortRejected"] = True
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass  # Native parser owns validation, including malformed responses.
        return response


def complete_final(response, payload, row):
    # Require one final response, never join partial messages or consume
    # event streams. The native parser separately verifies the STOP receipt.
    if "text/event-stream" in str(response.headers.get("Content-Type", "")).lower():
        return False
    if row["type"] == "gemini":
        candidates = payload["candidates"]
        parts = candidates[0]["content"]["parts"]
        visible = [p for p in parts if p.get("thought") is not True]
        return (len(candidates) == 1 and len(visible) == 1 and isinstance(visible[0].get("text"), str)
                and visible[0].get("thought", False) is False)
    choices = payload["choices"]
    return len(choices) == 1 and "delta" not in choices[0] and isinstance(choices[0]["message"]["content"], str)


def openssl(data, *args):
    # No shell, inherited credentials, plaintext files, stderr or command-line message.
    try:
        return subprocess.run(["/usr/bin/openssl", *args], input=data, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env={"LC_ALL": "C"}, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        raise pe.Invalid("Review encryption unavailable") from None


def seal(cert, data):
    packet = openssl(data, "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "DER",
                     "-recip", str(cert), "-keyopt", "rsa_padding_mode:oaep", "-keyopt", "rsa_oaep_md:sha256")
    if not 0 < len(packet) <= 24576:
        raise pe.Invalid("Invalid encrypted packet")
    return base64.b64encode(packet).decode("ascii")


@contextlib.contextmanager
def review_recipient(args):
    encoded = os.environ.get("REVIEW_CERTIFICATE", "")
    required = args.profile == FIXED_COMPARISON or (args.profile == "muse-free" and args.provider == ROUTER)
    if not encoded:
        if args.live and required:
            raise pe.Invalid("A public certificate is required before consuming free requests")
        yield None
        return
    hydrogen = args.profile in ("reviewed", "hydrogen-180") and args.provider == "gemini-hydrogen"
    if not args.live or not (hydrogen or required) or len(encoded) > 8192:
        raise pe.Invalid("Unexpected review recipient")
    try:
        pem = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise pe.Invalid("Invalid public certificate") from None
    # Require one canonical, unexpired public X.509 certificate. No trailing
    # blocks, arbitrary files or provider names. Check CMS before any POST.
    if not pem.startswith(b"-----BEGIN CERTIFICATE-----") or openssl(pem, "x509", "-outform", "PEM") != pem:
        raise pe.Invalid("Expected one public PEM certificate")
    openssl(pem, "x509", "-noout", "-checkend", "0")
    public = openssl(pem, "x509", "-noout", "-pubkey")
    details = openssl(public, "rsa", "-pubin", "-noout", "-text")
    if not re.match(rb"Public-Key: [(](2048|3072|4096) bit[)]", details):
        raise pe.Invalid("Unsupported recipient key")
    with tempfile.TemporaryDirectory() as folder:
        cert = Path(folder) / "recipient.pem"
        cert.write_bytes(pem)
        seal(cert, b"public control")
        yield cert


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate answer field")
    return obj


def encrypted_answer(cert, raw, result, seconds, credential):
    # Only STOP final content from the native parser; never the HTTP body,
    # thought parts, request headers, extra answer keys or nested metadata.
    if len(raw) > 32768 or result.get("modelMatch") is False:
        return None
    guarded = result.get("profile") == FIXED_COMPARISON
    try:
        answer = json.loads(raw, object_pairs_hook=unique_fields if guarded else None)
    except (ValueError, RecursionError):
        return None
    if not isinstance(answer, dict):
        return None
    fields = ("concern", "evidence", "confidence", "segmentEvidence", "riskEvidence")
    final = {k: answer[k] for k in fields if k in answer and
             (answer[k] is None or isinstance(answer[k], str) and len(answer[k]) <= 2000)}
    if not any(final.get(k) for k in ("concern", "evidence")):
        return None
    ratio = answer.get("affectedEarningsRatio")
    if "affectedEarningsRatio" in answer and (ratio is None or type(ratio) in (float, int) and 0 <= ratio <= 1):
        final["affectedEarningsRatio"] = ratio
    refs = answer.get("news")
    if isinstance(refs, list) and len(refs) <= 20:
        final["news"] = [{k: ref[k] for k in ("url", "date")} for ref in refs if isinstance(ref, dict)
                         and all(isinstance(ref.get(k), str) and len(ref[k]) <= 512 for k in ("url", "date"))]
    if guarded:
        # Preserve wrong evidence verbatim within the existing allowlist.
        # Never grade a fragment or an answer silently changed by sanitizing.
        if (set(final) != {*fields, "news", "affectedEarningsRatio"} or final != answer
                or not all(isinstance(final[k], str) for k in ("concern", "evidence", "confidence"))):
            return None
    data = {k: result[k] for k in ("case", "model", "requested", "cap", "timeout")}
    text = json.dumps(dict(data, seconds=round(seconds, 3), answer=final), ensure_ascii=False, allow_nan=False)
    if len(text) > 16384 or credential in text or re.search(r"</?(think|thought|reasoning)\b", text, re.I):
        return None
    try:
        payload = text.encode("utf-8")
    except UnicodeError:
        return None
    return seal(cert, payload) if len(payload) <= 16384 else None


def attempt(providers, row, effort, result, cert=None):
    key = row["id"]
    symbol = result["case"]
    guarded = result["profile"] == FIXED_COMPARISON
    if guarded and not cert:
        return "certificate-required"
    prompt, sources, segments = sample(symbol)
    if row["type"] == "gemini":
        row["thinking_level"] = effort.upper()
    elif key == ROUTER and effort == "default":
        row.pop("reasoning_effort", None)
    else:
        row["reasoning_effort"] = effort
    meter = providers.session
    meter.result, meter.row = result, row
    before = meter.calls
    try:
        # Suppress provider-request tracing including headers. Never use
        # analyze(): fallback or evidence repair would contaminate the sample.
        with contextlib.redirect_stdout(None):
            raw, _ = providers.call(key, prompt, symbol, single_attempt=True)
        if providers.latency[key] > result["timeout"]:
            return "deadline"
        if cert is not None and not guarded:
            result["encryptedAnswer"] = encrypted_answer(cert, raw, result, providers.latency[key],
                                                          providers.env[row["secret"]])
        if not guarded:
            result["quality"] = checks(raw, sources, segments, symbol)
        if result.get("modelMatch") is False or (guarded and result.get("modelMatch") is not True):
            return "different-model-version"
        if result.get("effortMismatch") or (result.get("reportedEffort") and effort != "default"
                                             and effort != result["reportedEffort"]):
            return "different-effort"
        if guarded:
            if not result.get("completeFinal") or result.get("finish") not in ("STOP", "stop"):
                return "capture-failed"
            # Capture before checking evidence so blind review includes errors.
            # Validation remains independent: a sealed answer may still be invalid.
            try:
                packet = encrypted_answer(cert, raw, result, providers.latency[key], providers.env[row["secret"]])
            except pe.Invalid:
                packet = None
            if not packet:
                return "capture-failed"
            result["encryptedAnswer"] = packet
            result["sealed"] = True
            result["quality"] = checks(raw, sources, segments, symbol)
        return "validated"
    except pe.RouteDeferred:
        return "free-recheck-blocked"
    except pe.ProviderInvalid as error:
        return str(error)
    except pe.ProviderTransient as error:
        if result.get("effortRejected"):
            # A rejected effort is not evidence against other documented levels.
            providers.disabled.discard(key)
            return "unsupported"
        return str(error)
    except pe.Exhausted:
        return "unavailable-or-budget"
    except pe.StopRun:
        return "deadline"
    finally:
        if meter.calls != before:
            result["seconds"] = round(providers.latency[key], 3)


def prepare_caps(parser, args, rows):
    if args.profile == "common":
        for row in rows:
            row.update(max_output_tokens=4000, timeout_seconds=60)
    if not args.output_cap and args.rerun_reason == "none":
        return
    if (args.auth_only or len(rows) != 1 or args.effort == "supported" or args.cases != 1
            or args.rerun_reason == "none"):
        parser.error("A cap increase requires one route, one effort, one case and a prior truncation signal.")
    row = rows[0]
    # Existing local ceiling (also Groq's max); below Gemini's synchronous
    # 65,536 and the pinned free route's 524,288. Keep the full CF daily
    # reservation from load_providers; never trade its slots for a larger cap.
    limit = 16384
    if row["id"] == "groq-qwen":
        prompt = sample(CASES[args.case_start - 1])[0]
        limit = min(limit, pe.GROQ_MINUTE_TOKENS - pe.request_tokens(dict(row, max_output_tokens=0), prompt))
    elif row["id"] == "cloudflare-qwen":
        framing = (pe.MAX_PROMPT_BYTES + pe.CHAT_OVERHEAD_TOKENS) * 40909
        limit = min(limit, (10_000 * 1_000_000 // row["daily_limit"] - framing) // 290909)
    original = row["max_output_tokens"]
    if not original < args.output_cap <= limit:
        parser.error(f"Output cap must exceed the profile cap ({original}) and fit the free route limit ({limit}).")
    row["max_output_tokens"] = args.output_cap


def cap_signal(result):
    # A manual rerun must match the original case, route, level and profile.
    # Never flag throttling, deadlines or ordinary validation errors.
    if result["status"] in ("incomplete:length", "incomplete:MAX_TOKENS"):
        return result.get("finish")
    if (result["status"] == "invalid-json" and result.get("finish") in ("stop", "STOP")
            and result.get("visibleTokens") is not None and result["visibleTokens"] <= 32
            and result.get("outputTokens") is not None and result["outputTokens"] * 100 >= result["cap"] * 95):
        return "near-zero-visible"
    return None


def reviewed_routes(parser, args, rows):
    if (args.auth_only or args.output_cap or args.rerun_reason != "none" or args.effort != "supported"
            or args.cases not in (1, 4)):
        parser.error("Reviewed comparison requires fixed efforts and caps, no auth-only mode, and 1 or 4 cases.")
    if args.profile == "hydrogen-180" and args.provider != "gemini-hydrogen":
        parser.error("The 180s control requires --provider gemini-hydrogen.")
    profile = FIXED_PROFILES[args.profile]
    selected = [r for r in rows if (r["id"], r["model"]) in profile]
    if len(selected) != (len(profile) if args.provider == "all" else 1):
        parser.error("Select all reviewed routes or one exact reviewed provider.")
    total = sum(len(profile[r["id"], r["model"]][1]) for r in selected) * args.cases
    if total > args.max_calls:
        parser.error(f"Reviewed profile needs room for {total} calls. Select fewer routes or cases.")
    return selected


def fixed_comparison(args, env, session, cert):
    """One isolated cell; never admit an unreviewed route or write a report."""
    from scripts import conservative_pe_pool as pool

    model = pe.openrouter_provider()["model"]
    effort = "max"
    results = [dict(provider=args.provider, model=model, requested=effort, case=symbol,
                    cap=16000, timeout=180, profile=FIXED_COMPARISON, attempted=False,
                    status="requires-free-review")
               for symbol in CASES[args.case_start - 1:args.case_start - 1 + args.cases]]
    if not args.live:
        return results
    if (args.provider != ROUTER or cert is None or env.get("CONSERVATIVE_PE_AI_ENABLED") != "1"
            or env.get("CONSERVATIVE_PE_AI_FREE_TIER") != "1"):
        raise pe.Invalid("Missing comparison prerequisites")
    path = Path("benchmark-budget/docs/report/conservative-pe-budget.json")
    if not path.is_file():
        raise pe.Invalid("Missing production budget snapshot")
    state = pe.budget_state(path, pe.now())
    if state.get("poolHalted"):
        for row in results:
            row["status"] = "daily-stop"
        return results

    # Reuse a current reviewed route with an output ceiling that covers this
    # smaller cap. Keep the reviewed identity intact for each recheck. This
    # trial is NOT a receipt for the other cap and never enters qualification.
    private = {key: env.get(key, "") for key in (
        "CONSERVATIVE_PE_OPENROUTER_ENABLED", "CONSERVATIVE_PE_FREE_REVIEW", "OPENROUTER_API_KEY")}
    selection = pool.select_pool(session, private, {}, pe.now)
    if not selection.profile:
        for row in results:
            row["status"] = "free-review:" + selection.status
        return results
    c = selection.profile.candidate
    if (c.route, c.model, c.effort, c.cap, c.timeout) != (ROUTER, model, effort, 16384, 180):
        return results

    class Trial(pool.Pool):
        def row(self):
            return dict(super().row(), max_output_tokens=16000)

    guarded = Trial("qualified", profile=selection.profile, remaining=selection.remaining)
    providers = pe.Providers(Meter(session), private, state=state, current=pe.now, pool=guarded)
    stopped = None
    for result in results:
        if stopped:
            status = stopped
        elif not guarded.remaining:
            status = "free-budget"
        else:
            status = attempt(providers, guarded.row(), effort, result, cert)
            result["attempted"] = "seconds" in result
            if result.get("http") == 429:
                stopped = "not-attempted:rate-limit"
            elif guarded.status != "qualified" or status in (
                    "capture-failed", "deadline", "different-model-version", "different-effort"):
                stopped = "not-attempted:guard"
        result["status"] = status
        if signal := cap_signal(result):
            result["capSignal"] = signal
    return results


def run(args, rows, env, session, cert=None):
    if args.profile == FIXED_COMPARISON:
        return fixed_comparison(args, env, session, cert)
    results = []
    providers = None
    auth = remaining = None
    if args.live:
        if env.get("CONSERVATIVE_PE_AI_ENABLED") != "1" or env.get("CONSERVATIVE_PE_AI_FREE_TIER") != "1":
            raise pe.Invalid("Explicit free-tier opt-in required")
        if any(row["id"] == ROUTER for row in rows):
            auth, free, remaining = router_auth(session, env.get("OPENROUTER_API_KEY", ""))
            results.append(dict(provider=ROUTER, case="auth", status=auth, freeTier=free, freeRemaining=remaining))
            if args.auth_only or (auth != "authenticated" and len(rows) == 1):
                return results
        budget = pe.BUDGET
        if env.get("GITHUB_ACTIONS") == "true":
            budget = Path("benchmark-budget/docs/report/conservative-pe-budget.json")
            if not budget.is_file():
                raise pe.Invalid("Missing production budget snapshot")
        providers = pe.Providers(Meter(session), env, state=pe.budget_state(budget, pe.now()), config=rows)

    matrix = []
    muse = args.profile == "muse-free"
    stopped = None
    rejected = set()
    for row in rows:
        key, model = row["id"], row["model"]
        levels = LEVELS.get((key, model))
        blocked = advertised = None
        if key == ROUTER:
            if not args.live:
                blocked = "requires-free-catalog"
            elif auth != "authenticated":
                blocked = "auth-unavailable"
            else:
                catalog = router_levels(session, model)
                if catalog:
                    levels, advertised = catalog
                else:
                    blocked = "free-catalog-unverified"
        if providers and key not in providers.rows:
            blocked = "not-configured"
        if muse:
            large = args.muse_setting == "max-16384"
            efforts = MUSE_BLOCKS.get(args.muse_setting, ("max" if large else args.muse_setting,))
            cells = [(dict(row, max_output_tokens=16384 if large else 8192, timeout_seconds=60), level)
                     for level in efforts]
        elif args.profile in FIXED_PROFILES:
            effort, caps, timeout = FIXED_PROFILES[args.profile][key, model]
            cells = [(dict(row, max_output_tokens=cap, timeout_seconds=timeout), effort) for cap in caps]
        else:
            efforts = (levels or ("supported",)) if args.effort == "supported" else (args.effort,)
            cells = [(row, effort) for effort in efforts]
        for cell, effort in cells:
            status = blocked
            if not status and (not levels or effort not in levels):
                status = "not-advertised" if key == ROUTER else "unsupported"
            if not status and advertised is not None and cell["max_output_tokens"] > advertised:
                status = "above-advertised-cap"
            matrix.append((cell, effort, status))
    for index, symbol in enumerate(CASES[args.case_start - 1:args.case_start - 1 + args.cases]):
        # Complete a control across all routes before the next one. Counterbalance
        # which cap runs first; a skipped cell is missing evidence, not a loss.
        reverse = (args.case_start - 1 + index) % 2 if muse else args.profile in FIXED_PROFILES and index % 2
        for row, effort, blocked in (reversed(matrix) if reverse else matrix):
            result = dict(provider=row["id"], model=row["model"], requested=effort, case=symbol,
                          cap=row["max_output_tokens"], timeout=row["timeout_seconds"], profile=args.profile)
            if args.output_cap:
                result["priorSignal"] = args.rerun_reason
            if blocked:
                status = blocked
            elif not args.live:
                status = "planned"
            elif stopped:
                status = stopped
            elif effort in rejected:
                status = "not-attempted:unsupported"
            elif row["id"] == ROUTER and remaining == 0:
                status = "free-budget"
            elif providers.session.calls >= args.max_calls:
                status = "call-limit"
            else:
                # Providers indexes routes by id. Select the exact cell for this
                # POST, retaining the same pacing, disable flags and quota ledger.
                providers.rows[row["id"]] = row
                status = attempt(providers, row, effort, result, cert)
                if row["id"] == ROUTER and remaining is not None and "seconds" in result:
                    remaining -= 1
            if muse:
                result["attempted"] = "seconds" in result
                if result.get("http") == 429:
                    stopped = "not-attempted:rate-limit"
                elif status == "unverified-free-response":
                    stopped = "not-attempted:free-unverified"
                elif status == "unsupported":
                    rejected.add(effort)
            result["status"] = status
            if signal := cap_signal(result):
                result["capSignal"] = signal
            results.append(result)
    return results


def summary(rows, profile, *, durable=False):
    lines = [f"### Public controls · {profile}",
             "Requested ≠ verified. No reported effort/token count = unknown. Checks are mechanical, not human review.",
             "A case passes only with both validated and control-pass. Discovery alone cannot validate the other three cases.",
             ("Project requests reserve quota before sending. No valuation reports or stock slots are written." if durable
              else "Free quota consumed by probes is not persisted; reserve separate headroom before another run."),
             "| Route | Case | Requested / reported | Cap / timeout s | Status | Finish | Seconds | Reasoning / visible tokens | Check | Cap signal |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    if profile == FIXED_COMPARISON:
        lines.insert(1, "A sealed final answer may fail validation. Include those errors in blind review; never score missing packets.")
    elif any(r["provider"] == "gemini-flash" for r in rows):
        lines.insert(1, "Legacy aggregate only: this run does not retain final answers for content comparison.")
    for row in rows:
        if row["case"] == "auth":
            lines.insert(1, f'OpenRouter auth: {row["status"]}; free tier: {row["freeTier"]}; reported free requests left: {row["freeRemaining"] if row["freeRemaining"] is not None else "unknown"}.')
            continue
        def value(field, item=row):
            return "—" if item.get(field) is None else item[field]
        lines.append(f'| {value("provider")} | {value("case")} | {value("requested")} / {value("reportedEffort")} '
                     f'| {value("cap")} / {value("timeout")} | {value("status")} | {value("finish")} | {value("seconds")} '
                     f'| {value("reasoningTokens")} / {value("visibleTokens")} | {value("quality")} | {value("capSignal")} |')
    return "\n".join(lines)


def main(argv=None):
    # Keep the historical configured comparison cells; daily tuning must not
    # change the control timeouts, token caps, or quota/retry accounting.
    rows = [dict(row, max_output_tokens=16000, timeout_seconds=180)
            if row["id"] in ("gemini-hydrogen", "gemini-flash") else row
            for row in pe.load_providers()] + [pe.openrouter_provider()]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["all"] + [r["id"] for r in rows], default="all")
    parser.add_argument("--effort", choices=("supported", "default", *EFFORTS), default="supported")
    parser.add_argument("--profile", choices=("common", "configured", "muse-free", FIXED_COMPARISON, *FIXED_PROFILES), default="common")
    parser.add_argument("--muse-setting", choices=MUSE_SETTINGS)
    parser.add_argument("--case-start", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--cases", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--max-calls", type=int, choices=range(1, 25), default=24)
    parser.add_argument("--output-cap", type=int, default=0, help="Matched one-case rerun only; 0 keeps profile defaults.")
    parser.add_argument("--rerun-reason", choices=("none", "length", "MAX_TOKENS", "near-zero-visible"),
                        default="none", help="Attest the cap signal of the same route, effort, case and profile.")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--auth-only", action="store_true")
    args = parser.parse_args(argv)
    if args.case_start + args.cases > 5 or args.auth_only and not (args.live and args.provider == ROUTER):
        parser.error("Select cases 1–4. Auth check requires --live --provider openrouter-free.")
    selected = [r for r in rows if args.provider in ("all", r["id"])]
    if args.profile == FIXED_COMPARISON:
        if (args.provider != ROUTER or args.muse_setting is not None
                or args.auth_only or args.effort != "supported" or args.output_cap
                or args.rerun_reason != "none" or args.cases > args.max_calls):
            parser.error("Expected one fixed sealed comparison without overrides.")
    elif args.profile == "muse-free":
        if (args.provider != ROUTER or len(selected) != 1 or selected[0]["model"] != "meta/muse-ember-1.1:free"
                or not args.muse_setting or args.auth_only or args.effort != "supported"
                or args.output_cap or args.rerun_reason != "none"):
            parser.error("Use the exact free route with a fixed comparison setting and no overrides.")
    elif args.muse_setting is not None:
        parser.error("The comparison setting is only for the pinned free profile.")
    elif args.profile in FIXED_PROFILES:
        selected = reviewed_routes(parser, args, selected)
    else:
        prepare_caps(parser, args, selected)
    try:
        with review_recipient(args) as cert:
            with requests.Session() if args.live else contextlib.nullcontext() as session:
                results = run(args, selected, os.environ, session, cert)
    except (pe.Invalid, requests.RequestException):
        raise SystemExit("Benchmark unavailable: check free opt-in, selected provider, budget and review certificate.") from None
    if cert is not None:
        # Separate bounded lines so a large multi-case report is not truncated.
        for row in results:
            if row["case"] == "auth":
                continue
            packet = {k: row[k] for k in ("case", "cap", "status")}
            if args.profile in ("muse-free", FIXED_COMPARISON):
                packet["requested"] = row["requested"]
            print(json.dumps(dict(packet, encryptedAnswer=row.pop("encryptedAnswer", None))))
    print(json.dumps(results, allow_nan=False))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(summary(results, args.profile) + "\n")
    if args.live and len(results) == 1 and results[0]["case"] == "auth" and results[0]["status"] != "authenticated":
        raise SystemExit("Auth check did not confirm this key.")


if __name__ == "__main__":
    main()
