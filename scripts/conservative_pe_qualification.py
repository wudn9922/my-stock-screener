"""Free-route policy only. Not a provider, dispatcher, report writer or production config.

Inputs must be independently verified, normalized snapshots. None of these attestations
can be inferred from a model name, a :free suffix, or missing API fields. The production
adapter must separately prove exact routing, billing exclusions and a private,
licensed, effort-specific AA crosswalk before calling these functions.
Synthetic demonstration: PYTHONPATH=. python tests/test_conservative_pe_qualification.py --demo
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

from scripts import benchmark_conservative_pe as bench
from scripts.conservative_pe_control_contract import CONTROL_PROMPT_VERSION

# https://openrouter.ai/docs/guides/overview/models#pricing-object
# Reject even a conditional override and require all relevant prices at BOTH
# levels. This may leave a real catalog empty; absence isn't evidence of zero.
CHARGES = frozenset(("prompt", "completion", "request", "internal_reasoning",
                     "input_cache_read", "input_cache_write"))
# https://openrouter.ai/docs/guides/routing/provider-selection
# Normalized proofs, NOT request parameters. A base provider slug and
# allow_fallbacks=false alone don't exclude variants or private endpoints.
PROOFS = frozenset(("immutable-version", "exact-endpoint-only", "no-private", "no-byok",
                    "no-fallback", "no-tools-or-addons", "hard-zero-limit", "require-parameters",
                    "json-object", "text-only", "reasoning-effort"))
CATALOG_TTL, RATING_TTL, HISTORY_TTL = 300, 86400, 7 * 86400
CAPS = (4096, 8192, 16384)
EFFORTS = tuple(level for level in bench.EFFORTS if level != "none")


@dataclass(frozen=True)
class Candidate:
    route: str
    model: str          # exact billable ID, not an alias/canonical name guess
    revision: str       # independent immutable identity
    endpoint: str       # exact provider variant
    effort: str
    cap: int
    timeout: int


@dataclass(frozen=True)
class Terms:
    """Immutable benchmark fingerprint, independent of snapshot refresh time."""
    model_prices: tuple[tuple[str, str], ...]
    endpoint_prices: tuple[tuple[str, str], ...]
    proofs: frozenset[str]
    efforts: tuple[str, ...]
    context: int
    max_output: int


@dataclass(frozen=True)
class Listing:
    model: str
    revision: str
    endpoint: str
    terms: Terms
    expires: int  # UTC Unix seconds, earliest end of offer or endpoint validity


@dataclass(frozen=True)
class Rating:
    """Private, reviewed crosswalk. No provider alias, model family or effort inference."""
    model: str
    revision: str
    effort: str
    evaluation_id: str
    index_version: str
    measured: int
    index: float = field(repr=False)
    finance: float | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Snapshot:
    observed: int
    listings: tuple[Listing, ...]
    ratings: tuple[Rating, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Receipt:
    candidate: Candidate
    terms: Terms
    trial: str
    case: str
    at: int
    outcome: str
    elapsed_ms: int
    prompt_version: int = CONTROL_PROMPT_VERSION


def zero(value):
    # Parse source numbers as Decimal, not floats (a tiny charge can underflow).
    if type(value) is str and not re.fullmatch(r"0(?:\.0+)?(?:[Ee][+-]?[0-9]+)?", value):
        return False
    if type(value) not in (Decimal, str, int):
        return False
    try:
        return Decimal(value).is_zero()
    except InvalidOperation:
        return False


def free(prices):
    try:
        return (type(prices) is tuple and len(prices) == len(CHARGES)
                and dict(prices).keys() == CHARGES and all(zero(price) for _, price in prices))
    except (ValueError, TypeError):
        return False


def current(now, stamp, ttl):
    return type(stamp) is int and type(now) is int and 0 <= stamp <= now < stamp + ttl


def listing_for(candidate, snapshot, now):
    c = candidate
    if not (current(now, snapshot.observed, CATALOG_TTL)
            and c.route == bench.ROUTER and isinstance(c.model, str) and isinstance(c.endpoint, str)
            and re.fullmatch(r"(?!openrouter/)[a-z0-9-]+/[a-z0-9][a-z0-9._-]*:free", c.model)
            and not re.search(r"(?:/|[-.])(?:auto|latest|default):free$", c.model)
            and re.fullmatch(r"[a-z0-9.-]+/[a-z0-9._-]+", c.endpoint)
            and isinstance(c.revision, str) and c.revision.strip() and c.effort in EFFORTS and type(c.cap) is int and c.cap in CAPS
            and type(c.timeout) is int and 10 <= c.timeout <= 180):
        return None
    matches = [x for x in snapshot.listings if (x.model, x.endpoint) == (c.model, c.endpoint)]
    if len(matches) != 1:
        return None
    item = matches[0]
    t = item.terms
    if (item.revision == c.revision and type(item.expires) is int and now + c.timeout < item.expires
            and now + c.timeout < snapshot.observed + CATALOG_TTL
            and free(t.model_prices) and free(t.endpoint_prices) and t.proofs == PROOFS
            and type(t.efforts) is tuple and c.effort in t.efforts and type(t.max_output) is int and t.max_output >= c.cap
            and type(t.context) is int and t.context >= c.cap + bench.pe.MAX_PROMPT_BYTES + bench.pe.CHAT_OVERHEAD_TOKENS):
        return item
    return None


def routing_constraints(candidate, snapshot, now):
    """Only a policy preview, never permission to call. No model/request body or secrets."""
    if not listing_for(candidate, snapshot, now):
        return None
    return {"only": [candidate.endpoint], "allow_fallbacks": False, "require_parameters": True,
            "max_price": {"prompt": 0, "completion": 0, "request": 0}}


def rating_for(c, snapshot, now, version):
    matches = [x for x in snapshot.ratings if (x.model, x.revision, x.effort) == (c.model, c.revision, c.effort)]
    if len(matches) != 1:
        return None
    r = matches[0]
    if (not isinstance(version, str) or not version or r.index_version != version or not r.evaluation_id
            or sum(x.evaluation_id == r.evaluation_id for x in snapshot.ratings) != 1
            or not current(now, r.measured, RATING_TTL)
            or any(type(s) not in (int, float) or not 0 <= s <= 100
                   for s in ([r.index] if r.finance is None else [r.index, r.finance]))):
        return None
    return r


@dataclass(frozen=True)
class Holdout:
    """Independently specified evidence and expected answer, not a provider's self-rating."""
    news: list
    segments: dict
    expected_ratio: float | None

    def identity(self):
        # Replaying the same evidence with a different trial ID isn't a new case.
        payload = json.dumps([self.news, self.segments], sort_keys=True, allow_nan=False)
        return "holdout:" + sha256(payload.encode()).hexdigest()


