"""Offline tests at the actual manual entry point; no provider calls."""
from datetime import datetime, timezone
from io import StringIO
import json
import os
import unittest
from unittest.mock import Mock, patch

from requests.structures import CaseInsensitiveDict

from scripts import conservative_pe_orca_1214_probe as probe
from scripts import conservative_pe_replacement as policy

MODEL = probe.MODEL
REQUEST_ID = "20261218000001-fixture"
ROOT = policy.pe.ROOT


def ok(payload, headers=None, status=200):
    response = Mock(status_code=status, headers=CaseInsensitiveDict(headers or {}))
    response.json.side_effect = lambda **kwargs: json.loads(payload, **kwargs)
    return response


def fake_session(*, catalog=None, response=None, receipt=None):
    catalog = catalog or {"data": [{"model_name": MODEL, "is_free_tier": True, "quota_type": 1,
                                   "free_base_model": MODEL.removesuffix("-free"),
                                   "model_price": 0, "model_ratio": "0.0", "completion_ratio": 0}]}
    receipt = receipt or ok(json.dumps({"data": {"id": REQUEST_ID, "model": MODEL,
                                                 "total_cost": 0.0, "cost_currency": "USD"}}))
    response = response or ok(json.dumps({"model": MODEL, "choices": [{"message": {"content": "4"}}]}),
                              {"X-Orca-Request-Id": REQUEST_ID})
    session = Mock()
    session.get.side_effect = [ok(catalog if isinstance(catalog, str) else json.dumps(catalog)), receipt]
    session.post.return_value = response
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    return session


