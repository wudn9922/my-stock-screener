"""Owner comparison entry point. No upstream requests, secrets, report writes or git."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from functools import partial
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import conservative_pe_controls as c
from test_conservative_pe_benchmark import answer, response

NOW = datetime(2026, 12, 15, 11, 2, tzinfo=UTC)
KEY = "fixture-key-not-for-use"
pe = c.pe


class PairedControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.key = Path(directory.name) / "private.pem"
        pem = subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                              "-subj", "/CN=offline-control", "-keyout", cls.key], check=True,
                             capture_output=True, env={"LC_ALL": "C"}).stdout
        cls.cert = base64.b64encode(pem).decode()

    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("offline")))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.now = self.enterContext(patch.object(pe, "now", return_value=NOW))
        self.state = pe.empty_budget(NOW)
        self.state.update(used=45, attempted={"TEST": "2026-12-15"})
        self.file = self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.enterContext(patch.object(pe, "budget_state", return_value=self.state))
        self.enterContext(patch.object(pe, "write_json", side_effect=AssertionError("no writes")))
        self.enterContext(patch.object(pe, "Providers", partial(pe.Providers, sleep=Mock())))
        self.saved = []
        self.publish = self.enterContext(patch.object(pe, "publish_budget",
            side_effect=lambda state: self.saved.append(deepcopy(state))))
        self.session = self.enterContext(patch.object(c.requests, "Session"))
        self.http = self.session.return_value.__enter__.return_value

        def reply(url, **kwargs):
            self.assertEqual(len(self.saved), self.http.post.call_count)
            self.assertEqual(self.state, self.saved[-1])
            body = kwargs["json"]
            model = url.split("/models/")[-1].split(":")[0]
            symbol = next(s for s in c.bench.CASES if body["contents"][0]["parts"][0]["text"] == c.bench.sample(s)[0])
            final = answer(symbol, .0931 if symbol == "CBAN" else None)
            return response(200, modelVersion=model, candidates=[dict(finishReason="STOP",
                            content=dict(parts=[dict(thought=True, text="hidden-reasoning"), dict(text=json.dumps(final))]))])
        self.http.post.side_effect = reply

    def env(self, control="direct-high", *, cases="1", pt=0, utc=0, extra=0):
        _, model, effort, _ = c.PRESETS[control]
        usage = f"{pt+extra}/20 0/5 0/250000 PT={pt} UTC={utc} EXTRA={extra}"
        return dict(GITHUB_REPOSITORY="wudn9922/my-stock-screener", GITHUB_REPOSITORY_OWNER="wudn9922",
                    GITHUB_WORKFLOW_REF="wudn9922/my-stock-screener/.github/workflows/conservative-pe-ai.yml@refs/heads/main",
                    GITHUB_ACTOR="wudn9922", GITHUB_TRIGGERING_ACTOR="wudn9922", GITHUB_ACTOR_ID="123",
                    GITHUB_REPOSITORY_OWNER_ID="123", GITHUB_RUN_ATTEMPT="1", PROJECT_CONFIRMED="1",
                    GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="workflow_dispatch", GENERATED_BRANCH_MODE="1",
                    CONSERVATIVE_PE_AI_ENABLED="1", CONSERVATIVE_PE_AI_FREE_TIER="1", PROJECT_DELIVERY="0",
                    GEMINI_API_KEY=KEY, REVIEW_CERTIFICATE=self.cert, CONTROL=control, CASES=cases,
                    PROJECT_OBSERVATION=f"2026-12-15T11:00Z {model} {effort.upper()} {usage}")

    def execute(self, env):
        with patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()) as log:
            c.main()
        text = log.getvalue()
        for value in (KEY, "PRIVATE KEY", "hidden-reasoning", "do-not-record", self.cert):
            self.assertNotIn(value, text)
        raw = [json.loads(x) for x in text.splitlines() if x.startswith(("{", "["))]
        return raw[:-1], raw[-1]

    def test_offline_matrix_and_unsupported_combinations_before_network(self):
        ids = set()
        for control in c.PRESETS:
            _, rows = self.execute(dict(CONTROL=control, CASES="1,2,3,4"))
            self.assertEqual([r["cap"] for r in rows], [8000, 16000, 16000, 8000]*2)
            self.assertEqual([r["case"] for r in rows], [s for s in c.bench.CASES for _ in range(2)])
            self.assertTrue(all(r["timeout"] == 180 and r["status"] == "planned" for r in rows))
            ids.update(r["cell"] for r in rows)
        self.assertEqual(len(ids), 40)
        for changes in (dict(CONTROL="flash-xhigh"), dict(CONTROL="direct-low"), dict(CASES="1,2,1"),
                        dict(CASES="0"), dict(CASES="5"), dict(REVIEW_CERTIFICATE="")):
            with self.assertRaises(pe.Invalid):
                self.execute(self.env() | changes)
        self.session.assert_not_called()
        self.publish.assert_not_called()

    def test_exact_pairs_sealed_and_reserved_against_one_ledger(self):
        for control in c.PRESETS:
            packets, rows = self.execute(self.env(control, cases="1,2,3,4"))
            self.assertEqual([r["status"] for r in rows], ["validated"]*8)
            _, model, effort, _ = c.PRESETS[control]
            for row, packet, call in zip(rows, packets, self.http.post.call_args_list, strict=True):
                self.assertEqual(row["cell"], packet["cell"])
                self.assertEqual(call.kwargs["timeout"], 180)
                self.assertIn("/models/" + model + ":generateContent", call.args[0])
                self.assertEqual(call.kwargs["json"]["generationConfig"], dict(responseMimeType="application/json",
                    maxOutputTokens=row["cap"], thinkingConfig=dict(thinkingLevel=effort.upper(), includeThoughts=False)))
                decoded = subprocess.run(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                                          "-inkey", self.key], input=base64.b64decode(packet["encryptedAnswer"]),
                                         capture_output=True, env={"LC_ALL": "C"}, check=True)
                expected = {k: row[k] for k in ("case", "model", "requested", "cap", "timeout", "seconds")}
                expected["answer"] = answer(row["case"], .0931 if row["case"] == "CBAN" else None)
                self.assertEqual(json.loads(decoded.stdout), expected)
            self.assertEqual(self.state["used"], 45)
            self.assertEqual(self.state["attempted"], {"TEST": "2026-12-15"})
            self.state["providers"].clear()
            self.state["windows"].clear()
            self.saved.clear()
            self.http.post.reset_mock()

    def test_blind_review_retains_invalid_citation_beside_valid_control(self):
        good = answer()
        bad = deepcopy(good)
        bad["news"][0]["date"] = "2000-01-01"
        expected = (bad, good)
        self.http.post.side_effect = [self.final_response(json.dumps(a)) for a in expected]
        packets, rows = self.execute(self.env())
        self.assertEqual([r["status"] for r in rows], ["validation:citation-not-in-input", "validated"])
        self.assertNotIn("quality", rows[0])
        for row, packet, original in zip(rows, packets, expected, strict=True):
            self.assertTrue(row["sealed"])
            self.assertEqual(packet["status"], row["status"])
            restored = subprocess.run(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                                       "-inkey", self.key], input=base64.b64decode(packet["encryptedAnswer"]),
                                      capture_output=True, env={"LC_ALL": "C"}, check=True)
            self.assertEqual(json.loads(restored.stdout)["answer"], original)

    @staticmethod
    def final_response(raw, *, model=c.project.MODEL, effort="HIGH", finish="STOP"):
        return response(200, modelVersion=model, thinkingLevel=effort, candidates=[dict(finishReason=finish,
                        content=dict(parts=[dict(thought=True, text="hidden-reasoning"), dict(text=raw)]))])

    def test_no_blind_packet_on_incomplete_unsafe_or_wrong_receipt(self):
        raw = json.dumps(answer())
        fragmented = self.final_response(raw)
        fragmented.json.return_value["candidates"][0]["content"]["parts"] = [dict(text=raw[:10]), dict(text=raw[10:])]
        stream = self.final_response(raw)
        stream.headers["Content-Type"] = "text/event-stream"
        for idx, (res, expected) in enumerate((
                (self.final_response(raw, model="other"), "different-model-version"),
                (self.final_response(raw, effort="LOW"), "different-effort"),
                (self.final_response(raw, effort="OTHER"), "different-effort"),
                (self.final_response(raw, finish="MAX_TOKENS"), "incomplete:MAX_TOKENS"),
                (c.requests.Timeout(), "timeout"),
                (self.final_response(raw[:-2]), "capture-failed"),
                (self.final_response(json.dumps(dict(answer(), evidence=KEY))), "capture-failed"),
                (self.final_response(json.dumps(dict(answer(), concern="<think>hidden-reasoning</think>"))), "capture-failed"),
                (self.final_response(json.dumps(dict(answer(), unknown="extra"))), "capture-failed"),
                (self.final_response('{"concern":"other",' + raw[1:]), "capture-failed"),
                (self.final_response('{"concern":"incomplete"}'), "capture-failed"),
                (fragmented, "capture-failed"), (stream, "capture-failed"))):
            with self.subTest(idx=idx):
                self.http.post.side_effect = [res]
                packets, rows = self.execute(self.env(pt=idx, utc=idx))
                self.assertEqual(rows[0]["status"], expected)
                self.assertNotIn("sealed", rows[0])
                self.assertIsNone(packets[0]["encryptedAnswer"])

    def test_no_partial_pair_and_no_replay_after_failed_attempt(self):
        self.state["providers"]["gemini-flash"] = 12
        packets, rows = self.execute(self.env("flash-low", cases="1,2", utc=12, extra=4))
        self.assertEqual([r["status"] for r in rows], ["validated"]*2 + ["insufficient-pair-quota"]*2)
        self.assertEqual(len(packets), 2)
        self.assertEqual(self.state["providers"], {"gemini-flash": 18})
        self.assertEqual(self.state["windows"]["GEMINI_API_KEY:gemini-3.8-flash"]["attempts"], 6)
        self.http.post.side_effect = [response(503)]
        packets, rows = self.execute(self.env())
        self.assertEqual([r["status"] for r in rows], ["http-503", "not-attempted:http-503"])
        self.assertIsNone(packets[0]["encryptedAnswer"])
        self.assertEqual(self.state["providers"][c.project.ID], 1)
        with self.assertRaises(pe.Invalid):
            self.execute(self.env())
        self.assertEqual(self.http.post.call_count, 3)

    def test_all_gemini_plans_exactly_40_unique_cells(self):
        _, rows = self.execute(dict(CONTROL="all-gemini", CASES="1,2,3,4"))
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({r["cell"] for r in rows}), 40)
        self.assertEqual([(rows[i]["model"], rows[i]["requested"]) for i in range(0, 40, 8)],
                         [(c.PRESETS[k][1], c.PRESETS[k][2]) for k in c.CONTROL_ORDER])
        self.http.post.assert_not_called()

    def test_all_gemini_continues_after_503_and_stops_429_for_only_that_model(self):
        env = self.env(cases="1,2") | {"CONTROL": "all-gemini", "PROJECT_OBSERVATION": ""}
        reply = self.http.post.side_effect

        def mixed(url, **kw):
            if self.http.post.call_count == 1:
                return response(503)
            if self.http.post.call_count == 3:
                return response(429)
            return reply(url, **kw)

        self.http.post.side_effect = mixed
        packets, rows = self.execute(env)
        self.assertEqual([r["status"] for r in rows], [
            "http-503", "validated", "http-429", "not-attempted:http-429",
            *(["validated"] * 8), *(["not-attempted:http-429"] * 8)])
        self.assertEqual(self.http.post.call_count, 11)
        self.assertEqual(len(self.saved), 11)
        self.assertEqual(sum(p["encryptedAnswer"] is not None for p in packets), 9)
        self.assertEqual(self.state["providers"],
                         {"gemini-flash": 3, c.project.ID: 4, "gemini-hydrogen": 4})
        self.assertEqual(self.state["used"], 45)

    def test_no_observation_uses_google_quota_not_the_local_daily_ceiling(self):
        env = self.env("flash-low", cases="2,3") | {"PROJECT_OBSERVATION": ""}
        self.state["providers"]["gemini-flash"] = 21
        self.state["windows"]["GEMINI_API_KEY:gemini-3.8-flash"] = dict(
            day="2026-12-15", used=19, attempts=19, tokens=100)
        reply = self.http.post.side_effect
        self.http.post.side_effect = lambda url, **kw: (
            reply(url, **kw) if self.http.post.call_count == 1 else response(429))
        packets, rows = self.execute(env)
        self.assertEqual([r["status"] for r in rows],
                         ["validated", "http-429", "not-attempted:http-429", "not-attempted:http-429"])
        self.assertIsNotNone(packets[0]["encryptedAnswer"])
        self.assertIsNone(packets[1]["encryptedAnswer"])
        self.assertEqual(len(self.saved), 2)
        self.assertEqual(self.state["providers"]["gemini-flash"], 23)
        self.assertEqual(self.state["windows"]["GEMINI_API_KEY:gemini-3.8-flash"]["attempts"], 21)
        self.assertEqual(self.state["used"], 45)

    def test_no_observation_still_requires_owner_free_project_and_durable_ledger(self):
        env = self.env() | {"PROJECT_OBSERVATION": ""}
        for key, value in (("GITHUB_ACTOR_ID", "400"), ("PROJECT_CONFIRMED", "0"),
                           ("CONSERVATIVE_PE_AI_FREE_TIER", "0"), ("GEMINI_API_KEY", "")):
            with self.subTest(key=key), self.assertRaises(pe.Invalid):
                self.execute(env | {key: value})
        self.file.return_value = False
        with self.assertRaises(pe.Invalid):
            self.execute(env)
        self.http.post.assert_not_called()
        self.publish.assert_not_called()

    def test_confirmed_only_in_exclusive_fresh_scope(self):
        env = self.env()
        for k, value in (("GITHUB_ACTOR_ID", "400"), ("GITHUB_TRIGGERING_ACTOR", "other"),
                         ("GITHUB_REF", "refs/heads/pr"), ("GENERATED_BRANCH_MODE", "0"),
                         ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_EVENT_NAME", "pull_request"),
                         ("GITHUB_REPOSITORY", "other/fork"), ("PROJECT_DELIVERY", "1"),
                         ("CONSERVATIVE_PE_AI_FREE_TIER", "0"), ("GEMINI_API_KEY", "")):
            with self.subTest(k=k), self.assertRaises(pe.Invalid):
                self.execute(env | {k: value})
        for old, new in (("11:00", "10:30"), ("11:00", "11:03"), ("0/20", "0/21"), ("0/5", "1/5"),
                         ("HIGH", "MEDIUM"), ("PT=0", "PT=1"), ("UTC=0", "UTC=1"), ("0/250000", "0/1000"),
                         ("0/20", "1/20"), ("EXTRA=0", "EXTRA=1")):
            with self.subTest(new=new), self.assertRaises(pe.Invalid):
                self.execute(env | dict(PROJECT_OBSERVATION=env["PROJECT_OBSERVATION"].replace(old, new)))
        self.state["providers"][c.project.ID] = 1
        self.state["windows"]["GEMINI_API_KEY:" + c.project.MODEL] = dict(day="2026-12-15", used=1, attempts=1, tokens=100)
        lower = self.env(pt=1, utc=1)
        lower["PROJECT_OBSERVATION"] = lower["PROJECT_OBSERVATION"].replace("1/20", "0/20")
        with self.assertRaises(pe.Invalid):
            self.execute(lower)
        self.file.return_value = False
        with self.assertRaises(pe.Invalid):
            self.execute(self.env(pt=1, utc=1))
        self.http.post.assert_not_called()
        self.publish.assert_not_called()

    def test_publish_failure_stale_recheck_and_missing_packet_never_count_as_sealed(self):
        self.publish.side_effect = OSError("not persisted")
        with self.assertRaises(OSError):
            self.execute(self.env())
        self.http.post.assert_not_called()
        self.publish.side_effect = lambda _: setattr(self.now, "return_value", NOW + timedelta(hours=1))
        _, rows = self.execute(self.env(pt=1, utc=1))
        self.assertEqual(rows[0]["status"], "deadline")
        self.http.post.assert_not_called()
        self.now.return_value = NOW
        self.publish.side_effect = lambda state: self.saved.append(deepcopy(state))
        with patch.object(c.bench, "encrypted_answer", return_value=None):
            packets, rows = self.execute(self.env(pt=2, utc=2))
        self.assertEqual([r["status"] for r in rows], ["capture-failed", "not-attempted:capture-failed"])
        self.assertIsNone(packets[0]["encryptedAnswer"])
        self.assertEqual(self.state["providers"][c.project.ID], 3)

    def test_workflow_is_owner_manual_and_only_binds_existing_key(self):
        file = Path(".github/workflows/conservative-pe-ai.yml").read_text()
        job = file.split("\n  comparison:\n")[1].split("\n  refresh:\n")[0]
        self.assertEqual(job.count("secrets."), 1)
        for guard in ("github.event_name == 'workflow_dispatch'", "github.actor == github.repository_owner",
                      "github.triggering_actor == github.repository_owner", "github.ref == 'refs/heads/main'",
                      "inputs.mode == 'comparison'", "!inputs.delivery", "group: conservative-pe-benchmark",
                      "inputs.confirm_comparison && secrets.GEMINI_API_KEY", "generated_branch.py restore"):
            self.assertIn(guard, job)
        self.assertIn("inputs.mode != 'comparison'", file.split("\n  refresh:\n")[1])
        self.assertNotIn("publish ", job)
        self.assertNotIn("upload-artifact", job)
