"""Offline SEC seeder client tests, using hand-written synthetic payloads."""
import contextlib
import io
import unittest
import urllib.error
from unittest import mock

from sec_seed_fixtures import (
    FakeSec, NOW, Runner, SYNTHETIC_BYTES, fin, ok, sec, world,
    setUpModule as setUpModule,
    tearDownModule as tearDownModule,
)


# ---------------------------------------------------------------------------------------------
# SEC access rules
# ---------------------------------------------------------------------------------------------
class AccessRulesTest(unittest.TestCase):
    def test_default_user_agent_is_exact(self):
        self.assertEqual(sec.DEFAULT_USER_AGENT, "SecSeed w556087587@gmail.com")
        self.assertEqual(sec.resolve_user_agent({}), "SecSeed w556087587@gmail.com")
        self.assertEqual(sec.resolve_user_agent({"PATH": "x"}), "SecSeed w556087587@gmail.com")

    def test_env_overrides_and_is_trimmed(self):
        self.assertEqual(sec.resolve_user_agent({"SEC_USER_AGENT": "  Me me@example.com "}), "Me me@example.com")

    def test_blank_env_is_refused(self):
        for value in ("", "   ", "\t\n"):
            with self.assertRaises(sec.UserAgentError):
                sec.resolve_user_agent({"SEC_USER_AGENT": value})
        with self.assertRaises(sec.UserAgentError):
            sec.resolve_user_agent({"SEC_USER_AGENT": "bad\nagent"})

    def test_main_refuses_blank_user_agent_without_any_request(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, SYNTHETIC_BYTES)})
        for value in ("", "  "):
            code, text = runner.run(fake, "--tickers", "AAPL", environ={"SEC_USER_AGENT": value})
            self.assertEqual(code, 2)
            self.assertIn("SEC_USER_AGENT", text)
        self.assertEqual(fake.requests, [])
        self.assertEqual(runner.files(), [])

    def test_main_refuses_in_ci(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, SYNTHETIC_BYTES)})
        for env in ({"CI": "true"}, {"GITHUB_ACTIONS": "true"}, {"CI": "1"}, {"GITHUB_ACTIONS": "yes"}):
            code, text = runner.run(fake, "--tickers", "AAPL", environ=env)
            self.assertEqual(code, 2, env)
            self.assertIn("local manual use only", text)
        self.assertEqual(fake.requests, [])
        # a false-looking CI variable does not block
        for env in ({"CI": "false"}, {"CI": "0"}, {"CI": ""}, {"GITHUB_ACTIONS": "false"}):
            self.assertIsNone(sec.refusal_reason(env), env)
        self.assertIsNotNone(sec.refusal_reason({"CI": "true"}))

    def test_every_request_carries_user_agent_and_gzip_is_decoded(self):
        fake = FakeSec()
        fake.route(sec.TICKERS_URL, ok({"0": {"cik_str": 320193, "ticker": "AAPL"}}, gzipped=True))
        fake.route(sec.FACTS_URL.format(cik="0000320193"), ok(SYNTHETIC_BYTES, gzipped=True))
        client = sec.SecClient(sec.resolve_user_agent({}), opener=fake, sleeper=lambda seconds: None)
        self.assertEqual(client.ticker_map(), {"AAPL": "0000320193"})
        payload = client.company_facts(320193)
        self.assertEqual(payload["entityName"], "Synthetic Inc.")
        self.assertEqual(len(fake.requests), 2)
        for request in fake.requests:
            self.assertEqual(request.get_header("User-agent"), "SecSeed w556087587@gmail.com")
            self.assertIn("gzip", request.get_header("Accept-encoding"))

    def test_default_client_uses_env_user_agent_and_urllib_opener(self):
        runner = Runner(self)
        fake = world({"AAPL": (320193, SYNTHETIC_BYTES)})
        buffer = io.StringIO()
        with mock.patch.object(sec, "urllib_opener", fake), mock.patch.object(sec.time, "sleep") as sleep, \
                contextlib.redirect_stdout(buffer):
            code = sec.main(["--tickers", "AAPL", "--out", runner.out, "--report-dir", runner.report,
                             "--data-dir", runner.data], now=NOW, environ={"SEC_USER_AGENT": "Env Agent a@b.co"})
        self.assertEqual(code, 0)
        self.assertEqual({r.get_header("User-agent") for r in fake.requests}, {"Env Agent a@b.co"})
        self.assertEqual(len(fake.requests), 2)
        self.assertEqual(sleep.call_count, 2)       # one sleep per request, nothing really slept


