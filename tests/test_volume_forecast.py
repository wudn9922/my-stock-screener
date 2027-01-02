"""突破提醒的估量必須與網站 VolumeEstimator.ts 一致，而且絕不能拖住或弄丟提醒。"""
import io
import json
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from breakout_alert import volume_forecast as volume
from breakout_alert.breakout_engine import BreakoutEngine
from breakout_alert.discord_notifier import DiscordNotifier
from breakout_alert.web_push import breakout_message

# 與 atlas/tests/volume-forecast-parity.test.tsx 共用；expected 由 TS 實作產生
FIXTURE = json.loads((Path(__file__).parent / "fixtures/volume-forecast/parity.json").read_text(encoding="utf-8"))
FIELDS = {
    "status": "status", "specialReason": "special_reason", "timeKey": "time_key", "delayMinutes": "delay_minutes",
    "currentCumVolume": "current_volume", "estimatedFullDayVolume": "estimated_volume", "refDate": "ref_date",
    "refFullDayVolume": "ref_volume", "isRefDateRolledBack": "ref_rolled_back", "vsRefChangePct": "change_pct",
    "rvol20SameTime": "rvol20", "historicalProgressF": "progress", "validHistoryDays": "valid_days",
}


def stamp(day, clock, market="US"):
    return int(datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=volume.CONFIG[market]["timezone"]).timestamp())


def case_bars(case):
    missing = {tuple(item) for item in case.get("missing", [])}
    bars = []
    for day, volumes in FIXTURE["volumes"][case["market"]].items():
        if not case.get("historyFrom", "") <= day <= case["day"]:
            continue
        divide = case.get("divide", case.get("divideToday", 1) if day == case["day"] else 1)
        opened = FIXTURE["calendars"][case["market"]]["sessions"][day]["open"]
        bars += [(opened + slot * 300, None if (day, slot) in missing else value // divide)
                 for slot, value in enumerate(volumes)]
    return bars


def yahoo_payload(market, day, clock, *, forming=True, meta=None, skip=(), row=None):
    """Yahoo v8 形狀的回覆：歷史各日加上今日到 clock 為止（最後一格仍在形成）。"""
    now = stamp(day, clock, market)
    bars = [(at, value) for at, value in case_bars({"market": market, "day": day}) if at <= now and at not in skip]
    if not forming:
        bars = [(at, value) for at, value in bars if at + 300 <= now]
    price = [100.0] * len(bars)
    volumes = [value for _, value in bars]
    if market == "TW":
        # 實際回覆：開盤競價時有時無、13:25 收盤競價固定為空值
        for index, (at, _) in enumerate(bars):
            slot = (at - volume.market_open("TW", datetime.fromtimestamp(at, volume.CONFIG["TW"]["timezone"]).date().isoformat())) // 300
            volumes[index] = None if slot == 53 else (0 if slot == 0 and index % 3 else volumes[index])
    times = [at for at, _ in bars]
    if row:
        times.append(row[0])
        volumes.append(row[1])
        price.append(100.0)
    identity = {"US": ("AAPL", "USD", "America/New_York"), "TW": ("2330.TW", "TWD", "Asia/Taipei")}[market]
    return now, {"chart": {"result": [{
        "meta": {"symbol": identity[0], "currency": identity[1], "exchangeTimezoneName": identity[2],
                 "instrumentType": "EQUITY", "dataGranularity": "5m", "regularMarketPrice": 100.0, **(meta or {})},
        "timestamp": times,
        "indicators": {"quote": [{"open": price, "high": price, "low": price, "close": price, "volume": volumes}]},
    }]}}


def read(market, payload, now):
    reader = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now)
    with redirect_stdout(io.StringIO()):
        return reader.read({"US": "AAPL", "TW": "2330.TW"}[market], market)


