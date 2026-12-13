"""No HTTP: only response-shaped synthetic fixtures and a fake HTTPS connection."""
from contextlib import redirect_stdout
from dataclasses import replace
from decimal import Decimal
import io
import json
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_catalog as cat

NOW = 1800000000
KEY = "fixture/alpha:free"
VERSION = "fixture/alpha-20261201"
FULL = dict.fromkeys(cat.policy.CHARGES, "0")
BASIC = {"prompt": "0", "completion": "0", "discount": 0}
MODEL = dict(id=KEY, pricing=FULL, created=1798000000, expiration_date=None, canonical_slug=VERSION)
ENDPOINT = dict(tag="sample/fp4/us", model_id=KEY, canonical_slug=VERSION, service_tier=None,
                pricing=FULL, context_length=32768, max_completion_tokens=8192, max_prompt_tokens=16384)
BINDING = cat.Binding(KEY, VERSION, ENDPOINT["tag"], 32768, 8192, 16384, NOW, NOW+300, cat.policy.PROOFS)


def detail(*routes):
    return dict(id=KEY, created=MODEL["created"], endpoints=list(routes))


def diagnose(model=MODEL, endpoint=ENDPOINT, binding=BINDING, observed=NOW):
    return cat.diagnose(model, detail(endpoint), observed, NOW, binding=binding)


def response(data=None, status=200, raw=None):
    obj = Mock(status=status)
    obj.getheader.side_effect = lambda key, default: "application/json; charset=utf-8" if key == "Content-Type" else default
    obj.read.return_value = raw if raw is not None else json.dumps({"data": data, "next": "https://untrusted.invalid"}).encode()
    return obj


