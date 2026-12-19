"""Reviewed private evidence + current public terms + current account limits.

CONSERVATIVE_PE_FREE_REVIEW is a reviewer-maintained, key-bound Actions secret,
not input from a dispatch, an answer, a report or the public catalog. It contains
normalized decisions and trial receipts, not the underlying licensed feed. No
learning/benchmarking in production. See test_conservative_pe_pool for the format.
"""
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import TYPE_CHECKING

import requests

from scripts import conservative_pe_catalog as catalog
from scripts import conservative_pe_qualification as q

if TYPE_CHECKING:
    from scripts.conservative_pe_project import Grant

ROUTER = q.bench.ROUTER
BASE = "https://openrouter.ai/api/v1"
MAX_DAILY = 50  # Shared across models, attempts, evidence repairs and both daily sweeps.
BAD_DATA = (catalog.Unavailable, requests.RequestException, ValueError, KeyError,
            TypeError, AttributeError, IndexError, OverflowError, InvalidOperation, RecursionError)


def parse(raw):
    if len(raw) > catalog.LIMIT:
        raise ValueError
    return json.loads(raw, parse_float=Decimal, parse_constant=catalog.invalid,
                      object_pairs_hook=catalog.unique)


def account(session, key, now):
    # https://openrouter.ai/openapi.json: GET /key, FreeModelDailyRequests.
    # Not a dollar guard: e.g. BYOK may be exempt from the request counter.
    response = session.get(BASE + "/key", headers={"Authorization": "Bearer " + key},
                           timeout=8, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError
    info = parse(response.content)["data"]
    quota = info["free_model_daily_requests"]
    limit, used, remaining = (quota[k] for k in ("limit", "used", "remaining"))
    if (info["is_free_tier"] is not True or info["is_management_key"] is not False
            or info["include_byok_in_limit"] is not True
            or not all(q.zero(info[k]) for k in ("limit", "limit_remaining", "byok_usage_daily"))
            or not all(type(n) is int and n >= 0 for n in (limit, used, remaining))
            or used + remaining != limit or not remaining):
        raise ValueError
    expiry = catalog.deprecation({"expiration_date": info["expires_at"]})
    return remaining, min(expiry if expiry is not None else now + 86400, (now // 86400 + 1) * 86400)


def reviewed_rating(item):
    rating = q.Rating(**item)
    if not all(isinstance(value, str) and value.strip() for value in
               (rating.model, rating.revision, rating.effort, rating.evaluation_id, rating.index_version)):
        raise ValueError
    return rating


def standard_scores(review, rows, now):
    # No guessing a provider default or borrowing a different effort's score.
    values = review["standard"]
    ratings = tuple(reviewed_rating(x["rating"]) for x in values)
    snapshot = q.Snapshot(now, (), ratings)
    scores = {}
    for item, rating in zip(values, ratings, strict=True):
        row = rows.get(item["provider"])
        if not row:
            continue
        effort = row.get("reasoning_effort") or row.get("thinking_level", "").lower()
        if (item["immutable"] is True and row["model"] == rating.model == rating.revision
                and effort in q.EFFORTS and effort == rating.effort
                and q.rating_for(rating, snapshot, now, review["indexVersion"])):
            scores[row["id"]] = rating
    return scores


@dataclass(frozen=True)
class Profile:
    candidate: q.Candidate
    binding: catalog.Binding
    terms: q.Terms
    rating: q.Rating
    history: tuple = field(repr=False)


def reviewed_profile(row, now, expires):
    """The review binds a complete cohort to ONE profile, fee schedule and prompt."""
    c = q.Candidate(**row["candidate"])
    rating = reviewed_rating(row["rating"])
    terms = row["terms"]
    proofs = frozenset(terms["proofs"])
    if (not catalog.valid_id(c.model) or not isinstance(c.revision, str)
            or not isinstance(c.endpoint, str) or not isinstance(c.effort, str)
            or (rating.model, rating.revision, rating.effort) != (c.model, c.revision, c.effort)
            or type(row["expires"]) is not int or proofs != q.PROOFS
            or catalog.prices(terms["model"]) or catalog.prices(terms["endpoint"])
            or type(terms["maxPrompt"]) is not int
            or terms["maxPrompt"] < q.bench.pe.MAX_PROMPT_BYTES + q.bench.pe.CHAT_OVERHEAD_TOKENS
            or type(row["promptVersion"]) is not int or row["promptVersion"] != q.CONTROL_PROMPT_VERSION):
        raise ValueError
    zero = tuple((k, "0") for k in sorted(q.CHARGES))
    expected = q.Terms(zero, zero, proofs, tuple(terms["efforts"]), terms["context"], terms["maxOutput"])
    binding = catalog.Binding(c.model, c.revision, c.endpoint, expected.context, expected.max_output,
                              terms["maxPrompt"], now, min(expires, row["expires"]), proofs)
    trials = []
    for r in row["trials"]:
        if (not isinstance(r["trial"], str) or not isinstance(r["case"], str)
                or not q.zero(r["cost"]) or not r["observedProfileVerified"] is True):
            raise ValueError
        trials.append(q.Receipt(c, expected, r["trial"], r["case"], r["at"], r["outcome"],
                                r["elapsedMs"], row["promptVersion"]))
    return Profile(c, binding, expected, rating, tuple(trials))


def confirmed_listing(profile, model, detail, observed, now):
    b, c = profile.binding, profile.candidate
    # The reviewed contract cannot be extended. Only the public observation is
    # refreshed here, by comparing BOTH live sheets against that contract.
    if observed < b.observed or now >= b.expires:
        return None
    result = catalog.diagnose(model, detail, observed, now, binding=replace(b, observed=observed))
    for route in result["endpoints"]:
        if (route["pricing"] == "qualified-price" and route["tag"] == c.endpoint
                and route["responseFormat"] and route["reasoningParameter"] and route["maxTokens"]
                and tuple(route["endpointEfforts"]) == profile.terms.efforts
                and c.effort in result["modelEfforts"]):
            raw = next(r for r in detail["endpoints"] if r.get("tag") == c.endpoint)
            if ("reasoning" not in raw["supported_parameters"]
                    or any(r.get("is_byok", False) is not False or r.get("is_private", False) is not False
                           for r in (model, raw))):
                return None
            return q.Listing(c.model, c.revision, c.endpoint, profile.terms,
                             min(b.expires, result["metadataValidUntil"], route["deprecationAt"] or b.expires))
    return None


@dataclass
class Pool:
    """All exposed statuses are fixed labels. No review, account or raw scores in logs."""
    status: str
    scores: dict = field(default_factory=dict, repr=False)
    profile: Profile | None = field(default=None, repr=False)
    remaining: int = 0
    constraints: dict | None = None
    ratings: tuple = field(default=(), repr=False)
    expires: int = 0
    project: "Grant | None" = field(default=None, repr=False)
    report_policy: int | None = None

    def include_project(self, grant):
        if not grant:
            return
        # Never mix index vintages or resolve conflicting assessments by
        # picking the higher score. Independent capacities stay independent.
        if self.scores and grant.scores:
            if (len({r.index_version for r in (*self.scores.values(), *grant.scores.values())}) != 1
                    or any(self.scores[k] != grant.scores[k] for k in self.scores.keys() & grant.scores.keys())):
                return
        self.project = grant

    def score(self, key, now):
        if self.project and now < self.project.expires and key in self.project.scores:
            r = self.project.scores[key]
            if q.current(now, r.measured, q.RATING_TTL):
                return r
        r = self.scores.get(key)
        if r and now < self.expires and q.current(now, r.measured, q.RATING_TTL):
            return r
        return None

    def improves(self, old, now, key):
        """No inference from old model names, alias families or mutable defaults."""
        target = self.score(key, now)
        if not target:
            return False
        if old.get("provider") == ROUTER:
            ratings = self.ratings
        else:
            ratings = (self.score(old.get("provider"), now),)
        identity = (old.get("model"), old.get("modelRevision"), old.get("modelEffort"))
        return any(r and (r.model, r.revision, r.effort) == identity
                   and q.current(now, r.measured, q.RATING_TTL) and target.index_version == r.index_version
                   and target.index > r.index for r in ratings)

    def row(self):
        c = self.profile.candidate
        return dict(id=ROUTER, type="openai-compatible", secret="OPENROUTER_API_KEY",
                    base_url=BASE, model=c.model, max_output_tokens=c.cap, timeout_seconds=c.timeout,
                    daily_limit=MAX_DAILY, min_interval_seconds=4, counts_failed_requests=True,
                    reasoning_effort=c.effort)

    def authorize(self, session, env, row, current):
        # Re-read both catalog levels AND account after pacing + durable reservation,
        # even for an evidence repair. Never POST against a stale initial choice.
        fresh = select_pool(session, env, {}, current, pin=self.profile.candidate, report_policy=self.report_policy)
        self.remaining = min(self.remaining, fresh.remaining)
        if not self.remaining or fresh.profile != self.profile or row != self.row():
            self.status = "recheck-blocked"
            self.remaining = 0
            return None
        self.remaining -= 1
        return fresh.constraints


def select_pool(session, env, rows, current, *, pin=None, report_policy=None):
    if env.get("CONSERVATIVE_PE_OPENROUTER_ENABLED") != "1":
        return Pool("disabled")
    key = env.get("OPENROUTER_API_KEY", "")
    evidence = env.get("CONSERVATIVE_PE_FREE_REVIEW", "")
    if not key.strip() or not evidence:
        return Pool("review-missing")
    try:
        now = int(current().timestamp())
        review = json.loads(evidence, parse_constant=catalog.invalid, object_pairs_hook=catalog.unique)
        if (type(review["version"]) is not int or review["version"] != 1 or review["keySha256"] != sha256(key.encode()).hexdigest()
                or not q.current(now, review["reviewedAt"], q.RATING_TTL)
                or type(review["expires"]) is not int or review["expires"] <= now
                or not isinstance(review["indexVersion"], str) or not review["indexVersion"].strip()
                or not isinstance(review["profiles"], list) or len(review["profiles"]) > catalog.SAMPLES):
            return Pool("review-invalid")
        scores = standard_scores(review, rows, now)
        expires = min(review["expires"], review["reviewedAt"] + q.RATING_TTL)
        # Current dynamic-provider receipts describe the frozen v3 quality
        # cohort. They can still be replayed as controls, but may not admit
        # the changed report prompt. Keep separately sourced standard AA scores.
        if report_policy is not None and report_policy != q.CONTROL_PROMPT_VERSION:
            return Pool("report-policy-unreviewed", scores, expires=expires)
        profiles = [reviewed_profile(r, review["reviewedAt"], expires) for r in review["profiles"]]
        if len({p.candidate for p in profiles}) != len(profiles):
            return Pool("review-invalid")
        if not profiles:
            return Pool("no-candidates", scores, expires=expires)
        observed, models = catalog.read_catalog()
        listings, details = {}, {}
        for p in profiles:
            c = p.candidate
            matches = [m for m in models if m["id"] == c.model]
            if len(matches) != 1 or catalog.prices(matches[0].get("pricing")):
                continue
            if c.model not in details:
                details[c.model] = catalog.get_data(f"{catalog.BASE}/{c.model}/endpoints")
            item = confirmed_listing(p, matches[0], details[c.model], observed, int(current().timestamp()))
            if item:
                if listings.setdefault((c.model, c.endpoint), item) != item:
                    return Pool("review-invalid")
        ratings = tuple(dict.fromkeys(p.rating for p in profiles))
        snapshot = q.Snapshot(observed, tuple(listings.values()), ratings)
        version = review["indexVersion"]
        history = tuple(r for p in profiles for r in p.history)
        def rank():
            stamp = int(current().timestamp())
            plan = q.shortlist([p.candidate for p in profiles], snapshot, history, stamp, version)
            return sorted(plan, key=lambda c: -q.rating_for(c, snapshot, stamp, version).index)
        if not rank():
            return Pool("unqualified", scores, expires=expires)
        remaining, expiry = account(session, key, now)
        for c in rank():
            stamp = int(current().timestamp())
            p = next(p for p in profiles if p.candidate == c)
            constraints = q.routing_constraints(c, snapshot, stamp)
            if (constraints and stamp + c.timeout < min(expiry, observed + q.CATALOG_TTL,
                                                        p.rating.measured + q.RATING_TTL)):
                if pin and c != pin:
                    return Pool("selection-changed")
                checked = tuple(r for r in ratings if q.rating_for(r, snapshot, stamp, version))
                return Pool("qualified", {**scores, ROUTER: p.rating}, p, remaining,
                            constraints, checked, expires, report_policy=report_policy)
        return Pool("expired", scores, expires=expires)
    except BAD_DATA:
        return Pool("unavailable")


def verified_response(response, profile):
    # https://openrouter.ai/openapi.json: opt-in OpenRouterMetadata. The selected
    # provider must identify the exact reviewed leaf, not a display name or alias.
    try:
        c = profile.candidate
        data = parse(response.content)
        meta = data["openrouter_metadata"]
        usage = data["usage"]
        endpoints = meta["endpoints"]
        selected = endpoints["available"]
        if (data["model"] != c.model or data["provider"] != c.endpoint
                or usage["is_byok"] is not False or not q.zero(usage["cost"])
                or any(not q.zero(value) for value in usage.get("cost_details", {}).values())
                or meta["requested"] != c.model or meta["strategy"] != "direct"
                or meta["is_byok"] is not False or type(meta["attempt"]) is not int or meta["attempt"] != 1
                or type(endpoints["total"]) is not int or endpoints["total"] != 1 or len(selected) != 1 or selected[0]["selected"] is not True
                or selected[0]["provider"] != c.endpoint or selected[0]["model"] != c.model
                or meta["attempts"] != [{"model": c.model, "provider": c.endpoint, "status": 200}]
                or meta.get("params", {}).get("reasoning", {}).get("effort", c.effort) != c.effort
                or data.get("canonical_slug", c.revision) != c.revision
                or len(data["choices"]) != 1):
            return None
        return data
    except BAD_DATA:
        return None
