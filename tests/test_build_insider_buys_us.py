from contextlib import redirect_stderr
import errno
import http.client
import io
import json
from datetime import datetime, date, timezone
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_insider_buys_us import (
    ARCHIVES, DAILY_INDEX, REQUEST_BUDGET, REQUEST_MAX_BYTES, Client, CollectionPending,
    SourceError, build, previous_edgar_date,
)

DAY = date(2026, 11, 27)
FORM = Path(__file__).with_name("fixtures") / "sec_ownership" / "form4.xml"
INDEX = b"""Description: Daily Form Index of EDGAR Dissemination Feed
Form Type   Company Name                               CIK       Date Filed  File Name
--------------------------------------------------------------------------------
4           EXAMPLE ISSUER INC                         1090001   20261127    edgar/data/1090001/0001090001-26-000001.txt
"""


class FakeSec:
    def __init__(self, pause=False, fail=False, missing=False):
        self.pause, self.fail, self.missing = pause, fail, missing
        self.queried = []

    def get(self, url):
        self.queried.append(url)
        if url.startswith(DAILY_INDEX) and url.endswith("index.json"):
            names = ["form.20261127.idx"] if "2026/QTR4" in url and not self.missing else ["form.20260930.idx"] if "QTR3" in url else ["form.20261125.idx"]
            return json.dumps({"directory": {"item": [{"name": name} for name in names]}}).encode()
        if url.startswith(DAILY_INDEX):
            if "20260930" in url:
                return INDEX.splitlines(keepends=True)[0] + b"".join(INDEX.splitlines(keepends=True)[1:3])
            return INDEX
        if self.pause:
            raise CollectionPending("budget")
        if self.fail:
            raise SourceError("bad source")
        return FORM.read_bytes()