class ParityTest(unittest.TestCase):
    def test_matches_the_website_estimator_and_headline(self):
        self.assertGreaterEqual(len(FIXTURE["cases"]), 20)
        for case in FIXTURE["cases"]:
            with self.subTest(case["name"]):
                calendar = FIXTURE["calendars"][case["market"]]
                actual = volume.forecast_volume(
                    market=case["market"], day=case["day"], now=case["now"], bars=case_bars(case), calendar=calendar,
                    completed_through=calendar["sessions"][case["day"]]["open"] + case["completedSlots"] * 300,
                    untrusted=case.get("untrusted", ()), daily_totals=case.get("dailyTotals"),
                    symbol=case.get("symbol"))
                for name, field in FIELDS.items():
                    expected, value = case["expected"][name], getattr(actual, field)
                    if isinstance(expected, float):
                        self.assertAlmostEqual(value, expected, delta=abs(expected) * 1e-10, msg=name)
                    else:
                        self.assertEqual(value, expected, name)
                self.assertEqual(actual.close_volume_basis, case["expected"].get("closeVolumeBasis"))
                expected_calibration = case["expected"].get("dailyCalibration")
                if expected_calibration:
                    self.assertEqual(actual.daily_calibration["days"], expected_calibration["days"])
                    self.assertAlmostEqual(actual.daily_calibration["factor"], expected_calibration["factor"])
                else:
                    self.assertIsNone(actual.daily_calibration)
                headline = case["expected"]["headline"].replace("×", " 倍")
                self.assertEqual(volume.volume_headline(actual) or "收盤量暫不估算", headline)

    def test_live_calendar_matches_the_published_one(self):
        for market, expected in FIXTURE["calendars"].items():
            self.assertEqual(volume.trading_calendar(market, "2026-12-24"), expected)



class DailyCalibrationTest(unittest.TestCase):
    day = "2026-12-16"

    def totals(self, market="US", day=None):
        return {key: sum(values) * 2 for key, values in FIXTURE["volumes"][market].items()
                if key <= (day or self.day)}

    def forecast(self, totals=None, *, market="US", day=None, clock="11:00:00", completed=18, symbol="AAPL"):
        day = day or self.day
        calendar = FIXTURE["calendars"][market]
        return volume.forecast_volume(market=market, day=day, calendar=calendar,
                                       bars=case_bars({"market": market, "day": day}),
                                       now=stamp(day, clock, market),
                                       completed_through=calendar["sessions"][day]["open"] + completed * 300,
                                       daily_totals=totals, symbol=symbol)

    def test_daily_anchor_preserves_same_time_and_never_uses_today_before_close(self):
        base = self.forecast()
        daily = self.totals()
        daily[self.day] *= 50
        result = self.forecast(daily)
        self.assertEqual(result.daily_calibration, {"factor": 2, "days": 20})
        self.assertEqual(result.ref_volume, base.ref_volume * 2)
        self.assertEqual(result.current_volume, base.current_volume)
        self.assertAlmostEqual(result.estimated_volume, base.estimated_volume * 2)
        self.assertAlmostEqual(result.change_pct, base.change_pct)
        self.assertEqual((result.rvol20, result.progress), (base.rvol20, base.progress))
        self.assertEqual(self.forecast(daily, symbol="^NDX"), base)

    def test_reference_missing_split_and_fourteen_verified_days_fall_back(self):
        base = self.forecast()
        totals = self.totals()
        for key in sorted(totals, reverse=True):
            # Exclude special days and only retain 14 historical normal sessions.
            if key != self.day and volume.classify_day("US", key, FIXTURE["calendars"]["US"], True)[0] != "normal":
                totals.pop(key)
        totals = dict((key, totals[key]) for key in sorted(totals, reverse=True)[1:15])
        self.assertEqual(self.forecast(totals), base)
        missing = self.totals()
        missing.pop(base.ref_date)
        self.assertEqual(self.forecast(missing), base)
        anomalous = self.totals()
        anomalous[base.ref_date] *= 3
        self.assertEqual(self.forecast(anomalous), base)
        anomalous = self.totals()
        other_day = next(key for key in sorted(anomalous, reverse=True)
                         if key < base.ref_date and volume.classify_day("US", key, FIXTURE["calendars"]["US"], True)[0] == "normal")
        anomalous[other_day] *= 4
        corrected = self.forecast(anomalous)
        self.assertEqual(corrected.daily_calibration, {"factor": 2, "days": 19})
        self.assertEqual(corrected.ref_volume, base.ref_volume * 2)

    def test_confirmed_close_and_pending_close_have_distinct_labels(self):
        totals = self.totals()
        result = self.forecast(totals, clock="16:15:00", completed=77)
        self.assertEqual((result.status, result.close_volume_basis, result.estimated_volume),
                         ("post_close", "daily", totals[self.day]))
        self.assertNotIn("至 15:55", volume.alert_volume_text("AAPL", None, result))
        totals.pop(self.day)
        result = self.forecast(totals, clock="16:15:00", completed=78)
        self.assertEqual((result.status, result.close_volume_basis), ("post_close", "estimated"))
        self.assertAlmostEqual(result.estimated_volume, result.current_volume * 2)
        self.assertIn("（估計）", volume.volume_headline(result))
        self.assertEqual(self.forecast(totals, clock="16:15:00", completed=77).status, "unavailable")

    def test_half_days_and_taiwan_not_adjusted(self):
        half = "2026-12-24"
        totals = self.totals(day=half)
        self.assertEqual(self.forecast(totals, day=half, clock="12:30:00", completed=36),
                         self.forecast(day=half, clock="12:30:00", completed=36))
        self.assertEqual(self.forecast(self.totals("TW"), market="TW"),
                         self.forecast(market="TW"))


