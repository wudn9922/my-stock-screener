"""Offline tests for the owner-only, native ModelScope backfill."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_aa as aa
from scripts import conservative_pe_ember_fill as ember
from scripts import conservative_pe_modelscope as ms
from scripts import conservative_pe_modelscope_fill as fill
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, response

KEY = "fake-modelscope-native-token"


def normal_receipt(model=ms.TARGET, **updates):
    payload = dict(model=model, choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
    return response(payload={**payload, **updates})


def state(**update):
    return {"day": fill.utc_day(NOW), "attempted": [], ms.BLOCKED_UNTIL: 0, **update}


def counters():
    return dict(sent=0, written=0, replaced=0, skipped=0, failed=0, stopped=0)


def company(symbol):
    return dict(PUBLIC, symbol=symbol)


class ModelScopeFillTest(unittest.TestCase):
    def test_native_chat_only_exact_url_identity_no_redirect_no_extra_routes(self):
        session = Mock()
        session.post.return_value = normal_receipt(usage={"total_tokens": 32})
        result = fill.call(session, KEY, "prompt", state(), Mock(), lambda: NOW)
        self.assertEqual(json.loads(result), ANSWER)
        session.get.assert_not_called()
        session.post.assert_called_once_with(
            "https://api-inference.modelscope.cn/v1/chat/completions",
            headers={"Authorization": "Bearer " + KEY},
            json={"model": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
                  "messages": [{"role": "user", "content": "prompt"}], "max_tokens": 8192},
            timeout=180, allow_redirects=False,
        )

    def test_first_redirect_auth_credits_rate_or_transport_failure_halts_and_honors_retry_after(self):
        for code in (301, 401, 402, 403, 429, 503, "timeout"):
            with self.subTest(code=code):
                session, publish, ledger = Mock(), Mock(), state()
                if code == "timeout":
                    session.post.side_effect = requests.Timeout("never put this in output")
                else:
                    session.post.return_value = response(code, headers={"Retry-After": "172800"})
                with self.assertRaises(fill.RouteStopped) as ctx:
                    fill.call(session, KEY, "prompt", ledger, publish, lambda: NOW)
                self.assertNotIn(KEY, str(ctx.exception))
                self.assertNotIn("never put this in output", str(ctx.exception))
                session.post.assert_called_once()
                publish.assert_called_once()
                self.assertEqual(ledger[ms.BLOCKED_UNTIL], int(NOW.timestamp()) + (86400 if code == "timeout" else 172800))

    def test_receipt_requires_exact_case_version_no_reported_cost_or_200_quota_denial(self):
        for receipt in (normal_receipt(ms.TARGET.lower()), normal_receipt(ms.TARGET.removesuffix("-1214")),
                        normal_receipt(None), normal_receipt(cost="0.01"), normal_receipt(usage={"cost": 1}),
                        normal_receipt(error={"code": "quota_exceeded"})):
            with self.subTest(receipt=receipt):
                session = Mock()
                session.post.return_value = receipt
                with self.assertRaisesRegex(fill.RouteStopped, "model, access or cost unverified"):
                    fill.call(session, KEY, "prompt", state(), Mock(), lambda: NOW)

    def test_hold_survives_utc_rollover_and_same_day_attempts_are_not_refunded(self):
        ledger = state(attempted=["TEST"], **{ms.BLOCKED_UNTIL: int(NOW.timestamp()) + 172800})
        path = Mock()
        path.read_text.return_value = json.dumps(ledger)
        self.assertEqual(fill.read_ledger(path, NOW), ledger)
        refreshed = fill.read_ledger(path, NOW + timedelta(days=1))
        self.assertEqual(refreshed["attempted"], [])
        self.assertEqual(refreshed[ms.BLOCKED_UNTIL], ledger[ms.BLOCKED_UNTIL])
        path.read_text.return_value = json.dumps(state(attempted=["TEST", "TEST"]))
        with self.assertRaises(pe.Invalid):
            fill.read_ledger(path, NOW)

    def test_missing_only_reserves_before_post_and_persists_model_provenance(self):
        session, news, sec = Mock(), Mock(), Mock()
        session.post.return_value = normal_receipt()
        sec.segments.side_effect = lambda c, day: c["symbol"] == "TEST"
        ledger, stats, saved = state(), counters(), []
        with TemporaryDirectory() as folder:
            output = Path(folder)
            old = output / "OLD.json"
            old.write_text('{"model":"prior"}')
            priors = old.read_bytes()
            chosen = fill.missing({"AAA": company("AAA"), "OLD": company("OLD"), "TEST": PUBLIC},
                                  output, ledger, sec, NOW)
            self.assertEqual([q["symbol"] for q in chosen], ["TEST", "AAA"])
            def publish(value):
                self.assertEqual(session.post.call_count, 0)
                saved.append(deepcopy(value))
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                stop = fill.fill([("missing", c) for c in chosen], output, ledger, publish, session, news, sec, KEY, 1, 500,
                                 current=lambda: NOW, clock=lambda: 0, counts=stats)
            self.assertEqual(stop, "Atlas attempt cap reached")
            self.assertEqual(saved[0]["attempted"], ["TEST"])
            self.assertEqual(old.read_bytes(), priors)
            report = json.loads((output / "TEST.json").read_text())
            self.assertEqual((report["provider"], report["model"], report["modelEffort"]), (ms.ROUTE, ms.TARGET, ms.EFFORT))
            self.assertNotIn("modelRevision", report)
            self.assertIsNone(aa.report_score(Mock(), report, {}))
            self.assertIsNone(ember.aa_index(report, {ms.TARGET: 41}))

    def test_ledger_unavailable_or_utc_budget_exhausted_never_posts(self):
        session, news, sec = Mock(), Mock(), Mock()
        with TemporaryDirectory() as folder:
            output = Path(folder)
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                with self.assertRaises(OSError):
                    fill.fill([("missing", PUBLIC)], output, state(), Mock(side_effect=OSError), session, news, sec, KEY, 1, 500,
                              current=lambda: NOW, clock=lambda: 0, counts=counters())
            # A fresh process restores these same-day reservations before it can ask for another completion.
            reserved = state(attempted=[f"T{i}" for i in range(ms.DAILY)])
            self.assertEqual(fill.fill([("missing", PUBLIC)], output, reserved, Mock(), session, news, sec, KEY, 10, 500,
                                       current=lambda: NOW, clock=lambda: 0, counts=counters()), "Atlas attempt cap reached")
        session.post.assert_not_called()

    def test_qwen_replacement_follows_missing_oldest_first_and_never_touches_other_reports(self):
        sec = Mock()
        sec.segments.return_value = False
        with TemporaryDirectory() as folder:
            output = Path(folder)
            for symbol, report in {
                "NEWQ": {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": "2026-12-10T00:00:00Z"},
                "OLDQ": {"provider": "cloudflare-qwen", "model": "@cf/qwen/qwen3.8-27b", "generatedAt": "2026-12-01T00:00:00Z"},
                "HY4": {"provider": "orca-hy4", "model": "hy4", "generatedAt": "2026-11-01T00:00:00Z"},
                "DONE": {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": "2026-11-01T00:00:00Z"},
            }.items():
                (output / (symbol + ".json")).write_text(json.dumps(report))
            (output / "LINK.json").symlink_to(output / "OLDQ.json")
            selected = {s: company(s) for s in ("NEWQ", "OLDQ", "HY4", "DONE", "LINK", "MISS")}
            ledger = state(attempted=["DONE"])
            chosen = fill.candidates(selected, output, ledger, sec, NOW, replace_qwen=True)
            self.assertEqual([(k, c["symbol"]) for k, c in chosen],
                             [("missing", "MISS"), ("qwen", "OLDQ"), ("qwen", "NEWQ")])
            self.assertEqual([(k, c["symbol"]) for k, c in fill.candidates(selected, output, ledger, sec, NOW,
                                                                            replace_qwen=False)], [("missing", "MISS")])

    def test_qwen_replacement_writes_once_and_skips_a_report_replaced_meanwhile(self):
        session, news, sec = Mock(), Mock(), Mock()
        session.post.return_value = normal_receipt()
        with TemporaryDirectory() as folder:
            output = Path(folder)
            path = output / "TEST.json"
            path.write_text(json.dumps({"provider": "groq-qwen", "model": "qwen/qwen3.8-27b"}))
            stats = counters()
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                fill.fill([("qwen", PUBLIC)], output, state(), Mock(), session, news, sec, KEY, 1, 500,
                          current=lambda: NOW, clock=lambda: 0, counts=stats)
            report = json.loads(path.read_text())
            self.assertEqual((report["provider"], report["model"]), (ms.ROUTE, ms.TARGET))
            self.assertEqual((stats["sent"], stats["replaced"], stats["written"]), (1, 1, 0))

            # HY4 replaced the Qwen report while the request was in flight: keep HY4's report.
            path.write_text(json.dumps({"provider": "groq-qwen", "model": "qwen/qwen3.8-27b"}))
            def answer(*args, **kwargs):
                path.write_text(json.dumps({"provider": "orca-hy4", "model": "hy4"}))
                return normal_receipt()
            session.post.side_effect = answer
            stats = counters()
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                fill.fill([("qwen", PUBLIC)], output, state(), Mock(), session, news, sec, KEY, 1, 500,
                          current=lambda: NOW, clock=lambda: 0, counts=stats)
            self.assertEqual(json.loads(path.read_text())["provider"], "orca-hy4")
            self.assertEqual((stats["sent"], stats["replaced"], stats["skipped"]), (1, 0, 1))

    def test_missing_token_cannot_reach_network_or_publication(self):
        with patch.dict("os.environ", {"MODELSCOPE_FILL_CONFIRMED": "1", "GENERATED_BRANCH_MODE": "1"}, clear=True):
            with patch.object(fill.requests, "Session") as session, self.assertRaises(pe.Invalid):
                fill.main(["--selector", "unused"])
            session.assert_not_called()