def score(case, raw):
    if isinstance(case, Holdout):
        # Holdout receipts from this historical comparison are replayed under
        # the same frozen contract as its four public controls.
        from scripts.conservative_pe_control_contract import validate_control_answer
        validated = validate_control_answer(bench.pe, raw, case.news, case.segments)
        ratio = json.loads(raw)["affectedEarningsRatio"]
        if ratio != validated["affectedEarningsRatio"]:
            return "unsupported-ratio"
        if case.expected_ratio is None:
            return "control-pass" if ratio is None else "unsupported-ratio"
        if ratio is None or not abs(ratio - case.expected_ratio) <= .0001:
            return "net-basis-miss"
        return "control-pass"
    if case not in bench.CASES:
        return "unknown-control"
    _, news, segments = bench.sample(case)
    return bench.checks(raw, news, segments, case)


def replay(c, terms, trial, case, at, elapsed_ms, *, observed, cost=None, raw=None):
    """Reduce a simulated answer to a receipt without retaining the answer."""
    if not zero(cost):
        outcome = "unproven-cost"
    elif observed != c:
        outcome = "wrong-profile"
    elif type(elapsed_ms) is not int or elapsed_ms <= 0:
        outcome = "invalid-timing"
    elif elapsed_ms > c.timeout * 1000 and raw is None:
        outcome = "timeout"
    else:
        try:
            outcome = score(case, raw)
            if outcome == "control-pass" and elapsed_ms > c.timeout * 1000:
                outcome = "timeout"
        except (bench.pe.ProviderInvalid, RecursionError, UnicodeError):
            outcome = "invalid-answer"
    if isinstance(case, Holdout):
        case = case.identity()
    return Receipt(c, terms, trial, case, at, outcome, elapsed_ms)


