"""Manual OrcaRouter / Zro free fill and blind comparison: offline HTTP only."""
from contextlib import redirect_stdout
from io import StringIO
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

from scripts import conservative_pe_free_fill as fill
from scripts import conservative_pe_ember_fill as ember
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, response

pe = fill.pe
KEY = "not-a-real-credential"
ENV = {pe.ORCA_SECRET: KEY, pe.ZRO_SECRET: KEY}


def company(symbol, market="US"):
    return dict(PUBLIC, symbol=symbol, market=market)


def completion(model, **changes):
    payload = dict(model=model, choices=[{"finish_reason": "stop", "message": {"content": json.dumps(ANSWER)}}])
    return response(payload={**payload, **changes})


RECEIPT_ID = "20261216223524-test-only"
UPSTREAM_1214 = "deepseek-v4-1-flash-261214"


def orca_1214_response(model, usage, headers=None):
    # A real Response exercises JSON's decimal decoder and case-insensitive headers.
    raw = completion(model).json()
    output = requests.Response()
    output.status_code = 200
    output.headers.update(headers if headers is not None else {"x-orca-request-id": RECEIPT_ID})
    encoded = json.dumps(raw)
    output._content = (encoded[:-1] + ', "usage": ' + usage + "}").encode("utf-8")
    return output


def settled_1214(cost=0, **changes):
    return response(payload={"data": dict(id=RECEIPT_ID, model=UPSTREAM_1214,
                                          cost_currency="USD", total_cost=cost) | changes})


def free_catalog_row(**changes):
    return dict(model_name=pe.ORCA_1214_FREE_MODEL, quota_type=1, is_free_tier=True,
                free_base_model=pe.ORCA_1214_FREE_MODEL.removesuffix("-free"),
                model_price=0, model_ratio=0, completion_ratio=0) | changes


def evidence(c, *args, **kwargs):
    return dict(c, companyName="Test Inc."), NEWS, SEGMENTS


