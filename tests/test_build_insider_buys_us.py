import io
import json
from datetime import datetime, date, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_insider_buys_us import ARCHIVES, DAILY_INDEX, Client, CollectionPending, SourceError, build, previous_edgar_date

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