class Catalog(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("offline only")))
        self.enterContext(patch.object(cat.time, "time", return_value=NOW))
        self.https = self.enterContext(patch.object(cat, "HTTPSConnection"))
        self.conn = self.https.return_value

    def run_cli(self, *args, expected=0):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(cat.main(args), expected)
        self.assertNotIn("sensitive", output.getvalue())
        result = json.loads(output.getvalue())
        self.assertEqual(result["eligibility"], "not-assessed")
        self.assertEqual(result["inferenceRequests"], 0)
        return result

    def test_default_no_connection_and_unknown_is_not_paid(self):
        result = self.run_cli()
        self.https.assert_not_called()
        self.assertEqual(result["accountAndPromotion"], "unknown")
        self.assertEqual(result["qualifiedPrice"], 0)
        for k in ("request", "internal_reasoning", "input_cache_read", "input_cache_write"):
            self.assertEqual(result["endpointIssues"]["missing:" + k], 1)

    def test_observed_shapes_never_patch_from_model_or_top_provider(self):
        # Public response shapes observed 2026-12-13: bare tags, no structured
        # endpoint revision, variable output caps and parameter support.
        for cap, fmt in [(32768, True), (65536, False), (131072, True)]:
            route = dict(model_id=KEY, name="sensitive | " + VERSION + ":free", pricing=BASIC, tag="sample",
                         context_length=1000000, max_completion_tokens=cap, service_tier=None,
                         supported_parameters=["reasoning", "max_tokens"] + (["response_format"] if fmt else []))
            result = diagnose(model=dict(MODEL, top_provider=ENDPOINT), endpoint=route)
            r = result["endpoints"][0]
            self.assertEqual(result["pricing"], "pricing-unproven")
            self.assertEqual(r["maxOutput"], cap)
            self.assertEqual(r["responseFormat"], fmt)
            self.assertEqual(r["endpointEfforts"], [])
            self.assertIn("endpoint-revision-unproven", r["issues"])
            self.assertIn("missing:input_cache_read", r["issues"])
            self.assertNotIn("sensitive", json.dumps(result))

    def test_zero_needs_both_sheets_and_independent_binding_not_public_claims(self):
        self.assertEqual(diagnose()["pricing"], "qualified-price")
        self.assertEqual(diagnose()["endpoints"][0]["withinOutputCap"], [4096, 8192])
        fake = dict(ENDPOINT, proofs=list(cat.policy.PROOFS), byok=False, private=False)
        self.assertEqual(diagnose(endpoint=fake, binding=None)["pricing"], "pricing-unproven")
        for proof in ("no-byok", "no-private", "exact-endpoint-only", "hard-zero-limit"):
            binding = replace(BINDING, proofs=BINDING.proofs - {proof})
            self.assertEqual(diagnose(binding=binding)["pricing"], "pricing-unproven")
        for changes in (dict(model_id="fixture/other:free"), dict(canonical_slug="fixture/new"),
                        dict(max_completion_tokens=16384), dict(service_tier="fast"), dict(tag="sample/fp4/eu")):
            self.assertEqual(diagnose(endpoint=dict(ENDPOINT, **changes))["pricing"], "pricing-unproven")
        self.assertEqual(diagnose(model=dict(MODEL, created=NOW-1))["pricing"], "pricing-unproven")

    def test_variant_prefix_matches_paid_region_and_duplicate_tags_are_not_leaf_proof(self):
        prefix = dict(ENDPOINT, tag="sample/fp4")
        paid = dict(ENDPOINT, tag="sample/fp4/eu", pricing=dict(FULL, request="1"))
        for routes in [(prefix, ENDPOINT, paid), (prefix, prefix)]:
            row = cat.diagnose(MODEL, detail(*routes), NOW, NOW, binding=replace(BINDING, endpoint=prefix["tag"]))
            self.assertEqual(row["pricing"], "pricing-unproven")
            self.assertIn("exact-endpoint-unproven", row["endpoints"][0]["issues"])

    def test_prices_are_strict_decimal_including_extra_and_conditionals(self):
        for sheet in (BASIC, dict(FULL, overrides=[]), dict(FULL, hidden=0), dict(FULL, discount=1),
                      dict(FULL, image="0.02"), dict(FULL, request=None), dict(FULL, prompt=False),
                      dict(FULL, completion=Decimal("1e-900")), dict(FULL, input_cache_read="NaN")):
            self.assertEqual(diagnose(model=dict(MODEL, pricing=sheet))["pricing"], "pricing-unproven")
            self.assertEqual(diagnose(endpoint=dict(ENDPOINT, pricing=sheet))["pricing"], "pricing-unproven")
        self.assertEqual(cat.prices(dict(FULL, discount=0, image="0", web_search="0")), [])

    def test_expiration_and_clock_boundaries(self):
        for date in ("2026-01-01", "2026-13-30", "2027-01-15T08:00:00-00:00", "2030-01-01T00:00:00",
                     "2030-01-01T00:00:00+15:88", 5):
            self.assertEqual(diagnose(model=dict(MODEL, expiration_date=date))["pricing"], "pricing-unproven")
            self.assertEqual(diagnose(endpoint=dict(ENDPOINT, expiration_date=date))["pricing"], "pricing-unproven")
        self.assertEqual(cat.deprecation({"expiration_date": "2027-01-15T16:00:01+08:00"}), NOW+1)
        self.assertEqual(diagnose(observed=NOW-300)["pricing"], "pricing-unproven")
        self.assertEqual(diagnose(observed=NOW+1)["pricing"], "pricing-unproven")
        self.assertEqual(diagnose(binding=replace(BINDING, expires=NOW))["pricing"], "pricing-unproven")

    def test_public_mode_bounded_paths_no_auth_redirect_or_untrusted_links(self):
        page = [dict(id=f"fixture/regular{i}") for i in range(cat.PAGE)]
        samples = [dict(MODEL, id=f"fixture/a{i}:free") for i in range(5)]
        self.conn.getresponse.side_effect = [response(page), response(samples)] + [
            response(dict(detail(dict(ENDPOINT, model_id=m["id"])), id=m["id"])) for m in samples[:3]]
        result = self.run_cli("--public-metadata")
        self.assertEqual((result["sampled"], result["qualifiedPrice"]), (3, 0))
        paths = ["/api/v1/models?offset=0&limit=500", "/api/v1/models?offset=500&limit=500"]
        paths += [f"/api/v1/models/fixture/a{i}:free/endpoints" for i in range(3)]
        self.assertEqual(self.https.call_count, 5)
        self.assertTrue(all(call.args == ("openrouter.ai",) for call in self.https.call_args_list))
        self.assertEqual([call.args for call in self.conn.request.call_args_list], [("GET", p) for p in paths])
        for call in self.conn.request.call_args_list:
            self.assertEqual(call.kwargs, {"headers": {"Accept": "application/json", "Accept-Encoding": "identity"}})

    def test_stop_first_error_and_never_echo_response(self):
        for bad in (response(status=302), response(status=429), response(raw=b"sensitive"),
                    response(raw=b'{"data": [], "data": ["sensitive"]}'), response(raw=b'{"data":[NaN]}'),
                    response(raw=b" " * (cat.LIMIT + 1)), response([MODEL, MODEL])):
            self.conn.getresponse.side_effect = [bad]
            self.assertIn("error", self.run_cli("--public-metadata", expected=1))
        self.conn.getresponse.side_effect = [response([MODEL]), response(status=429)]
        self.assertEqual(self.run_cli("--public-metadata", "--model", KEY, expected=1)["error"], "rate-limited")

    def test_pagination_limit_and_underflow(self):
        self.conn.getresponse.side_effect = [response([dict(id="fixture/paid")] * cat.PAGE)] * cat.PAGES
        self.assertEqual(self.run_cli("--public-metadata", expected=1)["error"], "incomplete-catalog")
        self.assertEqual(self.conn.request.call_count, cat.PAGES)
        self.conn.getresponse.side_effect = [response(raw=b'{"data":{"prompt":1e-800}}')]
        sheet = cat.get_data("/api/v1/models?offset=0&limit=500")
        self.assertIn("nonzero-or-invalid:prompt", cat.prices(sheet))
        self.assertFalse(cat.choose([dict(MODEL, canonical_slug="mock/muse-ember-alias")], []))

    def test_no_inference_or_unlisted_endpoint(self):
        for path in ("/api/v1/chat/completions", "https://elsewhere.invalid", "//elsewhere.invalid"):
            with self.assertRaises(cat.Unavailable):
                cat.get_data(path)
        for key in ("openrouter/free", "openrouter/auto:free", "fixture/alpha", "fixture/../x:free",
                    "fixture/alpha?x:free", "fixture/muse-ember-old:free", "fixture/latest:free"):
            with self.assertRaises(cat.Unavailable):
                cat.discover([key])
        self.https.assert_not_called()
        self.conn.getresponse.side_effect = [response([])]
        self.assertEqual(self.run_cli("--public-metadata", "--model", KEY, expected=1)["error"], "not-in-catalog")
