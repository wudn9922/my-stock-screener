"""Only canned responses; no live inference, external credentials or stock writes."""
import base64
import contextlib
from functools import partial
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from scripts import benchmark_conservative_pe as bench

pe = bench.pe
MODEL = pe.openrouter_provider()["model"]
ENV = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
       "OPENROUTER_API_KEY": "do-not-record", "CLOUDFLARE_API_TOKEN": "fake",
       "CLOUDFLARE_ACCOUNT_ID": "a" * 32, "GEMINI_API_KEY": "fake", "GROQ_API_KEY": "fake"}


def response(status, **data):
    return Mock(status_code=status, headers={}, **{"json.return_value": data})


def auth(remaining=8):
    return response(200, data={"is_free_tier": True, "label": "do-not-record", "limit_remaining": 0,
                               "free_model_daily_requests": {"remaining": remaining}})


def catalog(*levels, model=MODEL):
    return response(200, data=[dict(id=model, pricing=dict(prompt="0", completion="0"),
                                    reasoning={"supported_efforts": list(levels)})])


def answer(symbol="NHC", ratio=None):
    _, news, segments = bench.sample(symbol)
    return dict(concern="投資證券、淨利、2014、稅後", evidence="do-not-record", confidence="low",
                affectedEarningsRatio=ratio, segmentEvidence=next(iter(segments["facts"])),
                riskEvidence=next(iter(segments["riskFactors"]), None),
                news=[{"url": item["url"], "date": item["date"]} for item in news])


def reply(stop="stop", raw=None, model=MODEL):
    return response(200, model=model, usage={"cost": 0, "completion_tokens": 4000,
                    "completion_tokens_details": {"reasoning_tokens": 3998}},
                    choices=[dict(finish_reason=stop, message=dict(
                        content=json.dumps(answer()) if raw is None else raw, reasoning="do-not-record"))])


