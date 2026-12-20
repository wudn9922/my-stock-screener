"""Synthetic fixtures only. No outbound requests."""
import csv
from datetime import datetime
from email.message import Message
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from scripts import public_daily as feed


def fixture(dataset, day="1140102"):
    if dataset == "11549":
        head = "日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數"
        rows = [[day, code, name, "1,234", "0", "10", "12", "9", "11", "1", "9"]
                for code, name in [("2330", "台積電"), ("0050", "元大台灣50")]]
    else:
        head = "資料日期,代號,名稱,收盤,漲跌,開盤,最高,最低,成交股數,成交金額,成交筆數,最後買價,最後賣價,發行股數,次日漲停價,次日跌停價"
        rows = [[day, "6488", "環球晶", "11", "1", "10", "12", "9", "1,234", *(["0"] * 7)]]
    rows.extend([[day, str(i), "合成", *rows[0][3:]] for i in range(7000, 7500)])
    out = io.StringIO()
    csv.writer(out).writerows([head.split(","), *rows])
    return out.getvalue().encode("utf-8-sig")


class PublicDaily(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.file = self.folder / "daily.json"
        self.now = "2025-01-02T08:10:00+00:00"
        self.data = {k: fixture(k) for k in feed.SOURCES}
        opener = patch.object(feed.urllib.request, "build_opener")
        self.request = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.request.side_effect = self.respond

    def respond(self, url, timeout):
        dataset = next(k for k, s in feed.SOURCES.items() if s["url"] == url)
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = url
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "application/csv;charset=utf-8"
        response.read.return_value = self.data[dataset]
        return response

    def run_stage(self, previous=None):
        if previous is None:
            previous = feed.digest(self.file.read_bytes()) if self.file.exists() else "initialize"
        return feed.stage(self.folder, previous, clock=lambda: datetime.fromisoformat(self.now))

    def test_incremental_and_repeat(self):
        self.assertTrue(self.run_stage())
        first = self.file.read_bytes()
        self.now = "2025-01-02T10:00:00+00:00"
        self.assertFalse(self.run_stage())
        self.assertEqual(self.file.read_bytes(), first)
        self.now = "2025-01-03T08:30:00+00:00"
        self.data = {k: fixture(k, "1140103") for k in feed.SOURCES}
        self.assertTrue(self.run_stage())
        doc = json.loads(self.file.read_bytes())
        self.assertEqual(doc["sessions"][:-1], json.loads(first)["sessions"])
        self.assertEqual(doc["sessions"][-1]["date"], "2025-01-03")
        self.assertEqual(doc["license"], "OGDL-1.0")
        for key, market in doc["sessions"][-1]["markets"].items():
            self.assertEqual(market["csvSha256"], feed.digest(self.data[key]))
            for bar in market["bars"].values():
                self.assertEqual([bar[k] for k in ("open", "high", "low", "close", "volume")],
                                 [10, 12, 9, 11, 1234])
                self.assertRegex(bar["rowSha256"], "^[0-9a-f]{64}$")

    def test_only_two_pinned_origins_and_no_redirects(self):
        self.run_stage()
        self.assertEqual([c.args[0] for c in self.request.call_args_list], [
            "https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data",
            "https://www.tpex.org.tw/web/stock/aftertrading/otc_quotes_no1430/"
            "stk_wn1430_result.php?l=zh-tw&o=data&se=EW",
        ])
        with self.assertRaises(ValueError):
            feed.NoRedirect().redirect_request()
        for bad in ("Yahoo", "Alpaca", "FinMind", "Fugle"):
            response = self.respond(feed.SOURCES["11549"]["url"], 30)
            response.geturl.return_value = bad
            self.request.side_effect = [response]
            with self.assertRaises(ValueError):
                self.run_stage()

    def test_no_fallback_or_partial_write(self):
        self.request.side_effect = [self.respond(feed.SOURCES["11549"]["url"], 30), OSError()]
        with self.assertRaises(OSError):
            self.run_stage()
        self.assertEqual(self.request.call_count, 2)
        self.assertFalse(self.file.exists())

    def test_clock_and_calendar(self):
        for self.now in ("2025-01-02T05:00:00+00:00", "2025-01-02T07:59:00+00:00",
                         "2025-01-04T09:00:00+00:00", "2025-01-29T09:00:00+00:00",
                         "2025-01-02T16:00:00"):
            with self.assertRaises(ValueError):
                self.run_stage()
        self.request.assert_not_called()

    def test_bad_csv(self):
        src = fixture("11549")
        bad = [b"", fixture("11371"), fixture("11549", "1140103"), src[:300],
               src.replace(b"1140102", b"1140101", 1), src.replace(b"2330", b"0050", 1),
               src.replace(b"0050", b"0088", 1), src.replace("台積電".encode(), b"unknown", 1),
               src.replace(b"1,234", b"0", 1), src.replace(b"1,234", b"1,23", 1)]
        for x in (b"NaN", b"-1", b"1", b"", b"0", b"1e3"):
            bad.append(src.replace(b",12,", b"," + x + b",", 1))
        for data in bad:
            self.data["11549"] = data
            with self.assertRaises(ValueError):
                self.run_stage()
            self.assertFalse(self.file.exists())

    def test_stale_gap_or_revision_leaves_state_intact(self):
        self.run_stage()
        original = self.file.read_bytes()
        with self.assertRaises(ValueError):
            self.run_stage("initialize")
        with self.assertRaises(ValueError):
            self.run_stage("0" * 64)
        self.data["11371"] = fixture("11371").replace(b",12,", b",13,", 1)
        with self.assertRaises(ValueError):
            self.run_stage()
        self.now = "2025-01-06T08:00:00+00:00"
        with self.assertRaises(ValueError):
            self.run_stage()
        self.data = {k: fixture(k, "1140106") for k in feed.SOURCES}
        with self.assertRaises(ValueError):
            self.run_stage()
        self.assertEqual(original, self.file.read_bytes())

    def test_missing_source_and_corrupt_baseline(self):
        self.run_stage()
        baseline = self.file.read_bytes()
        for old, new in [(b"11549", b"12345"), (b"OGDL-1.0", b"other"), (b"2330.TW", b"2330.TWO"),
                         (b"csvSha256", b"unknown"), (b"rowSha256", b"unknown"),
                         (b"www.twse.com.tw", b"other.invalid")]:
            self.file.write_bytes(baseline.replace(old, new))
            with self.assertRaises(ValueError):
                self.run_stage()

    def test_stock_session_gap_across_2027_lunar_new_year(self):
        def on(day):
            self.now = f"2027-02-{day:02d}T08:30:00+00:00"
            self.data = {k: fixture(k, f"11602{day:02d}") for k in feed.SOURCES}
            return self.run_stage()

        self.assertTrue(on(1))
        original = self.file.read_bytes()
        self.request.reset_mock()
        for day in range(2, 11):
            with self.subTest(day=day), self.assertRaises(ValueError):
                on(day)
        self.request.assert_not_called()
        self.assertEqual(original, self.file.read_bytes())
        self.assertTrue(on(11))
        self.assertEqual([s["date"] for s in json.loads(self.file.read_bytes())["sessions"]],
                         ["2027-02-01", "2027-02-11"])

    def test_official_holidays_and_coverage(self):
        pairs = [
            ("2025-01-22", "2025-02-03"), ("2026-02-11", "2026-02-23"),
            ("2026-12-31", "2027-01-04"), ("2027-04-02", "2027-04-07"),
            ("2027-04-29", "2027-05-03"), ("2027-12-23", "2027-12-27"),
        ]
        for before, after in pairs:
            self.assertEqual(feed.next_session(before), after)
        for day in ("2027-04-06", "2027-12-24", "2027-12-31", "2024-12-31", "2028-01-03"):
            self.now = day + "T09:00:00+00:00"
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.run_stage()
        self.request.assert_not_called()
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            feed.next_session("2027-12-30")
