"""Production entry points, synthetic evidence only; no live requests or writes."""
from contextlib import redirect_stdout
from functools import partial
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_pool as pool
from scripts import conservative_pe_project as project
from test_conservative_pe_ai import ANSWER, NEWS, NOW, PUBLIC, SEGMENTS, m, model_answer
from test_conservative_pe_catalog import FULL

STAMP = int(NOW.timestamp())
KEY = "fictional-noncredential"
ID = "fictional/temporary:free"
TAG = "example/one"
ROUTER = "openrouter-free"
ENV = {"CONSERVATIVE_PE_AI_ENABLED": "1", "CONSERVATIVE_PE_AI_FREE_TIER": "1",
       "CONSERVATIVE_PE_OPENROUTER_ENABLED": "1", "OPENROUTER_API_KEY": KEY,
       "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch",
       "GROQ_API_KEY": "fixture"}


def rating(name, revision, index, effort="low"):
    return dict(model=name, revision=revision, effort=effort, evaluation_id="private-decision-" + name,
                index_version="private-index", measured=STAMP - 10, index=index)


def reviewed(name=ID, tag=TAG, index=29.875, finance=15):
    revision = name[:-5] + "-20261101"
    cases = [*pool.q.bench.CASES, *(f"holdout:{i:064x}" for i in range(16))]
    return dict(candidate=dict(route=ROUTER, model=name, revision=revision,
                               endpoint=tag, effort="high", cap=8192, timeout=60),
                rating=dict(rating(name, revision, index, "high"), finance=finance),
                terms=dict(proofs=sorted(pool.q.PROOFS), model=FULL.copy(), endpoint=FULL.copy(),
                           efforts=["high"], context=32768, maxPrompt=16384, maxOutput=8192),
                expires=STAMP+3600, promptVersion=m.PROMPT_VERSION,
                trials=[dict(trial=str(i), case=case, at=STAMP-100+i, elapsedMs=1500,
                             outcome="control-pass", cost="0", observedProfileVerified=True)
                        for i, case in enumerate(cases)])


def evidence(*profiles):
    return dict(version=1, keySha256=sha256(KEY.encode()).hexdigest(), reviewedAt=STAMP-2,
                expires=STAMP+3600, indexVersion="private-index", standard=[], profiles=list(profiles))


def catalog(profile):
    c = profile["candidate"]
    model = dict(id=c["model"], canonical_slug=c["revision"], created=STAMP-86400, expiration_date=None,
                 reasoning={"supported_efforts": ["high"]}, pricing=FULL.copy())
    endpoint = dict(model_id=c["model"], canonical_slug=c["revision"], tag=c["endpoint"],
                    service_tier=None, pricing=FULL.copy(), reasoning=model["reasoning"],
                    context_length=32768, max_prompt_tokens=16384, max_completion_tokens=8192,
                    supported_parameters=["max_tokens", "response_format", "reasoning"])
    return model, dict(id=c["model"], created=model["created"], endpoints=[endpoint])


def response(payload):
    return Mock(status_code=200, content=json.dumps(payload).encode())


def quota(left=2, **changes):
    data = dict(is_management_key=False, is_free_tier=True, limit=0, limit_remaining=0,
                include_byok_in_limit=True, byok_usage_daily=0, expires_at=None,
                free_model_daily_requests=dict(limit=50, used=50-left, remaining=left))
    return response({"data": data | changes})


def receipt():
    endpoint = dict(model=ID, provider=TAG)
    return dict(**endpoint, usage=dict(cost=0, is_byok=False),
                openrouter_metadata=dict(requested=ID, strategy="direct", is_byok=False, attempt=1,
                    attempts=[dict(endpoint, status=200)], endpoints=dict(total=1, available=[dict(endpoint, selected=True)])),
                choices=[dict(finish_reason="stop", message={"content": json.dumps(ANSWER)})])


