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
from scripts import conservative_pe_replacement as policy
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
    return fill.new_counts()


BOOK = policy.load()


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def write(folder, reports):
    for symbol, report in reports.items():
        (folder / (symbol + ".json")).write_text(report if isinstance(report, str) else json.dumps(report))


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
            # The daily pipeline's own AA lookup keeps it unknown; the shared registry scores it 40 (owner assumption).
            self.assertIsNone(aa.report_score(Mock(), report, {}))
            self.assertEqual(policy.report_score(BOOK, report), 40)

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

    def test_route_score_is_the_owner_assumption_40_without_sending_a_reasoning_parameter(self):
        scored = fill.route(BOOK)
        self.assertEqual((scored.model, scored.effort, scored.score, scored.provider),
                         (ms.TARGET, ms.EFFORT, 40, ms.ROUTE))
        self.assertIsNone(policy.step_down(BOOK, "modelscope"))  # Single level: no timeout step-down.
        entry = BOOK.routes["modelscope"]
        self.assertEqual((entry.daily_cap, entry.ledger, entry.reasoning_param), (ms.DAILY, fill.LEDGER_OWNER, None))
        session = Mock()
        session.post.return_value = normal_receipt()
        fill.call(session, KEY, "prompt", state(), Mock(), lambda: NOW)
        body = session.post.call_args.kwargs["json"]
        self.assertFalse({"reasoning", "reasoning_effort", "enable_thinking", "extra_body"} & set(body))
        changed = dict(BOOK.routes, modelscope=policy.Entry(**{**entry.__dict__, "levels": (policy.Level("max", 41),)}))
        with self.assertRaisesRegex(pe.Invalid, "does not match"):
            fill.route(policy.Book("x", changed, BOOK.snapshot))

    def test_missing_first_then_lower_score_and_stale_reports_by_mixed_priority_never_own_newer_or_symlinks(self):
        sec = Mock()
        sec.segments.return_value = False
        with TemporaryDirectory() as folder:
            output = Path(folder)
            write(output, {
                "QNEW": {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": ago(3)},
                "QOLD": {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": ago(26)},
                "HY4": {"provider": "orcarouter-aa", "model": "hy4", "generatedAt": ago(40)},
                "HYD": {"provider": "gemini-hydrogen", "model": "gemini-4-hydrogen", "generatedAt": ago(30)},
                "OWNNEW": {"provider": ms.ROUTE, "model": ms.TARGET, "modelEffort": ms.EFFORT, "generatedAt": ago(24)},
                "OWNOLD": {"provider": ms.ROUTE, "model": ms.TARGET, "modelEffort": ms.EFFORT, "generatedAt": ago(25)},
                "BROKEN": "{not json",
                "DONE": {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": ago(60)},
            })
            (output / "LINK.json").symlink_to(output / "QOLD.json")
            selected = {s: company(s) for s in ("QNEW", "QOLD", "HY4", "HYD", "OWNNEW", "OWNOLD", "BROKEN", "DONE",
                                                 "LINK", "MISS")}
            ledger = state(attempted=["DONE"])

            def plan(**flags):
                return [(k, c["symbol"]) for k, c in fill.candidates(selected, output, ledger, sec, NOW, book=BOOK, **flags)]
            # Route score 40: Qwen (16) and HY4 (35) are lower whatever their age; Hydrogen (41) and the
            # route's own reports only once 25 days old. Priority = gap + 0.4 x age days.
            self.assertEqual(plan(lower=True, stale=True), [
                ("missing", "MISS"),
                ("lower-score", "QOLD"),   # 24 + 10.4 = 34.4
                ("lower-score", "QNEW"),   # 24 + 1.2 = 25.2
                ("lower-score", "HY4"),    # 5 + 16 = 21
                ("stale", "HYD"),          # 12
                ("stale", "OWNOLD"),       # 10
            ])
            self.assertEqual(plan(lower=True, stale=False),
                             [("missing", "MISS"), ("lower-score", "QOLD"), ("lower-score", "QNEW"), ("lower-score", "HY4")])
            self.assertEqual(plan(lower=False, stale=True),
                             [("missing", "MISS"), ("stale", "QOLD"), ("stale", "HY4"), ("stale", "HYD"), ("stale", "OWNOLD")])
            self.assertEqual(plan(), [("missing", "MISS")])
            self.assertEqual([c["symbol"] for c in fill.missing(selected, output, ledger, sec, NOW)], ["MISS"])

    def test_stale_replacement_writes_once_and_skips_a_report_replaced_meanwhile(self):
        session, news, sec = Mock(), Mock(), Mock()
        session.post.return_value = normal_receipt()
        old = {"provider": "groq-qwen", "model": "qwen/qwen3.8-27b", "generatedAt": ago(30)}
        with TemporaryDirectory() as folder:
            output = Path(folder)
            path = output / "TEST.json"
            path.write_text(json.dumps(old))
            stats = counters()
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                fill.fill([("stale", PUBLIC)], output, state(), Mock(), session, news, sec, KEY, 1, 500,
                          current=lambda: NOW, clock=lambda: 0, counts=stats, book=BOOK)
            report = json.loads(path.read_text())
            self.assertEqual((report["provider"], report["model"], report["modelEffort"]), (ms.ROUTE, ms.TARGET, ms.EFFORT))
            self.assertEqual((stats["sent"], stats["stale"], stats["written"], stats["lower_score"]), (1, 1, 0, 0))

            # HY4 refreshed the report while the request was in flight: keep HY4's report.
            path.write_text(json.dumps(old))
            def answer(*args, **kwargs):
                path.write_text(json.dumps({"provider": "orcarouter-aa", "model": "hy4", "generatedAt": NOW.isoformat()}))
                return normal_receipt()
            session.post.side_effect = answer
            stats = counters()
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                fill.fill([("stale", PUBLIC)], output, state(), Mock(), session, news, sec, KEY, 1, 500,
                          current=lambda: NOW, clock=lambda: 0, counts=stats, book=BOOK)
            self.assertEqual(json.loads(path.read_text())["model"], "hy4")
            self.assertEqual((stats["sent"], stats["stale"], stats["skipped"]), (1, 0, 1))

    def test_recheck_before_reserving_never_reserves_a_report_refreshed_after_planning(self):
        session, news, sec, publish = Mock(), Mock(), Mock(), Mock()
        with TemporaryDirectory() as folder:
            output = Path(folder)
            (output / "TEST.json").write_text(json.dumps({"provider": "gemini-hydrogen", "model": "gemini-4-hydrogen",
                                                          "generatedAt": ago(1)}))
            ledger = state()
            with patch.object(pe, "evidence_for", return_value=(PUBLIC, NEWS, SEGMENTS)):
                fill.fill([("stale", PUBLIC)], output, ledger, publish, session, news, sec, KEY, 1, 500,
                          current=lambda: NOW, clock=lambda: 0, counts=counters(), book=BOOK)
            publish.assert_not_called()
            session.post.assert_not_called()
            self.assertEqual(ledger["attempted"], [])

    def test_summary_reports_each_category_and_publishes_only_after_a_write(self):
        def run(**done):
            def fake_fill(chosen, reports, state_, publish, *args, counts, book):
                self.assertIs(book, BOOK)
                counts.update(sent=3, **done)
                return "Atlas attempt cap reached"
            with TemporaryDirectory() as folder:
                out, step = Path(folder) / "out", Path(folder) / "summary"
                env = {"MODELSCOPE_FILL_CONFIRMED": "1", "GENERATED_BRANCH_MODE": "1", ms.SECRET: KEY,
                       "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(step)}
                with patch.dict("os.environ", env, clear=True), \
                        patch.object(fill, "read_ledger", return_value=state()), \
                        patch.object(policy, "load", return_value=BOOK), \
                        patch.object(pe, "select_public", return_value={}), patch.object(pe, "SecSegments"), \
                        patch.object(pe, "OUTPUT", Path(folder) / "reports"), patch.object(fill, "fill", fake_fill):
                    fill.main(["--selector", "unused", "--replace-lower-score", "--replace-stale"])
                return out.read_text(), step.read_text()
        out, text = run(stale=2)
        self.assertEqual(out, "publish_reports=true\n")  # Replacements alone still publish.
        self.assertIn("missing new: 0 | lower-score replaced: 0 | stale replaced: 2", text)
        self.assertIn("Route score: 40 (deepseek-ai/DeepSeek-V4.1-Flash-1214, effort provider-default-unverified)", text)
        self.assertIn("stale >= 25 days (on)", text)
        self.assertNotIn(KEY, text)
        out, _ = run()
        self.assertEqual(out, "publish_reports=false\n")

    def test_invalid_registry_or_snapshot_stops_before_ledger_or_network(self):
        env = {"MODELSCOPE_FILL_CONFIRMED": "1", "GENERATED_BRANCH_MODE": "1", ms.SECRET: KEY}
        with patch.dict("os.environ", env, clear=True), \
                patch.object(policy, "load", side_effect=pe.Invalid("Invalid route registry")), \
                patch.object(fill, "read_ledger") as ledger, patch.object(fill.requests, "Session") as session:
            with self.assertRaises(pe.Invalid):
                fill.main(["--selector", "unused", "--replace-stale"])
            ledger.assert_not_called()
            session.assert_not_called()

    def test_missing_token_cannot_reach_network_or_publication(self):
        with patch.dict("os.environ", {"MODELSCOPE_FILL_CONFIRMED": "1", "GENERATED_BRANCH_MODE": "1"}, clear=True):
            with patch.object(fill.requests, "Session") as session, self.assertRaises(pe.Invalid):
                fill.main(["--selector", "unused"])
            session.assert_not_called()