# ---------------------------------------------------------------------------------------------
# SecClient: pacing, backoff, failure budget
# ---------------------------------------------------------------------------------------------
class ClientTest(unittest.TestCase):
    URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"

    def client(self, *responses, url=None, **kwargs):
        events = []
        fake = FakeSec(events)
        fake.route(url or self.URL, *responses)
        client = sec.SecClient("T t@example.com", opener=fake, sleeper=lambda s: events.append(("sleep", s)), **kwargs)
        return client, fake, events

    def sleeps(self, events):
        return [value for kind, value in events if kind == "sleep"]

    def test_sleep_follows_every_request_success_or_failure(self):
        client, fake, events = self.client((500, b"x"), (200, b"{}"), url=None)
        client.get_json(self.URL)
        self.assertEqual(sec.MIN_INTERVAL, 0.13)
        requests = [i for i, (kind, _) in enumerate(events) if kind == "request"]
        self.assertEqual(len(requests), 2)
        for index in requests:
            kind, seconds = events[index + 1]
            self.assertEqual(kind, "sleep")
            self.assertGreaterEqual(seconds, 0.13)
        # a request that raises is followed by the pacing sleep too
        client, fake, events = self.client(urllib.error.URLError("boom"), (200, b"{}"))
        client.get_json(self.URL)
        self.assertEqual(events[0][0], "request")
        self.assertEqual(events[1], ("sleep", sec.MIN_INTERVAL))

    def test_429_backs_off_exponentially_then_succeeds(self):
        client, fake, events = self.client((429, b""), (429, b""), (429, b""), (200, b'{"a": 1}'))
        self.assertEqual(client.get_json(self.URL), {"a": 1})
        self.assertEqual(self.sleeps(events), [0.13, 2, 0.13, 4, 0.13, 8, 0.13])
        self.assertEqual(client.consecutive_failures, 0)

    def test_gives_up_on_one_url_after_bounded_attempts(self):
        client, fake, events = self.client((429, b""))
        with self.assertRaises(sec.FetchError):
            client.get_json(self.URL)
        self.assertEqual(len(fake.requests), 6)
        self.assertEqual([s for s in self.sleeps(events) if s != 0.13], [2, 4, 8, 16, 32])
        self.assertEqual(client.consecutive_failures, 6)

    def test_retryable_problems(self):
        for response in ((403, b""), (503, b""), (500, b""), urllib.error.URLError("down"),
                         TimeoutError("slow"), (200, b"not json"), (200, b"[1"), (200, b"\x1f\x8bbroken")):
            client, fake, events = self.client(response, (200, b"{}"))
            self.assertEqual(client.get_json(self.URL), {}, response)
            self.assertEqual(len(fake.requests), 2, response)
            self.assertIn(2, self.sleeps(events), response)

    def test_other_client_errors_are_not_retried(self):
        client, fake, events = self.client((400, b""), (200, b"{}"))
        with self.assertRaises(sec.FetchError):
            client.get_json(self.URL)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(client.consecutive_failures, 1)

    def test_404_on_companyfacts_is_not_a_failure(self):
        client, fake, events = self.client((404, b"{}"))
        for _ in range(30):
            self.assertIsNone(client.company_facts(1))
        self.assertEqual(client.consecutive_failures, 0)
        self.assertEqual(client.failed_attempts, 0)
        self.assertEqual(len(fake.requests), 30)
        # ... but a missing company_tickers.json is
        client, fake, events = self.client((404, b"{}"), url=sec.TICKERS_URL)
        with self.assertRaises(sec.FetchError):
            client.ticker_map()

    def test_ten_consecutive_failures_across_urls_stop_the_run(self):
        events = []
        fake = FakeSec(events)
        urls = [f"https://data.sec.gov/api/xbrl/companyfacts/CIK{n:010d}.json" for n in range(1, 5)]
        for url in urls:
            fake.route(url, (429, b""))
        client = sec.SecClient("T", opener=fake, sleeper=lambda s: None)
        with self.assertRaises(sec.FetchError):
            client.get_json(urls[0])                    # 6 failed attempts
        self.assertEqual(client.consecutive_failures, 6)
        with self.assertRaises(sec.TooManyFailures):
            client.get_json(urls[1])                    # 4 more → 10
        self.assertEqual(client.consecutive_failures, 10)
        self.assertEqual(len(fake.requests), 10)

    def test_404_and_success_reset_the_failure_count(self):
        events = []
        fake = FakeSec(events)
        bad = [f"https://data.sec.gov/api/xbrl/companyfacts/CIK{n:010d}.json" for n in (1, 2, 3)]
        for url in bad:
            fake.route(url, (500, b""))
        gone = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000009.json"
        fine = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000008.json"
        fake.route(gone, (404, b""))
        fake.route(fine, ok({}))
        client = sec.SecClient("T", opener=fake, sleeper=lambda s: None)
        with self.assertRaises(sec.FetchError):
            client.get_json(bad[0])                     # 6
        self.assertIsNone(client.get_json(gone, allow_404=True))
        self.assertEqual(client.consecutive_failures, 0)
        with self.assertRaises(sec.FetchError):
            client.get_json(bad[1])                     # 6 again: no TooManyFailures thanks to the 404
        client.get_json(fine)
        self.assertEqual(client.consecutive_failures, 0)
        with self.assertRaises(sec.FetchError):
            client.get_json(bad[2])

    def test_urllib_opener_returns_status_of_http_errors(self):
        error = urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, io.BytesIO(b"slow down"))
        self.addCleanup(error.close)
        with mock.patch.object(sec.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(sec.urllib_opener(object()), (429, b"slow down"))
        with mock.patch.object(sec.urllib.request, "urlopen", side_effect=urllib.error.URLError("dns")):
            with self.assertRaises(OSError):
                sec.urllib_opener(object())

    def test_cik_url_is_zero_padded(self):
        self.assertEqual(sec.cik10(320193), "0000320193")
        self.assertEqual(sec.cik10("1067983"), "0001067983")
        client, fake, events = self.client(ok({}), url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json")
        self.assertEqual(client.company_facts(320193), {})
        self.assertEqual(fake.urls(), ["https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"])

    def test_ticker_map(self):
        payload = {
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"},
            "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "Berkshire"},
            "2": {"cik_str": 14693, "ticker": "BF.B", "title": "Brown Forman"},
            "3": {"cik_str": "789019", "ticker": "msft"},
            "4": {"cik_str": 999, "ticker": "AAPL"},                 # duplicate: the first wins
            "5": {"cik_str": 5, "ticker": "^BAD"},
            "6": {"cik_str": None, "ticker": "NOCIK"},
            "7": {"cik_str": True, "ticker": "BOOL"},
            "8": "junk",
            "9": {"cik_str": 7, "ticker": "2330.TW"},                # not a US key
        }
        self.assertEqual(sec.parse_ticker_map(payload), {
            "AAPL": "0000320193", "BRK-B": "0001067983", "BF-B": "0000014693", "MSFT": "0000789019",
        })
        self.assertEqual(sec.parse_ticker_map([]), {})
        self.assertEqual(sec.parse_ticker_map(None), {})


class PreEpochSplitTest(unittest.TestCase):
    """Synthetic chart payload: Windows cannot convert negative timestamps, so pre-1970 splits are dropped."""

    def test_pre_epoch_events_dropped_and_parse_splits_works(self):
        payload = {"chart": {"result": [{"events": {"splits": {
            "-1": {"date": -1262304000, "numerator": 2, "denominator": 1},
            "2": {"date": 1400000000, "numerator": 2, "denominator": 1},
        }}}]}}
        cleaned = sec.drop_pre_epoch_splits(payload)
        self.assertEqual(list(cleaned["chart"]["result"][0]["events"]["splits"]), ["2"])
        self.assertEqual(fin.parse_splits(cleaned), [["2014-05-13", 2.0]])
        self.assertEqual(sec.drop_pre_epoch_splits({}), {})
        self.assertEqual(sec.drop_pre_epoch_splits(None), None)


if __name__ == "__main__":
    unittest.main()
