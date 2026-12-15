"""Paired public controls. Offline unless the owner confirms the dedicated unbilled project.

Optional comparison observation (UTC): YYYY-MM-DDTHH:MMZ MODEL EFFORT used/rpd 0/rpm 0/tpm PT=n UTC=m EXTRA=k
PT is the current Pacific window's gross attempts, UTC the provider's daily
count. Both come from the restored budget. EXTRA is independently verified
unrecorded requests in the same Pacific day (including failed attempts). Only the owner can attest to the
same dedicated key/project, Free Tier and billing disabled. With no observation,
Google determines quota availability; the local ledger records requests instead.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
import re
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import requests

from scripts import benchmark_conservative_pe as bench
from scripts import build_conservative_pe as pe
from scripts import conservative_pe_project as project

PRESETS = {
    **{"flash-" + level: ("gemini-flash", "gemini-3.8-flash", level, 18) for level in ("low", "medium", "high")},
    "hydrogen-high": ("gemini-hydrogen", "gemini-4-hydrogen", "high", 18),
    "direct-high": (project.ID, project.MODEL, "high", 20),
}
ALL_CONTROLS = "all-gemini"
CONTROL_ORDER = ("flash-low", "direct-high", "hydrogen-high", "flash-medium", "flash-high")
CAPS = (8000, 16000)
TIMEOUT = 180
LONG_TIMEOUT = 300
LONG_RUN_SECONDS = 70 * 60
URL = "https://generativelanguage.googleapis.com/v1beta"
SECRET = "GEMINI_API_KEY"
def comparison_timeout(env):
    value = env.get("CONTROL_TIMEOUT", "") or str(TIMEOUT)
    if value not in (str(TIMEOUT), str(LONG_TIMEOUT)):
        raise pe.Invalid("Unsupported comparison timeout")
    if value == str(LONG_TIMEOUT) and (env.get("CONTROL") == ALL_CONTROLS or env.get("PROJECT_OBSERVATION")):
        raise pe.Invalid("Use the longer timeout with one preset and no usage observation")
    return int(value)


def plan(control, selected, timeout=TIMEOUT):
    if timeout not in (TIMEOUT, LONG_TIMEOUT):
        raise pe.Invalid("Unsupported comparison timeout")
    if control not in PRESETS or not re.fullmatch(r"[1-4](?:,[1-4]){0,3}", selected):
        raise pe.Invalid("Select a fixed profile and case list")
    indices = [int(x) - 1 for x in selected.split(",")]
    if len(indices) != len(set(indices)):
        raise pe.Invalid("Repeated control")
    provider, model, effort, _ = PRESETS[control]
    # Counterbalance without changing the order on a partial resumption.
    return [dict(provider=provider, model=model, requested=effort, case=bench.CASES[i],
                 cap=cap, timeout=timeout, profile=bench.FIXED_COMPARISON, status="planned",
                 cell=f"{model}:{effort}:{cap}:{timeout}:{bench.CASES[i]}")
            for i in indices for cap in (CAPS[::-1] if i % 2 else CAPS)]


@dataclass(frozen=True)
class Window:
    row: dict
    start: datetime
    expiry: datetime
    binding: bytes = field(repr=False)
    pacific: int
    utc: int

    def valid(self, state, current, sent, seconds):
        usage = pe.provider_usage(state, self.row, current)
        return (self.start <= current and current + timedelta(seconds=seconds) < self.expiry
                and state["day"] == current.date().isoformat()
                and usage["used"] == usage.get("attempts", usage["used"]) == self.pacific + sent
                and state["providers"].get(self.row["id"], 0) == self.utc + sent)


def owner_grant(env, state, stamp, cells):
    owner = "wudn9922"
    actor = env.get("GITHUB_ACTOR_ID", "")
    if (not all(env.get(k) == "1" for k in ("PROJECT_CONFIRMED", "CONSERVATIVE_PE_AI_ENABLED",
                                            "CONSERVATIVE_PE_AI_FREE_TIER", "GENERATED_BRANCH_MODE", "GITHUB_RUN_ATTEMPT"))
            or not env.get(SECRET, "").strip() or not pe.analysis_limit(env)
            or env.get("PROJECT_DELIVERY") != "0" or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY") != owner + "/my-stock-screener"
            or env.get("GITHUB_WORKFLOW_REF") != owner + "/my-stock-screener/.github/workflows/conservative-pe-ai.yml@refs/heads/main"
            or any(env.get(k) != owner for k in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR", "GITHUB_REPOSITORY_OWNER"))
            or not re.fullmatch(r"[1-9][0-9]*", actor) or env.get("GITHUB_REPOSITORY_OWNER_ID") != actor):
        raise pe.Invalid("Not an owner-confirmed window")
    provider, model, effort, ceiling = PRESETS[env["CONTROL"]]
    if provider != project.ID:
        configured = next((r for r in pe.load_providers() if r["id"] == provider), {})
        if (configured.get("model") != model or configured.get("secret") != SECRET
                or configured.get("base_url") != URL or configured.get("counts_failed_requests") is not True):
            raise pe.Invalid("Configuration changed")
        ceiling = min(ceiling, configured["daily_limit"])
    timeout = comparison_timeout(env)
    row = dict(id=provider, type="gemini", model=model, base_url=URL, secret=SECRET,
               daily_limit=ceiling, counts_failed_requests=True, min_interval_seconds=60,
               timeout_seconds=timeout, thinking_level=effort.upper(), max_output_tokens=max(CAPS))
    usage = pe.provider_usage(state, row, stamp)
    observation = env.get("PROJECT_OBSERVATION", "")
    if not observation:
        # Limit this dispatch to the planned cells, not an estimate of Google's
        # remaining allowance. Production keeps its own stricter daily policy.
        pt = usage.get("attempts", usage["used"])
        utc = state["providers"].get(provider, 0)
        row["daily_limit"] = max(pt, utc) + cells
        seen, used = stamp, pt
    else:
        match = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z) " + re.escape(model)
                             + " " + effort.upper() + r" ([0-9]{1,3})/([1-9][0-9]{0,3}) 0/([1-9][0-9]{0,3}) "
                             r"0/([1-9][0-9]{0,8}) PT=([0-9]{1,3}) UTC=([0-9]{1,3}) EXTRA=([0-9]{1,3})", observation)
        if not match:
            raise pe.Invalid("Invalid optional usage observation")
        seen = datetime.strptime(match[1], "%Y-%m-%dT%H:%MZ").replace(tzinfo=pe.UTC)
        used, rpd, rpm, tpm, pt, utc, extra = map(int, match.groups()[1:])
        if (not seen <= stamp < seen + timedelta(minutes=30) or used != pt + extra or used > rpd
                or tpm < max(CAPS) + pe.MAX_PROMPT_BYTES + pe.CHAT_OVERHEAD_TOKENS
                or (provider == project.ID and ((rpd, rpm, tpm) != (20, 5, 250000) or used != pt or used != utc))):
            raise pe.Invalid("Stale or inconsistent window")
        row["daily_limit"] = min(ceiling, rpd)
    if (pt != usage["used"] or pt != usage.get("attempts", pt) or utc != state["providers"].get(provider, 0)):
        raise pe.Invalid("Ledger changed since attestation")
    # Legacy probes were not persisted. Debit confirmed additional usage
    # conservatively to both windows, never return attempts or infer tokens.
    delta = used - pt
    if delta:
        state["windows"][pe.quota_key(row)] = dict(usage, used=used, attempts=used)
        state["providers"][provider] = utc + delta

    def midnight(tz):
        return (seen.astimezone(tz) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    lifetime = timedelta(minutes=75 if timeout == LONG_TIMEOUT else 60)
    expires = min(seen + lifetime, *(midnight(tz) for tz in (pe.PACIFIC, pe.UTC, ZoneInfo("Asia/Taipei"))))
    return Window(row, seen, expires, sha256(env[SECRET].encode()).digest(), used, utc + delta)


class ReservedMeter(bench.Meter):
    """Require a *successful* producer-ledger publication before every HTTP request."""
    def __init__(self, session, grant, state):
        super().__init__(session)
        self.grant, self.state, self.reserved = grant, state, 0

    def reserve(self, state):
        if (state is not self.state or self.reserved != self.calls
                or not self.grant.valid(state, pe.now(), self.calls + 1,
                                        self.grant.row["timeout_seconds"] + pe.REQUEST_CLEANUP_SECONDS)):
            raise pe.StopRun()
        pe.publish_budget(state)
        self.reserved += 1

    def post(self, url, **kwargs):
        row = self.grant.row
        token = kwargs["headers"]["x-goog-api-key"]
        if (self.reserved != self.calls + 1 or self.row != dict(row, max_output_tokens=self.result["cap"])
                or url != URL + "/models/" + row["model"] + ":generateContent"
                or sha256(token.encode()).digest() != self.grant.binding or kwargs["timeout"] != row["timeout_seconds"]
                or kwargs["allow_redirects"] is not False or self.result["cap"] not in CAPS
                or kwargs["json"]["generationConfig"] != dict(
                    responseMimeType="application/json", maxOutputTokens=self.result["cap"],
                    thinkingConfig=dict(thinkingLevel=row["thinking_level"], includeThoughts=False))
                or not self.grant.valid(self.state, pe.now(), self.reserved, row["timeout_seconds"] + pe.REQUEST_CLEANUP_SECONDS)):
            raise pe.StopRun()
        return super().post(url, **kwargs)


def run(env, results, cert, session):
    timeout = comparison_timeout(env)
    if not cert or not pe.BUDGET.is_file() or results != plan(env["CONTROL"], env["CASES"], timeout):
        raise pe.Invalid("Missing certificate or restored budget")
    stamp = pe.now()
    state = pe.budget_state(pe.BUDGET, stamp)
    grant = owner_grant(env, state, stamp, len(results))
    meter = ReservedMeter(session, grant, state)
    timing = {"deadline": time.monotonic() + LONG_RUN_SECONDS} if timeout == LONG_TIMEOUT else {}
    p = pe.Providers(meter, {SECRET: env[SECRET]}, config=[grant.row], state=state, current=pe.now,
                     publish=meter.reserve, **timing)
    # Include per-request pacing, a durable reservation, and cleanup for BOTH cells.
    pair_seconds = 2 * (timeout + 60 + 90 + pe.REQUEST_CLEANUP_SECONDS)
    key = grant.row["id"]
    p.next[key] = p.clock() + 60
    stopped = None
    for index, result in enumerate(results):
        if not stopped and index % 2 == 0:
            if max(grant.pacific, grant.utc) + meter.calls + 2 > grant.row["daily_limit"]:
                stopped = "insufficient-pair-quota"
            elif (p.deadline - p.clock() <= pair_seconds
                  or not grant.valid(state, pe.now(), meter.calls, pair_seconds)):
                stopped = "insufficient-pair-time"
        if stopped:
            result.update(status=stopped, attempted=False)
            continue
        row = dict(grant.row, max_output_tokens=result["cap"])
        p.rows[key] = row
        status = bench.attempt(p, row, result["requested"], result, cert)
        packet = result.pop("encryptedAnswer", None)
        if status == "validated" and not packet:
            status = "capture-failed"
        result["status"] = status
        result["attempted"] = "seconds" in result
        print(json.dumps(dict(cell=result["cell"], status=status, encryptedAnswer=packet)), flush=True)
        if (not env.get("PROJECT_OBSERVATION")
                and (status in ("http-503", "timeout", "connection", "invalid-json") or status.startswith("incomplete:"))):
            # One failing cell is evidence, not a reason to suppress the next.
            # Retain the normal per-request pacing, but not the production
            # circuit breaker for this bounded comparison. Never retry this cell.
            p.cooling.pop(key, None)
            p.transient_streak.pop(key, None)
            p.last_failed_symbol.pop(key, None)
            continue
        if status != "validated" and not status.startswith("validation:"):
            stopped = "not-attempted:" + status
    return stopped


def compare(env, groups, cert, session):
    blocked = {}
    halted = None
    for control, rows in groups:
        provider = PRESETS[control][0]
        skip = halted or blocked.get(provider)
        if skip:
            for row in rows:
                row.update(status=skip, attempted=False)
            continue
        stop = run(dict(env, CONTROL=control), rows, cert, session)
        if stop == "not-attempted:http-429":
            blocked[provider] = stop
        if stop in ("not-attempted:http-401", "not-attempted:http-403"):
            halted = stop  # All groups use the same key.


def main():
    env = os.environ
    control, cases = env.get("CONTROL"), env.get("CASES", "")
    if control == ALL_CONTROLS and env.get("PROJECT_OBSERVATION"):
        raise pe.Invalid("Use the dedicated unbilled project confirmation without a single-model observation")
    timeout = comparison_timeout(env)
    groups = [(name, plan(name, cases, timeout))
              for name in (CONTROL_ORDER if control == ALL_CONTROLS else (control,))]
    results = [row for _, rows in groups for row in rows]
    live = env.get("PROJECT_CONFIRMED") == "1"
    args = SimpleNamespace(live=live, profile=bench.FIXED_COMPARISON, provider=results[0]["provider"])
    if live:
        with bench.review_recipient(args) as cert, requests.Session() as session:
            compare(env, groups, cert, session)
    elif env.get("PROJECT_OBSERVATION") or env.get("REVIEW_CERTIFICATE"):
        raise pe.Invalid("Unexpected evidence for offline plan")
    print(json.dumps(results, allow_nan=False))
    pe.summary(env, bench.summary(results, bench.FIXED_COMPARISON, durable=True))
    if live and not all(row["status"] == "validated" for row in results):
        print("::warning::Incomplete comparison. Only pairs with two sealed validated answers can be compared.")


if __name__ == "__main__":
    try:
        main()
    except (pe.Invalid, ValueError, OSError, requests.RequestException):
        raise SystemExit("Comparison unavailable. Check owner, quota, cases, certificate and budget.") from None
