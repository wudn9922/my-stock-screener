"""Offline policy examples only. Entirely fictitious model IDs, mappings and scores."""
import argparse
from dataclasses import replace
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

from scripts import conservative_pe_qualification as q

NOW = 2_000_000_000
VERSION = "fixture-index-v1"
C = q.Candidate("openrouter-free", "fixture/amber-v2:free", "v2.0.1", "synthetic/zone", "low", 8192, 60)
B = replace(C, model="fixture/blue-v1:free", revision="v1.0.1", endpoint="other/zone")
ZERO = tuple((k, "0.00") for k in sorted(q.CHARGES))
TERMS = q.Terms(ZERO, ZERO, q.PROOFS, ("low", "max"), 32768, 16384)


def listing(c):
    return q.Listing(c.model, c.revision, c.endpoint, TERMS, NOW + 3600)


def rating(c, index=26, finance=None):
    return q.Rating(c.model, c.revision, c.effort, c.model + "/" + c.effort,
                    VERSION, NOW - 10, index, finance)


CAT = q.Snapshot(NOW - 1, (listing(C), listing(B)), (rating(C), rating(B, 16)))


def answer(case):
    _, sources, segments = q.bench.sample(case)
    return dict(concern={"CBAN": "稅後淨利", "NHC": "證券損失", "ORCL": "稅後口徑", "AME": "2014"}[case],
                evidence="not-for-receipts", confidence="low", segmentEvidence=next(iter(segments["facts"])),
                affectedEarningsRatio=.1 * 26304 / 28253 if case == "CBAN" else None,
                riskEvidence=next(iter(segments["riskFactors"]), None),
                news=[dict(url=n["url"], date=n["date"]) for n in sources])


def reply(c, case="NHC", **updates):
    return dict(cost=Decimal("0"), observed=c, case=case, raw=json.dumps(dict(answer(case), **updates)),
                elapsed_ms=10000)


def holdout(c, i):
    # Sixteen fictitious stress cases, not additional real financial observations.
    share = (i + 1) / 20
    excerpt = f"Fictional unit {i}: net profit {i+1} of 20"
    news = [dict(url=f"https://example.invalid/case/{i}", date="2026-01-01")]
    segments = dict(url="https://example.invalid/filing", date="2026-01-01", periodEnd="2025-12-31",
                    metric="net-income", facts={excerpt: share})
    expected = .1 * share if i % 2 else None
    raw = dict(concern="假設壓力測試", evidence="not-for-receipts", confidence="low", news=news,
               segmentEvidence=excerpt, affectedEarningsRatio=expected, riskEvidence=None)
    return dict(cost=0, observed=c, case=q.Holdout(news, segments, expected), raw=json.dumps(raw), elapsed_ms=50000)


def receipts(c):
    cases = [reply(c, key) for key in q.bench.CASES] + [holdout(c, i) for i in range(16)]
    return tuple(q.replay(c, TERMS, str(i), at=NOW - 100 + i, **row) for i, row in enumerate(cases))


