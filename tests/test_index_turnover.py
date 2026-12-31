import csv
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_data_status as health
from scripts import build_index_turnover as build
from scripts import index_turnover_schema as schema

DEC = "2026-12-30"
CASH, SHARES = 475018850192, 7072029402


def csv_bytes(venue, entries):
    buf = io.StringIO(newline="")
    out = csv.writer(buf)
    out.writerow(build.HEADERS[venue])
    for day, (shares, cash, close) in entries:
        d = date.fromisoformat(day)
        out.writerow([f"{d.year-1911:03}{d:%m%d}", shares, cash, 438181, close, "-1.02"])
    return buf.getvalue().encode("utf-8-sig")


def archive(root, venue, closes):
    symbol = schema.SOURCES[venue][0]
    folder = root / "tw" / symbol
    folder.mkdir(parents=True)
    years = {}
    for year in sorted({d[:4] for d in closes}):
        body = "Date,Open,High,Low,Close,Volume\n"
        dates = sorted(d for d in closes if d[:4] == year)
        for day in dates:
            close = closes[day]
            body += f"{day},{close},{close},{close},{close},0\n"
        raw = body.encode()
        (folder / (year + ".csv")).write_bytes(raw)
        years[year] = dict(sha256=hashlib.sha256(raw).hexdigest(), csvBytes=len(raw), rows=len(dates),
                           firstDate=dates[0], lastDate=dates[-1])
    encoded = symbol.replace("^", "%5E")
    receipt = root / "index/tw" / (encoded + ".json")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(dict(version=1, market="tw", symbol=symbol, path="tw/" + encoded, years=years)))


class TurnoverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive, self.out = self.root / "archive", self.root / "output"
        self.day = date.fromisoformat(DEC)
        self.now = datetime(2026, 12, 31, 2, tzinfo=timezone.utc)
        self.series = {DEC: (SHARES, CASH, "39075.91"), "2026-12-29": (4051230000, 310000000000, "38774.44")}

    def run_tw(self, series, first="2026-12-29", read=None):
        return build.collect(self.archive, self.out, backfill=True, start=date.fromisoformat(first),
                             through=self.day, now=self.now, venues=("twse",),
                             read=read or (lambda venue, month: csv_bytes(venue, [(d, r) for d, r in series.items() if d[:7] == month])))

    def doc(self):
        return json.loads((self.out / "twse.json").read_bytes())

    def test_official_month_units_venues_and_headers(self):
        for venue, vals in [("twse", (SHARES, CASH, "39075.91")), ("tpex", (793987954, 153530482967, "299.96"))]:
            raw = csv_bytes(venue, [(DEC, vals)])
            self.assertEqual(build.parse_month(venue, "2026-12", raw)[DEC], {
                "shares": vals[0], "turnoverTwd": vals[1], "officialClose": vals[2]})
            self.assertIn("20261201" if venue == "twse" else "115/12", build.month_url(venue, "2026-12"))
            for bad in [raw.replace("成交金額".encode(), "成交金額(仟元)".encode()),
                        raw.replace(b"1151230", b"1151130"), raw.replace(b"1151230", b"1151232"),
                        raw.replace(str(vals[0]).encode(), b"-12"), raw.replace(str(vals[1]).encode(), b"1.0"),
                        raw.replace(str(vals[1]).encode(), b"0"), raw + raw.splitlines(keepends=True)[1]]:
                with self.subTest(venue=venue, body=bad), self.assertRaises(ValueError):
                    build.parse_month(venue, "2026-12", bad)

    def test_close_check_uses_exact_official_precision_and_never_changes_archive(self):
        archive(self.archive, "twse", {DEC: "39075.9102", "2026-12-29": "38774.4300"})
        path = self.archive / "tw/^TWII/2026.csv"
        original = path.read_bytes()
        self.run_tw(self.series)
        self.assertEqual(self.doc()["rows"][0]["turnoverTwd"], CASH)
        self.assertEqual(self.doc()["pending"], {"2026-12-29": "close-mismatch"})
        self.assertEqual(path.read_bytes(), original)

    def test_missing_then_filled_and_repeated_run_is_byte_identical_without_requests(self):
        archive(self.archive, "twse", {d: row[2] for d, row in self.series.items()})
        self.run_tw({"2026-12-29": self.series["2026-12-29"]})
        old = self.doc()
        self.assertEqual(old["pending"][DEC], "missing-official-day")
        self.assertNotIn(DEC, [r["date"] for r in old["rows"]])
        self.run_tw({}, read=lambda *_: (_ for _ in ()).throw(TimeoutError()))
        self.assertEqual(self.doc()["rows"], old["rows"])
        self.assertEqual(self.doc()["pending"][DEC], "source-unavailable")
        self.run_tw(self.series)
        self.assertEqual(self.doc()["pending"], {})
        self.assertEqual(self.doc()["rows"][0], old["rows"][0])
        path = self.out / "twse.json"
        raw = path.read_bytes()
        self.run_tw({}, read=lambda *_: self.fail("unnecessary network request"))
        self.assertEqual(raw, path.read_bytes())

    def test_interrupt_between_months_resumes_at_missing_month(self):
        dates = ["2026-11-30", "2026-12-01"]
        archive(self.archive, "twse", {d: "19800.00" for d in dates})
        seen = []
        def reader(venue, month):
            seen.append(month)
            if len(seen) == 2:
                raise KeyboardInterrupt()
            return csv_bytes(venue, [(d, (6, 100, "19800.00")) for d in dates if d[:7] == month])
        self.day = date(2026, 12, 1)
        with self.assertRaises(KeyboardInterrupt):
            self.run_tw({}, first=dates[0], read=reader)
        self.assertEqual([r["date"] for r in self.doc()["rows"]], dates[:1])
        self.run_tw({}, first=dates[0], read=reader)
        self.assertEqual(seen, ["2026-11", "2026-12", "2026-12"])
        self.assertEqual(self.doc()["firstCheckedSession"], DEC)  # not the historical chunk's end
        self.assertEqual([r["date"] for r in self.doc()["rows"]], dates)

    def test_bad_month_does_not_erase_history_and_incorrect_archive_hash_blocks(self):
        archive(self.archive, "twse", {d: r[2] for d, r in self.series.items()})
        self.run_tw({"2026-12-29": self.series["2026-12-29"]})
        rows = self.doc()["rows"]
        self.run_tw({}, read=lambda *_: b"renamed,header\n")
        self.assertEqual(self.doc()["pending"][DEC], "invalid-month")
        (self.archive / "tw/^TWII/2026.csv").write_text("changed")
        self.run_tw({}, read=lambda *_: self.fail("do not fetch without reference closes"))
        self.assertEqual(self.doc()["pending"][DEC], "archive-unavailable")
        self.assertEqual(self.doc()["rows"], rows)

    def test_holiday_is_not_missing_and_daily_fetch_is_recent_only(self):
        self.assertEqual(build.sessions(date(2026, 12, 25), date(2026, 12, 27)), [])
        picked = {}
        def read(_archive, _symbol, year):
            return {k: 2 for k in build.sessions(date(int(year), 1, 1), date(int(year), 12, 31))}
        with patch.object(build, "archive_year", side_effect=read):
            def fetch(venue, month):
                picked.setdefault(venue, []).append(month)
                return csv_bytes(venue, [])
            build.collect(self.archive, self.out, now=self.now, read=fetch)
        self.assertEqual(picked, {"twse": ["2026-12"], "tpex": ["2026-12"]})
        self.assertLessEqual(len(self.doc()["pending"]), build.RECENT_SESSIONS)
        self.assertNotIn("2026-12-25", self.doc()["pending"])

    def test_publisher_rejects_even_a_newer_sparse_document(self):
        archive(self.archive, "twse", {d: r[2] for d, r in self.series.items()})
        self.run_tw(self.series)
        old = self.doc()
        for bad in [dict(old, rows=old["rows"][1:]), dict(old, generatedAt="2026-12-31T01:59:59Z"),
                    dict(old, rows=[dict(old["rows"][0], shares=1), old["rows"][1]]), None]:
            with self.assertRaises(ValueError):
                schema.require_extension("twse", old, bad)
        with self.assertRaises(ValueError):
            build.collect(self.archive, self.archive / "tw/^TWII", now=self.now)

    def test_two_due_sessions_without_coverage_including_cold_start(self):
        # Dec 25-27 not expected. First possible due attempt is Dec 24.
        day = "2026-12-24"
        doc = dict(schema.empty("twse", day), generatedAt=day + "T15:36:00Z", pending={day: "source-unavailable"})
        source = next(s for s in health.SOURCES if s.id == "index-turnover-twse")
        def status(clock):
            return health.evaluate(source, doc, datetime.fromisoformat(clock + "+00:00"))
        self.assertEqual(status("2026-12-27T17:00:00")["status"], "ok")
        self.assertEqual(status("2026-12-28T15:40:00")["lagTradingDays"], 1)
        self.assertEqual(status("2026-12-28T17:00:00")["status"], "late")
        self.assertEqual(status("2026-12-29T17:00:00")["status"], "stale")


    def test_first_publication_can_arrive_late_without_immediate_failure(self):
        report = self.root / "docs/report"
        report.mkdir(parents=True)
        (report / "latest.json").write_text('{"reportDate":"2026-12-24","generatedAt":"2026-12-24T09:00:00Z"}')
        def state(when):
            status = health.build(self.root, datetime.fromisoformat(when + "+00:00"))
            (report / "data-status.json").write_text(json.dumps(status))
            return next(r for r in status["sources"] if r["id"] == "index-turnover-twse")
        self.assertEqual(state("2026-12-24T12:00:00")["status"], "ok")
        first = state("2026-12-25T17:00:00")
        self.assertEqual((first["status"], first["generatedAt"], first["lagTradingDays"]), ("ok", None, 1))
        self.assertEqual(state("2026-12-28T17:00:00")["status"], "late")

    def test_scheduled_outage_revisits_only_a_bounded_post_launch_month(self):
        # Last job was Nov 25. No per-day "pending" could have been written while it was down.
        prior = "2026-11-25"
        before = dict(schema.empty("twse", prior), asOf=prior, generatedAt=prior + "T16:30:00Z", rows=[
            dict(date=prior, shares=10, turnoverTwd=100, officialClose="123.00",
                 source="twse", fetchedAt=prior + "T16:30:00Z")])
        build.checkpoint(self.out / "twse.json", before)
        from_range = build.sessions(date(2026, 11, 1), date(2026, 12, 31))
        archive(self.archive, "twse", {d: "123.00" for d in from_range})
        called = []
        def fetch(venue, month):
            called.append(month)
            return csv_bytes(venue, [(d, (10, 100, "123.00")) for d in from_range if d[:7] == month])
        build.collect(self.archive, self.out, now=self.now, venues=("twse",), read=fetch)
        self.assertLessEqual(len(called), 2)
        self.assertTrue(all(m in ("2026-11", "2026-12") for m in called))
        doc = self.doc()
        self.assertEqual(doc["asOf"], DEC)
        self.assertLess(min(r["date"] for r in doc["rows"] if r["date"] != prior), "2026-12-18")
