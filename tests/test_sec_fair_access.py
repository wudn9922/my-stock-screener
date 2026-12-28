"""Real collector entry points with mocked SEC wire; no live calls, secrets, or production data."""
from email.message import Message
from functools import partial
import io
import json
import math
import multiprocessing
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.request import Request
from urllib.response import addinfourl

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_insider_buys_us import ARCHIVES, Client, CollectionPending
from build_sec_radar import Cooldown, NotPublished, SecHttp
from build_us_segments import Client as SegmentClient, StopFetch
from sec_edgar_throttle import ArchivesThrottle, LANE_GAPS, configured_agent
from sec_ipos import Edgar, SecIpoError

AGENT = "Atlas regression contact@example.invalid"
URL = ARCHIVES + "edgar/daily-index/2026/QTR4/index.json"
CHECKPOINT = ROOT / ".github/actions/sec-fair-access"
HANDOFF = runpy.run_path(str(CHECKPOINT / "checkpoint.py"))["handoff"]


def response(code, **headers):
    values = Message()
    for name, value in headers.items():
        values[name] = value
    reply = addinfourl(io.BytesIO(b"{}"), values, URL, code)
    reply.msg = "fixture"
    return reply


def compete(path, entered, release, done):
    """The parent holds the SEC lock; this independent collector must never reach its wire."""
    throttle = ArchivesThrottle(path, clock=lambda: 5000)
    entered.set()
    release.wait(10)
    try:
        throttle.admit(lambda: done.set(), sleep=lambda _: None)
    except OSError as exc:
        if getattr(exc, "code", None) == 429:
            return
        raise


