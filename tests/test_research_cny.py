"""Actual build, retention and publication rules for the isolated USD/CNY source."""
from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import research_candles
from build_data_status import SOURCES, evaluate
from research_candles import ASSETS, build_world_candles, read_csv, save_csv
from research_cny import ecb_cny_reference, ecb_cross_rates, ecb_due_day
from research_freshness import cny_market_session
from research_io import SourceError, meta, read
from research_publish import overlay, stage


NOW = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)
GOOD = [["2026-12-16", 6.70, 6.72, 6.69, 6.70, 0], ["2026-12-17", 6.70, 6.72, 6.69, 6.71, 0],
        ["2026-12-18", *([6.7052001953125] * 4), 0]]  # a new price: only its repeats are doubtful
STUCK_DAYS = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
STUCK = [[day, *([6.7052001953125] * 4), 0] for day in STUCK_DAYS]
ECB_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
                 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time="2026-12-24"><Cube currency="USD" rate="1.0695"/><Cube currency="CNY" rate="7.1433"/></Cube>
  <Cube time="2026-12-23"><Cube currency="USD" rate="1.0678"/><Cube currency="CNY" rate="7.1575"/></Cube></Cube>
</gesmes:Envelope>""".encode()


def yahoo(rows):
    return {"chart": {"result": [{
        "meta": {"symbol": "CNY=X", "dataGranularity": "1d", "exchangeTimezoneName": "Europe/London",
                 "currency": "CNY", "instrumentType": "CURRENCY"},
        "timestamp": [int(datetime.fromisoformat(r[0] + "T12:00:00+00:00").timestamp()) for r in rows],
        "indicators": {"quote": [dict(zip(
            ("open", "high", "low", "close", "volume"), zip(*(r[1:] for r in rows), strict=True), strict=True
        ))]},
    }]}}


class YuanWorldTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "report/research/world-assets.json"
        self.record = self.root / "world/FX-USDCNY.csv"
        self.enterContext(patch.object(research_candles.kline, "LOG_PATH", self.root / "audit.json"))
        self.enterContext(patch.dict(ASSETS, {"usdcny": ASSETS["usdcny"]}, clear=True))
        self.enterContext(patch("research_crypto.build_btc_usdt", return_value=meta("Binance", "https://example.com")))
        self.http = Mock()
        self.reference = Mock(return_value=ECB_FIXTURE)

    def run_build(self, rows=None, *, now=NOW):
        self.http.json.side_effect = SourceError("fixture network failure") if rows is None else None
        if rows is not None:
            self.http.json.return_value = yahoo(rows)
        build_world_candles(self.out, self.record.parent, self.http, now, reference_fetch=self.reference)
        return read(self.out)["series"]["usdcny"]

    def assert_held(self, asset):
        self.assertEqual(asset["status"], "stale")
        self.assertEqual(asset["asOf"], "2026-12-18")
        self.assertEqual(asset["latest"], 6.7052001953125)
        self.assertEqual(asset["stagnantDates"], STUCK_DAYS)
        self.assertEqual(asset["stalledThrough"], "2026-12-24")
        self.assertEqual(read(self.out.parent / asset["candlePath"])["bars"], GOOD)
        self.assertEqual(asset["cnyReference"]["asOf"], "2026-12-24")
        self.assertAlmostEqual(asset["cnyReference"]["history"][-1][1], 7.1433 / 1.0695, places=12)

    def test_completed_stagnation_blocks_append_and_stays_separate_from_reference(self):
        save_csv(self.record, GOOD[:2], now=NOW)
        original = self.record.read_bytes()
        weekend = [["2026-12-19", *STUCK[0][1:]]]
        asset = self.run_build([*GOOD, *STUCK[:1], *weekend, *STUCK[1:]])
        self.assert_held(asset)
        self.assertNotIn("lastFailureDate", asset)
        self.assertTrue(self.record.read_bytes().startswith(original))
        self.assertEqual(read_csv(self.record), GOOD)
        snapshot = self.out.read_bytes()
        self.run_build([*GOOD, *STUCK])
        self.assertEqual(self.out.read_bytes(), snapshot)
        self.reference.assert_called_once()
        source = next(s for s in SOURCES if s.id == "world-usdcny")
        report = read(self.out)
        status = evaluate(source, report, NOW)
        self.assertEqual((status["name"], status["calendar"], status["dataDate"], status["expectedDate"],
                          status["status"], status["lagTradingDays"]),
                         ("USD/CNY（ECB 參考價）", "TARGET", "2026-12-24", "2026-12-24", "ok", 0))
        self.assertIn("附註（Yahoo）", status["reason"])
        self.assertIn("疑似停滯", status["reason"])
        # Historical snapshots without a reference retain the complete Yahoo behavior.
        del report["series"]["usdcny"]["cnyReference"]
        status = evaluate(source, report, NOW)
        self.assertIn("Yahoo 市場日 K", status["name"])
        self.assertEqual(status["status"], "stale")
        self.assertIn("疑似停滯", status["reason"])
        self.assertNotIn("來源本次更新失敗", status["reason"])

    def test_ecb_clock_and_stale_yahoo_are_independent(self):
        source = next(s for s in SOURCES if s.id == "world-usdcny")
        now = datetime(2026, 12, 29, 4, 28, tzinfo=timezone.utc)  # 12:28 Taipei
        self.reference.return_value = ECB_FIXTURE.replace(b"2026-12-24", b"2026-12-28")
        asset = self.run_build([*GOOD, *STUCK], now=now)
        self.assertEqual(asset["asOf"], "2026-12-18")
        report = read(self.out)
        for clock, expected, lag, state in (
            (now, "2026-12-28", 0, "ok"),
            (now.replace(hour=14, minute=59), "2026-12-28", 0, "ok"),
            (now.replace(hour=15, minute=0), "2026-12-29", 1, "ok"),
            (now.replace(day=30, hour=15), "2026-12-30", 2, "late"),
            (now.replace(year=2027, month=1, day=4), "2026-12-31", 3, "stale"),
        ):
            with self.subTest(clock=clock):
                row = evaluate(source, report, clock)
                self.assertEqual((row["dataDate"], row["expectedDate"], row["lagTradingDays"], row["status"]),
                                 ("2026-12-28", expected, lag, state))
                self.assertIn("疑似停滯", row["reason"])
        # A healthy newer Yahoo quote cannot make a retained, old ECB value green.
        report["series"]["usdcny"].update(asOf="2026-12-31", status="ok")
        report["series"]["usdcny"]["cnyReference"]["status"] = "stale"
        self.assertEqual(evaluate(source, report, clock)["status"], "stale")

    def test_unreadable_ecb_reference_uses_original_yahoo_status(self):
        source = next(s for s in SOURCES if s.id == "world-usdcny")
        asset = self.run_build([*GOOD, *STUCK])
        ref = asset["cnyReference"]

        def row(series):
            return evaluate(source, {"series": {"usdcny": series}}, NOW)

        fallback = row({k: v for k, v in asset.items() if k != "cnyReference"})
        for invalid in (None, {}, {"asOf": ref["asOf"]}, {**ref, "status": "unavailable"},
                        {**ref, "history": [[ref["asOf"], None]]}, {**ref, "asOf": "2026-12-23"},
                        {**ref, "asOf": "2026-12-25", "history": [["2026-12-25", 6.68]]}):
            with self.subTest(invalid=invalid):
                self.assertEqual(row({**asset, "cnyReference": invalid}), fallback)

    def test_existing_rows_are_only_marked_even_when_yahoo_is_down(self):
        save_csv(self.record, [*GOOD, *STUCK], now=NOW)
        original = self.record.read_bytes()
        asset = self.run_build()
        self.assert_held(asset)
        self.assertEqual(asset["lastFailureDate"], "2026-12-26")
        self.assertEqual(self.record.read_bytes(), original)
        # The archived value, not a replacement or ECB observation, wins on a retry.
        restored = ["2026-12-28", 6.68, 6.70, 6.67, 6.69, 0]
        new = self.run_build([*GOOD, *STUCK, restored], now=NOW.replace(day=29))
        self.assertEqual(new["asOf"], "2026-12-28")
        self.assertNotIn("stalledThrough", new)
        self.assertTrue(self.record.read_bytes().startswith(original))
        self.assertEqual(read_csv(self.record)[-1], restored)

    def test_equal_closes_alone_are_not_stale_and_yahoo_does_not_adopt_ecb_holidays(self):
        non_stalled = [["2026-12-24", 6.70, 6.72, 6.67, 6.71, 0],
                       ["2026-12-25", 6.71, 6.75, 6.69, 6.71, 0]]
        asset = self.run_build(non_stalled)
        self.assertEqual(asset["asOf"], "2026-12-25")
        self.assertEqual(asset["cnyReference"]["asOf"], "2026-12-24")
        self.assertEqual(asset["stagnantDates"], [])
        self.assertEqual(read_csv(self.record), non_stalled)

    def test_real_mainland_holiday_rows_are_not_new_observations(self):
        sept = ["2026-09-30", 6.70, 6.71, 6.69, 6.70, 0]
        placeholder = [["2026-10-01", *sept[1:]], ["2026-10-02", *sept[1:]]]
        asset = self.run_build([sept, *placeholder], now=NOW.replace(month=10, day=5))
        self.assertEqual(asset["asOf"], "2026-09-30")
        self.assertEqual(asset["status"], "ok")
        self.assertEqual(asset["stagnantDates"], [])
        self.assertEqual(read_csv(self.record), [sept])
        self.assertFalse(cny_market_session(date(2027, 2, 12)))
        self.assertFalse(cny_market_session(date(2027, 2, 14)))  # makeup Sunday
        self.assertTrue(cny_market_session(date(2027, 2, 15)))

    def test_long_spring_festival_uses_open_sessions_not_calendar_age(self):
        before_break = ["2027-02-04", 6.70, 6.71, 6.69, 6.70, 0]
        now = datetime(2027, 2, 15, 9, tzinfo=timezone.utc)
        self.reference.side_effect = TimeoutError("no ECB fallback input")
        asset = self.run_build([before_break], now=now)
        self.assertEqual(asset["status"], "ok")
        self.assertEqual(asset["marketLateAt"], "2027-02-17T08:00:00+00:00")
        source = next(s for s in SOURCES if s.id == "world-usdcny")
        health = evaluate(source, read(self.out), now)
        self.assertEqual((health["dataDate"], health["expectedDate"], health["status"], health["lagTradingDays"]),
                         ("2027-02-04", "2027-02-04", "ok", 0))

    def test_publisher_rejects_even_a_valid_ohlc_rewrite_of_the_cny_archive(self):
        save_csv(self.record, GOOD, now=NOW)
        original = self.record.read_bytes()
        # Build a self-consistent candidate from different raw historical inputs.
        changed = [*GOOD[0][:4], 6.705, 0]
        other_record = self.root / "candidate" / self.record.name
        save_csv(other_record, [changed, GOOD[1]], now=NOW)
        self.http.json.return_value = yahoo([changed, GOOD[1]])
        build_world_candles(self.out, other_record.parent, self.http, NOW)
        artifacts = self.root / "artifacts"
        stage(self.out.parent, artifacts, "world", other_record.parent)
        with self.assertRaisesRegex(ValueError, "rewrite retained USD/CNY"):
            overlay(artifacts, self.out.parent, self.record.parent)
        self.assertEqual(self.record.read_bytes(), original)


class EcbReferenceTests(unittest.TestCase):
    def test_same_date_cross_conversion_and_target_closures(self):
        self.assertEqual(ecb_due_day(NOW), date(2026, 12, 24))  # Friday Christmas + Saturday.
        self.assertEqual(ecb_due_day(datetime(2027, 3, 29, 20, tzinfo=timezone.utc)), date(2027, 3, 25))
        self.assertEqual(ecb_due_day(datetime(2027, 6, 9, 13, 59, tzinfo=timezone.utc)), date(2027, 6, 8))
        self.assertEqual(ecb_due_day(datetime(2027, 6, 9, 14, tzinfo=timezone.utc)), date(2027, 6, 9))
        rows = ecb_cross_rates(ECB_FIXTURE, date(2026, 12, 24))
        self.assertEqual([row[0] for row in rows], ["2026-12-23", "2026-12-24"])
        self.assertAlmostEqual(rows[-1][1], 6.6791023842917255, places=12)

    def test_network_failure_and_lag_retain_original_period_and_values(self):
        good = ecb_cny_reference(None, NOW, lambda: ECB_FIXTURE)
        new_day = NOW.replace(day=28, hour=16)
        failed = ecb_cny_reference(good, new_day, Mock(side_effect=TimeoutError("fixture")))
        late = ecb_cny_reference(good, new_day, lambda: ECB_FIXTURE)
        for value in failed, late:
            self.assertEqual(value["status"], "stale")
            self.assertEqual(value["asOf"], "2026-12-24")
            self.assertEqual(value["fetchedAt"], good["fetchedAt"])
            self.assertEqual(value["history"], good["history"])

    def test_same_basis_backfill_and_late_feed_cannot_erase_prior_ecb_observations(self):
        early = ECB_FIXTURE.replace(b'2026-12-24', b'2026-12-15').replace(b'2026-12-23', b'2026-12-14')
        base = ecb_cny_reference(None, NOW.replace(day=15, hour=19), lambda: early)
        result = ecb_cny_reference(base, NOW.replace(day=28, hour=19), lambda: ECB_FIXTURE)
        self.assertEqual((result["asOf"], result["status"]), ("2026-12-24", "stale"))
        self.assertEqual([d for d, _ in result["history"]],
                         ["2026-12-14", "2026-12-15", "2026-12-23", "2026-12-24"])
        self.assertEqual(result["history"][:2], base["history"])
        self.assertEqual(result["history"][-1][1], 7.1433 / 1.0695)
        self.assertEqual(ecb_cny_reference(result, NOW.replace(day=29), lambda: early)["history"], result["history"])

    def test_bad_xml_is_not_a_partial_cross(self):
        for invalid in (b"<html/>", ECB_FIXTURE.replace(b'1.0695', b'0'),
                        ECB_FIXTURE.replace(b'currency="USD"', b'currency="JPY"'),
                        ECB_FIXTURE.replace(b'2026-12-24', b'2026-12-23')):
            with self.subTest(invalid=invalid):
                result = ecb_cny_reference(None, NOW, Mock(return_value=invalid))
                self.assertEqual(result["status"], "unavailable")
                self.assertIsNone(result["asOf"])
                self.assertNotIn("history", result)


if __name__ == "__main__":
    unittest.main()