class ProxyDailyTest(unittest.TestCase):
    def test_missing_proxy_batch_falls_back_even_after_worker_restart(self):
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00",
                                     meta={"symbol": "SOXX", "instrumentType": "ETF"})
        calls = []
        queried = []
        totals = {"^SOX": DailyCalibrationTest().totals()}

        def fetch(ticker, *_):
            calls.append(ticker)
            return payload

        def lookup(ticker, *_):
            queried.append(ticker)
            return totals.get(ticker, {})

        for _ in range(2):  # two independent Cloud Run workers / empty process caches
            reader = volume.VolumeForecastReader(fetch=fetch, clock=lambda: now, daily_lookup=lookup)
            value = reader.read("^SOX", "US")
            self.assertIs(value, reader.read("SOXX", "US"))
            self.assertIsNone(value.daily_calibration)
            self.assertRegex(volume.alert_volume_text("^SOX", 0.88, value), r"^估量較昨 .*（以 SOXX 估）$")
        self.assertEqual(calls, ["SOXX", "SOXX"])  # only each worker's original 5m read
        self.assertEqual(queried, ["SOXX", "SOXX"])
        totals["SOXX"] = DailyCalibrationTest().totals()
        reader = volume.VolumeForecastReader(fetch=fetch, clock=lambda: now, daily_lookup=lookup)
        value = reader.read("^SOX", "US")
        self.assertEqual(value.daily_calibration, {"factor": 2, "days": 20})
        self.assertRegex(volume.alert_volume_text("^SOX", 0.88, value), r"^估量較昨 .*（以 SOXX 估）$")

    def test_native_etfs_and_indices_use_only_own_daily_and_ndx_does_not_read(self):
        for ticker, kind in [(t, "ETF") for t in ("SPY", "QQQ", "DIA", "IWM")] + [
            (t, "INDEX") for t in ("^GSPC", "^IXIC", "^DJI", "^NDX")
        ]:
            with self.subTest(ticker):
                now, payload = yahoo_payload("US", "2026-12-16", "11:02:00",
                                             meta={"symbol": ticker, "instrumentType": kind})
                queried = []
                calls = []
                reader = volume.VolumeForecastReader(
                    fetch=lambda ticker, *_, recorded=calls, response=payload: recorded.append(ticker) or response,
                    clock=lambda at=now: at,
                    daily_lookup=lambda ticker, *_, recorded=queried: recorded.append(ticker) or DailyCalibrationTest().totals())
                value = reader.read(ticker, "US")
                base = volume.VolumeForecastReader(fetch=lambda *_, response=payload: response,
                                                   clock=lambda at=now: at).read(ticker, "US")
                self.assertIs(value, reader.read(ticker, "US"))
                self.assertEqual(calls, [ticker])
                if ticker == "^NDX":
                    self.assertEqual(queried, [])
                    self.assertEqual(value, base)
                else:
                    self.assertEqual(queried, [ticker])
                    self.assertEqual(value.daily_calibration, {"factor": 2, "days": 20})
                    self.assertEqual(value.ref_volume, base.ref_volume * 2)
                    self.assertAlmostEqual(value.estimated_volume, base.estimated_volume * 2)
                    self.assertEqual(value.rvol20, base.rvol20)
                    self.assertRegex(volume.alert_volume_text(ticker, 0.88, value), r"^估量較昨 [+-]\d+\.\d%$")

    def test_late_five_minute_closing_receipt_does_not_prove_daily_total(self):
        day = "2026-12-16"
        close = stamp(day, "16:00:00")
        observed = close + 5400
        totals = DailyCalibrationTest().totals()
        daily_total = totals[day]
        now, payload = yahoo_payload("US", day, "17:30:00",
                                     meta={"symbol": "^GSPC", "instrumentType": "INDEX",
                                           "regularMarketTime": close + 1800, "regularMarketVolume": daily_total - 1},
                                     row=(close, 0))

        def lookup(_ticker, _now, calendar, meta):
            values = dict(totals)
            if not volume.closing_daily_print(daily_total, 100.0, calendar["sessions"][day], observed, meta):
                values.pop(day)
            return values

        reader = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now, daily_lookup=lookup)
        value = reader.read("^GSPC", "US")
        self.assertEqual(value.time_key, "16:00")  # #1314's delayed native close receipt remains accepted
        self.assertEqual(value.close_volume_basis, "estimated")
        self.assertIn("（估計）", volume.alert_volume_text("^GSPC", 0.88, value))
        # A complete native 5m close is not independent confirmation of published daily
        # quantity. Index regular printing may be late, but both price and volume must match.
        payload["chart"]["result"][0]["meta"]["regularMarketVolume"] = daily_total
        reader = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now, daily_lookup=lookup)
        confirmed = reader.read("^GSPC", "US")
        self.assertEqual(confirmed.close_volume_basis, "daily")
        self.assertEqual(confirmed.estimated_volume, daily_total)
        self.assertNotIn("（估計）", volume.alert_volume_text("^GSPC", 0.88, confirmed))
        meta = payload["chart"]["result"][0]["meta"]
        self.assertFalse(volume.closing_daily_print(daily_total, 100.0, self._session_for_day(day), observed,
                                                    dict(meta, symbol="SOXX")))

    def _session_for_day(self, day):
        return FIXTURE["calendars"]["US"]["sessions"][day]