class Benchmark(unittest.TestCase):
    def setUp(self):
        self.http = Mock()
        self.http.get.side_effect = [auth(), catalog("low", "medium", "high")]
        self.http.post.return_value = reply()
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.session = self.enterContext(patch.object(requests, "Session"))
        self.session.return_value.__enter__.return_value = self.http
        self.enterContext(patch.object(pe, "Providers", partial(pe.Providers, sleep=lambda _: None)))
        self.enterContext(patch.object(pe, "budget_state", side_effect=lambda path, now: pe.empty_budget(now)))
        self.enterContext(patch.object(pe, "write_json", side_effect=AssertionError("no writes")))

    def run_cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            bench.main(list(args))
        rows = json.loads(output.getvalue())
        self.assertNotIn("do-not-record", output.getvalue() + bench.summary(rows, "common"))
        return rows

    def test_plan_no_network_levels_are_route_specific(self):
        rows = self.run_cli()
        self.session.assert_not_called()
        self.assertTrue(all("seconds" not in row for row in rows))
        self.assertEqual(len(rows), 16)
        self.assertEqual([r["requested"] for r in rows if r["provider"] == "cloudflare-qwen"], ["low", "medium", "xhigh"])
        self.assertEqual([r["requested"] for r in rows if r["provider"] == "gemini-flash"], ["low", "medium", "high"])
        self.assertEqual(rows[-1]["status"], "requires-free-catalog")

    def test_live_requires_free_opt_in_and_known_levels(self):
        del os.environ["CONSERVATIVE_PE_AI_FREE_TIER"]
        with self.assertRaises(SystemExit):
            self.run_cli("--live")
        self.http.get.assert_not_called()
        os.environ.update(ENV)
        rows = self.run_cli("--live", "--provider", "cloudflare-qwen", "--effort", "high")
        self.assertEqual(rows[0]["status"], "unsupported")
        self.http.post.assert_not_called()

    def test_auth_only_no_model_call_or_credit_confusion(self):
        rows = self.run_cli("--provider", bench.ROUTER, "--live", "--auth-only")
        self.assertEqual(rows[0]["freeRemaining"], 8)
        self.assertTrue(rows[0]["freeTier"])
        self.assertEqual(self.http.get.call_count, 1)
        self.http.post.assert_not_called()
        for code in (401, 403, 429):
            self.http.get.side_effect = [response(code, error="do-not-record")]
            self.assertEqual(bench.router_auth(self.http, "fake"), (f"http-{code}", None, None))

    def test_free_counter_and_exact_catalog(self):
        self.http.get.side_effect = [auth(1), catalog("minimal", "low", "unknown")]
        rows = self.run_cli("--live", "--provider", bench.ROUTER)
        self.assertEqual([r["status"] for r in rows], ["authenticated", "validated", "free-budget", "free-budget"])
        self.assertEqual(self.http.post.call_count, 1)
        self.assertNotIn("reasoning", self.http.post.call_args.kwargs["json"])
        self.http.get.side_effect = [auth(), catalog("high", model=MODEL.removesuffix(":free"))]
        rows = self.run_cli("--live", "--provider", bench.ROUTER)
        self.assertEqual(rows[-1]["status"], "free-catalog-unverified")
        self.assertEqual(self.http.post.call_count, 1)

    def test_high_effort_received_but_never_claimed_in_effect(self):
        self.http.post.return_value = reply("length")
        rows = self.run_cli("--live", "--provider", bench.ROUTER, "--effort", "high")
        self.assertEqual(self.http.post.call_args.kwargs["json"]["reasoning"]["effort"], "high")
        row = rows[-1]
        self.assertEqual((row["status"], row["reasoningTokens"], row["visibleTokens"]), ("incomplete:length", 3998, 2))
        self.assertIsNone(row["reportedEffort"])
        self.assertGreaterEqual(row["seconds"], 0)
        self.assertNotIn("quality", row)

    def test_failure_reasons_and_redaction(self):
        for fixture, expected in [(response(429), "http-429"), (requests.Timeout("do-not-record"), "timeout"),
                                  (reply(raw="do-not-record"), "invalid-json"), (reply(raw="{}"), "validation:schema"),
                                  (reply(model="do-not-record"), "unverified-free-response"),
                                  (response(400, error={"message": "reasoning_effort not supported"}), "unsupported")]:
            self.http.post.side_effect = [fixture]
            self.http.get.side_effect = [auth(), catalog("low")]
            row = self.run_cli("--live", "--provider", bench.ROUTER, "--effort", "low")[-1]
            self.assertEqual(row["status"], expected)

    def test_identical_cases_caps_and_measured_tokens(self):
        data = dict(candidates=[{"finishReason": "STOP", "content": {"parts": [
            {"thought": True, "text": "do-not-record"}, {"text": json.dumps(answer())}]}}],
                    usageMetadata={"thoughtsTokenCount": 750, "candidatesTokenCount": 140})
        self.http.post.side_effect = [reply(), response(200, **data), reply(), response(200, **data)]
        rows = self.run_cli("--live", "--effort", "low", "--max-calls", "4")
        self.assertEqual(rows[-1]["status"], "call-limit")
        self.assertEqual(self.http.post.call_count, 4)
        self.assertEqual([r.get("quality") for r in rows[1:5]], ["control-pass"] * 4)
        for call in self.http.post.call_args_list:
            body = call.kwargs["json"]
            text = body["contents"][0]["parts"][0]["text"] if "contents" in body else body["messages"][0]["content"]
            self.assertEqual(text, bench.sample("NHC")[0])
            self.assertEqual(call.kwargs["timeout"], 60)
        self.assertEqual((rows[2]["visibleTokens"], rows[2]["outputTokens"]), (140, 890))
        self.assertEqual(pe.load_providers()[0]["max_output_tokens"], 4500)

    def test_configured_limits_levels_and_quota(self):
        self.http.post.return_value = response(200, candidates=[dict(finishReason="MAX_TOKENS")])
        for provider, effort in (("gemini-hydrogen", "xhigh"), ("gemini-flash", "high")):
            with self.subTest(provider=provider):
                row = self.run_cli("--provider", provider, "--effort", effort, "--profile", "configured", "--live")[0]
                call = self.http.post.call_args.kwargs
                config = call["json"]["generationConfig"]
                self.assertEqual((config["thinkingConfig"]["thinkingLevel"], config["maxOutputTokens"]),
                                 (effort.upper(), 16000))
                self.assertEqual((row["cap"], row["timeout"], call["timeout"]), (16000, 180, 180))
                self.assertEqual(row["status"], "incomplete:MAX_TOKENS")
                self.assertIsNone(row["reasoningTokens"])
        self.http.post.reset_mock()
        self.http.post.return_value = reply()
        rows = self.run_cli("--provider", "cloudflare-qwen", "--cases", "4", "--live")
        self.assertEqual(self.http.post.call_count, 7)
        self.assertEqual(rows[-1]["status"], "unavailable-or-budget")
        self.assertNotIn("seconds", rows[-1])

    def test_control_distinguishes_raw_null_from_numeric_hallucination(self):
        for symbol in bench.CASES:
            _, sources, segments = bench.sample(symbol)
            expected = .0931 if symbol == "CBAN" else None
            raw = answer(symbol, expected)
            self.assertEqual(bench.checks(json.dumps(raw), sources, segments, symbol), "control-pass")
            wrong = dict(raw, affectedEarningsRatio=None if symbol == "CBAN" else .1)
            if symbol != "CBAN":
                wrong["segmentEvidence"] = None
            self.assertNotEqual(bench.checks(json.dumps(wrong), sources, segments, symbol), "control-pass")

    def test_router_absent_reasoning_metadata_does_not_invent_efforts(self):
        self.http.get.side_effect = [auth(), catalog()]
        result = self.run_cli("--live", "--provider", bench.ROUTER, "--effort", "high")
        self.assertEqual(result[-1]["status"], "not-advertised")
        self.http.post.assert_not_called()

    def test_reported_effort_and_disabled_route_stay_distinct(self):
        self.http.post.return_value = reply()
        self.http.post.return_value.json.return_value["reasoning_effort"] = "medium"
        result = self.run_cli("--live", "--provider", bench.ROUTER, "--effort", "high")[-1]
        self.assertEqual((result["status"], result["reportedEffort"]), ("different-effort", "medium"))
        self.http.post.reset_mock()
        self.http.get.side_effect = [auth(), catalog("low", "medium")]
        self.http.post.return_value = reply(model="do-not-record")
        result = self.run_cli("--live", "--provider", bench.ROUTER)
        self.assertEqual(result[1]["status"], "unverified-free-response")
        self.assertEqual(self.http.post.call_count, 1)
        self.assertNotIn("seconds", result[-1])

    def test_matched_rerun_changes_only_cap(self):
        args = ("--live", "--provider", bench.ROUTER, "--effort", "high", "--profile", "common")
        self.http.post.return_value = reply("length")
        previous = self.run_cli(*args)[-1]
        self.assertEqual((previous["capSignal"], previous["cap"], self.http.post.call_count), ("length", 4000, 1))
        self.http.get.side_effect = [auth(), catalog("high")]
        self.http.post.return_value = reply()
        rerun = self.run_cli(*args, "--output-cap", "8192", "--rerun-reason", previous["capSignal"])[-1]
        self.assertEqual((rerun["cap"], rerun["priorSignal"], rerun["timeout"]), (8192, "length", 60))
        before, after = (call.kwargs["json"].copy() for call in self.http.post.call_args_list)
        self.assertEqual((before.pop("max_tokens"), after.pop("max_tokens")), (4000, 8192))
        self.assertEqual(before, after)
        self.assertEqual(after["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})

    def test_override_rejects_unmatched_or_unsafe_cases_before_network(self):
        args = ("--live", "--provider", "groq-qwen", "--effort", "low", "--rerun-reason", "length")
        with contextlib.redirect_stderr(io.StringIO()):
            for change in (("--cases", "2"), ("--provider", "all"), ("--effort", "supported"),
                           ("--rerun-reason", "none"), ("--rerun-reason", "http-429"),
                           ("--output-cap", "4000"), ("--output-cap", "3999"), ("--output-cap", "7000"),
                           ("--provider", "cloudflare-qwen", "--output-cap", "4021"),
                           ("--provider", "gemini-hydrogen", "--output-cap", "16385")):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    self.run_cli(*args, "--output-cap", "5000", *change)
        self.session.assert_not_called()

    def test_targeted_rerun_preserves_configured_timeout_and_free_counter(self):
        args = ("--live", "--effort", "high", "--profile", "configured", "--output-cap", "16384")
        self.http.post.return_value = response(200, candidates=[dict(finishReason="MAX_TOKENS")])
        row = self.run_cli(*args, "--provider", "gemini-hydrogen", "--rerun-reason", "MAX_TOKENS")[0]
        self.assertEqual((row["cap"], row["timeout"], row["capSignal"]), (16384, 180, "MAX_TOKENS"))
        self.assertEqual(self.http.post.call_args.kwargs["json"]["generationConfig"]["maxOutputTokens"], 16384)
        self.http.get.side_effect = [auth(0), catalog("high")]
        row = self.run_cli(*args, "--provider", bench.ROUTER, "--rerun-reason", "length")[-1]
        self.assertEqual(row["status"], "free-budget")
        self.assertEqual(self.http.post.call_count, 1)

    def test_near_zero_requires_actual_usage_not_just_empty_text(self):
        args = ("--live", "--provider", "groq-qwen", "--effort", "high")
        unknown = reply(raw="")
        del unknown.json.return_value["usage"]["completion_tokens_details"]
        self.http.post.side_effect = [reply(raw=""), unknown, response(429), requests.Timeout()]
        self.assertEqual(self.run_cli(*args)[0]["capSignal"], "near-zero-visible")
        for status in ("invalid-json", "http-429", "timeout"):
            row = self.run_cli(*args)[0]
            self.assertEqual(row["status"], status)
            self.assertNotIn("capSignal", row)
        self.assertEqual(self.http.post.call_count, 4)

    def test_reviewed_profile_uses_exact_wire_settings_for_every_control(self):
        self.http.get.side_effect = [auth(), catalog("max")]
        def receive(url, *, json, **_):
            if "generationConfig" in json:
                return response(200, candidates=[dict(finishReason="MAX_TOKENS")])
            return reply("length")

        self.http.post.side_effect = receive
        rows = self.run_cli("--profile", "reviewed", "--cases", "4", "--live")[1:]
        expected = [("gemini-hydrogen", "high", 8192, 60), ("gemini-hydrogen", "high", 16384, 60),
                    ("gemini-flash", "medium", 8192, 180),
                    (bench.ROUTER, "max", 8192, 60), (bench.ROUTER, "max", 16384, 60)]
        self.assertEqual((len(rows), self.http.post.call_count), (20, 20))
        for index, symbol in enumerate(bench.CASES):
            subset = rows[index * 5:index * 5 + 5]
            self.assertEqual({row["case"] for row in subset}, {symbol})
            self.assertEqual([(r["provider"], r["requested"], r["cap"], r["timeout"]) for r in subset],
                             expected[::-1] if index % 2 else expected)
        for row, call in zip(rows, self.http.post.call_args_list, strict=True):
            body = call.kwargs["json"]
            self.assertEqual(call.kwargs["timeout"], row["timeout"])
            if row["provider"] == bench.ROUTER:
                self.assertEqual((body["model"], body["reasoning"]["effort"], body["max_tokens"]),
                                 (MODEL, "max", row["cap"]))
                self.assertFalse(body["provider"]["allow_fallbacks"])
                self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
                prompt = body["messages"][0]["content"]
            else:
                self.assertIn(row["model"] + ":generateContent", call.args[0])
                gen = body["generationConfig"]
                self.assertEqual(gen["maxOutputTokens"], row["cap"])
                self.assertEqual(gen["thinkingConfig"]["thinkingLevel"], row["requested"].upper())
                prompt = body["contents"][0]["parts"][0]["text"]
            self.assertEqual(prompt, bench.sample(row["case"])[0])
        self.assertEqual(self.http.get.call_count, 2)  # key + one free catalog

    def test_reviewed_route_pair_shares_budget_and_honors_exact_capability(self):
        args = ("--profile", "reviewed", "--provider", bench.ROUTER, "--live")
        self.http.get.side_effect = [auth(1), catalog("max")]
        pair = self.run_cli(*args)[1:]
        self.assertEqual([r["status"] for r in pair], ["validated", "free-budget"])
        self.http.get.side_effect = [auth(), catalog("xhigh")]
        self.assertEqual([r["status"] for r in self.run_cli(*args)[1:]], ["not-advertised"] * 2)
        limited = catalog("max")
        limited.json.return_value["data"][0]["top_provider"] = {"max_completion_tokens": 8192}
        self.http.get.side_effect = [auth(), limited]
        self.assertEqual([r["status"] for r in self.run_cli(*args)[1:]], ["validated", "above-advertised-cap"])
        self.assertEqual(self.http.post.call_count, 2)

    def test_reviewed_profile_no_arbitrary_overrides_or_extra_routes(self):
        args = ("--profile", "reviewed")
        self.assertEqual(len(self.run_cli(*args)), 5)
        self.assertEqual(len(self.run_cli(*args, "--provider", "gemini-flash", "--case-start", "3")), 1)
        with contextlib.redirect_stderr(io.StringIO()):
            for change in (("--provider", "groq-qwen"), ("--provider", "cloudflare-qwen"),
                           ("--output-cap", "9000"), ("--effort", "low"), ("--rerun-reason", "length"),
                           ("--max-calls", "4"), ("--cases", "2"), ("--cases", "3")):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    self.run_cli(*args, "--live", *change)
        self.session.assert_not_called()

    def test_hydrogen_180_changes_only_timeout_for_the_same_four_controls(self):
        args = ("--live", "--provider", "gemini-hydrogen", "--cases", "4", "--max-calls", "8")
        self.http.post.return_value = response(200, candidates=[dict(finishReason="MAX_TOKENS")])
        baseline = self.run_cli(*args, "--profile", "reviewed")
        calls = self.http.post.call_args_list[:]
        self.http.post.reset_mock()
        rows = self.run_cli(*args, "--profile", "hydrogen-180")
        self.assertEqual([row["case"] for row in rows], [case for case in bench.CASES for _ in range(2)])
        self.assertEqual([row["cap"] for row in rows], [8192, 16384, 16384, 8192] * 2)
        self.assertEqual([row["timeout"] for row in baseline], [60] * 8)
        for row, old, new in zip(rows, calls, self.http.post.call_args_list, strict=True):
            self.assertEqual((row["requested"], row["timeout"]), ("high", 180))
            self.assertIn("gemini-4-hydrogen:generateContent", new.args[0])
            self.assertEqual((old.kwargs["timeout"], new.kwargs["timeout"]), (60, 180))
            self.assertEqual(old.kwargs["json"], new.kwargs["json"])
            gen = new.kwargs["json"]["generationConfig"]
            self.assertEqual(gen["thinkingConfig"], {"thinkingLevel": "HIGH", "includeThoughts": False})
            self.assertEqual(gen["maxOutputTokens"], row["cap"])
        self.http.get.assert_not_called()

    def test_hydrogen_180_keeps_route_and_budget_guards(self):
        args = ("--profile", "hydrogen-180", "--provider", "gemini-hydrogen", "--live", "--cases", "4")
        with contextlib.redirect_stderr(io.StringIO()):
            for change in (("--provider", "all"), ("--provider", "gemini-flash"), ("--provider", bench.ROUTER),
                           ("--output-cap", "16384"), ("--effort", "xhigh"), ("--rerun-reason", "length"),
                           ("--max-calls", "7")):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    self.run_cli(*args, *change)
        self.session.assert_not_called()
        moment, row = pe.now(), next(r for r in pe.load_providers() if r["id"] == "gemini-hydrogen")
        state = pe.empty_budget(moment)
        state["windows"][pe.quota_key(row)] = dict(day=pe.quota_day(row, moment), used=17, tokens=1)
        self.http.post.return_value = response(200, candidates=[dict(finishReason="MAX_TOKENS")])
        with patch.object(pe, "budget_state", return_value=state):
            rows = self.run_cli(*args)
        self.assertEqual(self.http.post.call_count, 1)
        self.assertEqual([r["status"] for r in rows], ["incomplete:MAX_TOKENS"] + ["unavailable-or-budget"] * 7)

    def make_recipient(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cert, key = directory / "public.pem", directory / "private.pem"
        subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "1",
                        "-subj", "/CN=offline-control", "-keyout", key, "-out", cert], check=True,
                       capture_output=True, env={"LC_ALL": "C"})
        os.environ["REVIEW_CERTIFICATE"] = base64.b64encode(cert.read_bytes()).decode("ascii")
        return key

    def test_encrypted_review_is_bound_to_case_and_contains_final_fields_only(self):
        key = self.make_recipient()
        answers = [answer(), dict(answer(), news=[dict(url="https://not-in-input", date="2026-01-01")])]
        self.http.post.side_effect = [response(200, candidates=[{"finishReason": "STOP", "content": {"parts": [
            {"thought": True, "text": "private-thought"}, {"text": json.dumps(body)}]}}]) for body in answers]
        output = io.StringIO()
        summary = key.parent / "summary.md"
        os.environ["GITHUB_STEP_SUMMARY"] = str(summary)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            bench.main(["--live", "--profile", "hydrogen-180", "--provider", "gemini-hydrogen"])
        logs = output.getvalue() + summary.read_text()
        for forbidden in ("private-thought", "do-not-record", "https://not-in-input", "PRIVATE KEY", "fake"):
            self.assertNotIn(forbidden, logs)
        first, second, rows = map(json.loads, output.getvalue().splitlines())
        self.assertEqual([r["status"] for r in rows], ["validated", "validation:citation-not-in-input"])
        for packet, row, expected in zip([first, second], rows, answers, strict=True):
            self.assertEqual(set(packet), {"case", "cap", "status", "encryptedAnswer"})
            self.assertNotIn("encryptedAnswer", row)
            decoded = subprocess.run(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                                      "-inkey", key], input=base64.b64decode(packet["encryptedAnswer"]),
                                     capture_output=True, env={"LC_ALL": "C"}, check=True)
            reference = {k: row[k] for k in ("case", "model", "requested", "cap", "timeout", "seconds")}
            self.assertEqual(json.loads(decoded.stdout), dict(reference, answer=expected))

    def test_no_capture_on_timeout_malformed_or_unrequested(self):
        args = ("--live", "--profile", "reviewed", "--provider", "gemini-hydrogen")
        self.http.post.return_value = response(200, candidates=[{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps(answer())}]}}])
        with patch.object(bench, "openssl", side_effect=AssertionError("not requested")):
            rows = self.run_cli(*args)
            self.assertTrue(all("encryptedAnswer" not in row for row in rows))
        self.make_recipient()
        self.http.post.side_effect = [response(200, candidates=[{"finishReason": "STOP", "content": {
            "parts": [{"text": "do-not-record"}]}}]), requests.Timeout("do-not-record")]
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            bench.main(list(args))
        self.assertNotIn("do-not-record", output.getvalue())
        first, second, _ = map(json.loads, output.getvalue().splitlines())
        self.assertEqual([r["status"] for r in [first, second]], ["invalid-json", "timeout"])
        self.assertEqual([r["encryptedAnswer"] for r in [first, second]], [None, None])

    def test_invalid_or_out_of_scope_recipient_fails_before_network(self):
        key = self.make_recipient()
        encoded = os.environ["REVIEW_CERTIFICATE"]
        args = ("--live", "--profile", "reviewed", "--provider", "gemini-hydrogen")
        for change in (("--profile", "common"), ("--profile", "configured"),
                       ("--provider", "gemini-flash"), ("--provider", "all")):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                self.run_cli(*args, *change)
        for value in ("malformed", "x" * 8193, base64.b64encode(key.read_bytes()).decode(),
                      base64.b64encode(base64.b64decode(encoded) * 2).decode()):
            os.environ["REVIEW_CERTIFICATE"] = value
            with self.assertRaises(SystemExit):
                self.run_cli(*args)
        self.session.assert_not_called()

    def test_manual_only_workflow(self):
        workflow = Path(".github/workflows/conservative-pe-benchmark.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertNotIn("publish ", workflow)

    def test_paired_workflow_limits_inputs_and_secrets(self):
        paired = Path(".github/workflows/conservative-pe-hydrogen-compare.yml").read_text()
        self.assertIn("options: [hydrogen-180, reviewed]", paired)
        self.assertIn("default: hydrogen-180", paired)
        self.assertIn("group: conservative-pe-benchmark", paired)
        self.assertIn("--provider gemini-hydrogen --effort supported", paired)
        self.assertIn("--max-calls 8", paired)
        self.assertIn("REVIEW_CERTIFICATE: ${{ inputs.review_certificate }}", paired)
        self.assertEqual(paired.count("secrets."), 1)
        self.assertIn("inputs.live && secrets.GEMINI_API_KEY", paired)
        self.assertNotIn("upload-artifact", paired)

    def muse(self, setting, *options):
        output = io.StringIO()
        os.environ["OPENROUTER_API_KEY"] = "synthetic-api-credential"
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            bench.main(["--live", "--provider", bench.ROUTER, "--profile", "muse-free",
                        "--muse-setting", setting, *options])
        for marker in ("synthetic-api-credential", "do-not-record", "hidden-reasoning"):
            self.assertNotIn(marker, output.getvalue())
        *packets, rows = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(len(packets), len(rows) - 1)  # auth has no answer
        return packets, rows[1:]

    def test_muse_exact_controls_and_sealed_final_only(self):
        key = self.make_recipient()
        self.http.get.side_effect = [auth(50), catalog("minimal", "low", "medium")]
        self.http.post.return_value.json.return_value["choices"][0]["message"]["reasoning"] = "hidden-reasoning"
        packets, rows = self.muse("lower", "--cases", "4")
        self.assertEqual((len(rows), self.http.post.call_count, self.http.get.call_count), (16, 16, 2))
        order = ["default", "minimal", "low", "medium"]
        self.assertEqual([r["requested"] for r in rows], (order + order[::-1]) * 2)
        self.assertEqual([r["case"] for r in rows], [symbol for symbol in bench.CASES for _ in order])
        for packet, row, call in zip(packets, rows, self.http.post.call_args_list, strict=True):
            self.assertTrue(row["attempted"])
            self.assertEqual((packet["requested"], packet["case"]), (row["requested"], row["case"]))
            body = call.kwargs["json"]
            self.assertEqual((body["model"], body["max_tokens"], call.kwargs["timeout"]),
                             ("meta/muse-ember-1.1:free", 8192, 60))
            self.assertEqual(body["messages"][0]["content"], bench.sample(row["case"])[0])
            self.assertFalse(body["provider"]["allow_fallbacks"])
            self.assertTrue(body["provider"]["require_parameters"])
            self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
            if row["requested"] == "default":
                self.assertNotIn("reasoning", body)
            else:
                self.assertEqual(body["reasoning"], {"effort": row["requested"], "exclude": True})
        decoded = subprocess.run(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                                  "-inkey", key], input=base64.b64decode(packets[1]["encryptedAnswer"]),
                                 capture_output=True, env={"LC_ALL": "C"}, check=True)
        expected = {k: rows[1][k] for k in ("case", "model", "requested", "cap", "timeout", "seconds")}
        self.assertEqual(json.loads(decoded.stdout), dict(expected, answer=answer()))

    def test_muse_429_ends_block_without_retries_or_extra_evidence(self):
        self.make_recipient()
        self.http.get.side_effect = [auth(50), catalog("high", "max")]
        self.http.post.side_effect = [reply(), response(429)]
        packets, rows = self.muse("upper", "--cases", "4")
        self.assertEqual(self.http.post.call_count, 2)
        self.assertEqual([r["status"] for r in rows[:3]], ["validated", "not-advertised", "http-429"])
        self.assertTrue(all(r["status"] == ("not-advertised" if r["requested"] == "xhigh"
                                             else "not-attempted:rate-limit") for r in rows[3:]))
        self.assertTrue(all(not r["attempted"] and "seconds" not in r for r in rows[3:]))
        self.assertTrue(all(p["encryptedAnswer"] is None for p in packets[1:]))
        self.http.get.side_effect = [auth(), catalog("max")]
        self.http.post.side_effect = [reply()]
        _, resumed = self.muse("max", "--case-start", "2", "--cases", "1")
        self.assertEqual([(r["case"], r["requested"], r["cap"]) for r in resumed], [("CBAN", "max", 8192)])

    def test_muse_strict_capability_and_zero_charge(self):
        self.make_recipient()
        smaller = catalog("max")
        smaller.json.return_value["data"][0]["top_provider"] = {"max_completion_tokens": 8192}
        self.http.get.side_effect = [auth(), smaller, auth(), catalog("max"), auth(1), catalog("max")]
        _, failed = self.muse("max-16384")
        self.assertEqual(failed[0]["status"], "above-advertised-cap")
        self.http.post.assert_not_called()
        nonzero = reply()
        nonzero.json.return_value["usage"]["cost"] = 0.01
        self.http.post.side_effect = [nonzero, reply()]
        packets, failed = self.muse("max-16384", "--cases", "2")
        self.assertEqual([r["status"] for r in failed], ["unverified-free-response", "not-attempted:free-unverified"])
        self.assertTrue(all(p["encryptedAnswer"] is None for p in packets))
        _, ok = self.muse("max-16384", "--cases", "2")
        self.assertEqual([r["status"] for r in ok], ["validated", "free-budget"])
        self.assertEqual(self.http.post.call_count, 2)
        wire = self.http.post.call_args.kwargs["json"]
        self.assertEqual((wire["max_tokens"], wire["reasoning"]["effort"]), (16384, "max"))

    def test_muse_requires_explicit_live_review_and_pinned_settings(self):
        args = ("--profile", "muse-free", "--provider", bench.ROUTER, "--muse-setting", "upper")
        self.assertEqual(len(self.run_cli(*args)), 3)
        with self.assertRaises(SystemExit):
            self.run_cli(*args, "--live")  # no certificate
        with contextlib.redirect_stderr(io.StringIO()):
            for change in (("--provider", "all"), ("--provider", "gemini-hydrogen"),
                           ("--muse-setting", "none"), ("--profile", "reviewed"),
                           ("--output-cap", "8192"), ("--effort", "high"), ("--auth-only",)):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    self.run_cli(*args, "--live", *change)
        self.session.assert_not_called()
        workflow = Path(".github/workflows/conservative-pe-muse-compare.yml").read_text()
        self.assertIn("--provider openrouter-free --profile muse-free", workflow)
        self.assertIn("--max-calls 16", workflow)
        self.assertEqual(workflow.count("secrets."), 2)
        self.assertIn("inputs.live && secrets.OPENROUTER_API_KEY", workflow)
        self.assertIn("inputs.live && inputs.setting == 'max-16000-180' && secrets.CONSERVATIVE_PE_FREE_REVIEW", workflow)
        self.assertNotIn("GEMINI_API_KEY", workflow)
        self.assertIn("--profile sealed-review", workflow)
        self.assertIn("group: conservative-pe-benchmark", workflow)
        self.assertNotIn("upload-artifact", workflow)

    def test_sealed_cells_are_fixed_offline_and_direct_live_is_not_allowed(self):
        args = ("--profile", "sealed-review", "--cases", "4")
        rows = self.run_cli(*args, "--provider", bench.ROUTER)
        self.assertEqual([(r["case"], r["model"], r["requested"], r["cap"], r["timeout"]) for r in rows],
                         [(symbol, MODEL, "max", 16000, 180) for symbol in bench.CASES])
        self.assertTrue(all(not row["attempted"] for row in rows))
        with self.assertRaises(SystemExit):
            self.run_cli(*args, "--provider", bench.ROUTER, "--live")
        self.make_recipient()
        with contextlib.redirect_stderr(io.StringIO()):
            for change in (("--provider", "gemini-direct-high"), ("--provider", "gemini-flash"),
                           ("--provider", "all"), ("--provider", "gemini-hydrogen"), ("--effort", "max"),
                           ("--muse-setting", "max"), ("--max-calls", "3"), ("--case-start", "2"),
                           ("--output-cap", "16384"), ("--rerun-reason", "length"), ("--auth-only",)):
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    self.run_cli(*args, "--provider", bench.ROUTER, "--live", *change)
        self.session.assert_not_called()
        self.assertIn("Legacy aggregate only", bench.summary([{"provider": "gemini-flash", "case": "NHC"}], "reviewed"))

    def fixed_review(self):
        import test_conservative_pe_pool as f
        self.enterContext(patch.object(pe, "now", return_value=f.NOW))
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        profile = f.reviewed(MODEL)
        profile["candidate"].update(cap=16384, timeout=180, effort="max")
        profile["rating"]["effort"] = "max"
        profile["terms"].update(maxOutput=16384, efforts=["max"])
        model, detail = f.catalog(profile)
        model["reasoning"]["supported_efforts"] = ["max"]
        detail["endpoints"][0]["max_completion_tokens"] = 16384
        self.enterContext(patch.object(f.pool.catalog, "read_catalog", return_value=(f.STAMP, [model])))
        self.enterContext(patch.object(f.pool.catalog, "get_data", return_value=detail))
        os.environ.update(OPENROUTER_API_KEY=f.KEY, CONSERVATIVE_PE_FREE_REVIEW=json.dumps(f.evidence(profile)),
                          CONSERVATIVE_PE_OPENROUTER_ENABLED="1")
        self.http.get.side_effect = None
        self.http.get.return_value = f.quota(4)
        return model

    def sealed(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            bench.main(["--profile", "sealed-review", "--provider", bench.ROUTER, "--cases", "4", "--live"])
        *packets, rows = map(json.loads, output.getvalue().splitlines())
        for marker in ("do-not-record", "private-decision", "fictional-noncredential", "hidden-reasoning",
                       "PRIVATE KEY", "private-index"):
            self.assertNotIn(marker, output.getvalue() + bench.summary(rows, "sealed-review"))
        return packets, rows

    @staticmethod
    def trial_reply(symbol, cost=0):
        import test_conservative_pe_pool as f
        body = f.receipt()
        body.update(model=MODEL, reasoning_effort="max")
        meta = body["openrouter_metadata"]
        meta["requested"] = meta["attempts"][0]["model"] = meta["endpoints"]["available"][0]["model"] = MODEL
        body["usage"]["cost"] = cost
        final = answer(symbol, .0931 if symbol == "CBAN" else None)
        body["choices"][0]["message"].update(content=json.dumps(final), reasoning="hidden-reasoning")
        result = f.response(body)
        result.json.return_value = body
        return result

    def test_sealed_controls_use_reviewed_zero_cost_leaf_and_exact_smaller_cap(self):
        key = self.make_recipient()
        self.fixed_review()
        self.http.post.side_effect = [self.trial_reply(symbol) for symbol in bench.CASES]
        packets, rows = self.sealed()
        self.assertEqual([r["status"] for r in rows], ["validated"] * 4)
        self.assertEqual(self.http.get.call_count, 5)  # initial + after every reservation
        for row, packet, call in zip(rows, packets, self.http.post.call_args_list, strict=True):
            body = call.kwargs["json"]
            self.assertEqual((body["model"], body["max_tokens"], call.kwargs["timeout"]), (MODEL, 16000, 180))
            self.assertEqual(body["reasoning"], dict(effort="max", exclude=True))
            self.assertEqual(body["provider"], dict(only=["example/one"], allow_fallbacks=False,
                             require_parameters=True, max_price=dict(prompt=0, completion=0, request=0)))
            self.assertEqual(body["messages"][0]["content"], bench.sample(row["case"])[0])
            decoded = subprocess.run(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                                      "-inkey", key], input=base64.b64decode(packet["encryptedAnswer"]),
                                     capture_output=True, env={"LC_ALL": "C"}, check=True)
            expected = {k: row[k] for k in ("case", "model", "requested", "cap", "timeout", "seconds")}
            expected["answer"] = answer(row["case"], .0931 if row["case"] == "CBAN" else None)
            self.assertEqual(json.loads(decoded.stdout), expected)

    def test_sealed_review_fail_closed_before_and_after_post(self):
        import test_conservative_pe_pool as f
        self.make_recipient()
        model = self.fixed_review()
        del model["pricing"]["internal_reasoning"]
        self.assertEqual(self.sealed()[1][0]["status"], "free-review:unqualified")
        model["pricing"]["internal_reasoning"] = "0"
        self.http.get.side_effect = [f.quota(4), f.quota(0)]
        self.assertEqual(self.sealed()[1][0]["status"], "free-recheck-blocked")
        self.http.post.assert_not_called()
        self.http.get.side_effect = None
        for first, reason in ((self.trial_reply("NHC", .01), "unverified-free-response"),
                              (response(429), "http-429")):
            self.http.post.side_effect = [first]
            packets, rows = self.sealed()
            self.assertEqual(rows[0]["status"], reason)
            self.assertEqual(sum(row["attempted"] for row in rows), 1)
            self.assertTrue(all(p["encryptedAnswer"] is None for p in packets))
        self.http.post.side_effect = [self.trial_reply("NHC")]
        with patch.object(bench, "encrypted_answer", return_value=None):
            packets, rows = self.sealed()
        self.assertEqual(rows[0]["status"], "capture-failed")
        self.assertTrue(all(p["encryptedAnswer"] is None for p in packets))