class FairAccess(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(TemporaryDirectory())
        self.state = Path(self.dir) / "local/clock.json"
        self.enterContext(patch.dict(os.environ, {"SEC_USER_AGENT": AGENT, "ATLAS_SEC_STATE": str(self.state),
                                                 "ATLAS_SEC_LANE": "archives"}))
        # Real throttle, but omit the first pacing sleep in these transport-contract tests.
        self.enterContext(patch.object(ArchivesThrottle, "gap", return_value=0))

    def test_radar_denial_stops_form4_ipo_segments_and_next_pe_reader_before_network(self):
        for code, hint in [(403, "5400"), (429, "7200"), (503, "4000")]:
            with self.subTest(code=code):
                self.state.unlink(missing_ok=True)
                with patch("urllib.request.AbstractHTTPHandler.do_open", return_value=response(code, **{"Retry-After": hint})) as wire, \
                     patch.object(requests.Session, "get", side_effect=AssertionError("should be locally blocked")):
                    with self.assertRaisesRegex(Cooldown, f"SEC HTTP {code}"):
                        SecHttp({}).get(URL)
                    self.assertEqual(wire.call_args.args[-1].get_header("User-agent"), AGENT)
                    expiry = json.loads(self.state.read_text())["cooldownUntil"]
                    self.assertGreater(expiry, time.time() + int(hint) - 2)
                    with self.assertRaises(CollectionPending):
                        Client().get(URL)
                    with self.assertRaises(SecIpoError):
                        Edgar(configured_agent()).read("edgar/index")
                    with self.assertRaises(StopFetch):
                        SegmentClient(requests.Session(), configured_agent(), 30).get(URL)
                    with self.assertRaises(Cooldown):
                        SecHttp({}).get(URL)
                    self.assertEqual(wire.call_count, 1)
                    self.assertEqual(json.loads(self.state.read_text())["cooldownUntil"], expiry)

    def test_ipo_denial_stops_radar_and_404_does_not_stop_a_healthy_later_request(self):
        class Denied:
            status_code, headers = 403, {"Retry-After": "77"}
            def close(self):
                pass
        with patch.object(requests.Session, "get", return_value=Denied()) as get:
            with self.assertRaises(SecIpoError):
                Edgar(configured_agent()).read("edgar/index")
            self.assertIs(get.call_args.kwargs["allow_redirects"], False)
            self.assertEqual(get.call_args.kwargs["headers"]["User-Agent"], AGENT)
        with patch("urllib.request.AbstractHTTPHandler.do_open", side_effect=[response(404), response(200)]) as wire:
            with self.assertRaises(Cooldown):
                SecHttp({}).get(URL)
            self.assertEqual(wire.call_count, 0)
            self.state.unlink()
            with self.assertRaises(NotPublished):
                SecHttp({}).get(URL)
            self.assertEqual(SecHttp({}).get(URL), b"{}")
            self.assertEqual(wire.call_count, 2)

    def test_independent_process_sees_refusal_before_it_can_send(self):
        ctx = multiprocessing.get_context("spawn")
        entering, go, sent = (ctx.Event() for _ in range(3))
        process = ctx.Process(target=compete, args=(self.state, entering, go, sent))
        throttle = ArchivesThrottle(self.state, clock=lambda: 5000)
        def first():
            process.start()
            self.assertTrue(entering.wait(10))
            go.set()
            return response(403)
        try:
            throttle.admit(first, sleep=lambda _: None).close()
            process.join(10)
            self.assertEqual(process.exitcode, 0)
            self.assertFalse(sent.is_set())
        finally:
            if process.is_alive():
                process.terminate()
                process.join(10)

    def test_two_senders_share_one_rate_clock_and_corruption_fails_closed(self):
        mono = 10
        delays = []
        def sleep(delay):
            nonlocal mono
            self.assertGreaterEqual(delay, 0)
            delays.append(delay)
            mono += delay
        with patch("time.monotonic", side_effect=lambda: mono):
            for _ in range(3):
                ArchivesThrottle.network().admit(partial(response, 200), sleep=sleep, gap=.7).close()
        self.assertEqual(len(delays), 3)
        for pause in delays:
            self.assertAlmostEqual(pause, .7)
        self.assertLessEqual(sum(math.ceil(1 / gap) for gap in LANE_GAPS.values()), 5)
        self.state.write_text("corrupt")
        with patch("urllib.request.AbstractHTTPHandler.do_open", side_effect=AssertionError("no wire")):
            with self.assertRaises(Cooldown):
                SecHttp({}).get(URL)

    def test_invalid_agent_or_redirect_target_makes_no_network_request(self):
        with patch("urllib.request.AbstractHTTPHandler.do_open", side_effect=AssertionError("no wire")):
            for url in ["http://www.sec.gov/files/check", "https://invalid.example/"]:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    ArchivesThrottle.network().opener(AGENT)(Request(url), timeout=1)
            with patch.dict(os.environ, {"SEC_USER_AGENT": "unnamed"}), self.assertRaises(ValueError):
                SecHttp({})

    def test_cross_runner_handoff_maximum_conflicting_snapshots_and_no_healthy_overwrite(self):
        workspace, scratch = Path(self.dir), Path(self.dir) / "temp"
        scratch.mkdir()
        state = workspace / ".cache/sec-edgar-cooldown.json"
        state.parent.mkdir()
        state.write_text('{"cooldownUntil":2800}')
        HANDOFF("remember", "archives", workspace, scratch)
        state.write_text('{"cooldownUntil":1000}')
        for lane, deadline in [("ipo", 5200), ("pe", 1400)]:
            path = workspace / f".cache/sec-holds/{lane}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"cooldownUntil": deadline}))
        HANDOFF("start", "archives", workspace, scratch)
        self.assertEqual(json.loads(state.read_text())["cooldownUntil"], 5200)
        self.assertFalse(HANDOFF("finish", "archives", workspace, scratch))
        state.write_text('{"cooldownUntil":10800}')
        self.assertTrue(HANDOFF("finish", "archives", workspace, scratch))
        self.assertEqual(json.loads((workspace / ".cache/sec-holds/archives.json").read_text())["cooldownUntil"], 10800)

    def test_malformed_restored_snapshot_does_not_admit_requests_or_poison_remote_cache(self):
        workspace, scratch = Path(self.dir), Path(self.dir) / "temp"
        scratch.mkdir()
        state = workspace / ".cache/sec-edgar-cooldown.json"
        state.parent.mkdir()
        state.write_text("{}")
        HANDOFF("start", "ipo", workspace, scratch)
        self.assertTrue(ArchivesThrottle(state).active())
        self.assertFalse(HANDOFF("finish", "ipo", workspace, scratch))

    def test_all_existing_sec_stage_pairs_share_one_contact_and_checkpoint_action(self):
        def load(path):
            return yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        action = load(CHECKPOINT / "action.yml")["runs"]["steps"]
        restored = {step["with"]["path"] for step in action if "cache/restore@" in step.get("uses", "")}
        self.assertEqual(restored, {".cache/sec-edgar-cooldown.json", *(f".cache/sec-holds/{name}.json" for name in LANE_GAPS)})
        for name, lane, groups in [("research-data","archives",2), ("insider-buys-us","archives",1),
                                   ("market-extras","ipo",1), ("conservative-pe-ai","pe",1),
                                   ("conservative-pe-free-fill","pe-fill",1)]:
            workflow = load(ROOT / f".github/workflows/{name}.yml")
            steps = [s for job in workflow["jobs"].values() for s in job.get("steps", [])]
            guarded = [s for s in steps if s.get("uses") == "./.github/actions/sec-fair-access"]
            self.assertEqual([s["with"] for s in guarded], [{"mode":"start","lane":lane}, {"mode":"finish","lane":lane}] * groups)
            self.assertIn("${{ secrets.SEC_USER_AGENT }}", [s.get("env", {}).get("SEC_USER_AGENT") for s in steps])