class RouteTests(unittest.TestCase):
    def test_bare_upstream_model_name_is_accepted_but_other_models_are_not(self):
        requested = "tencent/hy4-preview-free"
        for actual in ("hy4", "hy4-preview", "tencent/hy4-preview", "tencent/hy4-preview-free", "hy4-20261201"):
            self.assertTrue(pe.orcarouter_model_matches(actual, requested), actual)
        for actual in ("hy5", "hy4-pro", "tencent/hy4-pro", "hy3", "deepseek-v4.1-flash", "", None):
            self.assertFalse(pe.orcarouter_model_matches(actual, requested), actual)
        self.assertTrue(pe.orcarouter_model_matches("deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash-free"))

    def test_v41_month_day_snapshot_counts_as_the_free_model(self):
        requested = "deepseek/deepseek-v4.1-flash-free"
        for actual in ("deepseek-v4.1-flash-1214", "deepseek-v4.1-flash-0910", "deepseek/deepseek-v4.1-flash-1214"):
            self.assertTrue(pe.orcarouter_model_matches(actual, requested), actual)
        for actual in ("deepseek-v4.1-flash-12", "deepseek-v4.1-flash-121", "deepseek-v4.1-flash-pro-1214",
                       "deepseek-v4.2-flash-1214", "deepseek-v4.1-flash-1214x"):
            self.assertFalse(pe.orcarouter_model_matches(actual, requested), actual)

    def test_route_effort_32000_tokens_and_300_seconds(self):
        for name in fill.ROUTES:
            row = fill.route_row(name, 50)
            pe.check_openrouter(row)
            self.assertEqual((row["reasoning_effort"], row["max_output_tokens"], row["timeout_seconds"]),
                             ("max", 32000, 300))
            self.assertEqual(row["model"], fill.ROUTES[name][1])

    def test_orca_1214_checks_live_exact_free_catalog_without_credentials(self):
        session = Mock()
        exact = free_catalog_row()
        session.get.return_value = response(payload={"data": [exact]})
        fill.require_pinned_1214_free(session)
        session.get.assert_called_once_with(fill.ORCA_PRICING_URL, timeout=15, allow_redirects=False)
        for rows in ([], [exact, exact], [free_catalog_row(model_name="deepseek/deepseek-v4.1-flash-free")],
                     [free_catalog_row(is_free_tier=1)], [free_catalog_row(quota_type=0)],
                     [free_catalog_row(free_base_model="deepseek/deepseek-v4.1-flash-0910")],
                     [free_catalog_row(model_price="0.01")], [free_catalog_row(cache_ratio=.01)],
                     [free_catalog_row(completion_ratio=None)], [{k:v for k,v in exact.items() if k != "model_price"}]):
            session.get.return_value = response(payload={"data": rows})
            with self.assertRaisesRegex(pe.Invalid, "zero-price catalog unavailable"):
                fill.require_pinned_1214_free(session)
        session.get.side_effect = fill.requests.ConnectionError()
        with self.assertRaisesRegex(pe.Invalid, "zero-price catalog unavailable"):
            fill.require_pinned_1214_free(session)
        session.post.assert_not_called()

    def test_1214_receipt_requires_gateway_inline_zero_and_the_pinned_model_identity(self):
        pinned = pe.ORCA_1214_FREE_MODEL
        zero = '{"cost_usd":0}'
        cases = [
            (pinned, zero, None, "exact-free-alias"),
            (UPSTREAM_1214, '{"cost_usd":0.000000,"cost":0}', None, "observed-1214-snapshot"),
            (pinned, '{"cost_usd":0e-400}', None, "exact-free-alias"),
            # No inline cost: OrcaRouter omits it for this model; the owner confirmed $0 on 2026-12-16.
            (UPSTREAM_1214, '{"cost":0}', None, "observed-1214-snapshot-owner-confirmed-free"),
            (pinned, '{}', None, "exact-free-alias-owner-confirmed-free"),
            (pinned, 'null', None, "exact-free-alias-owner-confirmed-free"),
            (pinned.removesuffix("-free"), zero, None, "unrecognized-model"),
            (pinned.replace("1214", "0910"), zero, None, "unrecognized-model"),
            (pinned.replace("1214", "1215"), zero, None, "unrecognized-model"),
            (pinned.replace("deepseek/", "unknown/"), zero, None, "unrecognized-model"),
            (pinned.replace("-1214", ""), zero, None, "unrecognized-model"),
            (UPSTREAM_1214.replace("261214", "261215"), zero, None, "unrecognized-model"),
            (KEY, zero, None, "unrecognized-model"),
            (UPSTREAM_1214, '{"cost":0.001}', None, "conflicting-legacy-cost"),
            (pinned, '{"cost":"0.01"}', None, "conflicting-legacy-cost"),
            (pinned, '{"cost_usd":"0.00"}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":null}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":false}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":NaN}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":Infinity}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":[]}', None, "invalid-inline-cost"),
            (pinned, '{"cost_usd":0.001}', None, "nonzero-inline-cost"),
            (UPSTREAM_1214, '{"cost_usd":1e-400}', None, "nonzero-inline-cost"),
            (UPSTREAM_1214, '{"cost_usd":-0.1}', None, "nonzero-inline-cost"),
            (pinned, '{"cost_usd":0,"cost":0.001}', None, "conflicting-legacy-cost"),
            (pinned, '{"cost_usd":0.001,"cost_usd":0}', None, "invalid-json"),
            (pinned, zero, {}, "missing-or-invalid-request-id"),
            (pinned, zero, {"X-Orca-Request-Id": "invalid,duplicate"}, "missing-or-invalid-request-id"),
            (pinned, zero, {"X-Orca-Request-Id": "a" * 129}, "missing-or-invalid-request-id"),
        ]
        for routed_header in ("X-Orca-Router", "X-Orca-Resolved-Model", "X-Orca-Session-Tier",
                              "X-Orca-Fallback-Level", "X-Orca-Fallback-Model"):
            cases.append((UPSTREAM_1214, zero, {"x-orca-request-id": RECEIPT_ID, routed_header: KEY},
                          "unexpected-routing"))
        for actual, usage, headers, tag in cases:
            with self.subTest(tag=tag, usage=usage, headers=headers):
                session = Mock()
                session.post.return_value = orca_1214_response(actual, usage, headers)
                session.get.return_value = settled_1214()
                p = fill.make_providers(session, ENV, fill.ORCA_1214_ROUTE, 10, 10_000, current=lambda: NOW,
                                        clock=lambda: 0, sleep=Mock())
                with redirect_stdout(StringIO()) as log:
                    if tag.startswith(("exact-free-alias", "observed-1214-snapshot")):
                        value = p.analyze(*evidence(company("A")))
                        self.assertEqual(value["model"], actual)
                        self.assertIn(f"outcome=verified-zero-settled tag={tag}", log.getvalue())
                        self.assertEqual((value["modelRevision"], value["modelEffort"]), ("1214", "max"))
                    else:
                        why = "invalid-json" if tag == "invalid-json" else "unverified-free-response"
                        with self.assertRaisesRegex(pe.ProviderInvalid, why):
                            p.analyze(*evidence(company("A")))
                        if tag != "invalid-json":
                            self.assertIn(f"outcome=rejected tag={tag}", log.getvalue())
                        self.assertIn(pe.ORCA_ROUTE, p.disabled)
                self.assertNotIn(KEY, log.getvalue())
                self.assertNotIn(RECEIPT_ID, log.getvalue())
                call = session.post.call_args
                self.assertEqual(call.args[0], pe.ORCA_BASE + "/chat/completions")
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertEqual(call.kwargs["headers"]["X-OrcaRouter-Include-Cost"], "true")
                self.assertEqual(call.kwargs["json"]["model"], pinned)
                self.assertEqual(call.kwargs["json"]["reasoning_effort"], "max")
                self.assertEqual(call.kwargs["json"]["max_tokens"], 32000)
                self.assertNotIn("models", call.kwargs["json"])
                self.assertNotIn("provider", call.kwargs["json"])
                if tag.startswith(("exact-free-alias", "observed-1214-snapshot")):
                    session.get.assert_called_once_with(pe.ORCA_BASE + "/generation", params={"id": RECEIPT_ID},
                                                       headers={"Authorization": "Bearer " + KEY},
                                                       timeout=15, allow_redirects=False)
                else:
                    session.get.assert_not_called()
                self.assertEqual(session.post.call_count, 1)

    def test_1214_hourly_writes_only_with_supported_identity_and_zero_receipt(self):
        for usage, settlement, allowed in (('{"cost_usd":0}', 0, True), ('{"cost":0}', 0, True),
                                           ('{"cost":0.01}', 0, False), ('{"cost_usd":0.001}', 0, False),
                                           ('{"cost_usd":0}', 0.001, False), ('{}', False, False)):
            with self.subTest(usage=usage, settlement=settlement), TemporaryDirectory() as directory:
                output = Path(directory)
                flag = output / "github-output.txt"
                env = dict(ENV, FREE_FILL_CONFIRMED="1", FREE_FILL_DELIVERY="1", GITHUB_OUTPUT=str(flag))
                with patch.dict(fill.os.environ, env, clear=True), patch.object(pe, "OUTPUT", output), \
                        patch.object(pe, "now", return_value=NOW), \
                        patch.object(pe, "select_public", return_value={"A": company("A")}), \
                        patch.object(pe, "SecSegments"), patch.object(fill.requests, "Session") as factory, \
                        patch.object(pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()):
                    s = factory.return_value
                    s.get.side_effect = [response(payload={"data": [free_catalog_row()]}), settled_1214(settlement)]
                    s.post.return_value = orca_1214_response(UPSTREAM_1214, usage)
                    fill.main(["--selector", "x", "--mode", "fill", "--routes", "orca-hy4", "--max-calls", "10",
                               "--replace-lower-score", "--replace-stale"])
                self.assertEqual(s.get.call_args_list[0].args[0], fill.ORCA_PRICING_URL)
                s.post.assert_called_once()
                inline_positive = any(v > 0 for v in json.loads(usage).values())
                self.assertEqual([step[0] for step in s.method_calls],
                                 ["get", "post"] if inline_positive else ["get", "post", "get"])
                self.assertEqual(flag.read_text(), f"publish_reports={str(allowed).lower()}\n")
                report = output / "A.json"
                self.assertEqual(report.is_file(), allowed)
                if allowed:
                    written = json.loads(report.read_text())
                    self.assertEqual((written["model"], written["modelRevision"], written["modelEffort"]),
                                     (UPSTREAM_1214, "1214", "max"))

    def test_pinned_settlement_read_verifies_same_identity_and_retries_early_404_only(self):
        for sequence, ok in (
                ([response(404), settled_1214()], True),
                ([response(404), response(404)], False),
                ([settled_1214(id=KEY)], False),
                ([settled_1214(model=pe.ORCA_1214_FREE_MODEL.removesuffix("-free"))], False),
                ([settled_1214(cost_currency="TWD")], False),
                ([settled_1214(cost="0")], False)):
            with self.subTest(ok=ok, n=len(sequence)):
                session, sleep = Mock(), Mock()
                session.get.side_effect = sequence
                self.assertIs(pe.orca_1214_settled_zero(session, "Bearer " + KEY, RECEIPT_ID,
                                                        deadline=100, clock=lambda: 0, sleep=sleep), ok)
                self.assertEqual(session.get.call_count, len(sequence))
                session.post.assert_not_called()
                if len(sequence) > 1:
                    sleep.assert_called_once_with(2)

    def test_pinned_step_down_once_and_preserves_existing_policy(self):
        from scripts import conservative_pe_replacement as policy

        for failure, kind, cap, second_error, expected in (
                (response(429, headers={"Retry-After": "75"}), "missing", 2, False, ["max", "high"]),
                (requests.Timeout(), "missing", 2, False, ["max", "high"]),
                (response(429), "missing", 2, True, ["max", "high"]),
                (response(429), "missing", 1, False, ["max"]),
                (response(429, headers={"Retry-After": "1800"}), "missing", 2, False, ["max"]),
                (response(429, payload={"error": {"metadata": {"retry_after_seconds": 1800}}}),
                 "missing", 2, False, ["max"]),
                (response(429, headers={"Retry-After": "75"},
                          payload={"error": {"metadata": {"retry_after_seconds": 1800}}}),
                 "missing", 2, False, ["max"]),
                (response(429, headers={"Retry-After": "1800"},
                          payload={"error": {"metadata": {"retry_after_seconds": 75}}}),
                 "missing", 2, False, ["max"]),
                (response(402), "missing", 2, False, ["max"]),
                (response(429, payload={"error": {"metadata": {"reason": "err_free_access_denied"}}}),
                 "missing", 2, False, ["max"]),
                (response(503), "missing", 2, False, ["max"]),
                (response(429), "lower-score", 2, False, ["max"])):
            with self.subTest(kind=kind, cap=cap, expected=expected), TemporaryDirectory() as directory:
                session, sleep = Mock(), Mock()
                session.post.side_effect = [failure, response(429) if second_error
                                            else orca_1214_response(UPSTREAM_1214, '{"cost_usd":0}')]
                providers = fill.make_providers(session, ENV, fill.ORCA_1214_ROUTE, cap, 10_000,
                                                current=lambda: NOW, clock=lambda: 0, sleep=Mock())
                book = policy.load()
                route, lower = ember.registry_route(book, fill.ORCA_1214_ROUTE, pe.ORCA_1214_FREE_MODEL, "max", NOW)
                output = Path(directory)
                report = output / "A.json"
                prior = dict(model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=NOW.isoformat())
                if kind == "lower-score":
                    report.write_text(json.dumps(prior))
                with patch.object(pe, "now", return_value=NOW), patch.object(
                        pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()):
                    ember.run([(kind, company("A"))], output, session, None, providers, current=lambda: NOW,
                              sleep=sleep, effort="max", still=ember.checker(route, book), lower=lower,
                              bounded_429_step=lambda providers=providers: fill.pinned_429_wait(providers, pe.ORCA_ROUTE))
                self.assertEqual([c.kwargs["json"]["reasoning_effort"] for c in session.post.call_args_list], expected)
                for call in session.post.call_args_list:
                    self.assertEqual(call.kwargs["json"]["model"], pe.ORCA_1214_FREE_MODEL)
                if len(expected) == 2 and not second_error:
                    written = json.loads(report.read_text())
                    self.assertEqual((written["modelEffort"], written["modelRevision"]), ("high", "1214"))
                    self.assertIsNone(policy.report_score(book, written))
                    if not isinstance(failure, requests.Timeout):
                        sleep.assert_called_once_with(80)
                elif kind == "lower-score":
                    self.assertEqual(json.loads(report.read_text()), prior)
                else:
                    self.assertFalse(report.exists())
                session.get.assert_not_called()

    def test_validator_still_rejects_out_of_range_limits(self):
        row = fill.route_row("orca-hy4", 50)
        for bad in (dict(timeout_seconds=301), dict(reasoning_effort="ultra"), dict(daily_limit=51),
                    dict(max_output_tokens=32769), dict(model="tencent/hy4-preview")):
            with self.assertRaises(pe.Invalid):
                pe.check_openrouter(dict(row, **bad))
        with self.assertRaises(pe.Invalid):
            pe.check_openrouter(dict(fill.route_row("zro-v41", 50), model="auto"))
        # The daily routes send no reasoning effort.
        daily = pe.aa_orcarouter_provider("tencent/hy4-preview-free")
        self.assertNotIn("reasoning_effort", daily)
        self.assertEqual((daily["timeout_seconds"], daily["max_output_tokens"]), (300, 32768))

    def test_request_body_asks_for_max_effort_and_32000_tokens(self):
        session = Mock()
        session.post.return_value = completion("tencent/hy4-preview-free")
        providers = fill.make_providers(session, ENV, "orca-hy4", 5, 10_000, current=lambda: NOW,
                                        clock=lambda: 0, sleep=Mock())
        with redirect_stdout(StringIO()):
            providers.analyze(*evidence(company("A")))
        call = session.post.call_args
        self.assertEqual(call.args[0], pe.ORCA_BASE + "/chat/completions")
        self.assertEqual((call.kwargs["json"]["reasoning_effort"], call.kwargs["json"]["max_tokens"]), ("max", 32000))
        self.assertEqual(call.kwargs["json"]["model"], "tencent/hy4-preview-free")