class ProbeTests(unittest.TestCase):
    def run_cli(self, session, *, confirmed=True):
        with (patch.dict(os.environ, {probe.pe.ORCA_SECRET: "fixture-key"}, clear=True),
              patch.object(probe.requests, "Session", return_value=session),
              patch.object(probe.sys, "stdout", new_callable=StringIO) as out):
            code = probe.main(["--confirm-free-probe"] if confirmed else [])
            result = json.loads(out.getvalue())
        return code, result

    def test_no_requests_without_confirmation(self):
        client = fake_session()
        exit_code, actual = self.run_cli(client, confirmed=False)
        self.assertEqual((exit_code, actual["status"]), (1, "confirmation-or-key-required"))
        self.assertEqual(client.method_calls, [])

    def test_real_entry_point_sends_no_fallback_and_does_not_infer_effort(self):
        client = fake_session()
        code, actual = self.run_cli(client)
        self.assertEqual(code, 0)
        self.assertEqual(actual, {"http": 200, "requested_effort": "max", "effective_effort": None,
                                  "settled_cost_usd": 0, "status": "settled-zero-effort-unverified",
                                  "version": "1214"})
        call = client.post.call_args
        self.assertEqual(client.post.call_count, 1)
        self.assertEqual(call.args, (probe.pe.ORCA_BASE + "/chat/completions",))
        self.assertEqual(set(call.kwargs["json"]), {"model", "reasoning_effort", "max_tokens", "messages"})
        self.assertEqual(call.kwargs["json"]["model"], MODEL)
        self.assertEqual(call.kwargs["json"]["reasoning_effort"], "max")
        self.assertIn(probe.pe.ORCA_INCLUDE_COST_HEADER, call.kwargs["headers"])
        self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual(client.get.call_count, 2)
        self.assertNotIn("headers", client.get.call_args_list[0].kwargs)
        self.assertEqual(client.get.call_args.args, (probe.pe.ORCA_BASE + "/generation",))
        self.assertEqual(client.get.call_args.kwargs["params"], {"id": REQUEST_ID})
        self.assertFalse(client.get.call_args.kwargs["allow_redirects"])

    def test_catalog_failure_prevents_any_authenticated_request(self):
        row = {"model_name": MODEL, "is_free_tier": True, "quota_type": 1,
               "free_base_model": MODEL.removesuffix("-free"), "model_price": "NONZERO",
               "model_ratio": 0, "completion_ratio": 0}
        payload = json.dumps({"data": [row]}).replace('"NONZERO"', '1e-400')
        for catalog in (payload, payload.replace('1e-400', '1, "model_price": 0')):
            client = fake_session(catalog=catalog)
            code, actual = self.run_cli(client)
            self.assertEqual((code, actual["status"]), (1, "exact-zero-price-preflight-failed"))
            client.post.assert_not_called()
            self.assertEqual(client.get.call_count, 1)

    def test_429_collects_retry_after_without_retry_or_high(self):
        client = fake_session(response=ok("{}", {"Retry-After": "3600"}, 429))
        code, actual = self.run_cli(client)
        self.assertEqual((code, actual["status"], actual["retry_after_seconds"]), (1, "rate-limited", 3600))
        self.assertEqual(client.post.call_count, 1)
        self.assertEqual(client.get.call_count, 1)

    def test_wrong_snapshot_fallback_and_nonzero_inline_rejected(self):
        for model, inline, headers in (
            (MODEL.replace("1214", "0910"), 0, {}),
            (MODEL, 0, {"X-Orca-Fallback-Level": "1"}),
            (MODEL, 0.01, {}),
        ):
            with self.subTest(model=model, inline=inline, headers=headers):
                client = fake_session(response=ok(json.dumps({"model": model, "choices": [{}],
                                                               "usage": {"cost_usd": inline}}),
                                                  {"X-Orca-Request-Id": REQUEST_ID, **headers}))
                code, actual = self.run_cli(client)
                self.assertEqual((code, actual["status"]), (1, "response-not-verified"))
                self.assertEqual(client.post.call_count, 1)
                self.assertEqual(client.get.call_count, 1)

    def test_settlement_requires_match_currency_and_strict_numeric_zero(self):
        base = {"id": REQUEST_ID, "model": MODEL, "total_cost": 0, "cost_currency": "USD"}
        for delta, status in (
            ({"model": MODEL.removesuffix("-free")}, "settlement-unverified"),
            ({"id": "other"}, "settlement-unverified"),
            ({"cost_currency": "OTHER"}, "settlement-unverified"),
            ({"total_cost": None}, "settlement-unverified"),
            ({"total_cost": "0"}, "settlement-unverified"),
            ({"total_cost": False}, "settlement-unverified"),
            ({"total_cost": 0.01}, "nonzero-settled-cost"),
        ):
            with self.subTest(delta=delta):
                client = fake_session(receipt=ok(json.dumps({"data": {**base, **delta}})))
                self.assertEqual(self.run_cli(client)[1]["status"], status)
                self.assertEqual(client.post.call_count, 1)
        client = fake_session(receipt=ok("{}", status=404))
        self.assertEqual(self.run_cli(client)[1]["status"], "settlement-unverified")

    def test_workflow_is_manual_main_owner_read_only(self):
        workflow = (ROOT / ".github/workflows/conservative-pe-orca-1214-probe.yml").read_text()
        for gate in ("workflow_dispatch:", "refs/heads/main", "inputs.confirm", "github.run_attempt == 1",
                     "github.actor == github.repository_owner", "github.triggering_actor == github.repository_owner",
                     "contents: read", "persist-credentials: false"):
            self.assertIn(gate, workflow)
        for capability in ("schedule:", "contents: write", "generated_branch.py", "git push", "upload-artifact"):
            self.assertNotIn(capability, workflow)


class ScopedScoreGapTests(unittest.TestCase):
    def test_minimum_gap_and_low_effort_recheck_apply_only_to_1214(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        path = Mock()
        path.is_symlink.return_value = False
        max_route = policy.Route("orca-v41-1214", MODEL, "max", 41)
        high_route = policy.Route("orca-v41-1214", MODEL, "high", 40)
        other = policy.Route("other", "other/model", "max", 41)
        for score, max_ok, high_ok in [(37, True, True), (38, True, False), (39, False, False), (40, False, False)]:
            book = policy.Book("2026-12-18", {}, policy.Snapshot("2026-12-18", {"older/different-assistant": score}))
            path.read_text.return_value = json.dumps({"model": "older/different-assistant", "modelEffort": "high", "generatedAt": now.isoformat()})
            self.assertEqual(policy.still("lower-score", path, max_route, book, now), max_ok)
            self.assertEqual(policy.still("lower-score", path, high_route, book, now), high_ok)
            self.assertTrue(policy.still("lower-score", path, other, book, now))