class ProducerTest(unittest.TestCase):
    def test_collection_resumes_without_refetching_indexes_and_preserves_report_on_error(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            universe, report, cache = (root / n for n in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            report.write_bytes(b'{"asOf":"2026-11-25","keep":true}')
            for source, exception in [(FakeSec(pause=True), CollectionPending), (FakeSec(fail=True), SourceError), (FakeSec(missing=True), SourceError)]:
                with self.assertRaises(exception):
                    build(client=source, cache=cache, universe=universe, report=report, as_of=DAY)
                self.assertEqual(report.read_bytes(), b'{"asOf":"2026-11-25","keep":true}')
            source = FakeSec()
            result = build(client=source, cache=cache, universe=universe, report=report, as_of=DAY)
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)
            self.assertEqual([u for u in source.queried if not u.endswith("index.json")],
                             [ARCHIVES + "edgar/data/1090001/0001090001-26-000001.txt"])
            source = FakeSec()
            self.assertEqual(build(client=source, cache=cache, universe=universe, report=report, as_of=DAY)["stocks"], result["stocks"])
            self.assertTrue(all(u.endswith("index.json") for u in source.queried))

    def test_cutoff_uses_us_local_day_and_excludes_sec_federal_holidays(self):
        self.assertEqual(previous_edgar_date(datetime(2026, 11, 27, 8, 13, tzinfo=timezone.utc)), date(2026, 11, 25))
        self.assertEqual(previous_edgar_date(datetime(2026, 7, 8, 6, 59, tzinfo=timezone.utc)), date(2026, 7, 6))
        self.assertEqual(previous_edgar_date(datetime(2026, 7, 8, 7, 0, tzinfo=timezone.utc)), date(2026, 7, 7))

    def test_request_pacing_and_required_user_agent(self):
        now = 0.0
        started = []

        def sleep(delay):
            nonlocal now
            now += delay

        def open_fake(request, timeout):
            self.assertEqual(request.get_header("User-agent"), "Test Contact fixture@example.invalid")
            self.assertLessEqual(timeout, 20)
            started.append(now)
            stream = io.BytesIO(b"{}")
            stream.headers = {"Content-Length": "2"}
            return stream

        with self.assertRaises(SourceError):
            Client("")
        client = Client("Test Contact fixture@example.invalid", opener=open_fake, clock=lambda: now, sleep=sleep)
        for _ in range(5):
            self.assertEqual(client.get(ARCHIVES + "fixture"), b"{}")
        self.assertEqual([round(t, 1) for t in started], [0.0, 0.3, 0.6, 0.9, 1.2])
        with self.assertRaises(SourceError):
            client.get("https://offhost.example.test/")


def response(body=b"ok", length=None):
    stream = io.BytesIO(body)
    stream.headers = {"Content-Length": str(len(body) if length is None else length)}
    return stream


def http_error(code, retry_after=None):
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return HTTPError(ARCHIVES + "private-url", code, "private-response", headers, io.BytesIO())


class TransportTest(unittest.TestCase):
    url = DAILY_INDEX + "2026/QTR4/index.json"

    def client(self, *answers):
        self.now = 0.0
        self.calls = []
        replies = iter(answers)

        def advance(delay):
            self.now += delay

        def opener(request, timeout):
            self.calls.append((self.now, request.full_url, timeout))
            answer = next(replies)
            if isinstance(answer, Exception):
                raise answer
            return answer

        return Client("private-identity", opener=opener, sleep=advance, clock=lambda: self.now, wall_clock=lambda: 0)

    def test_transient_failures_retry_once_then_resume_pacing(self):
        for fault in [URLError(TimeoutError()), URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")),
                      http.client.IncompleteRead(b"partial"), http.client.RemoteDisconnected(),
                      ConnectionResetError(), response(b"x", 2), http_error(502)]:
            with self.subTest(fault=type(fault).__name__), redirect_stderr(io.StringIO()):
                client = self.client(fault, response(), response())
                self.assertEqual(client.get(self.url), b"ok")
                self.assertEqual(client.get(self.url), b"ok")
                self.assertEqual([call[0] for call in self.calls], [0, 1, 1.3])
                self.assertEqual(client.requests, 3)

    def test_eof_and_interrupted_transport_recover_once_or_retain_the_report(self):
        for fault, label in [
            (URLError(ssl.SSLEOFError("private-tls")), "tls-eof"),
            (http.client.BadStatusLine("HTTP/1.1 20"), "incomplete-status"),
            (URLError(OSError(errno.ENETRESET, "private-network")), "connection-interrupted"),
        ]:
            with self.subTest(label=label), TemporaryDirectory() as directory, redirect_stderr(io.StringIO()) as log:
                root = Path(directory)
                universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
                universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
                old = b'{"asOf":"2026-11-25","keep":true}'
                report.write_bytes(old)
                sec = FakeSec()
                q3, q4 = (sec.get(DAILY_INDEX + f"2026/QTR{q}/index.json") for q in (3, 4))
                client = self.client(response(q3), response(q4), response(sec.get(DAILY_INDEX + "form.20260930.idx")),
                                     response(INDEX), fault, fault)
                with self.assertRaises(SourceError) as caught:
                    build(client=client, cache=cache, universe=universe, report=report, as_of=DAY)
                self.assertEqual(str(caught.exception), f"EDGAR filing: {label} after retry; previous report retained")
                self.assertEqual(client.requests, 6)
                self.assertEqual(report.read_bytes(), old)
                resumed = self.client(response(q3), response(q4), fault, response(FORM.read_bytes()))
                result = build(client=resumed, cache=cache, universe=universe, report=report, as_of=DAY)
                self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)
                self.assertEqual(json.loads(report.read_bytes()), result)
                self.assertEqual(resumed.requests, 4)
                self.assertEqual(self.calls[-1][1], self.calls[-2][1])
                self.assertAlmostEqual(self.calls[-1][0] - self.calls[-2][0], 1.0)
                self.assertEqual(log.getvalue(), f"EDGAR filing: {label}; one bounded retry allowed\n" * 2)

    def test_retry_after_is_a_minimum_and_never_ignored(self):
        for header in ["4", "Thu, 01 Jan 1970 00:00:04 GMT"]:
            with self.subTest(header=header), redirect_stderr(io.StringIO()):
                client = self.client(http_error(503, header), response())
                client.deadline = 6
                self.assertEqual(client.get(self.url), b"ok")
                self.assertEqual(self.calls, [(0, self.url, 6), (4, self.url, 2)])
        for header in ["11", "invalid", "-5"]:
            with self.subTest(header=header):
                client = self.client(http_error(503, header))
                with self.assertRaisesRegex(SourceError, "HTTP 503"):
                    client.get(self.url)
                self.assertEqual(client.requests, 1)

    def test_access_denials_malformed_responses_and_unknown_errors_do_not_retry_or_log_raw_messages(self):
        for fault, label in [
            (http_error(403, "1"), "HTTP 403"), (http_error(429, "1"), "HTTP 429"),
            (http_error(302), "HTTP 302"), (http_error(404), "HTTP 404"),
            (URLError(ssl.SSLCertVerificationError("private-cert")), "certificate"),
            (URLError(socket.gaierror(socket.EAI_NONAME, "private-host")), "dns"),
            (ssl.SSLError("unknown TLS error"), "tls"),
            (OSError("unknown socket failure"), "transport-other"),
            (http.client.BadStatusLine("HTTP/1.1 20\r\n"), "http-protocol"),
            (URLError("private-message"), "transport-other"),
            (http.client.BadStatusLine("private-body"), "http-protocol"),
            (ValueError("private-agent"), "invalid-request-or-response"),
            (response(length="private-header"), "invalid-content-length"),
            (response(length=REQUEST_MAX_BYTES + 1), "oversized-response"),
        ]:
            with self.subTest(label=label), redirect_stderr(io.StringIO()) as log:
                client = self.client(fault)
                with self.assertRaises(SourceError) as caught:
                    client.get(self.url)
                self.assertEqual(str(caught.exception), f"EDGAR quarter-index: {label}; previous report retained")
                self.assertEqual(client.requests, 1)
                self.assertEqual(log.getvalue(), "")

    def test_retry_respects_request_budget_and_deadline_even_when_sleep_overshoots(self):
        for limit in ("requests", "deadline", "oversleep"):
            with self.subTest(limit=limit), redirect_stderr(io.StringIO()):
                client = self.client(TimeoutError())
                if limit == "requests":
                    client.requests = REQUEST_BUDGET - 1
                elif limit == "deadline":
                    client.deadline = 1
                else:
                    client.deadline = 2
                    client.sleep = lambda delay: setattr(self, "now", self.now + 3 * delay)
                with self.assertRaises(CollectionPending):
                    client.get(self.url)
                self.assertEqual(len(self.calls), 1)

    def test_second_transient_error_stops_without_leaking_response_bytes(self):
        client = self.client(http_error(500), http.client.IncompleteRead(b"private-body"))
        with self.assertRaises(SourceError) as caught, redirect_stderr(io.StringIO()) as log:
            client.get(DAILY_INDEX + "2026/QTR4/form.20261127.idx")
        self.assertEqual(client.requests, 2)
        self.assertEqual(log.getvalue(), "EDGAR daily-form-index: HTTP 500; one bounded retry allowed\n")
        self.assertEqual(str(caught.exception), "EDGAR daily-form-index: incomplete-read after retry; previous report retained")

    def test_failed_retry_preserves_prior_report_and_resumes_from_saved_indexes(self):
        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()) as log:
            root = Path(directory)
            universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            old = b'{"asOf":"2026-11-25","keep":true}'
            report.write_bytes(old)
            sec = FakeSec()
            q3, q4 = (sec.get(DAILY_INDEX + f"2026/QTR{q}/index.json") for q in (3, 4))
            client = self.client(response(q3), response(q4), response(sec.get(DAILY_INDEX + "form.20260930.idx")),
                                 response(INDEX), TimeoutError("private-identity"), http_error(429))
            with self.assertRaises(SourceError) as caught:
                build(client=client, cache=cache, universe=universe, report=report, as_of=DAY)
            self.assertEqual(client.requests, 6)
            self.assertEqual(str(caught.exception), "EDGAR filing: HTTP 429 after retry; previous report retained")
            self.assertEqual(log.getvalue(), "EDGAR filing: timeout; one bounded retry allowed\n")
            self.assertEqual(report.read_bytes(), old)
            resumed = self.client(response(q3), response(q4), response(FORM.read_bytes()))
            result = build(client=resumed, cache=cache, universe=universe, report=report, as_of=DAY)
            self.assertEqual(resumed.requests, 3)
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)