class YahooEvidenceTest(unittest.TestCase):
    def test_us_forming_bucket_is_never_counted(self):
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00")
        forecast = read("US", payload, now)
        expected = next(case["expected"] for case in FIXTURE["cases"] if case["name"] == "美股一般盤中")
        self.assertEqual((forecast.status, forecast.time_key), ("ok", "11:00"))
        self.assertAlmostEqual(forecast.change_pct, expected["vsRefChangePct"])
        self.assertEqual(volume.alert_volume_text("AAPL", 0.88, forecast), expected["headline"])

    def test_unverifiable_today_falls_back_without_a_forecast(self):
        # 今日 5 分 K 加總超過 Yahoo 自己的同場累計：不估量
        meta = {"regularMarketTime": stamp("2026-12-16", "11:01:00"), "regularMarketVolume": 1000}
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00", meta=meta)
        self.assertIsNone(volume.alert_volume_text("AAPL", 0.88, read("US", payload, now)))
        for change in ({"symbol": "MSFT"}, {"instrumentType": "INDEX"}, {"dataGranularity": "1d"}, {"currency": "TWD"}):
            now, payload = yahoo_payload("US", "2026-12-16", "11:02:00", meta=change)
            self.assertIsNone(read("US", payload, now), change)

    def test_final_bucket_needs_yahoo_to_close_it(self):
        close = stamp("2026-12-16", "16:00:00")
        now, payload = yahoo_payload("US", "2026-12-16", "16:15:00")
        pending = read("US", payload, now)
        self.assertEqual((pending.status, pending.time_key), ("unavailable", "15:55"))
        self.assertRegex(volume.alert_volume_text("AAPL", 0.88, pending), r"^20日同期 \d\.\d\d 倍（至 15:55 ET）$")
        for late in (0, 2, 194):  # 官方收盤價多半晚幾秒到幾分鐘才印出
            now, payload = yahoo_payload("US", "2026-12-16", "16:15:00", meta={"regularMarketTime": close + late}, row=(close, 0))
            self.assertRegex(volume.alert_volume_text("AAPL", 0.88, read("US", payload, now)), r"^收盤量較昨 [+-]\d+\.\d%$")

    def test_taiwan_yahoo_compares_only_continuous_trading(self):
        now, payload = yahoo_payload("TW", "2026-12-16", "10:32:00")
        forecast = read("TW", payload, now)
        slots = slice(1, 18)  # 09:05～10:30
        history = FIXTURE["volumes"]["TW"]
        days = [day for day in history if day < "2026-12-16" and day != "2026-11-30"][-20:]
        typical = volume.median(sum(history[day][slots]) for day in days)
        self.assertAlmostEqual(forecast.rvol20, sum(history["2026-12-16"][slots]) / typical)
        self.assertEqual((forecast.valid_days, forecast.change_pct, forecast.estimated_volume), (20, None, None))
        self.assertEqual(volume.alert_volume_text("2330.TW", 1.35, forecast, detailed=True),
                         f"20日同期 {forecast.rvol20:.2f} 倍（不含集合競價）")

    def test_taiwan_never_prints_a_partial_total(self):
        now, payload = yahoo_payload("TW", "2026-12-16", "10:32:00")
        payload["chart"]["result"][0]["timestamp"] = [
            at if at >= stamp("2026-12-16", "00:00", "TW") else at - 200 * 86400
            for at in payload["chart"]["result"][0]["timestamp"]]
        forecast = read("TW", payload, now)
        self.assertEqual(forecast.valid_days, 0)
        self.assertIsNotNone(forecast.current_volume)
        self.assertIsNone(volume.alert_volume_text("2330.TW", 1.35, forecast))