class OfflineSelection(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("no calls")))
        self.enterContext(patch.object(q.bench.pe, "write_json", side_effect=AssertionError("no writes")))
        self.history = receipts(C)
        self.both = self.history + receipts(B)

    def classify(self, c=C, catalog=CAT, history=None, **kw):
        return q.eligibility(c, catalog, self.history if history is None else history, NOW, VERSION, **kw)

    def simulate(self, fresh=CAT, *, remaining=1, data=None):
        return q.simulate((C, B), CAT, fresh, self.both, NOW, VERSION, remaining=remaining,
                          reply=reply(C) if data is None else data)

    def test_both_price_sheets_require_every_explicit_zero(self):
        for key in q.CHARGES:
            for value in (None, False, 0., " 0", "", "NaN", "-1", "1e-900", {}, Decimal("0.0001")):
                prices = tuple((k, value if k == key else v) for k, v in ZERO)
                self.assertFalse(q.free(prices), (key, value))
        for prices in (ZERO[:-1], ZERO + (("overrides", []),), ZERO + (("unknown", "0"),),
                       ZERO[1:] + (ZERO[-1],)):
            for name in ("model_prices", "endpoint_prices"):
                cat = replace(CAT, listings=(replace(listing(C), terms=replace(TERMS, **{name: prices})),))
                self.assertEqual(self.classify(catalog=cat), "catalog-blocked")

    def test_no_implicit_capability_alias_private_route_or_expired_offer(self):
        for field, value in (("route", "other"), ("model", "fixture/amber-v2"),
                             ("model", "openrouter/auto:free"), ("model", "vendor/latest:free"),
                             ("endpoint", "synthetic"), ("effort", "default"), ("cap", 9999), ("timeout", 181)):
            c = replace(C, **{field: value})
            self.assertIsNone(q.listing_for(c, replace(CAT, listings=(listing(c),)), NOW))
        terms = [replace(TERMS, proofs=q.PROOFS - {p}) for p in q.PROOFS]
        terms += [replace(TERMS, context=8192), replace(TERMS, max_output=8191), replace(TERMS, efforts=("max",))]
        for t in terms:
            bad = replace(listing(C), terms=t)
            self.assertEqual(self.classify(catalog=replace(CAT, listings=(bad,))), "catalog-blocked")
        for cat in (replace(CAT, observed=NOW - 300), replace(CAT, observed=NOW + 1),
                    replace(CAT, listings=(listing(C), listing(C))),
                    replace(CAT, listings=(replace(listing(C), expires=NOW + 60),)), replace(CAT, listings=())):
            self.assertEqual(self.simulate(cat), (None, "deferred"))

    def test_policy_preview_never_builds_a_live_request(self):
        self.assertEqual(q.routing_constraints(C, CAT, NOW),
                         {"only": [C.endpoint], "allow_fallbacks": False, "require_parameters": True,
                          "max_price": {"prompt": 0, "completion": 0, "request": 0}})
        self.assertIsNone(q.routing_constraints(C, CAT, NOW + q.CATALOG_TTL))

    def test_no_missing_stale_ambiguous_wrong_version_or_effort_rating(self):
        r = rating(C)
        for ratings in ((), (r, r), (r, replace(r, model=B.model)), (replace(r, effort="max"),),
                        (replace(r, measured=NOW-86400),), (replace(r, index_version="old"),),
                        (replace(r, index=float("nan")),), (replace(r, revision="old"),)):
            self.assertEqual(self.classify(catalog=replace(CAT, ratings=ratings)), "rating-unknown")
        self.assertEqual(self.classify(catalog=replace(CAT, ratings=(rating(C, 15.99),))), "below-threshold")

    def test_four_controls_not_a_reliability_estimate_or_transferable(self):
        self.assertEqual(self.classify(), "offline-qualified")
        with self.assertRaises(ValueError):
            self.classify(minimum=4)
        old = tuple(replace(r, at=NOW-q.HISTORY_TTL) for r in self.history)
        for rows in (self.history[:4], old, tuple(replace(r, prompt_version=0) for r in self.history),
                     self.history[1:]):
            self.assertEqual(self.classify(history=rows), "insufficient-controls")
        self.assertEqual(self.classify(history=self.history * 2), "unsafe-receipt")
        repeated = tuple(replace(self.history[i % 4], trial=str(i)) for i in range(20))
        self.assertEqual(self.classify(history=repeated), "unsafe-receipt")
        alternate = q.replay(B, TERMS, "19", at=NOW, **holdout(B, 16))
        self.assertFalse(q.shortlist((C, B), CAT, self.both[:-1] + (alternate,), NOW, VERSION))
        for c in (replace(C, effort="max"), replace(C, cap=4096), replace(C, cap=16384),
                  replace(C, timeout=180), replace(C, endpoint="synthetic/new")):
            cat = replace(CAT, listings=(listing(c),), ratings=(rating(c),))
            self.assertEqual(self.classify(c, cat), "insufficient-controls")
        self.assertEqual(self.classify(minimum=21), "insufficient-controls")
        for n, expected in [(2, "offline-qualified"), (3, "unstable")]:
            history = tuple(replace(r, outcome="timeout") for r in self.history[-n:]) + self.history[:-n:]
            self.assertEqual(self.classify(history=history), expected)

    def test_evidence_quality_and_mismatch_veto_even_one_in_twenty(self):
        for bad in (dict(reply(C), raw="{}"), reply(C, news=[dict(url="other", date="2026-12-01")]),
                    reply(C, "CBAN", affectedEarningsRatio=.01), reply(C, "ORCL", affectedEarningsRatio=.1),
                    dict(reply(C), observed=B)):
            receipt = q.replay(C, TERMS, "0", at=NOW, **bad)
            self.assertNotIn("not-for-receipts", repr(receipt))
            self.assertEqual(self.classify(history=(receipt, *self.history[1:])), "unsafe-receipt")

    def test_preflight_can_only_substitute_locally_with_qualified_backup(self):
        self.assertEqual(self.simulate(), (C, "control-pass"))
        self.assertEqual(self.simulate(replace(CAT, listings=(listing(B),)), data=reply(B)), (B, "control-pass"))
        repriced = tuple((k, "1" if k == "prompt" else v) for k, v in ZERO)
        for changes in (dict(context=65536), dict(endpoint_prices=repriced),
                        dict(efforts=("low",))):
            updated = replace(listing(C), terms=replace(TERMS, **changes))
            cat = replace(CAT, observed=NOW, listings=(updated, listing(B)))
            self.assertEqual(self.simulate(cat, data=reply(B)), (B, "control-pass"))
            self.assertEqual(self.simulate(replace(cat, listings=(updated,))), (None, "deferred"))
        rotated = replace(CAT, listings=(replace(listing(C), revision="v3"),))
        self.assertEqual(self.simulate(rotated), (None, "deferred"))

    def test_no_second_attempt_on_429_quota_unknown_cost_or_mismatch(self):
        for remaining in (False, 0, None):
            self.assertEqual(self.simulate(remaining=remaining), (None, "quota-unavailable"))
        self.assertEqual(self.simulate(data="http-429"), (C, "http-429"))
        self.assertEqual(self.simulate(data=reply(B)), (C, "wrong-profile"))
        for cost in (None, False, "1e-999", Decimal("NaN"), 1):
            self.assertEqual(self.simulate(data=dict(reply(C), cost=cost)), (C, "unproven-cost"))
        self.assertEqual(self.simulate(data=dict(reply(C), elapsed_ms=60001)), (C, "timeout"))
        self.assertEqual(self.simulate(data=dict(reply(C), elapsed_ms=60001, raw="{}")), (C, "invalid-answer"))
        self.assertEqual(self.classify(history=self.history + (replace(self.history[0], outcome="unproven-cost"),)),
                         "cost-blocked")

    def test_only_proven_endpoint_throttle_uses_one_fresh_independent_alternate(self):
        local = q.EndpointThrottle(C.endpoint, B.endpoint, 1, reply(B))
        self.assertEqual(self.simulate(data=local, remaining=2), (B, "control-pass"))
        for insufficient in (replace(local, independent_remaining=None), replace(local, backup=C.endpoint)):
            self.assertEqual(self.simulate(data=insufficient, remaining=2), (C, "http-429"))
        self.assertEqual(self.simulate(data=local), (C, "http-429"))
        self.assertEqual(self.simulate(replace(CAT, listings=(listing(C),)), data=local, remaining=2),
                         (C, "http-429"))

    def test_index_tier_finance_effort_and_actual_duration(self):
        def first(c, scores):
            return q.shortlist((C, B, c), replace(CAT, ratings=scores),
                               self.both + receipts(c), NOW, VERSION)[0]
        strong = replace(C, effort="max")
        self.assertEqual(first(strong, (rating(C), rating(B, 24, 99), rating(strong))), strong)
        self.assertEqual(first(strong, (rating(C), rating(B, 25, 70), rating(strong))), B)
        fast = replace(C, timeout=180, cap=4096)
        slow = tuple(replace(r, elapsed_ms=61000) for r in receipts(fast))
        self.assertEqual(q.shortlist((fast, C), CAT, slow + self.history, NOW, VERSION), (C, fast))


def demo():
    """No live flag, transport, credentials, report path or public score output."""
    parser = argparse.ArgumentParser(description="Offline only: 4 controls + 16 fictional holdouts; "
                                     "caps 4096/8192/16384, matched profiles, no billing or writes.")
    parser.add_argument("--demo", action="store_true", required=True, help="simulate qualification and failover")
    parser.parse_args()
    print("Synthetic simulation only | live inferences: 0 | report writes: 0")
    history = receipts(C) + receipts(B)
    print("4-case smoke:", q.eligibility(C, CAT, history[:4], NOW, VERSION))
    for scenario, current, response in (
            ("matched", CAT, reply(C)),
            ("offer removed", replace(CAT, listings=(listing(B),)), reply(B)),
            ("expired", replace(CAT, observed=NOW - 300), reply(C)),
            ("unknown throttle", CAT, "http-429"),
            ("unknown cost", CAT, dict(reply(C), cost=None))):
        profile, reason = q.simulate((C, B), CAT, current, history, NOW, VERSION, remaining=1, reply=response)
        print(scenario, profile.model if profile else "none", reason)


if __name__ == "__main__":
    demo()