class PrivateFreePool(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("no network")))
        self.session = Mock()
        self.session.get.return_value = quota()
        self.session.post.return_value = response(receipt())
        self.model, self.detail = catalog(reviewed())
        self.models = self.enterContext(patch.object(pool.catalog, "read_catalog", return_value=(STAMP, [self.model])))
        self.endpoint = self.enterContext(patch.object(pool.catalog, "get_data", return_value=self.detail))
        self.review = evidence(reviewed())
        self.rows = {r["id"]: r for r in m.load_providers()}
        self.current = lambda: NOW

    def env(self):
        return dict(ENV, CONSERVATIVE_PE_FREE_REVIEW=json.dumps(self.review))

    def selection(self):
        return pool.select_pool(self.session, self.env(), self.rows, self.current)

    def provider(self, **kwargs):
        return m.Providers(self.session, self.env(), pool=self.selection(), current=self.current, sleep=Mock(), **kwargs)

    def test_old_signed_control_cohort_cannot_admit_changed_production_evidence(self):
        selected = pool.select_pool(self.session, self.env(), self.rows, self.current,
                                    report_policy=m.PRODUCTION_EVIDENCE_POLICY)
        self.assertEqual(selected.status, "report-policy-unreviewed")
        self.assertIsNone(selected.profile)
        self.assertFalse(selected.remaining)
        self.models.assert_not_called()
        self.endpoint.assert_not_called()
        self.session.get.assert_not_called()
        self.session.post.assert_not_called()
        # The legacy run is still independently replayable under v3.
        self.assertIsNotNone(self.selection().profile)

    def test_private_evidence_and_account_must_match(self):
        for changes in ({"keySha256": "other"}, {"reviewedAt": STAMP+1}, {"expires": STAMP},
                        {"indexVersion": "other"}, {"profiles": []}, {"profiles": [None]}):
            self.review = evidence(reviewed()) | changes
            self.assertIsNone(self.selection().profile)
        self.review = evidence(reviewed())
        for bad in (quota(0), quota(limit=None), quota(limit=1), quota(is_free_tier=False),
                    quota(include_byok_in_limit=False), quota(free_model_daily_requests={"remaining": 42}),
                    quota(expires_at=NOW.isoformat()), Mock(status_code=429), response({"data": None})):
            self.session.get.return_value = bad
            self.assertIsNone(self.selection().profile)
        self.session.post.assert_not_called()

    def test_never_infer_prices_capabilities_or_independent_controls(self):
        for key in pool.q.CHARGES:
            for row in (self.model, self.detail["endpoints"][0]):
                del row["pricing"][key]
                self.assertIsNone(self.selection().profile, key)
                row["pricing"][key] = "0"
        for proof in pool.q.PROOFS:
            p = reviewed()
            p["terms"]["proofs"].remove(proof)
            self.review = evidence(p)
            self.assertIsNone(self.selection().profile)
        for trial in ("missing", "duplicate", "too-old", "billing", "unverified", "wrong-effort"):
            p = reviewed()
            r = p["trials"][-1]
            if trial == "missing":
                p["trials"].pop()
            elif trial == "duplicate":
                r["case"] = "NHC"
            elif trial == "too-old":
                r["at"] -= 7 * 86400
            elif trial == "billing":
                r["cost"] = "1e-1000"
            elif trial == "unverified":
                r["observedProfileVerified"] = False
            else:
                p["rating"]["effort"] = "max"
            self.review = evidence(p)
            self.assertIsNone(self.selection().profile, trial)
        self.session.post.assert_not_called()

    def test_highest_exact_index_beats_finance_and_unrated_defaults_keep_order(self):
        alternate = reviewed("fictional/second:free", "other/two", 41, 5)
        model2, detail2 = catalog(alternate)
        self.models.return_value = (STAMP, [self.model, model2])
        self.endpoint.side_effect = lambda path: detail2 if "second" in path else self.detail
        self.review = evidence(reviewed(), alternate)
        self.assertEqual(self.selection().profile.candidate.model, model2["id"])
        row = self.rows["groq-qwen"]
        rank = rating(row["model"], row["model"], 52)
        self.review["standard"] = [dict(provider=row["id"], immutable=True, rating=rank)]
        self.assertEqual(self.provider().available(), [row["id"], ROUTER])
        for change in (dict(effort="high"), dict(revision="different"), dict(index_version="unknown"),
                       dict(measured=STAMP - 86400), dict(index=17)):
            self.review["standard"][0]["rating"] = rank | change
            self.assertEqual(self.provider().available(), [ROUTER, row["id"]])
        self.models.return_value = (STAMP, [self.model])
        self.assertEqual(self.selection().profile.candidate.model, ID)
        self.models.return_value = (STAMP, [])
        self.assertEqual(self.provider().available(), [row["id"]])

    def test_recheck_after_reservation_and_stop_on_tiny_cost_no_more_posts(self):
        def change(ledger):
            self.detail["endpoints"][0]["pricing"]["internal_reasoning"] = "0.00001"
        p = self.provider(publish=change)
        self.session.post.return_value = model_answer("groq", json.dumps(ANSWER))
        self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "groq-qwen")
        self.assertEqual(self.session.post.call_count, 1)
        self.assertNotIn("openrouter.ai", self.session.post.call_args.args[0])
        self.detail["endpoints"][0]["pricing"]["internal_reasoning"] = "0"
        p = self.provider()
        self.session.post.return_value = Mock(status_code=200, content=json.dumps(receipt()).replace('"cost": 0', '"cost": 1e-900').encode())
        with self.assertRaisesRegex(m.ProviderInvalid, "unverified-free-response"):
            p.call(ROUTER, "test")
        self.assertTrue(p.state["poolHalted"])
        self.assertNotIn(ROUTER, p.available())
        self.assertEqual(self.session.get.call_args.args[0], pool.BASE + "/key")
        self.assertFalse(self.session.get.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.session.post.call_args.kwargs["json"]["provider"], dict(
            only=[TAG], allow_fallbacks=False, require_parameters=True, max_price=dict(prompt=0, completion=0, request=0)))
        self.assertEqual(self.session.post.call_args.kwargs["json"]["reasoning"], dict(effort="high", exclude=True))

    def test_no_provider_reply_model_never_substitutes_a_configured_default(self):
        p = m.Providers(self.session, ENV, current=self.current, sleep=Mock())
        self.session.post.return_value = model_answer("groq", json.dumps(ANSWER))
        self.assertIsNone(p.analyze(PUBLIC, NEWS, SEGMENTS)["model"])

    def test_429_does_not_unlock_extra_capacity_or_switch_back_to_a_disabled_route(self):
        p = self.provider()
        self.session.post.side_effect = [Mock(status_code=429), model_answer("groq", json.dumps(ANSWER))]
        self.assertEqual(p.analyze(PUBLIC, NEWS, SEGMENTS)["provider"], "groq-qwen")
        self.assertTrue(p.state["poolHalted"])
        self.assertNotIn(ROUTER, p.available())
        p.extra_only = True
        self.assertEqual(p.available(), [])
        self.assertEqual(self.session.post.call_count, 2)

    def test_unknown_402_holds_reviewed_model_without_halting_entire_pool(self):
        p = self.provider()
        row = p.rows[ROUTER]
        self.session.post.return_value = Mock(status_code=402, headers={})
        with self.assertRaisesRegex(m.ProviderTransient, "^http-402$"):
            p.call(ROUTER, "fixture")
        self.session.post.assert_called_once()
        self.assertNotIn(ROUTER, p.available())
        self.assertNotIn("poolHalted", p.state)
        self.assertEqual(set(p.state["providerHolds"]), {m.quota_key(row)})
        constraints = self.session.post.call_args.kwargs["json"]["provider"]
        self.assertFalse(constraints["allow_fallbacks"])
        self.assertEqual(constraints["max_price"], dict(prompt=0, completion=0, request=0))

    def test_incomplete_or_mismatched_receipt_never_admitted(self):
        for path, key, value in (
            ("", "model", "alias"), ("", "provider", "example"), ("usage", "cost", None),
            ("usage", "is_byok", True), ("usage", "cost_details", {"request_cost": 1}),
            ("openrouter_metadata", "attempt", 2), ("openrouter_metadata", "is_byok", True),
            ("openrouter_metadata", "strategy", "fallback"), ("openrouter_metadata", "attempts", [])):
            data = receipt()
            (data[path] if path else data)[key] = value
            self.assertIsNone(pool.verified_response(response(data), self.selection().profile))

    def test_no_post_on_quota_change_expiry_new_day_or_deadline(self):
        for case in ("quota", "expired", "midnight", "deadline"):
            self.session.get.return_value = quota()
            p = self.provider()
            def reserve(ledger, case=case, p=p):
                if case == "quota":
                    self.session.get.return_value = quota(0)
                if case == "expired":
                    self.review["profiles"][0]["expires"] = STAMP
                    p.env = self.env()
                if case == "midnight":
                    p.current = lambda: NOW + m.dt.timedelta(days=1)
                if case == "deadline":
                    p.deadline = p.clock() + 10
            p.publish = reserve
            with self.assertRaises((m.RouteDeferred, m.StopRun)):
                p.call(ROUTER, "test")
            self.review = evidence(reviewed())
        self.session.post.assert_not_called()

    def run_main(self, folder, state, symbols=None, *, evidence=None, selected_fixture_policy=True, **env_changes):
        tmp = Path(folder)
        out = tmp / "reports"
        out.mkdir(exist_ok=True)
        (out / "DONE.json").write_text('{"already":"published"}')
        state["attempted"]["ALREADY"] = state["day"]
        stocks = {s: dict(PUBLIC, symbol=s) for s in symbols or ("AAA", "BBB", "CCC", "DONE", "ABSENT", "ALREADY")}
        sec = Mock()
        sec.segments.side_effect = lambda company, _: dict(SEGMENTS, metric="operating-income") if company["symbol"] != "ABSENT" else None
        env = dict(self.env(), GITHUB_OUTPUT=str(tmp / "outputs"), GITHUB_STEP_SUMMARY=str(tmp / "summary"))
        real_select_pool = pool.select_pool

        def accepted_fixture(session, env, rows, current, *, pin=None, report_policy=None):
            if pin is None:
                self.assertEqual(report_policy, m.PRODUCTION_EVIDENCE_POLICY)
            # Capacity/ordering tests inject an already-authorized synthetic catalog.
            # A real v3 authorization must not unlock the v4 production policy.
            return real_select_pool(session, env, rows, current, pin=pin,
                                    report_policy=None if selected_fixture_policy else report_policy)
        with (patch.dict(os.environ, env | env_changes, clear=True), redirect_stdout(StringIO()) as log,
              patch.object(pool, "select_pool", side_effect=accepted_fixture),
              patch.object(sys, "argv", ["build_conservative_pe.py", "--selector", "offline", "--mode", "normal"]),
              patch.object(m, "now", return_value=NOW), patch.object(m, "select_public", return_value=stocks),
              patch.object(m, "SecSegments", return_value=sec), patch.object(m.requests, "Session", return_value=self.session),
              patch.object(m, "budget_state", return_value=state), patch.object(m, "publish_budget"),
              patch.object(m, "OUTPUT", out), patch.object(m, "STRESS_OUTPUT", tmp / "stress.json"),
              patch.object(m, "refresh_reports", side_effect=partial(m.refresh_reports, current=self.current)),
              patch.object(m, "evidence_for", side_effect=evidence or (lambda company, *_, **__: (company, NEWS, SEGMENTS))),
              patch.object(m.Providers, "wait_for_request")):
            m.main()
        for private in (KEY, sha256(KEY.encode()).hexdigest(), "private-index", "private-decision", "29.875"):
            self.assertNotIn(private, log.getvalue() + "".join(p.read_text() for p in tmp.rglob("*") if p.is_file()))
        self.assertEqual((out / "DONE.json").read_text(), '{"already":"published"}')
        return sorted(p.stem for p in out.glob("*.json")), (tmp / "outputs").read_text()

    def test_old_review_cannot_admit_new_production_report_prompt(self):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
        with TemporaryDirectory() as folder:
            reports, _ = self.run_main(folder, state, selected_fixture_policy=False)
        self.assertEqual(reports, ["DONE"])
        self.assertEqual(state["used"], m.DAILY_LIMIT)
        self.session.post.assert_not_called()
        self.session.get.assert_not_called()

    def test_normal_crosses_45_only_for_verified_unpublished_gaps_and_stops_at_account_limit(self):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT - 1)
        with TemporaryDirectory() as directory:
            reports, outputs = self.run_main(directory, state)
            self.assertEqual(reports, ["AAA", "BBB", "DONE"])
            self.assertEqual(state["used"], m.DAILY_LIMIT)
            self.assertEqual(state["providers"], {ROUTER: 2})
            self.assertEqual(self.session.post.call_count, 2)
            self.assertIn("publish_stress=true", outputs)
            self.assertIn("analysis_outcome=ok", outputs)
            self.assertEqual(json.loads((Path(directory) / "reports/BBB.json").read_text())["model"], ID)
            self.session.get.return_value = quota(0)
            again, _ = self.run_main(directory, state)
            self.assertEqual(reports, again)
            self.assertEqual(self.session.post.call_count, 2)

    def test_daily_sweep_resumes_without_repeating_or_taking_extra_primary_slots(self):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
        with TemporaryDirectory() as directory:
            self.session.get.return_value = quota(1)
            reports, outputs = self.run_main(directory, state, GITHUB_EVENT_NAME="schedule")
            self.assertEqual(reports, ["AAA", "DONE"])
            self.assertIn("publish_reports=true", outputs)
            self.assertIn("publish_stress=true", outputs)
            reports, _ = self.run_main(directory, state)
            self.assertEqual(reports, ["AAA", "BBB", "DONE"])
            self.assertEqual(state["providers"], {ROUTER: 2})
            self.assertEqual(state["used"], m.DAILY_LIMIT)
            self.assertTrue(all("openrouter.ai" in c.args[0] for c in self.session.post.call_args_list))
            self.assertEqual(self.session.post.call_count, 2)

    def previous(self, folder, index=17, **override):
        row = self.rows["groq-qwen"]
        rank = rating(row["model"], row["model"], index)
        self.review["standard"] = [dict(provider=row["id"], immutable=True, rating=rank)]
        path = Path(folder) / "reports/TEST.json"
        path.parent.mkdir(exist_ok=True)
        answer = dict(m.validate_answer(json.dumps(ANSWER), NEWS, SEGMENTS),
                      provider=row["id"], model=row["model"], modelRevision=row["model"], modelEffort="low")
        m.write_report(path, PUBLIC, answer | override, NOW - m.dt.timedelta(days=1), window=m.FIRST_LOOKBACK_DAYS)
        return path

    def test_fill_first_then_upgrade_only_the_lower_proven_profile(self):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
        with TemporaryDirectory() as folder:
            old = self.previous(folder)
            self.run_main(folder, state, ["TEST", "MISS"])
            prompts = [c.kwargs["json"]["messages"][0]["content"] for c in self.session.post.call_args_list]
            self.assertEqual(len(prompts), 2)
            self.assertIn('"symbol":"MISS"', prompts[0])
            self.assertIn('"symbol":"TEST"', prompts[1])
            report = json.loads(old.read_text())
            self.assertEqual(report["model"], ID)
            self.assertEqual(report["modelRevision"], reviewed()["candidate"]["revision"])
            self.assertEqual(report["modelEffort"], "high")
            self.assertIn("upgraded: 1", (Path(folder) / "summary").read_text())

    def test_only_confirmed_absence_of_evidence_can_exempt_a_missing_stock(self):
        for error, calls in ((m.NoEvidence("No recent public evidence"), 1),
                             (m.Skipped("Public company name unavailable"), 0),
                             (m.Invalid("RSS unavailable"), 0)):
            def evidence(company, *_, error=error, **__):
                if company["symbol"] == "MISS":
                    raise error
                return company, NEWS, SEGMENTS

            with self.subTest(error=error), TemporaryDirectory() as directory:
                state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
                old = self.previous(directory)
                before = old.read_bytes()
                self.run_main(directory, state, ["TEST", "MISS"], evidence=evidence)
                self.assertFalse((old.parent / "MISS.json").exists())
                self.assertEqual(self.session.post.call_count, calls)
                self.assertEqual(old.read_bytes() != before, bool(calls))
                self.session.post.reset_mock()

    def test_no_upgrade_when_gap_remains_or_effort_or_score_is_unknown_or_not_better(self):
        for changes in (dict(modelEffort=None), dict(modelRevision="other"), dict(index=29.875),
                        dict(index=70), dict(provider="other"), dict(model="unknown"), {}):
            with TemporaryDirectory() as directory:
                state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
                old = self.previous(directory, **changes)
                before = old.read_bytes()
                self.run_main(directory, state, ["TEST"] if changes else ["TEST", "ALREADY"])
                self.assertEqual(old.read_bytes(), before)
        self.session.post.assert_not_called()

    def test_abstention_and_failed_validation_retain_previous_report_and_dedup_across_midnight(self):
        for changes in ({"affectedEarningsRatio": None, "segmentEvidence": None}, {"confidence": "bad schema"}):
            with TemporaryDirectory() as directory:
                state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
                old = self.previous(directory)
                before = old.read_bytes()
                value = receipt()
                value["choices"][0]["message"]["content"] = json.dumps(ANSWER | changes)
                self.session.post.return_value = response(value)
                self.run_main(directory, state, ["TEST"])
                self.assertEqual(old.read_bytes(), before)
                self.assertEqual(len(state["upgrades"]["TEST"]), 1)
                path = Path(directory) / "state"
                m.write_json(path, state)
                tomorrow = m.budget_state(path, NOW + m.dt.timedelta(days=1))
                p = self.provider()
                p.upgrading = ROUTER
                with self.assertRaisesRegex(m.Skipped, "already attempted"):
                    m.reserve_upgrade(PUBLIC, NEWS, SEGMENTS, p, tomorrow, Mock())
                self.assertEqual(self.session.post.call_count, 1)
                self.session.post.reset_mock()

    def test_catalog_and_review_have_distinct_expiries(self):
        self.current = lambda: NOW + m.dt.timedelta(minutes=7)
        self.assertIsNone(self.selection().profile)
        self.models.return_value = (STAMP + 420, [self.model])
        self.assertTrue(self.selection().profile)
        self.review["expires"] = STAMP + 430
        self.assertIsNone(self.selection().profile)

    def project_proof(self, **changes):
        target = rating(project.MODEL, project.MODEL, 39, "high")
        return dict(version=1, keySha256=sha256(KEY.encode()).hexdigest(), observedAt=STAMP-10,
                    expires=STAMP+3600, pacificDay="2026-11-26", model=project.MODEL, effort="high",
                    projectChecked=True, freeTier=True, billingDisabled=True, dedicatedWindow=True,
                    noPaidFallback=True, noOtherLimits=True, rpm=1, tpm=20_000, rpd=8, used=7, remaining=1,
                    ledgerAttempts=0, indexVersion="private-index",
                    standard=[dict(provider=project.ID, immutable=True, rating=target)]) | changes

    def project_env(self, **changes):
        return dict(GEMINI_API_KEY=KEY, CONSERVATIVE_PE_PROJECT_REVIEW=json.dumps(self.project_proof(**changes)))

    def owner_env(self, **changes):
        return dict(ENV, GEMINI_API_KEY=KEY, GITHUB_ACTOR="wudn9922", GITHUB_TRIGGERING_ACTOR="wudn9922",
                    GITHUB_REPOSITORY="wudn9922/my-stock-screener", GITHUB_REPOSITORY_OWNER="wudn9922",
                    GITHUB_ACTOR_ID="123", GITHUB_REPOSITORY_OWNER_ID="123",
                    GITHUB_RUN_ATTEMPT="1", PROJECT_CONFIRMED="1", PROJECT_DELIVERY="0",
                    PROJECT_OBSERVATION="2026-11-26T23:15Z " + project.MODEL + " HIGH 0/20 0/5 0/250000") | changes

    def test_owner_dispatch_needs_fresh_confirmation_on_main_and_is_never_a_delivery(self):
        state = m.empty_budget(NOW)
        self.assertIsNone(project.owner_window(ENV, state, NOW, "normal"))
        for key, wrong in (("GITHUB_ACTOR_ID", "456"), ("GITHUB_TRIGGERING_ACTOR", "other"),
                           ("GITHUB_ACTOR", "other"), ("GITHUB_RUN_ATTEMPT", "2"),
                           ("GITHUB_REPOSITORY", "other/fork"), ("GITHUB_REF", "refs/heads/test"),
                           ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_EVENT_NAME", "schedule"),
                           ("PROJECT_CONFIRMED", "0"), ("PROJECT_DELIVERY", "1"),
                           ("PROJECT_OBSERVATION", ""), ("GEMINI_API_KEY", "")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                project.owner_window(self.owner_env(**{key: wrong}), state, NOW, "normal")
        with self.assertRaises(ValueError):
            project.owner_window(self.owner_env(), state, NOW, "probe")
        for before, after in (("HIGH", "LOW"), (project.MODEL, "other"), ("0/20", "1/20"),
                              ("0/20", "0/200"), ("0/5", "1/5"), ("0/25", "0/12"),
                              ("23:15", "16:00"), ("26T23", "27T01"), ("Z", "+00:00"),
                              ("Z", "Z\n"), ("23:15", "18:01")):
            value = self.owner_env()["PROJECT_OBSERVATION"].replace(before, after)
            with self.subTest(value=value), self.assertRaises(ValueError):
                project.owner_window(self.owner_env(PROJECT_OBSERVATION=value), state, NOW, "normal")
        for hour in (8, 16):  # Pacific and Taipei midnight in November
            stamp = NOW + m.dt.timedelta(hours=hour)
            observation = (stamp - m.dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%MZ")
            value = self.owner_env()["PROJECT_OBSERVATION"].replace("2026-11-26T23:15Z", observation)
            with self.subTest(hour=hour), self.assertRaises(ValueError):
                project.owner_window(self.owner_env(PROJECT_OBSERVATION=value), state, stamp, "normal")

    def test_owner_dispatch_main_writes_missing_reports_only_and_does_not_reuse_quota(self):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
        direct = model_answer("gemini", json.dumps(ANSWER))
        direct.json.return_value["modelVersion"] = project.MODEL
        self.session.post.return_value = direct
        symbols = [f"T{i:02}" for i in range(22)] + ["DONE", "ALREADY"]
        with TemporaryDirectory() as directory, patch.object(m, "BUDGET", Path(directory) / "budget"):
            with self.assertRaises(m.Invalid):
                self.run_main(directory, state, symbols, **self.owner_env())
            m.write_json(m.BUDGET, state)
            reports, outputs = self.run_main(directory, state, symbols, **self.owner_env())
            self.assertEqual(reports, ["DONE", *symbols[:20]])
            for expected in ("publish_reports=true", "publish_stress=true", "analysis_outcome=ok"):
                self.assertIn(expected, outputs)
            self.assertEqual(state["providers"], {project.ID: 20})
            self.assertEqual(state["used"], m.DAILY_LIMIT)
            m.write_json(m.BUDGET, state)
            restored = m.budget_state(m.BUDGET, NOW)
            with self.assertRaises(ValueError):
                self.run_main(directory, restored, symbols, **self.owner_env())
            self.assertEqual(self.session.post.call_count, 20)
            for call in self.session.post.call_args_list:
                self.assertTrue(call.args[0].endswith("/" + project.MODEL + ":generateContent"))
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertEqual(call.kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"], "HIGH")
            self.session.get.assert_not_called()
            self.models.assert_not_called()

    def test_owner_window_will_not_fall_back_or_repeat_a_failed_attempt(self):
        state = m.empty_budget(NOW)
        self.session.post.return_value = Mock(status_code=429)
        with TemporaryDirectory() as directory, patch.object(m, "BUDGET", Path(directory) / "budget"):
            m.write_json(m.BUDGET, state)
            reports, _ = self.run_main(directory, state, **self.owner_env())
            self.assertEqual(reports, ["DONE"])
            self.assertEqual(state["providers"], {project.ID: 1})
            with self.assertRaises(ValueError):
                self.run_main(directory, state, **self.owner_env())
            self.session.post.assert_called_once()
            self.session.get.assert_not_called()
            self.models.assert_not_called()

    def resume(self, used=1):
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT, providers={project.ID: used})
        state["attempted"]["DHI"] = state["day"]
        state["windows"]["GEMINI_API_KEY:" + project.MODEL] = dict(
            day="2026-11-26", used=used, attempts=used, tokens=14374 * used)
        env = self.owner_env(PROJECT_OBSERVATION=(
            f"2026-11-27T00:00Z {project.MODEL} HIGH RESUME-503 {used}/20 0/5 0/250000"))
        return state, env

    def test_resume_keeps_prior_reservation_and_retry_debits_then_stops_at_twenty(self):
        state, env = self.resume()
        direct = model_answer("gemini", json.dumps(ANSWER))
        direct.json.return_value["modelVersion"] = project.MODEL
        self.session.post.side_effect = [Mock(status_code=503, headers={}), *([direct] * 18)]
        symbols = ["DHI", *(f"T{i:02}" for i in range(22))]
        with TemporaryDirectory() as directory, patch.object(m, "BUDGET", Path(directory) / "budget"):
            m.write_json(m.BUDGET, state)
            reports, outputs = self.run_main(directory, state, symbols, **env)
            self.assertEqual(reports, ["DONE", *symbols[1:19]])
            self.assertIn("analysis_outcome=ok", outputs)
            self.assertEqual(state["providers"], {project.ID: 20})
            self.assertEqual(state["windows"]["GEMINI_API_KEY:" + project.MODEL]["attempts"], 20)
            self.assertEqual(self.session.post.call_count, 19)
            first, retry = self.session.post.call_args_list[:2]
            self.assertEqual(first, retry)
            self.assertNotIn("DHI", json.dumps(first.kwargs["json"]))
            self.assertEqual(state["used"], m.DAILY_LIMIT)
            with self.assertRaises(ValueError):
                self.run_main(directory, state, symbols, **env)
            self.session.get.assert_not_called()

    def test_resume_rejects_unconfirmed_stale_or_divergent_counts_and_foreign_windows(self):
        state, env = self.resume()
        observed = env["PROJECT_OBSERVATION"]
        for value in ("0", "1", "RESUME-503 0", "RESUME-503 2", "RESUME-503 20"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                project.owner_window(self.owner_env(PROJECT_OBSERVATION=observed.replace(
                    "RESUME-503 1", value)), state, NOW, "normal")
        with self.assertRaises(ValueError):
            project.owner_window(env, state, NOW + m.dt.timedelta(minutes=31), "normal")
        for bad in (dict(used=0), dict(attempts=2), dict(tokens=0), dict(day="2026-11-25")):
            state, env = self.resume()
            state["windows"]["GEMINI_API_KEY:" + project.MODEL].update(bad)
            with self.assertRaises(ValueError):
                project.owner_window(env, state, NOW, "normal")
        state, env = self.resume()
        state["providers"].clear()
        with self.assertRaises(ValueError):
            project.owner_window(env, state, NOW, "normal")
        self.session.post.assert_not_called()

    def test_only_owner_503_may_retry_once_with_available_quota_time_and_no_evidence_repair(self):
        for status, hint, used, deadline, repair, owner, posts in (
                (503, "25", 1, 900, False, True, 2), (503, "61", 1, 900, False, True, 1),
                (503, "bad", 1, 900, False, True, 1), (503, "10", 19, 900, False, True, 1),
                (503, "5", 1, 270, False, True, 1), (503, "5", 1, 900, True, True, 1),
                (503, "5", 1, 900, False, False, 1), (429, "10", 1, 900, False, True, 1)):
            state, env = self.resume(used)
            private = project.owner_window(env, state, NOW, "normal")
            group = pool.Pool("disabled")
            group.include_project(project.grant(private, {}, state, NOW))
            clock = [0]
            def sleep(delay, clock=clock):
                clock[0] += delay
            reservations = []
            def persist(ledger, reservations=reservations):
                reservations.append(ledger["providers"][project.ID])
            def send(*_, status=status, hint=hint, reservations=reservations, used=used, **kwargs):
                self.assertEqual(reservations[-1], used + self.session.post.call_count)
                return Mock(status_code=status, headers={"Retry-After": hint})
            self.session.post.side_effect = send
            provider = m.Providers(self.session, private, state=state, pool=group, current=self.current,
                                   clock=lambda clock=clock: clock[0], sleep=sleep, deadline=deadline,
                                   project_only=owner, publish=persist)
            with self.subTest(status=status, hint=hint, posts=posts):
                with self.assertRaises(m.ProviderTransient):
                    provider.call(project.ID, "example", single_attempt=repair)
                self.assertEqual(self.session.post.call_count, posts)
                self.assertEqual(reservations, list(range(used + 1, used + posts + 1)))
                self.assertEqual(clock[0], posts * 60)
                self.assertNotIn(project.ID, provider.available())
                if owner:
                    self.assertFalse(provider.available())
                self.session.post.reset_mock()

    def test_owner_window_does_not_override_a_lower_administrator_cap(self):
        state = m.empty_budget(NOW)
        direct = model_answer("gemini", json.dumps(ANSWER))
        direct.json.return_value["modelVersion"] = project.MODEL
        self.session.post.return_value = direct
        with TemporaryDirectory() as directory, patch.object(m, "BUDGET", Path(directory) / "budget"):
            m.write_json(m.BUDGET, state)
            reports, _ = self.run_main(directory, state, **self.owner_env(CONSERVATIVE_PE_AI_LIMIT="1"))
            self.assertEqual(reports, ["AAA", "DONE"])
            self.session.post.assert_called_once()

    def test_project_free_proof_is_specific_to_key_model_effort_and_pacific_quota_window(self):
        for bad in (dict(keySha256="unbound"), dict(projectChecked=False), dict(dedicatedWindow=False),
                    dict(noPaidFallback=False), dict(noOtherLimits=False), dict(billingDisabled=False),
                    dict(freeTier=False), dict(model="gemini-3.8-flash"), dict(effort="medium"),
                    dict(used=8, remaining=0), dict(remaining=2), dict(rpd=True), dict(tpm=1000), dict(rpm=0),
                    dict(observedAt=STAMP+1), dict(pacificDay="2026-11-27"), dict(expires=STAMP+180),
                    dict(expires=STAMP+86400), dict(ledgerAttempts=1)):
            with self.subTest(bad=bad), TemporaryDirectory() as directory:
                self.run_main(directory, dict(m.empty_budget(NOW), used=m.DAILY_LIMIT),
                              CONSERVATIVE_PE_OPENROUTER_ENABLED="0", **self.project_env(**bad))
        self.session.post.assert_not_called()

    def test_project_one_remaining_attempt_ranked_first_then_other_confirmed_capacity(self):
        # One reviewed call even though another model still has an unrelated balance.
        state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT)
        other = self.rows["gemini-flash"]
        state["windows"][m.quota_key(other)] = dict(day="2026-11-26", used=10, tokens=1000)
        direct = model_answer("gemini", json.dumps(ANSWER))
        direct.json.return_value["modelVersion"] = project.MODEL
        self.session.get.return_value = quota(1)
        self.session.post.side_effect = [direct, response(receipt())]
        with TemporaryDirectory() as directory:
            reports, _ = self.run_main(directory, state, **self.project_env())
            self.assertEqual(reports, ["AAA", "BBB", "DONE"])
            first, second = self.session.post.call_args_list
            self.assertTrue(first.args[0].endswith("/models/gemini-3.6-flash:generateContent"))
            generation = first.kwargs["json"]["generationConfig"]
            self.assertEqual(generation["thinkingConfig"], {"thinkingLevel": "HIGH", "includeThoughts": False})
            self.assertEqual(generation["maxOutputTokens"], 8192)
            self.assertEqual(first.kwargs["timeout"], 180)
            self.assertIn("openrouter.ai", second.args[0])
            self.assertEqual(state["providers"], {ROUTER: 1, project.ID: 1})
            self.assertEqual(state["windows"][m.quota_key(other)]["used"], 10)
            self.assertEqual(state["windows"]["GEMINI_API_KEY:" + project.MODEL]["attempts"], 1)
            again, _ = self.run_main(directory, state, CONSERVATIVE_PE_OPENROUTER_ENABLED="0", **self.project_env())
            self.assertEqual(reports, again)
            self.assertEqual(self.session.post.call_count, 2)

    def test_project_free_grant_rechecked_after_durable_reservation_and_on_rotation(self):
        env = self.project_env()
        state = m.empty_budget(NOW)
        checked = project.grant(env, self.rows, state, NOW)
        self.assertTrue(checked)
        group = pool.Pool("disabled")
        group.include_project(checked)
        def revoke(ledger):
            env.update(self.project_env(billingDisabled=False))
        p = m.Providers(self.session, env, state=state, pool=group, current=self.current, publish=revoke, sleep=Mock())
        with self.assertRaises(m.RouteDeferred):
            p.call(project.ID, "test")
        self.session.post.assert_not_called()
        self.assertIsNone(project.grant(self.project_env(), self.rows, state, NOW))
        self.assertIsNone(project.grant(self.project_env(), self.rows, state, NOW + m.dt.timedelta(days=1)))
        # Newly verified snapshot: 9 total / 8 used, one extra, including the
        # prior reservation in ledgerAttempts. Neither count can be added twice.
        rechecked = self.project_env(rpd=9, used=8, ledgerAttempts=1)
        self.assertEqual(project.grant(rechecked, self.rows, state, NOW).row["daily_limit"], 2)

    def test_project_rejects_wrong_response_and_no_benchmark_or_static_registration(self):
        env = self.project_env()
        state = m.empty_budget(NOW)
        checked = project.grant(env, self.rows, state, NOW)
        self.assertNotIn(project.ID, [row["id"] for row in m.load_providers(env=env)])
        group = pool.Pool("disabled")
        group.include_project(checked)
        p = m.Providers(self.session, env, state=state, pool=group, current=self.current, sleep=Mock())
        direct = model_answer("gemini", json.dumps(ANSWER))
        direct.json.return_value["modelVersion"] = "gemini-3.8-flash"
        self.session.post.return_value = direct
        with self.assertRaisesRegex(m.ProviderInvalid, "unverified-project-model"):
            p.call(project.ID, "test")
        self.assertNotIn(project.ID, p.available())
        self.assertEqual(state["providers"], {project.ID: 1})

    def test_extra_requires_proof_reduced_admin_limit_or_exhausted_shared_counter_stops(self):
        for kwargs in (dict(CONSERVATIVE_PE_FREE_REVIEW=""), dict(CONSERVATIVE_PE_AI_LIMIT="1"),
                       dict(CONSERVATIVE_PE_OPENROUTER_ENABLED="0"), dict(CONSERVATIVE_PE_FREE_REVIEW="{")):
            with TemporaryDirectory() as directory:
                self.run_main(directory, dict(m.empty_budget(NOW), used=m.DAILY_LIMIT), **kwargs)
        with TemporaryDirectory() as directory:
            state = dict(m.empty_budget(NOW), used=m.DAILY_LIMIT, providers={ROUTER: 50})
            self.run_main(directory, state)
            hint = {**ENV, "OPENROUTER_KEY_PRESENT": "1", "FREE_REVIEW_PRESENT": "1"}
            path = Path(directory) / "budget.json"
            m.write_json(path, state)
            self.assertFalse(m.followup_has_budget(path, NOW, hint))
            state["providers"][ROUTER] -= 1
            m.write_json(path, state)
            self.assertTrue(m.followup_has_budget(path, NOW, hint))
            state["poolHalted"] = True
            m.write_json(path, state)
            self.assertFalse(m.followup_has_budget(path, NOW, hint))
        self.session.post.assert_not_called()