class ReaderTest(unittest.TestCase):
    def quiet_read(self, reader, *args):
        with redirect_stdout(io.StringIO()):
            return reader.read(*args)

    def test_errors_and_slow_sources_return_nothing_within_the_run_budget(self):
        def broken(*_):
            raise RuntimeError("offline")

        self.assertIsNone(self.quiet_read(volume.VolumeForecastReader(fetch=broken), "AAPL", "US"))
        calls = []

        def slow(ticker, *_):
            calls.append(ticker)
            time.sleep(0.5)

        with patch.object(volume, "READ_SECONDS", 0.05), patch.object(volume, "RUN_BUDGET_SECONDS", 0.08):
            reader = volume.VolumeForecastReader(fetch=slow)
            started = time.monotonic()
            for ticker in ("AAPL", "AAPL", "MSFT", "NVDA", "TSLA"):
                self.assertIsNone(self.quiet_read(reader, ticker, "US"))
            self.assertLess(time.monotonic() - started, 0.4)
        self.assertEqual(calls, ["AAPL", "MSFT"])

    def test_one_request_per_ticker_and_none_for_unsupported_symbols(self):
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00")
        calls = []

        def fetch(ticker, *_):
            calls.append(ticker)
            return payload

        reader = volume.VolumeForecastReader(fetch=fetch, clock=lambda: now)
        self.assertIs(reader.read("AAPL", "US"), reader.read("AAPL", "US"))
        for ticker, market in (("^RUT", "US"), ("^TWII", "TW"), ("0050.TW", "TW")):
            self.assertIsNone(reader.read(ticker, market))
        self.assertEqual(calls, ["AAPL"])

    def test_etfs_and_us_indices_are_forecast_and_sox_follows_its_labelled_etf(self):
        calls = []
        for ticker, kind in (("SPY", "ETF"), ("^GSPC", "INDEX"), ("^SOX", "ETF")):
            source = volume.INDEX_PROXIES.get(ticker, ticker)
            now, payload = yahoo_payload("US", "2026-12-16", "11:02:00", meta={"symbol": source, "instrumentType": kind})
            reader = volume.VolumeForecastReader(fetch=lambda name, *_, p=payload: calls.append(name) or p, clock=lambda at=now: at)
            text = volume.alert_volume_text(ticker, 0.88, reader.read(ticker, "US"))
            self.assertRegex(text, r"^估量較昨 [+-]\d+\.\d%" + ("（以 SOXX 估）$" if ticker == "^SOX" else "$"))
        self.assertEqual(calls, ["SPY", "^GSPC", "SOXX"])



    def test_daily_lookup_failure_or_deadline_returns_five_minute_fallback(self):
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00")
        base = read("US", payload, now)
        calls = []

        def slow(ticker, *_):
            calls.append(ticker)
            time.sleep(0.3)
            return DailyCalibrationTest().totals()

        with patch.object(volume, "READ_SECONDS", 0.12), patch.object(volume, "RUN_BUDGET_SECONDS", 0.19):
            reader = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now, daily_lookup=slow)
            started = time.monotonic()
            self.assertEqual(reader.read("AAPL", "US"), base)
            self.assertEqual(reader.read("AAPL", "US"), base)
            self.assertLess(time.monotonic() - started, 0.26)
        self.assertEqual(calls, ["AAPL"])
        broken = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now,
                                             daily_lookup=lambda *_: (_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(broken.read("AAPL", "US"), base)

    def test_reuses_daily_lookup_once_per_stock_and_never_for_taiwan(self):
        now, payload = yahoo_payload("US", "2026-12-16", "11:02:00")
        calls = []

        def totals(ticker, *_):
            calls.append(ticker)
            return DailyCalibrationTest().totals()

        reader = volume.VolumeForecastReader(fetch=lambda *_: payload, clock=lambda: now, daily_lookup=totals)
        self.assertEqual(reader.read("AAPL", "US").daily_calibration, {"factor": 2, "days": 20})
        self.assertEqual(reader.read("AAPL", "US").daily_calibration, {"factor": 2, "days": 20})
        tw_now, tw_payload = yahoo_payload("TW", "2026-12-16", "10:32:00")
        tw_reader = volume.VolumeForecastReader(fetch=lambda *_: tw_payload, clock=lambda: tw_now, daily_lookup=totals)
        self.assertIsNone(tw_reader.read("2330.TW", "TW").daily_calibration)
        self.assertEqual(calls, ["AAPL"])

class MessageTest(unittest.TestCase):
    FORECAST = volume.VolumeForecast(status="ok", time_key="11:00", delay_minutes=1, change_pct=12.34, rvol20=1.35, valid_days=20)

    def discord(self, ticker, ratio, forecast):
        with redirect_stdout(io.StringIO()), patch("breakout_alert.discord_notifier.get_discord_webhook_url", return_value="https://x"):
            notifier = DiscordNotifier()
            sent = []
            notifier.session.post = lambda _url, json, **_: sent.append(json["content"]) or SimpleNamespace(status_code=204)
            notifier.send_breakout(ticker=ticker, display_name="", group_name="美股", ma_period=22, ma_value=461.1,
                                   ma_values={}, price=465.91, volume_ratio=ratio, volume_forecast=forecast, direction="breakout_up")
        return next(line for line in sent[0].splitlines() if line.startswith("量能｜"))

    def push(self, ticker, ratio, forecast):
        return breakout_message(ticker=ticker, display_name="", ma_period=22, ma_value=461.1, price=465.91,
                                volume_ratio=ratio, volume_forecast=forecast, direction="breakout_up")["body"]

    def test_stock_messages_use_the_website_measure_and_never_the_old_ratio(self):
        self.assertEqual(self.discord("MSFT", 0.88, self.FORECAST), "量能｜估量較昨 +12.3%｜20日同期 1.35 倍")
        self.assertEqual(self.push("MSFT", 0.88, self.FORECAST), "現價 465.91（距 MA22 +1.04%）｜估量較昨 +12.3%")
        self.assertEqual(self.discord("MSFT", 0.88, None), "量能｜昨日同時段 0.88 倍")
        self.assertEqual(self.discord("SPY", None, None), "量能｜無資料")
        self.assertEqual(self.discord("2330.TW", 0.88, None), "量能｜無資料")
        self.assertEqual(self.push("MSFT", 0.88, None), "現價 465.91（距 MA22 +1.04%）｜昨日同時段 0.88 倍")

    def test_settled_volume_is_explicit_in_push_and_discord_after_reference_rollback(self):
        closed = volume.VolumeForecast(status="post_close", change_pct=-26.3, ref_rolled_back=True, ref_date="2026-12-24")
        self.assertEqual(self.push("MSFT", 0.88, closed), "現價 465.91（距 MA22 +1.04%）｜收盤量較 12/24 -26.3%")
        self.assertEqual(self.discord("MSFT", 0.88, closed), "量能｜收盤量較 12/24 -26.3%")

    def test_index_uses_the_estimate_and_falls_back_to_the_labelled_ratio(self):
        self.assertEqual(self.discord("^GSPC", 0.88, self.FORECAST), "量能｜估量較昨 +12.3%｜20日同期 1.35 倍")
        # 指數的 5 分量加總不是公布的全日量，不單獨顯示數量
        total = volume.VolumeForecast(status="post_close", current_volume=1_436_700_677)
        self.assertEqual(self.discord("^GSPC", 0.88, total), "量能｜昨日同時段 0.88 倍")
        self.assertEqual(self.discord("^GSPC", 0.88, None), "量能｜昨日同時段 0.88 倍")
        self.assertEqual(self.push("^GSPC", 0.88, None), "現價 465.91（距 MA22 +1.04%）｜昨日同時段 0.88 倍")
        self.assertEqual(self.discord("^TWII", None, None), "量能｜無資料")

    def test_notes_and_rounding(self):
        early = volume.VolumeForecast(status="early_noise", time_key="09:40", delay_minutes=0, change_pct=-0.04, rvol20=0.5, valid_days=18)
        self.assertEqual(volume.alert_volume_text("MSFT", None, early, detailed=True),
                         "估量較昨 0.0%（早盤波動大）｜20日同期 0.50 倍（有效 18 日）")
        self.assertEqual([volume._signed_percent(value) for value in (6.85, -6.85, 0.05, 105.55)],
                         ["+6.9%", "-6.9%", "+0.1%", "+105.6%"])


class EngineTest(unittest.TestCase):
    def test_forecast_is_read_only_for_a_real_crossing_and_stored_ratio_is_unchanged(self):
        reads, saved, sent = [], [], []
        store = SimpleNamespace(
            get_states_for_stock=lambda *_: [{"ma_period": 20, "previous_side": "below"}, {"ma_period": 50, "previous_side": "above"}],
            upsert_alert_state=lambda **state: saved.append(state))
        notifier = SimpleNamespace(send_breakout=lambda **alert: sent.append(alert) or True)
        reader = SimpleNamespace(read=lambda *args: reads.append(args) or MessageTest.FORECAST)
        engine = BreakoutEngine(store, notifier, volume_reader=reader)
        analysis = SimpleNamespace(ma_values={"20": 100, "50": 100}, volume_ratio=0.88, volume_source="yahoo_1m",
                                   volume_cutoff_minute=90, current_cumulative_volume=88, previous_cumulative_volume=100,
                                   current_session_date="2026-12-16", previous_session_date="2026-12-15")
        decision = SimpleNamespace(session_type="regular", session_date="2026-12-16", slot_key="x", interval_minutes=5)
        quote = SimpleNamespace(price=110, display_name="", source="fixture", quoted_at="")
        with redirect_stdout(io.StringIO()):
            engine.process_config(config={"ticker": "MSFT", "group_id": "g", "group_name": "g", "market": "US", "ma_list": [20, 50]},
                                  quote=quote, analysis=analysis, decision=decision)
        self.assertEqual(reads, [("MSFT", "US")])
        self.assertIs(sent[0]["volume_forecast"], MessageTest.FORECAST)
        self.assertEqual([state["last_alert_volume_ratio"] for state in saved if "last_alert_at" in state], [0.88])
        self.assertTrue(all(state["volume_ratio"] == 0.88 for state in saved))


if __name__ == "__main__":
    unittest.main()