class CompareTests(unittest.TestCase):
    def test_saves_each_route_answer_and_the_qwen_report_without_touching_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output, out = root / "reports", root / "compare"
            output.mkdir()
            original = json.dumps(dict(provider="groq-qwen", model="qwen/qwen3.8-27b"))
            (output / "QW.json").write_text(original)
            sessions = {name: Mock() for name in ("orca-hy4", "orca-v41")}
            sessions["orca-hy4"].post.return_value = completion("tencent/hy4-preview-free")
            sessions["orca-v41"].post.return_value = completion("deepseek/deepseek-v4.1-flash-free", usage={"cost": 0.002})
            factories = {name: fill.make_providers(sessions[name], ENV, name, 3, 10_000, current=lambda: NOW,
                                                   clock=lambda: 0, sleep=Mock()) for name in sessions}
            with patch.object(pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()) as log:
                rows = fill.compare([company("QW")], output, out, Mock(), Mock(), factories, current=lambda: NOW,
                                    sleep=Mock())
            self.assertNotIn(KEY, log.getvalue())
            self.assertIn("provider_receipt provider=orcarouter-aa charged=true model=deepseek/deepseek-v4.1-flash-free",
                          log.getvalue())
            self.assertEqual([(r[1], r[2]) for r in rows], [("orca-hy4", "written"), ("orca-v41", "failed")])
            self.assertEqual(json.loads((out / "orca-hy4" / "QW.json").read_text())["model"], "tencent/hy4-preview-free")
            self.assertFalse((out / "orca-v41" / "QW.json").exists())  # a reported charge is never kept
            self.assertEqual((out / "qwen" / "QW.json").read_text(), original)
            self.assertTrue((out / "evidence" / "QW.txt").read_text().strip())
            self.assertEqual((output / "QW.json").read_text(), original)


    def test_a_news_outage_skips_the_stock_and_the_next_one_takes_its_place(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            session.post.return_value = completion("tencent/hy4-preview-free")
            factories = {"orca-hy4": fill.make_providers(session, ENV, "orca-hy4", 3, 10_000, current=lambda: NOW,
                                                         clock=lambda: 0, sleep=Mock())}

            def flaky(company, *args, **kwargs):
                if company["symbol"] == "A":
                    raise pe.Invalid("RSS unavailable")
                return evidence(company, *args)

            with patch.object(pe, "evidence_for", side_effect=flaky), redirect_stdout(StringIO()) as log:
                rows = fill.compare([company("A"), company("B"), company("C")], root, root / "out", Mock(), Mock(),
                                    factories, current=lambda: NOW, sleep=Mock(), limit=1)
            self.assertEqual([(r[0], r[2]) for r in rows], [("A", "skipped"), ("B", "written")])
            self.assertEqual(rows[0][3], "RSS unavailable")
            self.assertIn("compare_result route=- symbol=A status=skipped reason=RSS unavailable", log.getvalue())
            self.assertEqual(session.post.call_count, 1)

    def test_named_stocks_are_compared_over_half_a_year_and_only_in_compare_mode(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            session.post.return_value = completion("tencent/hy4-preview-free")
            factories = {"orca-hy4": fill.make_providers(session, ENV, "orca-hy4", 1, 10_000, current=lambda: NOW,
                                                         clock=lambda: 0, sleep=Mock())}
            seen = []

            def read(company, *args, window, **kwargs):
                seen.append(window)
                return evidence(company)

            with patch.object(pe, "evidence_for", side_effect=read), redirect_stdout(StringIO()):
                rows = fill.compare([company("ZTS")], root, root / "out", Mock(), Mock(), factories,
                                    current=lambda: NOW, sleep=Mock(), window=pe.FIRST_LOOKBACK_DAYS)
            self.assertEqual((seen, rows[0][2]), ([pe.FIRST_LOOKBACK_DAYS], "written"))
        env = dict(ENV, FREE_FILL_CONFIRMED="1")
        with patch.dict(fill.os.environ, env, clear=True):
            for flags in (["--mode", "fill", "--routes", "orca-v41-1214", "--symbols", "ZTS"],
                          ["--mode", "compare", "--routes", "orca-v41-1214", "--symbols", "A,B,C,D,E,F,G"]):
                with self.subTest(flags=flags), self.assertRaisesRegex(pe.Invalid, "Request counts out of range"):
                    fill.main(["--selector", "unused", *flags])

    def test_evidence_only_writes_inputs_and_sec_summaries_without_a_model_request(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "sec"
            from scripts import conservative_pe_sec_releases as releases
            releases.keep(cache, "ZTS", dict(accession="0000000001-26-000001", date="2026-11-04",
                                             url="https://www.sec.gov/Archives/edgar/data/1/x-index.htm", body=None),
                          NOW.date())
            built = Mock(wraps=pe.build_prompt)
            with patch.object(pe, "evidence_for", side_effect=lambda c, *a, **k: evidence(c)), \
                    patch.object(pe, "build_prompt", built), \
                    patch.object(fill.sec_releases, "CACHE", cache), redirect_stdout(StringIO()):
                rows = fill.compare([company("ZTS")], root, root / "out", Mock(), Mock(), {},
                                    current=lambda: NOW, sleep=Mock())
            self.assertEqual(rows, [])
            self.assertTrue(pe.long_context(built.call_args.args[3]))  # the input the OrcaRouter routes read
            self.assertTrue((root / "out/evidence/ZTS.txt").is_file())
            summary = json.loads((root / "out/sec-cache/ZTS.json").read_text())
            self.assertEqual([(r["date"], r["bodyChars"], r["reader"]) for r in summary["releases"]],
                             [("2026-11-04", 0, 1)])
        with patch.dict(fill.os.environ, {"FREE_FILL_CONFIRMED": "1"}, clear=True), \
                self.assertRaisesRegex(pe.Invalid, "Owner confirmation"):
            fill.main(["--selector", "x", "--mode", "fill", "--routes", "evidence"])
        with patch.dict(fill.os.environ, {}, clear=True), self.assertRaisesRegex(pe.Invalid, "Owner confirmation"):
            fill.main(["--selector", "x", "--mode", "compare", "--routes", "evidence"])

    def test_evidence_failures_name_only_codes_and_classes(self):
        self.assertEqual(fill.evidence_failure(pe.RssUnavailable("rss-http-429")), "evidence unavailable (rss-http-429)")
        self.assertEqual(fill.evidence_failure(pe.RssUnavailable("https://x?key=secret")),
                         "evidence unavailable (RssUnavailable)")
        self.assertEqual(fill.evidence_failure(KeyError("secret")), "evidence unavailable (KeyError)")
        self.assertEqual(fill.evidence_failure(pe.Invalid("RSS unavailable")), "RSS unavailable")

    def test_three_news_outages_in_a_row_end_the_run(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            session.post.return_value = completion("deepseek/deepseek-v4.1-flash-free")
            providers = fill.make_providers(session, ENV, "orca-v41", 3, 10_000, current=lambda: NOW,
                                            clock=lambda: 0, sleep=Mock())
            down = {"A", "C", "D", "E", "F"}

            def flaky(company, *args, **kwargs):
                if company["symbol"] in down:
                    raise pe.Invalid("RSS unavailable")
                return evidence(company, *args)

            chosen = [("lower-score", company(symbol)) for symbol in "ABCDEFG"]
            with patch.object(pe, "evidence_for", side_effect=flaky), redirect_stdout(StringIO()):
                counts, rows, stop_reason = ember.run(chosen, root, Mock(), Mock(), providers, current=lambda: NOW,
                                                      sleep=Mock(), rss_stop=fill.RSS_STOP)
            self.assertEqual([r[1] for r in rows], ["A", "B", "C", "D", "E"])  # B resets the count; F and G untouched
            self.assertEqual(stop_reason, "News feed unavailable (3 stocks in a row)")
            self.assertEqual(counts["lower-score"]["written"], 1)

    def test_per_minute_limit_waits_and_retries_the_same_stock(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            limited = response(429, payload={"error": {"code": "rate_limit_exceeded", "message": KEY}},
                               headers={"Retry-After": "30"})
            session.post.side_effect = [limited, completion("tencent/hy4-preview-20261201-free")]
            factories = {"orca-hy4": fill.make_providers(session, ENV, "orca-hy4", 3, 10_000, current=lambda: NOW,
                                                         clock=lambda: 0, sleep=Mock())}
            sleep = Mock()
            with patch.object(pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()) as log:
                rows = fill.compare([company("A")], root, root / "out", Mock(), Mock(), factories,
                                    current=lambda: NOW, sleep=sleep)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [fill.RATE_LIMIT_WAITS[0]])  # 30 s hint < 65 s
            self.assertEqual(rows[0][2], "written")
            self.assertIn("provider_error provider=orcarouter-aa code=rate_limit_exceeded", log.getvalue())
            self.assertNotIn(KEY, log.getvalue())

    def test_persistent_limit_stops_after_the_last_wait(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            session.post.return_value = response(429)
            factories = {"orca-v41": fill.make_providers(session, ENV, "orca-v41", 5, 10_000, current=lambda: NOW,
                                                         clock=lambda: 0, sleep=Mock())}
            sleep = Mock()
            with patch.object(pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()):
                rows = fill.compare([company("A")], root, root / "out", Mock(), Mock(), factories,
                                    current=lambda: NOW, sleep=sleep)
            self.assertEqual(sleep.call_count, len(fill.RATE_LIMIT_WAITS))
            self.assertEqual(session.post.call_count, len(fill.RATE_LIMIT_WAITS) + 1)
            self.assertEqual(rows[0][2], "failed")


    def test_long_upstream_wait_is_honored_up_to_the_cap(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            session = Mock()
            session.post.side_effect = [response(429, headers={"Retry-After": "540"}),
                                        response(429, headers={"Retry-After": "900"}),
                                        completion("hy4")]
            factories = {"orca-hy4": fill.make_providers(session, ENV, "orca-hy4", 3, 10_000, current=lambda: NOW,
                                                         clock=lambda: 0, sleep=Mock())}
            sleep = Mock()
            with patch.object(pe, "evidence_for", side_effect=evidence), redirect_stdout(StringIO()):
                rows = fill.compare([company("A")], root, root / "out", Mock(), Mock(), factories,
                                    current=lambda: NOW, sleep=sleep)
            # 540 s is waited (+5); a 900 s wait is over the cap, so the stock fails without a third request.
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [545])
            self.assertEqual((session.post.call_count, rows[0][2]), (2, "failed"))


class LongWaitTests(unittest.TestCase):
    def test_a_retry_after_longer_than_the_run_ends_the_fill_with_that_wait(self):
        providers = fill.make_providers(Mock(), ENV, "orca-v41", 50, 10_000, current=lambda: NOW,
                                        clock=lambda: 0, sleep=Mock())
        route = next(iter(providers.rows))
        self.assertEqual(fill.free_left(providers, route), (1, 1))  # no hint yet
        providers.retry_hint[route] = 300
        self.assertEqual(fill.free_left(providers, route), (1, 1))  # fits within MAX_WAIT
        providers.retry_hint[route] = 3023
        self.assertEqual(fill.free_left(providers, route), (0, 1))
        self.assertEqual(fill.stop_text("Rate limit (HTTP 429); no free requests left today", providers, route),
                         "Rate limit (HTTP 429); upstream asks to wait 3023s")
        self.assertEqual(fill.stop_text("list finished", providers, route), "list finished")


class MainTests(unittest.TestCase):
    def test_registry_preserves_legacy_efforts_and_new_high_is_unscored(self):
        from scripts import conservative_pe_replacement as policy
        book = policy.load()
        for name, (_, model) in fill.ROUTES.items():
            route, lower = ember.registry_route(book, name, model, fill.route_effort(name), NOW)
            if name == fill.ORCA_1214_ROUTE:
                self.assertEqual((route.effort, route.score, lower[0]), ("max", 41, "high"))
                self.assertEqual(book.routes[name].version, "1214")
            else:
                self.assertEqual((route.effort, lower[0]), ("max", "high"), name)
            self.assertEqual(book.routes[name].daily_cap, fill.MAX_CALLS, name)
        self.assertEqual(policy.route(book, "orca-hy4").score, 35)

    def test_fill_mode_plans_lower_score_and_stale_reports_for_hy4(self):
        from scripts import conservative_pe_replacement as policy
        stamp = lambda days: (NOW - dt.timedelta(days=days)).isoformat()  # noqa: E731
        with TemporaryDirectory() as directory:
            output = Path(directory)
            for symbol, report in {
                "Q": dict(provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low", generatedAt=stamp(1)),
                "EMB": dict(provider="openrouter-free", model="meta/muse-ember-1.1:free", modelEffort="max",
                            generatedAt=stamp(5)),
                "OLD": dict(provider="openrouter-free", model="meta/muse-ember-1.1:free", generatedAt=stamp(25)),
                "OWN": dict(provider="orcarouter-aa", model="tencent/hy4-preview-free", modelEffort="max",
                            generatedAt=stamp(2)),
            }.items():
                (output / (symbol + ".json")).write_text(json.dumps(report))
            seen = {}

            def fake_run(chosen, *args, **kwargs):
                seen["order"] = [(kind, c["symbol"]) for kind, c in chosen]
                seen["effort"], seen["lower"] = kwargs["effort"], kwargs["lower"][0]
                return {kind: dict(written=0, skipped=0, failed=0) for kind in policy.KINDS}, [], "list finished"

            env = dict(ENV, FREE_FILL_CONFIRMED="1")
            with patch.dict(fill.os.environ, env, clear=True), patch.object(pe, "OUTPUT", output), \
                    patch.object(pe, "now", return_value=NOW), \
                    patch.object(pe, "select_public", return_value={s: company(s) for s in ("Q", "EMB", "OLD", "OWN", "M")}), \
                    patch.object(pe, "SecSegments"), patch.object(fill.requests, "Session"), \
                    patch.object(ember, "run", side_effect=fake_run), redirect_stdout(StringIO()) as log:
                fill.main(["--selector", "x", "--mode", "fill", "--routes", "orca-hy4", "--max-calls", "10",
                           "--replace-lower-score", "--replace-stale"])
        # HY4 (35) never replaces ember's newer report (41) or its own, only lower or 25-day-old ones.
        self.assertEqual(seen["order"], [("missing", "M"), ("lower-score", "Q"), ("stale", "OLD")])
        self.assertEqual((seen["effort"], seen["lower"]), ("max", "high"))
        self.assertIn("Route score: 35 (tencent/hy4-preview-free, effort max)", log.getvalue())
        self.assertIn("Stale (>= 25 days): planned 1", log.getvalue())

    def test_delivery_compatibility_routes_both_owner_payloads_to_ranked_max_fill(self):
        from scripts import conservative_pe_replacement as policy
        for legacy in ("orca-hy4", fill.ORCA_1214_ROUTE):
            with self.subTest(delivery=legacy), TemporaryDirectory() as directory:
                output = Path(directory)
                for name, days in (("Q", 1), ("OLD", 25)):
                    (output / (name + ".json")).write_text(json.dumps(dict(
                        provider="groq-qwen", model="qwen/qwen3.8-27b", modelEffort="low",
                        generatedAt=(NOW - dt.timedelta(days=days)).isoformat())))
                seen = {}

                def fake_run(chosen, *args, seen=seen, **kwargs):
                    seen["order"] = [(kind, c["symbol"]) for kind, c in chosen]
                    seen["effort"], seen["lower"] = kwargs["effort"], kwargs["lower"]
                    return {kind: dict(written=0, skipped=0, failed=0) for kind in policy.KINDS}, [], "list finished"

                env = dict(ENV, FREE_FILL_CONFIRMED="1", FREE_FILL_DELIVERY="1")
                with patch.dict(fill.os.environ, env, clear=True), patch.object(pe, "OUTPUT", output), \
                        patch.object(pe, "now", return_value=NOW), \
                        patch.object(pe, "select_public", return_value={s: company(s) for s in ("Q", "OLD", "M")}), \
                        patch.object(pe, "SecSegments"), patch.object(fill.requests, "Session") as session, \
                        patch.object(ember, "run", side_effect=fake_run), redirect_stdout(StringIO()):
                    session.return_value.get.return_value = response(payload={"data": [free_catalog_row()]})
                    fill.main(["--selector", "x", "--mode", "fill", "--routes", legacy, "--max-calls", "10",
                               "--replace-lower-score", "--replace-stale"])
                self.assertEqual(seen["order"], [("missing", "M"), ("lower-score", "OLD"), ("lower-score", "Q")])
                self.assertEqual((seen["effort"], seen["lower"][0]), ("max", "high"))
        workflow = (pe.ROOT / ".github/workflows/conservative-pe-free-fill.yml").read_text()
        self.assertIn("inputs.routes == 'orca-hy4' || inputs.routes == 'orca-v41-1214'", workflow)
        self.assertIn("inputs.routes || 'orca-v41-1214'", workflow)
        self.assertIn("github.event_name == 'schedule' || inputs.delivery) && '10'", workflow)
        self.assertIn("github.actor == github.repository_owner && github.triggering_actor == github.repository_owner", workflow)
        self.assertIn("2026-12-18T09:00:00Z", workflow)

    def test_delivery_rejects_invalid_mode_route_or_higher_cap_before_provider_use(self):
        env = dict(ENV, FREE_FILL_CONFIRMED="1", FREE_FILL_DELIVERY="1")
        for mode, name, count in (("compare", "orca-hy4", "10"), ("fill", "orca-v41", "10"),
                                  ("fill", "orca-hy4", "11"), ("fill", "orca-hy4,orca-v41-1214", "10")):
            with patch.dict(fill.os.environ, env, clear=True), patch.object(fill.requests, "Session") as session, \
                    self.assertRaisesRegex(pe.Invalid, "Invalid scheduled free fill"):
                fill.main(["--selector", "x", "--mode", mode, "--routes", name, "--max-calls", count])
            session.assert_not_called()

    def test_openrouter_models_are_compare_only_and_checked_at_zero_price(self):
        sheet = {"prompt": "0", "completion": "0", "request": "0"}
        rows = [dict(id="nvidia/nemotron-3-ultra-550b-a55b:free", pricing=sheet, supported_parameters=["response_format"]),
                dict(id="particle-ai/particle-1:free", pricing=sheet, supported_parameters=["max_tokens"]),
                dict(id="recursive/flint-v1.1:free", pricing=dict(sheet, request="0.01"))]
        with redirect_stdout(StringIO()):
            ready = fill.openrouter_free(["or-nemotron", "or-particle", "or-flint", "orca-hy4"], lambda: (0, rows))
        self.assertEqual(ready, {"or-nemotron": True, "or-particle": False})
        session = Mock()
        session.post.return_value = response(503)
        for name, json_mode in ready.items():
            providers = fill.make_providers(session, {"OPENROUTER_API_KEY": "fake"}, name, 3, 10_000,
                                            current=lambda: NOW, clock=lambda: 0, sleep=Mock(), json_mode=json_mode)
            with self.assertRaises(pe.Transient):
                providers.call(pe.AA_ROUTE, "prompt", "TEST")
            body = session.post.call_args.kwargs["json"]
            self.assertEqual((body["model"], "response_format" in body), (fill.COMPARE_ROUTES[name][1], json_mode))
            self.assertEqual(body["provider"]["max_price"], {"prompt": 0, "completion": 0, "request": 0})
        env = {"FREE_FILL_CONFIRMED": "1", "OPENROUTER_API_KEY": "fake"}
        with patch.dict(fill.os.environ, env, clear=True), self.assertRaisesRegex(pe.Invalid, "known route"):
            fill.main(["--selector", "x", "--mode", "fill", "--routes", "or-nemotron"])
        self.assertFalse(set(fill.COMPARE_ROUTES) & set(fill.ROUTES))

    def test_a_watched_run_of_named_stocks_sends_no_line_message(self):
        text = (pe.ROOT / ".github/workflows/conservative-pe-ai.yml").read_text()
        notify = text.split("  notify-system-failure:\n", 1)[1]
        self.assertIn("!(inputs.symbols && !inputs.delivery)", notify)

    def test_requires_confirmation_known_routes_and_keys(self):
        cases = (({}, ["--mode", "compare"]),
                 (dict(ENV), ["--mode", "compare"]),
                 ({"FREE_FILL_CONFIRMED": "1"}, ["--mode", "compare"]),
                 (dict(ENV, FREE_FILL_CONFIRMED="1"), ["--mode", "compare", "--routes", "orca-hy4,openrouter"]),
                 (dict(ENV, FREE_FILL_CONFIRMED="1"), ["--mode", "compare", "--routes", "orca-hy4,orca-hy4"]),
                 (dict(ENV, FREE_FILL_CONFIRMED="1"), ["--mode", "fill", "--routes", "orca-hy4,orca-v41"]),
                 (dict(ENV, FREE_FILL_CONFIRMED="1"), ["--mode", "fill", "--routes", "orca-hy4", "--max-calls", "51"]),
                 (dict(ENV, FREE_FILL_CONFIRMED="1"), ["--mode", "compare", "--count", "7"]))
        for env, argv in cases:
            with patch.dict(fill.os.environ, env, clear=True), self.assertRaises(pe.Invalid):
                fill.main(["--selector", "x", *argv])


if __name__ == "__main__":
    unittest.main()
