from contextlib import redirect_stderr, redirect_stdout
import errno
import gzip
import http.client
import io
import json
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
import socket
import sqlite3
import ssl
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError, URLError
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_insider_buys_us import (
    ARCHIVES, DAILY_INDEX, MAX_PENDING_FILINGS, REQUEST_BUDGET, REQUEST_MAX_BYTES, Client, CollectionPending,
    FilingNotFound, SourceError, build, classify_filter_coverage, main, previous_edgar_date, published_index_days,
)
from insider_collection import expected_index_days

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


class Documents(FakeSec):
    defect_type = "missing"
    failures = 1

    def get(self, url):
        if url.endswith("form.20261127.idx"):
            return INDEX + b"".join(INDEX.splitlines()[-1].replace(b"000001", f"{i:06d}".encode()) + b"\n"
                                    for i in range(2, 2 + self.failures))
        if url.startswith(ARCHIVES + "edgar/data/") and not url.endswith("000001.txt"):
            if self.defect_type != "clean":
                self.queried.append(url)
            if self.defect_type == "missing":
                raise FilingNotFound("EDGAR filing: HTTP 404")
            if self.defect_type == "transport":
                raise SourceError("EDGAR filing: HTTP 429")
            if self.defect_type == "malformed":
                return b"<invalid/>"
        return super().get(url)