def eligibility(c, snapshot, history, now, version, *, minimum=20):
    """Return a reason, not AA measurements. Repeated controls test repeatability only."""
    if type(minimum) is not int or minimum < 20:
        raise ValueError("at least 20 attempts required")
    item = listing_for(c, snapshot, now)
    if not item:
        return "catalog-blocked"
    rating = rating_for(c, snapshot, now, version)
    if not rating:
        return "rating-unknown"
    if rating.index < 16:
        return "below-threshold"
    attempts = [r for r in history if r.candidate == c and current(now, r.at, HISTORY_TTL)]
    if any(r.outcome == "unproven-cost" for r in attempts):
        return "cost-blocked"
    matched = [r for r in attempts if r.terms == item.terms
               and r.prompt_version == CONTROL_PROMPT_VERSION]
    seen, cases = set(), set()
    passed = []
    for r in matched:
        if (not r.trial or r.trial in seen or r.case in cases
                or not (r.case in bench.CASES or re.fullmatch(r"holdout:[0-9a-f]{64}", r.case))
                or type(r.elapsed_ms) is not int or r.elapsed_ms <= 0
                or r.outcome not in ("control-pass", "timeout", "http-429")):
            return "unsafe-receipt"
        seen.add(r.trial)
        cases.add(r.case)
        if r.outcome == "control-pass" and r.elapsed_ms <= c.timeout * 1000:
            passed.append(r.case)
    if len(cases) < minimum or not set(bench.CASES).issubset(passed):
        return "insufficient-controls"
    return "offline-qualified" if len(passed) * 10 >= len(seen) * 9 else "unstable"


def shortlist(candidates, snapshot, history, now, version, *, minimum=20):
    def trials(c):
        terms = listing_for(c, snapshot, now).terms
        return [r for r in history if r.candidate == c and r.terms == terms
                and r.prompt_version == CONTROL_PROMPT_VERSION and current(now, r.at, HISTORY_TTL)]

    def rank(c):
        rating = rating_for(c, snapshot, now, version)
        timings = [r.elapsed_ms for r in trials(c) if r.outcome == "control-pass" and r.elapsed_ms <= c.timeout * 1000]
        return (rating.index >= 25, rating.finance if rating.finance is not None else -1,
                EFFORTS.index(c.effort), rating.index, max(timings) <= 60_000, -c.cap, -c.timeout)

    qualified = [c for c in dict.fromkeys(candidates)
                 if eligibility(c, snapshot, history, now, version, minimum=minimum) == "offline-qualified"]
    # Compare only complete, matched cohorts, not cherry-picked sets.
    cohorts = {frozenset(r.case for r in trials(c)) for c in qualified}
    return tuple(sorted(qualified, key=rank, reverse=True)) if len(cohorts) == 1 else ()


@dataclass(frozen=True)
class EndpointThrottle:
    """Only used with trusted proof that the 429 is local to an endpoint, not the account."""
    primary: str
    backup: str
    independent_remaining: int
    backup_reply: dict = field(repr=False)


def simulate(candidates, initial, refreshed, history, now, version, *, remaining, reply, minimum=20):
    """Dry run only: at most ONE local substitution before a simulated request.
    No retry on an unscoped 429, uncertain charge, or failed control. No report argument or write path.
    """
    if type(remaining) is not int or remaining < 1:
        return None, "quota-unavailable"
    plan = shortlist(candidates, initial, history, now, version, minimum=minimum)
    throttled = None
    for c in plan[:2]:
        if eligibility(c, refreshed, history, now, version, minimum=minimum) != "offline-qualified":
            continue
        before = listing_for(c, initial, now)
        after = listing_for(c, refreshed, now)
        if before.terms != after.terms or refreshed.observed < initial.observed:
            continue
        if isinstance(reply, EndpointThrottle):
            if (throttled or c != plan[0] or c.endpoint != reply.primary
                    or len(plan) < 2 or reply.backup != plan[1].endpoint or reply.primary == reply.backup
                    or remaining < 2 or type(reply.independent_remaining) is not int or reply.independent_remaining < 1):
                return c, "http-429"
            throttled, reply = c, reply.backup_reply
            continue
        if reply == "http-429":
            return c, "http-429"
        receipt = replay(c, after.terms, "simulation", at=now, **reply)
        return c, receipt.outcome
    return (throttled, "http-429") if throttled else (None, "deferred")