class ProducerTest(unittest.TestCase):
    def test_persistent_404_requires_recheck_after_seven_days_then_survives_cache_loss(self):
        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
            root = Path(directory)
            universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            report.write_text('{"asOf":"2026-11-25"}')
            prior = report.read_bytes()
            client = Documents()
            args = dict(client=client, cache=cache, universe=universe, report=report, as_of=DAY)
            for days in (0, 0, 7):
                with self.assertRaises(CollectionPending):
                    build(**args, observed_on=DAY + timedelta(days=days))
                self.assertEqual(report.read_bytes(), prior)
            result = build(**args, observed_on=DAY + timedelta(days=8))
            self.assertEqual(result["permanentlySkipped404"], ["0001090001-26-000002"])
            self.assertNotIn("incomplete", result)
            self.assertEqual(result["asOf"], DAY.isoformat())
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)
            self.assertEqual(sum(url.endswith("000002.txt") for url in client.queried), 4)
            client.queried.clear()
            build(**args, observed_on=DAY + timedelta(days=9))
            self.assertFalse(any(url.endswith("000002.txt") for url in client.queried))
            cache.unlink()
            client.queried.clear()
            again = build(**args, observed_on=DAY + timedelta(days=9))
            self.assertEqual(again["permanentlySkipped404"], result["permanentlySkipped404"])
            self.assertFalse(any(url.endswith("000002.txt") for url in client.queried))

    def test_known_404s_do_not_stop_later_runs_at_the_same_filings(self):
        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()), \
             patch("build_insider_buys_us.MAX_BAD_FILING_RATE", 1.0):
            root = Path(directory)
            universe, report = root / "universe.json", root / "report.json"
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            client = Documents()
            client.failures = 12
            args = dict(client=client, cache=root / "cache.sqlite", universe=universe, report=report, as_of=DAY)
            for _ in range(2):  # Five new ones per run are recorded, then the run stops.
                with self.assertRaisesRegex(SourceError, "limit exceeded"):
                    build(**args, observed_on=DAY)
            self.assertEqual(build(**args, observed_on=DAY)["filingsSkipped"], {"notFound": 12})
            result = build(**args, observed_on=DAY + timedelta(days=8))
            self.assertEqual(len(result["permanentlySkipped404"]), 12)
            self.assertNotIn("incomplete", result)
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)

    def test_missing_amendment_excludes_only_the_filers_its_index_rows_name(self):
        class MissingAmendment(FakeSec):
            filers = (b"1090001", b"1990009")

            def get(self, url):
                row = INDEX.splitlines()[-1]
                if url.endswith("form.20261127.idx"):
                    lost = row.replace(b"4 ", b"4/A ", 1).replace(b"-26-000001", b"-26-000003")
                    return (INDEX + row.replace(b"1090001", b"1090002") + b"\n"
                            + b"".join(lost.replace(b" 1090001", b" " + cik).replace(b"data/1090001", b"data/" + cik) + b"\n"
                                       for cik in self.filers))
                if url.endswith("000003.txt"):
                    raise FilingNotFound("EDGAR filing: HTTP 404")
                if url.endswith("0001090002-26-000001.txt"):
                    return FORM.read_bytes().replace(b"EXMP", b"KEEP").replace(b"1090001", b"1090002")
                return super().get(url)

        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
            root = Path(directory)
            universe, report = root / "universe.json", root / "report.json"
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"], ["KEEP"]]}}}))
            client = MissingAmendment()
            args = dict(client=client, cache=root / "cache", universe=universe, report=report, as_of=DAY)
            first = build(**args, observed_on=DAY)
            self.assertEqual((list(first["stocks"]), first["filingsSkipped"]), (["KEEP"], {"notFound": 1}))
            for days in (8, 9):  # The issuer stays excluded once the 404 is permanent.
                later = build(**args, observed_on=DAY + timedelta(days=days))
                self.assertEqual(list(later["stocks"]), ["KEEP"])
                self.assertNotIn("incomplete", later)
            client.filers = (b"1990009",)  # Only one filer: it may not be the issuer.
            with self.assertRaisesRegex(SourceError, "amendment identity"):
                build(**args, observed_on=DAY + timedelta(days=9))

    def test_pending_fails_only_after_three_sessions_and_resets_on_publication(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            report, universe = root / "report.json", root / "universe.json"
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            args = ["--cache", str(root / "cache"), "--report", str(report), "--universe", str(universe)]
            client = Documents()
            client.user_agent = "Test Contact fixture@example.invalid"
            client.requests = 0
            # Thanksgiving is closed, Black Friday counts, weekends and reruns do not.
            report.write_text('{"asOf":"2026-11-24"}')
            with patch("build_insider_buys_us.Client", return_value=client), \
                 patch("build_insider_buys_us.previous_edgar_date") as expected:
                expected.return_value = date(2026, 11, 30)
                with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                    for _ in range(4):
                        self.assertEqual(main(args), 0)
                self.assertIn("::warning::EDGAR incomplete", out.getvalue())
                expected.return_value = date(2026, 12, 1)
                with redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(main(args), 1)
                self.assertIn("::error::SEC Form 4 report unchanged for 4 US trading days", err.getvalue())
                self.assertEqual(json.loads(report.read_text()), {"asOf": "2026-11-24"})
                client.defect_type = "clean"
                self.assertEqual(main(args), 0)
                self.assertEqual(json.loads(report.read_text())["asOf"], DAY.isoformat())
                self.assertEqual(main(args), 0)

    def test_date_quarantine_through_action_entrypoint_and_recovery(self):
        class MixedSec(FakeSec):
            user_agent = "Test Contact fixture@example.invalid"
            requests = 0
            bad = True

            def get(self, url):
                raw = super().get(url)
                if not self.bad:
                    return raw
                if url.endswith("form.20261127.idx"):
                    return raw + raw.splitlines()[-1].replace(b"20261127", b"20260230").replace(
                        b"-26-000001", b"-26-000002") + b"\n"
                return raw.replace(b"<value>2026-11-24", b"<value>2026-02-30")

        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()) as log:
            root = Path(directory)
            universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            sec = MixedSec()
            with patch("build_insider_buys_us.previous_edgar_date", return_value=DAY), \
                 patch("build_insider_buys_us.Client", return_value=sec):
                self.assertEqual(main(["--cache", str(cache), "--report", str(report), "--universe", str(universe),
                                       "--github-output", str(root / "out")]), 0)
            self.assertEqual((root / "out").read_text(), "complete=false\npublishable=true\n")
            self.assertTrue(json.loads(report.read_text())["incomplete"])
            result = json.loads(report.read_text())
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 735)
            self.assertEqual(result["invalidDatesSkipped"], {"index.dateFiled": 1, "xml.transactionDate/value": 1})
            self.assertIn("raw='20260230'", log.getvalue())
            self.assertIn("row=1 raw='2026-02-30'", log.getvalue())
            self.assertIn("skipped=2", log.getvalue())
            self.assertNotIn("EXAMPLE OWNER", log.getvalue())
            prior = report.read_bytes()
            report.write_text('{"asOf":"2026-11-20"}')
            with patch("build_insider_buys_us.previous_edgar_date", return_value=DAY), \
                 patch("build_insider_buys_us.Client", return_value=sec):
                self.assertEqual(main(["--cache", str(cache), "--report", str(report), "--universe", str(universe)]), 1)
            self.assertIn("::error::SEC Form 4 report unchanged for 4 US trading days", log.getvalue())
            self.assertEqual(json.loads(report.read_text()), {"asOf": "2026-11-20"})
            report.write_bytes(prior)
            sec.bad = False
            clean = build(client=sec, cache=cache, universe=universe, report=report, as_of=DAY)
            self.assertEqual(clean["stocks"]["EXMP"]["totalAmount"], 1785)
            self.assertNotIn("invalidDatesSkipped", clean)

    def test_xml_schema_dates_preserve_the_filed_calendar_day(self):
        from insider_form4 import FormError, parse_date, parse_filing

        for raw in ("2026-11-24-05:00", "2026-11-24Z", "2026-11-24+14:00"):
            self.assertEqual(parse_date(raw, ownership_xml=True), date(2026, 11, 24))
            with self.assertRaises(FormError):
                parse_date(raw)  # daily index remains strict
        for invalid in ("2026-11-24+14:01", "2026-11-24+20:00", "2026-11-24T00:00:00Z", "2026-02-30Z"):
            with self.assertRaises(FormError):
                parse_date(invalid, ownership_xml=True)
        raw = FORM.read_bytes().replace(b"2026-11-24", b"2026-11-24-05:00")
        filing = parse_filing(raw, {"filed": DAY.isoformat(), "form": "4", "accession": "0001090001-26-000001"})
        self.assertEqual(filing["period"], "2026-11-24")
        self.assertEqual(filing["trades"][0]["date"], "2026-11-24")

    def test_document_only_defects_are_bounded_retried_and_visibly_incomplete(self):
        for kind in ("missing", "malformed", "transport"):
            with self.subTest(kind=kind), TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
                root = Path(directory)
                universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
                universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
                client = Documents()
                client.defect_type = kind
                args = dict(client=client, cache=cache, universe=universe, report=report, as_of=DAY)
                if kind == "transport":
                    with self.assertRaises(SourceError):
                        build(**args)
                    self.assertFalse(report.exists())
                    continue
                self.assertTrue(build(**args)["incomplete"])
                prior = report.read_bytes()
                with self.assertRaises(CollectionPending):
                    build(**args)
                self.assertEqual(report.read_bytes(), prior)
                client.defect_type = "clean"
                self.assertNotIn("incomplete", build(**args))
                self.assertGreaterEqual(sum(path.endswith("000002.txt") for path in client.queried), 2)
        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
            root = Path(directory)
            universe = root / "universe.json"
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            client = Documents()
            client.failures = 6
            with self.assertRaisesRegex(SourceError, "limit exceeded"):
                build(client=client, cache=root / "cache.sqlite", universe=universe, report=root / "report.json", as_of=DAY)

    def test_bad_company_date_does_not_relax_radar_or_identity_checks(self):
        from build_insider_buys_us import _parse_company
        from insider_form4 import DateAudit, FormError
        from sec_daily_index import company_rows

        audit = DateAudit(lambda _: None)
        index = (b"Company Name   Form Type   CIK       Date Filed  File Name\n-----\n"
                 b"Example        4           1090001   20261127    edgar/data/1090001/0001090001-26-000001.txt\n"
                 b"Example        4           1090001   20261327    edgar/data/1090001/0001090001-26-000002.txt\n")
        self.assertEqual(list(_parse_company(index, DAY, audit=audit)), ["0001090001-26-000001"])
        self.assertEqual(audit.skipped, {"index.dateFiled": 1})
        with self.assertRaisesRegex(ValueError, "index date"):
            list(company_rows(index, DAY))
        for invalid in (index.replace(b"20261127", b"20261327"), index.replace(b"1090001/", b"1090002/"),
                        index.replace(b"20261127", b"20261128")):
            with self.assertRaises(FormError):
                _parse_company(invalid, DAY, audit=audit)

    def test_undated_amendment_quarantines_issuer_not_unrelated_filings(self):
        class AmendmentSec(FakeSec):
            def get(self, url):
                row = INDEX.splitlines()[-1]
                if url.endswith("form.20261127.idx"):
                    other = row.replace(b"1090001", b"1090002")
                    correction = row.replace(b"4 ", b"4/A ", 1).replace(b"20261127", b"20261131")
                    return INDEX + other + b"\n" + correction.replace(b"-26-000001", b"-26-000003") + b"\n"
                if url.endswith("000003.txt"):
                    return FORM.read_bytes().replace(b"<documentType>4<", b"<documentType>4/A<")
                if url.endswith("0001090002-26-000001.txt"):
                    return FORM.read_bytes().replace(b"EXMP", b"KEEP").replace(b"1090001", b"1090002")
                return super().get(url)

        with TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
            root = Path(directory)
            universe = root / "universe.json"
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"], ["KEEP"]]}}}))
            result = build(client=AmendmentSec(), cache=root / "cache", universe=universe,
                           report=root / "report.json", as_of=DAY)
            self.assertEqual(list(result["stocks"]), ["KEEP"])
            self.assertEqual(result["invalidDatesSkipped"], {"index.dateFiled": 1})

    def test_bad_date_does_not_publish_false_zero_or_leave_unresolved_original(self):
        from insider_form4 import FormError

        class FixtureSec(FakeSec):
            def get(self, url):
                if url.endswith("form.20261127.idx") and amendment:
                    return INDEX + INDEX.splitlines()[-1].replace(b"4 ", b"4/A ", 1).replace(
                        b"-26-000001", b"-26-000002") + b"\n"
                if url.endswith("000002.txt") or (not amendment and url.endswith("000001.txt")):
                    return xml
                return super().get(url)

        raw = FORM.read_bytes()
        amended = raw.replace(b"<documentType>4</documentType>", b"<documentType>4/A</documentType>"
                              b"<dateOfOriginalSubmission>2026-11-27</dateOfOriginalSubmission>")
        for amendment, xml in ((False, raw.replace(b"<periodOfReport>2026-11-24", b"<periodOfReport>")),
                               (False, raw.replace(b"<transactionDate><value>", b"<transactionDate><value>0")),
                               (True, amended.replace(b"2026-11-27", b"")),
                               (True, amended.replace(b"<value>2026-11-24", b"<value>"))):
            with self.subTest(amendment=amendment, fixtureBytes=len(xml)), TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
                root = Path(directory)
                universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
                universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
                old = b'{"asOf":"2026-11-25","keep":true}'
                report.write_bytes(old)
                with self.assertRaisesRegex(FormError, "previous report retained"):
                    build(client=FixtureSec(), cache=cache, universe=universe, report=report, as_of=DAY)
                self.assertEqual(report.read_bytes(), old)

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

    def test_edgar_closure_excludes_nyse_early_close_but_not_unlisted_open_dates(self):
        now = datetime(2026, 12, 26, 8, 13, tzinfo=timezone.utc)
        self.assertEqual(previous_edgar_date(now), date(2026, 12, 23))
        self.assertEqual(expected_index_days(date(2026, 12, 23), date(2026, 12, 28)),
                         {date(2026, 12, 23), date(2026, 12, 28)})

    def test_real_sec_company_index_wrapped_heading_for_insiders_and_radar(self):
        from build_insider_buys_us import _parse_company
        from build_sec_radar import parse_index
        from insider_form4 import FormError

        # SEC daily-index/2026/QTR4/company.20261211.idx, two public issuer rows.
        index = (
            b"Company Name                                                  Form Type   CIK\n"
            b"      Date Filed  File Name\n"
            + b"-" * 145 + b"\n"
            b"ACADIA PHARMACEUTICALS INC                                    4                1070494     20261211    "
            b"edgar/data/1070494/0001996325-26-000003.txt\n"
            b"AGCO CORP /DE                                                 8-K              880266      20261211    "
            b"edgar/data/880266/0000880266-26-000083.txt\n"
        )
        day = date(2026, 12, 11)
        self.assertEqual(list(_parse_company(index, day)), ["0001996325-26-000003"])
        events = parse_index(index, {"0000880266": ["AGCO"]}, day=day)
        self.assertEqual([(e["symbol"], e["date"]) for e in events], [("AGCO", "2026-12-11")])
        for bad in (index.replace(b"Date Filed", b"Other Date"), index.replace(b"CIK\n", b"CIK\nerror\n"),
                    index.replace(b"1070494/", b"1070495/"), index.replace(b"-" * 145, b"")):
            with self.assertRaises(FormError):
                _parse_company(bad, day)
            with self.assertRaises(ValueError):
                parse_index(bad, {}, day=day)

    def test_december_changeover_and_latest_published_date(self):
        # Dec 13 SEC QTR4 directory excerpt: company continued, form did not.
        class Inventory(FakeSec):
            empty = False
            latest = 11

            def get(self, url):
                if url.endswith("index.json"):
                    names = []
                    if "QTR3" in url and not self.empty:
                        names = ["form.20260930.idx"]
                    if "QTR4" in url and not self.empty:
                        names = ["form.20261204.idx", "company.20261204.idx",
                                 "index.20261211.json", "crawler.20261211.idx"]
                        names.extend(f"company.202612{d:02d}.idx" for d in range(7, self.latest + 1))
                    return json.dumps({"directory": {"item": [{"name": name} for name in names]}}).encode()
                if "company." in url:
                    self.queried.append(url)
                    return (b"Company Name                Form Type  CIK       Date Filed  File Name\n"
                            b"-----------------------------------------------------------------------\n"
                            b"EXAMPLE ISSUER INC          4          1090001   20261127    edgar/data/1090001/0001090001-26-000001.txt\n")
                return super().get(url)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            universe, report, cache = (root / n for n in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            source = Inventory()
            def collect():
                return build(client=source, cache=cache, universe=universe, report=report,
                             as_of=previous_edgar_date(datetime(2026, 12, 13, 8, 10, tzinfo=timezone.utc)))
            source.empty = True
            for i in (1, 2):
                with self.assertRaisesRegex(CollectionPending, f"{i}/3"):
                    collect()
            with self.assertRaisesRegex(SourceError, "3/3") as error:
                collect()
            self.assertNotIsInstance(error.exception, CollectionPending)
            self.assertFalse(report.exists())
            source.empty = False
            source.latest = 10
            self.assertEqual(collect()["asOf"], "2026-12-10")
            prior = report.read_bytes()
            with self.assertRaises(CollectionPending):
                collect()
            self.assertEqual(report.read_bytes(), prior)
            source.latest = 11
            self.assertEqual(collect()["asOf"], "2026-12-11")
            self.assertEqual(json.loads(report.read_text())["stocks"]["EXMP"]["totalAmount"], 1785)
            self.assertEqual([u.rsplit("/", 1)[1] for u in source.queried if u.endswith(".idx")],
                             ["form.20260930.idx", "form.20261204.idx", "company.20261207.idx", "company.20261208.idx",
                              "company.20261209.idx", "company.20261210.idx", "company.20261211.idx"])
            source.empty = True
            with self.assertRaisesRegex(CollectionPending, "1/3"):
                collect()

    def test_request_pacing_and_required_user_agent(self):
        now = 0.0
        started = []

        def sleep(delay):
            nonlocal now
            now += delay

        def open_fake(request, timeout):
            self.assertEqual(request.get_header("User-agent"), "Test Contact fixture@example.invalid")
            self.assertEqual(request.get_header("Host"), "www.sec.gov")
            self.assertEqual(request.get_header("Accept-encoding"), "gzip")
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
        # The A6 shared SEC cadence is stricter than the old 0.3s.
        self.assertEqual([round(t, 1) for t in started], [0.0, 0.7, 1.4, 2.1, 2.8])
        with self.assertRaises(SourceError):
            client.get("https://offhost.example.test/")


def response(body=b"ok", length=None):
    stream = io.BytesIO(body)
    stream.headers = {"Content-Length": str(len(body) if length is None else length)}
    return stream


def http_error(code, retry_after=None):
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return HTTPError(ARCHIVES + "private-url", code, "private-response", headers, io.BytesIO())



class FilterCoverageTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        universe = root / "universe.json"
        universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"], ["KEEP"]]}}}))
        self.args = dict(cache=root / "cache", universe=universe, report=root / "report", observed_on=DAY)

    class CalendarSec:
        """All expected date files are verified, not merely listed in inventory."""
        target = DAY
        omit = set()
        fault = None

        def __init__(self):
            self.requests = []

        def get(self, url):
            self.requests.append(url)
            if url.endswith("index.json"):
                days = expected_index_days(self.target - timedelta(days=97), self.target) - self.omit
                return json.dumps({"directory": {"item": [
                    {"name": f"form.{d:%Y%m%d}.idx"} for d in sorted(days)
                    if f"{d.year}/QTR{(d.month-1)//3+1}/" in url
                ]}}).encode()
            header, first = INDEX.rsplit(b"\n", 2)[:2]
            if url.endswith("form.20261127.idx"):
                if self.fault is None:
                    return INDEX
                lost = first.replace(b"-26-000001", b"-26-000002")
                owner = lost.replace(b"1090001   ", b"1990009   ").replace(b"data/1090001/", b"data/1990009/")
                other = first.replace(b"1090001", b"1090002")
                # A joint index names both filer candidates. The roster/known
                # filings only map EXMP; KEEP is not involved.
                if self.fault == "reverse-known":
                    return INDEX + owner + b"\n" + lost + b"\n" + other + b"\n"
                extra = b"" if self.fault == "unknown" else owner + b"\n"
                return INDEX + lost + b"\n" + extra + other + b"\n"
            if url.endswith(".idx"):
                return header + b"\n"
            if url.endswith("000002.txt"):
                raise FilingNotFound("EDGAR filing: HTTP 404")
            document = FORM.read_bytes()
            if "/1090002/" in url:
                return document.replace(b"EXMP", b"KEEP").replace(b"1090001", b"1090002")
            return document

    def test_complete_and_isolated_attributed_404_use_all_validated_index_days(self):
        source = self.CalendarSec()
        complete = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(complete["filterCoverage"]["status"], "complete")
        self.assertEqual(complete["filterCoverage"]["missingIndexDates"], [])
        # Recapture the fixture to represent a newly discovered bad filing;
        # production keeps a validated day immutable between reads.
        self.args["cache"].unlink()
        source.fault = "known"
        partial = build(client=source, as_of=DAY, **self.args)
        self.assertTrue(partial["incomplete"])
        coverage = partial["filterCoverage"]
        self.assertEqual((coverage["status"], coverage["unconfirmedSymbols"], coverage["unattributedFilings"]),
                         ("limited", ["EXMP"], 0))
        self.assertEqual(coverage["readIndexDays"], coverage["expectedIndexDays"])
        self.assertEqual(partial["stocks"]["KEEP"]["totalAmount"], 1785)
        self.assertEqual(partial["filingsSkipped"], {"notFound": 1})
        # The first path now names the reporting owner, not the issuer.
        self.args["cache"].unlink()
        source.fault = "reverse-known"
        reversed_rows = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(reversed_rows["filterCoverage"], coverage)
        self.assertEqual(reversed_rows["stocks"], partial["stocks"])

    def test_genuine_index_hole_is_blocked_then_recovered_without_new_latest_date(self):
        source = self.CalendarSec()
        target, gap = date(2026, 11, 30), date(2026, 11, 25)
        source.target = target
        source.omit = {target, gap}
        first = build(client=source, as_of=target, **self.args)
        self.assertEqual(first["asOf"], DAY.isoformat())
        self.assertEqual(first["filterCoverage"]["reason"], "index-gap")
        self.assertEqual(first["filterCoverage"]["missingIndexDates"], [gap.isoformat()])
        source.omit.remove(gap)
        source.requests.clear()
        # The newest index is still late: the older asOf says so, and the screen works again.
        recovered = build(client=source, as_of=target, **self.args)
        self.assertEqual(recovered["asOf"], DAY.isoformat())
        self.assertEqual(recovered["filterCoverage"]["status"], "complete")
        self.assertEqual([url.rsplit("/", 1)[-1] for url in source.requests if url.endswith(".idx")], ["form.20261125.idx"])
        source.omit.clear()
        fixed = build(client=source, as_of=target, **self.args)
        self.assertEqual((fixed["asOf"], fixed["filterCoverage"]["status"]), (target.isoformat(), "complete"))

    def test_missing_business_days_remain_blocked_after_five_or_more_later_indexes(self):
        source = self.CalendarSec()
        # Once 11/20 is restored, 11/19 has five later indexes up to 11/27
        # (11/26 is a holiday). Tuesday 11/10 already has many later indexes.
        # None of these omitted dates is a documented closure.
        source.omit = {date(2026, 11, 10), date(2026, 11, 19), date(2026, 11, 20)}
        expected_days = expected_index_days(DAY - timedelta(days=93), DAY)
        report = build(client=source, as_of=DAY, **self.args)
        coverage = report["filterCoverage"]
        self.assertEqual(report["asOf"], DAY.isoformat())
        self.assertEqual((coverage["status"], coverage["reason"]), ("blocked", "index-gap"))
        self.assertEqual(coverage["missingIndexDates"], ["2026-11-10", "2026-11-19", "2026-11-20"])
        self.assertEqual(coverage["expectedIndexDays"], len(expected_days))
        self.assertEqual(coverage["readIndexDays"], len(expected_days) - 3)

        # Recover just one previously missing index, without advancing asOf.
        source.omit.remove(date(2026, 11, 10))
        source.requests.clear()
        partial = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(partial["filterCoverage"]["status"], "blocked")
        self.assertEqual(partial["filterCoverage"]["missingIndexDates"], ["2026-11-19", "2026-11-20"])
        self.assertEqual([url.rsplit("/", 1)[-1] for url in source.requests if url.endswith(".idx")],
                         ["form.20261110.idx"])
        source.omit.remove(date(2026, 11, 20))
        source.requests.clear()
        five_later = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(five_later["filterCoverage"]["status"], "blocked")
        self.assertEqual(five_later["filterCoverage"]["missingIndexDates"], ["2026-11-19"])
        self.assertEqual([url.rsplit("/", 1)[-1] for url in source.requests if url.endswith(".idx")],
                         ["form.20261120.idx"])
        source.omit.clear()
        recovered = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(recovered["filterCoverage"]["status"], "complete")
        self.assertEqual(recovered["filterCoverage"]["missingIndexDates"], [])
        self.assertEqual(recovered["stocks"], report["stocks"])

    def test_documented_edgar_christmas_eve_closure_does_not_block_coverage(self):
        source = self.CalendarSec()
        source.target = date(2026, 12, 28)
        report = build(client=source, as_of=source.target, **self.args)
        coverage = report["filterCoverage"]
        self.assertEqual(report["asOf"], "2026-12-28")
        self.assertEqual((coverage["status"], coverage["missingIndexDates"]), ("complete", []))
        self.assertEqual(coverage["readIndexDays"], coverage["expectedIndexDays"])
        self.assertFalse(any(url.endswith(("form.20261224.idx", "form.20261225.idx")) for url in source.requests))

    def test_high_unattributed_rate_is_blocked_even_when_ingestion_allows_one_small_sample_failure(self):
        source = self.CalendarSec()
        source.fault = "unknown"
        report = build(client=source, as_of=DAY, **self.args)
        self.assertEqual(report["filterCoverage"]["reason"], "filing-limit")
        self.assertEqual(report["filterCoverage"]["unattributedFilings"], 1)
        self.assertEqual(report["filterCoverage"]["unconfirmedSymbols"], [])

    def test_only_complete_coverage_sets_the_scheduled_delivery_output(self):
        cache, report, universe = (self.args[name] for name in ("cache", "report", "universe"))
        out = cache.with_name("github-output")
        for status, fault, omitted in (
                ("complete", None, set()), ("limited", "known", set()),
                ("blocked", None, {date(2026, 11, 25)}),
                ("blocked", None, {date(2026, 11, 19)}), ("blocked", "unknown", set())):
            with self.subTest(status=status, fault=fault):
                for path in (cache, report, out):
                    path.unlink(missing_ok=True)
                source = self.CalendarSec()
                source.user_agent = "Test contact@example.invalid"
                source.fault, source.omit = fault, omitted
                with patch("build_insider_buys_us.Client", return_value=source), \
                     patch("build_insider_buys_us.previous_edgar_date", return_value=DAY):
                    self.assertEqual(main(["--cache", str(cache), "--report", str(report), "--universe",
                                           str(universe), "--github-output", str(out)]), 0)
                result = json.loads(report.read_text())
                self.assertEqual(result["filterCoverage"]["status"], status)
                self.assertIn("EXMP", result["stocks"])
                complete = str(status == "complete").lower()
                self.assertEqual(out.read_text(), f"complete={complete}\npublishable=true\n")

    def test_screen_does_not_lift_a_broad_failure_or_treat_pending_transport_as_404(self):
        common = dict(expected_days={DAY}, read_days={DAY}, indexed_count=1000)
        five = classify_filter_coverage(**common, defect_symbols=[set()] * 5)
        self.assertEqual(five["status"], "limited")
        six = classify_filter_coverage(**common, defect_symbols=[set()] * 6)
        self.assertEqual((six["status"], six["reason"]), ("blocked", "filing-limit"))
        pending = classify_filter_coverage(**common, defect_symbols=[], unresolved=True)
        self.assertEqual((pending["status"], pending["reason"]), ("blocked", "pending-verification"))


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

    def test_shared_radar_cooldown_stops_cross_job_archive_requests(self):
        from build_sec_radar import Cooldown, SecHttp
        from sec_edgar_throttle import ArchivesThrottle

        with TemporaryDirectory() as directory:
            cooldown = Path(directory) / "sec-cooldown.json"
            with patch.dict("os.environ", {"SEC_EDGAR_THROTTLE_FILE": str(cooldown),
                                          "SEC_USER_AGENT": "Test contact@example.invalid"}):
                denied = self.client(http_error(429, "3600"))
                with self.assertRaises(SourceError):
                    denied.get(self.url)
                self.assertEqual(ArchivesThrottle(cooldown, clock=lambda: 0).until(), 3600)
                radar = SecHttp({}, opener=lambda *_a, **_kw: self.fail("must not call SEC"))
                radar.throttle = ArchivesThrottle(cooldown, clock=lambda: 1000)
                with self.assertRaisesRegex(Cooldown, "shared EDGAR"):
                    radar.get(self.url)
                self.assertFalse(ArchivesThrottle(cooldown, clock=lambda: 3601).active())
                self.assertNotIn("contact", cooldown.read_text())

    def test_only_filing_404_is_typed_as_missing_document(self):

        for path, kind in ((ARCHIVES + "edgar/data/1090001/0001090001-26-000002.txt", FilingNotFound),
                           (self.url.replace("index.json", "form.20261127.idx"), SourceError)):
            with self.assertRaises(kind) as error:
                self.client(http_error(404)).get(path)
            self.assertIs(type(error.exception), kind)
        with self.assertRaises(SourceError) as error:
            self.client(http_error(404, "30")).get(ARCHIVES + "edgar/data/1090001/0001090001-26-000002.txt")
        self.assertIs(type(error.exception), SourceError)

    def test_contact_and_shared_request_decoding(self):
        with patch.dict("os.environ", {"SEC_USER_AGENT": "no-email"}), redirect_stderr(io.StringIO()) as log:
            self.assertEqual(main([]), 1)
            self.assertNotIn("no-email", log.getvalue())
        with self.assertRaises(SourceError):
            Client("contact@example.invalid\nsecond line")
        self.assertEqual(Client("  contact@example.invalid\r\n").user_agent, "contact@example.invalid")
        client = self.client(response(gzip.compress(INDEX)))
        self.assertEqual(client.get(self.url), INDEX)
        with patch("build_insider_buys_us.REQUEST_MAX_BYTES", 50), self.assertRaisesRegex(SourceError, "oversized"):
            self.client(response(gzip.compress(b"X" * 51))).get(self.url)

    def test_daily_fallback_only_for_directory_failure_not_denial_or_rate_limits(self):
        start = date(2026, 11, 25)
        for replies in [(http_error(403),), (http_error(429),), (http_error(503, "45"),),
                        (http_error(503), http_error(503, "4")), (response(b"<html>Access denied</html>"),),
                        (response(b'{"error":"Access denied"}'),)]:
            client = self.client(*replies)
            with self.assertRaises(SourceError):
                published_index_days(client, start, DAY)
            self.assertEqual(client.requests, len(replies))
        for replies in [(http_error(404),), (response(b'{"directory":{}}'),),
                        (TimeoutError(), TimeoutError()), (http_error(503), http_error(503))]:
            client = self.client(*replies)
            self.assertEqual(published_index_days(client, start, DAY), [start, DAY])  # Thanksgiving excluded
            self.assertEqual(client.requests, len(replies))

    def test_quarter_error_requires_every_daily_file_before_publication(self):
        # The 2026-12-13 diagnostic came from a ValueError inside the network
        # call, not proof of an HTTP denial or a JSON decoder failure.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            universe, report, cache = (root / name for name in ("universe.json", "report.json", "cache.sqlite"))
            universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"]]}}}))
            old = b'{"asOf":"2026-11-25","keep":true}'
            report.write_bytes(old)
            q3 = FakeSec().get(DAILY_INDEX + "2026/QTR3/index.json")
            empty_day = b"".join(INDEX.splitlines(keepends=True)[:3])
            def collect(client):
                return build(client=client, cache=cache, universe=universe, report=report, as_of=DAY)

            client = self.client(response(q3), ValueError("private"), response(empty_day), http_error(404))
            with self.assertRaisesRegex(SourceError, "daily-form-index: HTTP 404"):
                collect(client)
            self.assertEqual(report.read_bytes(), old)
            self.assertTrue(self.calls[-1][1].endswith("form.20261001.idx"))

            # The success fixture also needs the complete preceding quarter's
            # portion of the rolling window; a sparse inventory is not proof.
            q3_days = expected_index_days(DAY - timedelta(days=93), date(2026, 9, 30))
            full_q3 = json.dumps({"directory": {"item": [
                {"name": f"form.{d:%Y%m%d}.idx"} for d in sorted(q3_days)
            ]}}).encode()

            def daily(url):
                if url.endswith("QTR3/index.json"):
                    return response(full_q3)
                if url.endswith("QTR4/index.json"):
                    raise ValueError("private")
                if url.endswith(".idx"):
                    return response(INDEX if url.endswith("20261127.idx") else empty_day)
                return response(FORM.read_bytes())

            paths = []
            def open_fake(request, timeout):
                paths.append(request.full_url)
                return daily(request.full_url)

            with patch.dict("os.environ", {"SEC_USER_AGENT": "contact@example.invalid"}), \
                 patch("build_insider_buys_us.previous_edgar_date", return_value=DAY), \
                 patch("build_insider_buys_us.Client", return_value=Client(
                     "contact@example.invalid", opener=open_fake, sleep=lambda _: None)):
                self.assertEqual(main(["--cache", str(cache), "--report", str(report), "--universe", str(universe),
                                       "--github-output", str(root / "out")]), 0)
            self.assertEqual((root / "out").read_text(), "complete=true\npublishable=true\n")
            result = json.loads(report.read_text())
            self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 1785)
            self.assertEqual(result["asOf"], DAY.isoformat())
            self.assertTrue(any(p.endswith("form.20261127.idx") for p in paths))
            self.assertFalse(any(p.endswith("form.20261126.idx") for p in paths))
            self.assertEqual(len([p for p in paths if "QTR4/" in p and p.endswith(".idx")]), 39)
            self.assertEqual(result["filterCoverage"]["status"], "complete")

    def test_transient_failures_retry_once_then_resume_pacing(self):
        for fault in [URLError(TimeoutError()), URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")),
                      http.client.IncompleteRead(b"partial"), http.client.RemoteDisconnected(),
                      ConnectionResetError(), response(b"x", 2), http_error(502)]:
            with self.subTest(fault=type(fault).__name__), redirect_stderr(io.StringIO()):
                client = self.client(fault, response(), response())
                self.assertEqual(client.get(self.url), b"ok")
                self.assertEqual(client.get(self.url), b"ok")
                self.assertEqual([call[0] for call in self.calls], [0, 1, 1.7])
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
                retry_message = f"EDGAR filing: {label}; one bounded retry allowed"
                self.assertEqual(log.getvalue().splitlines(), [
                    retry_message,
                    f"EDGAR filing deferred accession=0001090001-26-000001: EDGAR filing: {label} after retry",
                    retry_message,
                ])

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


class DeferredFilingTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cache, self.universe, self.report = (self.root / n for n in ("cache", "universe.json", "report.json"))
        self.universe.write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {"rows": [["EXMP"], ["KEEP"]]}}}))
        self.baseline = b'{"version":1,"asOf":"2026-11-25","stocks":{}}'
        self.report.write_bytes(self.baseline)
        for redirect in (redirect_stderr, redirect_stdout):
            self.enterContext(redirect(io.StringIO()))

    @staticmethod
    def accession(n):
        return f"0001090001-26-{n:06d}"

    def source(self, faults=None, *, count=4, next_day=False, amendment=False):
        now, calls = 0.0, []
        faults = faults or {}
        line = INDEX.splitlines()[-1]
        index = INDEX + b"".join(line.replace(b"000001", f"{n:06d}".encode()) + b"\n" for n in range(2, count + 1))
        raw_form = FORM.read_bytes()
        amended_form = raw_form.replace(b"<documentType>4</documentType>", b"<documentType>4/A</documentType>"
                                       b"<dateOfOriginalSubmission>2026-11-27</dateOfOriginalSubmission>")
        amended_form = amended_form.replace(b"<transactionCode>P", b"<transactionCode>S")
        if amendment:
            other = line.replace(b"1090001", b"1090002")
            amendment_row = line.replace(b"4 ", b"4/A ", 1).replace(b"-26-000001", b"-26-000002")
            index = INDEX + other + b"\n" + amendment_row + b"\n" + amendment_row.replace(
                b" 1090001", b" 1970001").replace(b"data/1090001/", b"data/1970001/") + b"\n"

        def advance(delay):
            nonlocal now
            now += delay

        def opener(request, timeout):
            url = request.full_url
            calls.append(url)
            if url.endswith("QTR3/index.json"):
                return response(b'{"directory":{"item":[{"name":"form.20260930.idx"}]}}')
            if url.endswith("QTR4/index.json"):
                days = ["20261127", "20261130"] if next_day else ["20261127"]
                return response(json.dumps({"directory": {"item": [{"name": f"form.{d}.idx"} for d in days]}}).encode())
            if url.endswith("form.20260930.idx"):
                return response(b"".join(INDEX.splitlines(keepends=True)[:3]))
            if url.endswith("form.20261127.idx"):
                return response(index)
            if url.endswith("form.20261130.idx"):
                return response(INDEX.replace(b"20261127", b"20261130").replace(b"000001", b"000099"))
            n = int(url.rsplit("-", 1)[1].removesuffix(".txt"))
            fault = faults.get(n)
            if isinstance(fault, int):
                raise http_error(fault)
            if callable(fault):
                raise fault()
            if isinstance(fault, bytes):
                return response(fault)
            if url.endswith("0001090002-26-000001.txt"):
                return response(raw_form.replace(b"EXMP", b"KEEP").replace(b"1090001", b"1090002"))
            return response(amended_form if amendment and n == 2 else raw_form)

        return Client("Test contact@example.invalid", opener=opener, clock=lambda: now, sleep=advance, wall_clock=lambda: 0), calls

    def collect(self, client, day=DAY):
        return build(client=client, cache=self.cache, universe=self.universe, report=self.report,
                     as_of=day, observed_on=day)

    def pending(self):
        with sqlite3.connect(self.cache) as db:
            return list(db.execute("SELECT accession, indexed_day FROM pending_filing ORDER BY accession"))

    def test_502_and_existing_document_defect_publish_explicitly_incomplete_via_cli(self):
        from insider_collection import PROGRESS, collection_note

        # The December 25 run also had one malformed filing before the 502.
        client, calls = self.source({2: 502, 3: b"<invalid/>"})
        out = self.root / "outputs"
        with patch("build_insider_buys_us.Client", return_value=client), \
             patch("build_insider_buys_us.previous_edgar_date", return_value=DAY):
            self.assertEqual(main(["--cache", str(self.cache), "--report", str(self.report),
                                   "--universe", str(self.universe), "--github-output", str(out)]), 0)
        result = json.loads(self.report.read_text())
        self.assertEqual(out.read_text(), "complete=false\npublishable=true\n")
        self.assertEqual(result["asOf"], DAY.isoformat())
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["pendingFilings"], [{"accession": self.accession(2), "indexDate": DAY.isoformat()}])
        self.assertEqual(self.pending(), [(self.accession(2), DAY.isoformat())])
        self.assertEqual(result["filingsSkipped"], {"malformed": 1})
        self.assertEqual(result["stocks"]["EXMP"]["totalAmount"], 2 * 1785)
        filings = [url for url in calls if url.endswith(".txt")]
        self.assertEqual(len(filings), 5)
        self.assertTrue(all(filings[pos].endswith(self.accession(2) + ".txt") for pos in (1, 2)))
        progress = json.loads(self.report.with_name(PROGRESS).read_text())
        self.assertIn("1 份 Form 4 因暫時連線問題待補", collection_note(progress, result, DAY))

        # Clearing the recovered transport gap must still reflect the unrelated malformed filing.
        client, _ = self.source({3: b"<invalid/>"})
        recovered = self.collect(client)
        self.assertTrue(recovered["incomplete"])
        self.assertNotIn("pendingFilings", recovered)
        self.assertEqual(recovered["stocks"]["EXMP"]["totalAmount"], 3 * 1785)
        self.assertEqual(self.pending(), [])

    def test_transient_gap_does_not_bypass_ordinary_404_or_bad_date_holds(self):
        bad_date = FORM.read_bytes().replace(b"<value>2026-11-24", b"<value>2026-02-30")
        for other_defect in (404, bad_date):
            with self.subTest(other_defect=type(other_defect)):
                self.cache.unlink(missing_ok=True)
                client, _ = self.source({2: 502, 3: other_defect})
                with self.assertRaisesRegex(CollectionPending, "incomplete filing coverage"):
                    self.collect(client)
                self.assertEqual(self.report.read_bytes(), self.baseline)
                self.assertEqual(self.pending(), [(self.accession(2), DAY.isoformat())])

    def test_verified_non_purchase_with_transient_gap_is_not_a_complete_zero(self):
        no_purchases = FORM.read_bytes().replace(b"<transactionCode>P", b"<transactionCode>S")
        client, _ = self.source({1: no_purchases, 2: 502}, count=2)
        result = self.collect(client)
        self.assertEqual(result["stocks"], {})
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["pendingFilings"][0]["accession"], self.accession(2))

    def test_retries_queue_first_and_never_duplicates_after_recovery(self):
        for cold_cache in (False, True):
            with self.subTest(cold_cache=cold_cache):
                self.cache.unlink(missing_ok=True)
                self.report.write_bytes(self.baseline)
                client, _ = self.source({2: TimeoutError, 3: ConnectionResetError})
                partial = self.collect(client)
                self.assertTrue(partial["incomplete"])
                self.assertEqual([row["accession"] for row in partial["pendingFilings"]], [self.accession(2), self.accession(3)])
                if cold_cache:
                    self.cache.unlink()
                # Prior pending filings precede any new day / normal filing, even on a cold cache.
                client, calls = self.source(next_day=True)
                complete = self.collect(client, date(2026, 11, 30))
                filings = [url.rsplit("/", 1)[1] for url in calls if url.endswith(".txt")]
                self.assertEqual(filings[:2], [self.accession(2) + ".txt", self.accession(3) + ".txt"])
                self.assertEqual(complete["stocks"]["EXMP"]["totalAmount"], 5 * 1785)
                self.assertNotIn("incomplete", complete)
                self.assertNotIn("pendingFilings", complete)
                self.assertEqual(self.pending(), [])
                before = self.report.read_bytes()
                client, calls = self.source(next_day=True)
                self.assertEqual(self.collect(client, date(2026, 11, 30))["stocks"], complete["stocks"])
                self.assertTrue(all(url.endswith("index.json") for url in calls), calls)
                self.assertEqual(self.report.read_bytes(), before)

    def test_retries_even_if_the_index_date_has_not_advanced(self):
        client, _ = self.source({2: 502})
        self.assertTrue(self.collect(client)["incomplete"])
        client, calls = self.source()
        recovered = self.collect(client, date(2026, 11, 30))
        self.assertEqual(recovered["asOf"], DAY.isoformat())
        self.assertNotIn("incomplete", recovered)
        self.assertEqual([u.rsplit("/", 1)[1] for u in calls if u.endswith(".txt")], [self.accession(2) + ".txt"])

    def test_five_pending_allowed_six_stop_and_next_run_retries_before_expanding(self):
        count = MAX_PENDING_FILINGS + 3
        allowed = {n: 502 for n in range(2, MAX_PENDING_FILINGS + 2)}
        client, _ = self.source(allowed, count=count)
        partial = self.collect(client)
        self.assertEqual(len(partial["pendingFilings"]), 5)
        self.assertEqual(partial["stocks"]["EXMP"]["totalAmount"], 3 * 1785)
        self.cache.unlink()
        prior = self.report.read_bytes()
        overflow = {**allowed, MAX_PENDING_FILINGS + 2: 503}
        client, calls = self.source(overflow, count=count)
        with self.assertRaisesRegex(SourceError, "backlog exceeds 5"):
            self.collect(client)
        self.assertEqual(len(self.pending()), 6)
        self.assertEqual(self.report.read_bytes(), prior)
        self.assertFalse(any(url.endswith(self.accession(count) + ".txt") for url in calls))
        client, calls = self.source(overflow, count=count)
        with self.assertRaisesRegex(SourceError, "backlog exceeds 5"):
            self.collect(client)
        self.assertTrue(all(not url.endswith(self.accession(n) + ".txt") for url in calls for n in (1, count)))
        self.assertEqual(self.report.read_bytes(), prior)
        client, calls = self.source({}, count=count)
        complete = self.collect(client)
        self.assertNotIn("incomplete", complete)
        self.assertEqual(complete["stocks"]["EXMP"]["totalAmount"], count * 1785)
        self.assertEqual(self.pending(), [])

    def test_overflow_retries_from_cache_when_no_newer_index_was_published(self):
        self.report.write_bytes(self.baseline.replace(b"2026-11-25", b"2026-11-27"))
        client, _ = self.source({n: 502 for n in range(2, 8)}, count=8)
        with self.assertRaisesRegex(SourceError, "backlog exceeds 5"):
            self.collect(client)
        self.assertNotIn("pendingFilings", json.loads(self.report.read_text()))
        client, calls = self.source(count=8)
        recovered = self.collect(client, date(2026, 11, 30))
        self.assertEqual(recovered["asOf"], DAY.isoformat())
        self.assertNotIn("incomplete", recovered)
        filings = [u.rsplit("/", 1)[1] for u in calls if u.endswith(".txt")]
        self.assertEqual(filings, [self.accession(n) + ".txt" for n in range(2, 9)])

    def test_403_429_or_server_wait_abort_before_another_filing(self):
        for fault in (403, 429, lambda: http_error(503, "4")):
            with self.subTest(fault=fault):
                self.cache.unlink(missing_ok=True)
                cooldown = self.root / "cooldown.json"
                cooldown.unlink(missing_ok=True)
                with patch.dict("os.environ", {"SEC_EDGAR_THROTTLE_FILE": str(cooldown)}):
                    client, calls = self.source({2: fault})
                    with self.assertRaisesRegex(SourceError, "previous report retained") as caught:
                        self.collect(client)
                self.assertIs(type(caught.exception), SourceError)
                self.assertEqual(self.report.read_bytes(), self.baseline)
                self.assertEqual(self.pending(), [])
                self.assertGreaterEqual(json.loads(cooldown.read_text())["cooldownUntil"], 1800)
                self.assertEqual([u.rsplit("/", 1)[1] for u in calls if u.endswith(".txt")],
                                 [self.accession(1) + ".txt", self.accession(2) + ".txt"])

    def test_amendment_pending_quarantines_named_issuer_then_reconciles_once(self):
        client, _ = self.source({2: 502}, amendment=True)
        pending = self.collect(client)
        self.assertTrue(pending["incomplete"])
        self.assertEqual(list(pending["stocks"]), ["KEEP"])
        self.assertEqual(pending["pendingFilings"][0]["accession"], self.accession(2))
        client, calls = self.source(amendment=True)
        complete = self.collect(client)
        self.assertEqual([u.rsplit("/", 1)[1] for u in calls if u.endswith(".txt")], [self.accession(2) + ".txt"])
        self.assertNotIn("incomplete", complete)
        self.assertEqual(complete["stocks"]["KEEP"]["totalAmount"], 1785)
        self.assertNotIn("EXMP", complete["stocks"])
