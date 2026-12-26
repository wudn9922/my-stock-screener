"""Candle provenance, source quality, retention and publication contracts."""

import hashlib
import json
import os
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import research_candles
from research_freshness import cny_market_session
from research_candles import ASSETS, parse_ohlc, save_csv, read_csv, build_world_candles
from research_io import SourceError, read
from research_publish import stage, overlay

_journal_dir = None
_journal_patch = None


def setUpModule():
    # parse_ohlc records corrections and rejections through kline_integrity. Without this, a local run
    # (CI sets KLINE_CORRECTIONS_LOG) appends these fixtures to the real docs/report/kline-corrections.json.
    global _journal_dir, _journal_patch
    _journal_dir = tempfile.TemporaryDirectory()
    _journal_patch = patch.object(research_candles.kline, "LOG_PATH", Path(_journal_dir.name) / "kline-corrections.json")
    _journal_patch.start()


def tearDownModule():
    _journal_patch.stop()
    _journal_dir.cleanup()


def payload(symbol="GC=F"):
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "symbol": symbol,
                        "dataGranularity": "1d",
                        "exchangeTimezoneName": "America/New_York",
                        "currency": "USD",
                        "instrumentType": "FUTURE",
                        "shortName": "Gold",
                    },
                    "timestamp": [1792512000, 1792598400, 1792684800],
                    "indicators": {
                        "quote": [
                            {
                                "open": [10, 11, 12],
                                "high": [12, 13, 14],
                                "low": [9, 10, 11],
                                "close": [11, 12, 13],
                                "volume": [100, None, 120],
                            }
                        ]
                    },
                }
            ]
        }
    }


def crypto_response(url):
    if "/exchangeInfo?" in url:
        return {"timezone": "UTC", "symbols": [{"symbol": "BTCUSDT", "baseAsset": "BTC",
                "quoteAsset": "USDT", "isSpotTradingAllowed": True, "status": "TRADING"}]}
    if "/klines?" in url:
        return [[1792454400000, "10", "12", "9", "11", "1.25", 1792540799999],
                [1792540800000, "11", "13", "10", "12", "2.5", 1792627199999]]
    return None


def holiday_replay(tmp, key):
    """12/26 early fetch: valid Christmas Eve, only close missing on Christmas."""
    from unittest.mock import Mock

    _, ticker, identity, unit = ASSETS[key]
    response = payload(ticker)
    item = response["chart"]["result"][0]
    item["meta"].update(currency=unit.split("/")[0],
                        instrumentType="CURRENCY" if identity.startswith("FX-") else "FUTURE",
                        regularMarketPrice=99)
    item["timestamp"] = [
        int(datetime(2026, 12, day, 12, tzinfo=timezone.utc).timestamp()) for day in (24, 25)
    ]
    for values in item["indicators"]["quote"][0].values():
        del values[2:]
    item["indicators"]["quote"][0]["close"][1] = None
    http = Mock()
    http.json.side_effect = lambda url: crypto_response(url) or response
    return Path(tmp) / "world-assets.json", Path(tmp) / "records", item, http


class CandleSources(unittest.TestCase):
    def test_single_close_pending_then_arrives_for_fx_and_futures(self):
        from build_data_status import SOURCES, evaluate

        # Replay the same successful response through publication *and* the health monitor.
        times = (("2026-12-26T05:30:00+00:00", 0, "ok"), ("2026-12-26T09:25:45+00:00", 1, "ok"),
                 ("2026-12-27T09:25:45+00:00", 1, "ok"), ("2026-12-29T08:00:00+00:00", 2, "late"),
                 ("2026-12-30T08:00:00+00:00", 3, "stale"), ("2026-12-31T08:00:00+00:00", 4, "stale"))
        for key in ("usdtwd", "usdjpy", "eurusd", "usdcny", "usdkrw", "wti", "gold"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                out, records, item, http = holiday_replay(tmp, key)
                source = next(s for s in SOURCES if s.id == f"world-{key}")
                with patch.dict(ASSETS, {key: ASSETS[key]}, clear=True):
                    for at, lag, status in times:
                        now = datetime.fromisoformat(at)
                        with patch("builtins.print") as log:
                            build_world_candles(out, records, http, now)
                        doc = read(out)
                        asset = doc["series"][key]
                        self.assertEqual((asset["asOf"], asset["latest"], asset["status"]), ("2026-12-24", 11, "ok"))
                        self.assertEqual(asset["pendingClose"], {
                            "date": "2026-12-25", "dueAt": "2026-12-26T08:00:00+00:00", "lateAt": "2026-12-29T08:00:00+00:00",
                        })
                        self.assertNotIn("lastFailureDate", asset)
                        self.assertEqual(asset["missingReason"], "來源尚未提供 2026-12-25 收盤價。")
                        log.assert_not_called()
                        result = evaluate(source, doc, now)
                        self.assertEqual((result["status"], result["lagTradingDays"]), (status, lag), result["reason"])
                        self.assertIn(asset["missingReason"], result["reason"])
                        self.assertNotIn("失敗", result["reason"])
                        if status != "ok":
                            self.assertIn(f"落後 {lag} 個交易日", result["reason"])
                        self.assertEqual(read_csv(records / (ASSETS[key][2] + ".csv")), [["2026-12-24", 10, 12, 9, 11, 100]])
                        self.assertEqual(read(out.parent / asset["candlePath"])["bars"][-1][0:5], ["2026-12-24", 10, 12, 9, 11])
                    # The published row, not O/H/L or the metadata quote, becomes the close.
                    item["indicators"]["quote"][0]["close"][1] = 11.5
                    build_world_candles(out, records, http, now + timedelta(days=1))
                    repaired = read(out)["series"][key]
                    self.assertEqual((repaired["asOf"], repaired["latest"], repaired["status"]), ("2026-12-25", 11.5, "ok"))
                    self.assertNotIn("pendingClose", repaired)
                    self.assertIsNone(repaired["missingReason"])
                    self.assertEqual(read_csv(records / (ASSETS[key][2] + ".csv"))[-1][0:5], ["2026-12-25", 11, 13, 10, 11.5])

    def test_intervening_gap_repeated_missing_close_and_bad_prices_remain_failures(self):
        key = "usdjpy"
        for case in ("missing-middle", "consecutive", "bad-bounds", "missing-open", "invalid-close", "bad-volume"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, patch.dict(ASSETS, {key: ASSETS[key]}, clear=True):
                out, records, item, http = holiday_replay(tmp, key)
                now = datetime(2026, 12, 26, 5, 30, tzinfo=timezone.utc)
                quote = item["indicators"]["quote"][0]
                if case == "missing-middle":
                    # 12/24 is missing entirely between the last valid 12/23 and the null 12/25.
                    item["timestamp"][0] -= 86_400
                    now = now.replace(hour=9, minute=25)
                elif case == "consecutive":
                    # Friday is still the latest due weekday, but two
                    # consecutive completed source dates are not one pending close.
                    now += timedelta(days=2)
                    item["timestamp"] = [
                        int(datetime(2026, 12, day, 12, tzinfo=timezone.utc).timestamp())
                        for day in (25, 26, 27)
                    ]
                    for values in quote.values():
                        values.append(values[-1])
                elif case == "bad-bounds":
                    quote["high"][1] = 10
                elif case == "missing-open":
                    quote["open"][1] = None
                elif case == "bad-volume":
                    quote["volume"][1] = -1
                else:
                    quote["close"][1] = 100
                build_world_candles(out, records, http, now)
                asset = read(out)["series"][key]
                self.assertEqual(asset["status"], "stale")
                self.assertIn("未通過驗證", asset["missingReason"])
                self.assertEqual(asset["lastFailureDate"], now.date().isoformat())
                self.assertNotIn("pendingClose", asset)

    def test_connection_failure_supersedes_pending_close(self):
        key = "usdjpy"
        now = datetime(2026, 12, 26, 5, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(ASSETS, {key: ASSETS[key]}, clear=True):
            out, records, _, http = holiday_replay(tmp, key)
            build_world_candles(out, records, http, now)
            csv = records / "FX-USDJPY.csv"
            retained = csv.read_bytes(), (out.parent / "candles/usdjpy.json").read_bytes()
            def offline(url):
                reply = crypto_response(url)
                if reply is not None:
                    return reply
                raise SourceError("offline")
            http.json.side_effect = offline
            build_world_candles(out, records, http, now.replace(hour=9, minute=25))
            asset = read(out)["series"][key]
            self.assertEqual((asset["asOf"], asset["status"], asset["missingReason"]), ("2026-12-24", "stale", "offline"))
            self.assertEqual(asset["lastFailureDate"], "2026-12-26")
            self.assertNotIn("pendingClose", asset)
            self.assertEqual(retained, (csv.read_bytes(), (out.parent / "candles/usdjpy.json").read_bytes()))

    def test_real_yahoo_fx_aliases_and_audited_eurusd_bounds(self):
        # 2026-12-11 Yahoo chart (range=1mo, interval=1d), relevant meta + O/H/L/C.
        from unittest.mock import Mock
        bars = {
            "USDTWD=X": ("TWD", 33.035701751708984, 33.108001708984375, 33.03179931640625, 33.036598205566406),
            "USDKRW=X": ("KRW", 1327.800048828125, 1335.22998046875, 1321.77001953125, 1325.9100341796875),
            "EURUSD=X": ("USD", 1.0767276287078857, 1.0848339796066284, 1.076484203338623, 1.0761945247650146),
        }

        def response(url):
            for ticker, (currency, *prices) in bars.items():
                if (ticker.removeprefix("USD").replace("=", "%3D")) in url:
                    return {"chart": {"result": [{
                        "meta": {"symbol": ticker, "instrumentType": "CURRENCY", "currency": currency,
                                 "exchangeTimezoneName": "Europe/London", "dataGranularity": "1d"},
                        "timestamp": [1796947200],
                        "indicators": {"quote": [dict(zip(("open", "high", "low", "close", "volume"),
                                                          ([v] for v in [*prices, 0]), strict=True))]},
                    }]}}
            raise SourceError("not in replay")

        now = datetime(2026, 12, 12, 5, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out, data = root / "research/world-assets.json", root / "records"
            http = Mock()
            http.json.side_effect = response
            build_world_candles(out, data, http, now)
            series = read(out)["series"]
            for key in ("usdtwd", "usdkrw", "eurusd"):
                self.assertEqual((series[key]["asOf"], series[key]["status"]), ("2026-12-11", "ok"))
            euro = series["eurusd"]
            self.assertEqual(euro["repaired"]["2026-12-11"]["originalLow"], bars["EURUSD=X"][3])
            row = read_csv(data / "FX-EURUSD.csv")[-1]
            self.assertEqual(row[3:5], [bars["EURUSD=X"][4]] * 2)
            self.assertEqual(row[1:3], list(bars["EURUSD=X"][1:3]))
            # Neither a reversed quote nor a >3 bp discrepancy qualifies.
            with self.assertRaises(SourceError):
                parse_ohlc(payload("TWDUSD=X"), "TWD=X", now)
            bad = response("EURUSD%3DX")
            bad["chart"]["result"][0]["indicators"]["quote"][0]["low"] = [1.077]
            with self.assertRaises(SourceError):
                parse_ohlc(bad, "EURUSD=X", now)
            http.json.side_effect = SourceError("offline")
            with patch("builtins.print") as log:
                build_world_candles(out, data, http, now)
                build_world_candles(out, data, http, now)
                self.assertNotIn("::warning::eurusd", str(log.call_args_list))
                build_world_candles(out, data, http, now + timedelta(days=1))
                self.assertIn("::warning::eurusd", str(log.call_args_list))

    def test_fx_pairs_accept_only_their_own_same_direction_aliases(self):
        for name, symbol, identity, _ in ASSETS.values():
            if not identity.startswith("FX-"):
                continue
            base, quote = name.split("/")
            for ticker in (symbol, (base + quote + "=X").lower()):
                with self.subTest(ticker=ticker):
                    self.assertTrue(parse_ohlc(payload(ticker), symbol)[0])
            with self.assertRaises(SourceError):
                parse_ohlc(payload(quote + base + "=X"), symbol)

    def test_krw_audits_history_once_and_only_fills_verified_missing_dates(self):
        from unittest.mock import Mock
        # Yahoo KRW=X daily: Oct 22 is already verified, Nov 9 is 2.42 bp
        # outside the envelope; Nov 22 is 13.44 bp outside and must stay out.
        points = [
            (1634857200, 1176.56, 1179.98, 1172.95, 1176.55),
            (1636416000, 1199.5699462890625, 1199.5699462890625, 1171.8900146484375, 1199.8599853515625),
            (1637539200, 1187.0999755859375, 1190.030029296875, 1183.9000244140625, 1191.6300048828125),
            (1735689600, None, None, None, None),
            (1796947200, 1327.80, 1335.23, 1321.77, 1325.91),
        ]
        response = payload("USDKRW=X")
        item = response["chart"]["result"][0]
        item["meta"].update(exchangeTimezoneName="Europe/London", currency="KRW", instrumentType="CURRENCY")
        def set_points(values):
            item["timestamp"] = [r[0] for r in values]
            item["indicators"]["quote"][0] = {
                k: [r[i] for r in values] for i, k in enumerate(("open", "high", "low", "close"), 1)
            }

        with tempfile.TemporaryDirectory() as tmp, patch.dict(ASSETS, {"usdkrw": ASSETS["usdkrw"]}, clear=True):
            root = Path(tmp)
            out, records = root / "world-assets.json", root / "records"
            path = records / "FX-USDKRW.csv"
            old = ["2021-10-22", 1176.56, 1179.98, 1172.95, 1176.550048828125, 0]
            save_csv(path, [old])
            http = Mock()
            http.json.side_effect = lambda url: crypto_response(url) or response
            now = datetime(2026, 12, 14, 5, tzinfo=timezone.utc)
            set_points(points)
            build_world_candles(out, records, http, now)
            self.assertIn("period1=1634774400", http.json.call_args_list[0].args[0])
            asset = read(out)["series"]["usdkrw"]
            self.assertEqual(asset["historyGaps"], {"2021-11-22": "invalid-ohlc", "2025-01-01": "unusable-source-ohlc"})
            self.assertEqual(asset["repaired"]["2021-11-09"]["originalHigh"], points[1][2])
            rows = read_csv(path)
            self.assertEqual(rows[0], old)
            self.assertEqual(rows[1][2], points[1][-1])
            self.assertEqual(len(rows), 3)
            http.reset_mock()
            set_points(points[-1:])
            build_world_candles(out, records, http, now)
            self.assertIn("range=1mo", http.json.call_args_list[0].args[0])
            self.assertEqual(read(out)["series"]["usdkrw"]["historyGaps"], asset["historyGaps"])
            self.assertEqual(read_csv(path), rows)

    def test_latest_completed_invalid_bar_refetches_once_before_the_forming_row(self):
        from unittest.mock import Mock
        p = payload()
        p['chart']['result'][0]['indicators']['quote'][0]['high'][1] = 1
        retry = Mock(return_value=payload())
        rows, _ = parse_ohlc(p, 'GC=F', datetime(2026,10,22,18,tzinfo=timezone.utc), refetch=retry)
        retry.assert_called_once()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1][2], 13)

    def test_overnight_active_session_is_excluded_even_if_its_date_is_yesterday(self):
        p = payload()
        item = p['chart']['result'][0]
        start = int(datetime(2026,10,21,22,tzinfo=timezone.utc).timestamp())
        end = int(datetime(2026,10,22,21,tzinfo=timezone.utc).timestamp())
        item['timestamp'] = [int(datetime(2026,10,20,4,tzinfo=timezone.utc).timestamp()),start,start+3600]
        item['meta']['currentTradingPeriod'] = {'regular':{'start':start,'end':end}}
        rows, _ = parse_ohlc(p,'GC=F',datetime(2026,10,22,18,tzinfo=timezone.utc))
        self.assertEqual(len(rows),1)

    def test_real_ohlc_missing_volume_and_forming_session(self):
        rows, meta = parse_ohlc(
            payload(), "GC=F", datetime(2026, 10, 22, 18, tzinfo=timezone.utc)
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1:5], [10, 12, 9, 11])
        self.assertIsNone(rows[-1][-1])

    def test_source_symbol_interval_and_invalid_prices(self):
        with self.assertRaises(SourceError):
            parse_ohlc(payload(), "CL=F")
        p = payload()
        p["chart"]["result"][0]["meta"]["dataGranularity"] = "1mo"
        with self.assertRaises(SourceError):
            parse_ohlc(p, "GC=F")
        p = payload()
        p["chart"]["result"][0]["indicators"]["quote"][0]["high"][0] = 1
        rows, meta = parse_ohlc(
            p, "GC=F", datetime(2026, 10, 22, 18, tzinfo=timezone.utc)
        )
        self.assertEqual(meta["excludedInvalidOHLC"], 1)
        self.assertEqual(len(rows), 1)

    def test_usdjpy_mismatch_reports_only_safe_tickers_and_keeps_last_good(self):
        from unittest.mock import Mock

        clock = datetime(2026, 10, 22, 18, tzinfo=timezone.utc)
        http = Mock()
        quote = payload("JPY=X")
        quote["chart"]["result"][0]["meta"].update(currency="JPY", instrumentType="CURRENCY")

        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            ASSETS, {"usdjpy": ASSETS["usdjpy"]}, clear=True
        ):
            root = Path(tmp)
            out, records = root / "world-assets.json", root / "records"
            csv, snapshot = records / "FX-USDJPY.csv", root / "candles/usdjpy.json"
            http.json.side_effect = lambda url: crypto_response(url) or quote
            build_world_candles(out, records, http, now=clock)
            original = read(out)["series"]["usdjpy"]
            before = csv.read_bytes(), snapshot.read_bytes()
            self.assertEqual(original["status"], "ok")
            quote["chart"]["result"][0]["meta"]["symbol"] = "usdjpy=x"
            build_world_candles(out, records, http, now=clock)
            self.assertIsNone(read(out)["series"]["usdjpy"]["missingReason"])
            for reported, label in (
                ("usdcny=x", "USDCNY=X"), ("JPYUSD=X", "JPYUSD=X"),
                ("GC=F", "GC=F"), (None, "<missing>"),
                ("https://example.invalid/?key=private", "<unrecognized>"),
                ("JPY=X\nprivate", "<unrecognized>"), ({"private": 1}, "<unrecognized>"),
            ):
                with self.subTest(reported=reported):
                    quote["chart"]["result"][0]["meta"]["symbol"] = reported
                    with patch("builtins.print") as logged:
                        build_world_candles(out, records, http, now=clock)
                    expected = f"World candle source symbol mismatch: expected=JPY=X, received={label}"
                    logged.assert_any_call("usdjpy", expected, flush=True)
                    kept = read(out)["series"]["usdjpy"]
                    self.assertEqual((kept["status"], kept["missingReason"]), ("stale", expected))
                    self.assertEqual(kept["asOf"], original["asOf"])
                    self.assertEqual((csv.read_bytes(), snapshot.read_bytes()), before)

    def test_nonpositive_prices_are_rejected_under_the_positive_kline_policy(self):
        p = payload()
        q = p["chart"]["result"][0]["indicators"]["quote"][0]
        q.update(open=[-10] * 3, high=[-8] * 3, low=[-13] * 3, close=[-11] * 3)
        with self.assertRaises(SourceError):
            parse_ohlc(p, "GC=F")

    def test_csv_noop_atomic_failure_and_historical_deletion_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.csv"
            rows = [["2026-10-20", 1, 3, 0.5, 2, None]]
            save_csv(p, rows)
            before = p.read_bytes(), p.stat().st_mtime_ns
            save_csv(p, rows)
            self.assertEqual(before, (p.read_bytes(), p.stat().st_mtime_ns))
            with self.assertRaises(ValueError):
                save_csv(p, [])
            with patch("research_candles.os.replace", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    save_csv(p, rows + [["2026-10-21", 2, 4, 1, 3, 10]])
            self.assertEqual(p.read_bytes(), before[0])

    def test_rerun_source_failure_preserves_candles_and_dates(self):
        class Transport:
            fail = False
            calls = 0

            def json(self, url):
                from urllib.parse import unquote

                self.calls += 1
                if self.fail:
                    raise SourceError("429", status=429)
                crypto = crypto_response(url)
                if crypto is not None:
                    return crypto
                symbol = unquote(url.split("/chart/")[1].split("?")[0])
                p = payload(symbol)
                if symbol.endswith("=X"):
                    p["chart"]["result"][0]["meta"].update(
                        instrumentType="CURRENCY",
                        currency=next(
                            v[3].split("/")[0]
                            for v in ASSETS.values()
                            if v[1] == symbol
                        ),
                    )
                return p

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transport = Transport()
            out = root / "research/world-assets.json"
            data = root / "data"
            build_world_candles(out, data, transport)
            before = {
                p.name: p.read_bytes() for p in (out.parent / "candles").glob("*.json")
            }
            csv_before = {
                p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                for p in data.glob("*.csv")
            }
            self.assertEqual(len(before), 12)
            build_world_candles(out, data, transport)
            self.assertEqual(
                before,
                {
                    p.name: p.read_bytes()
                    for p in (out.parent / "candles").glob("*.json")
                },
            )
            self.assertEqual(
                csv_before,
                {
                    p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                    for p in data.glob("*.csv")
                },
            )
            transport.fail = True
            before_limit = transport.calls
            build_world_candles(out, data, transport)
            # Rate limits are isolated per source; Yahoo cannot suppress BTC.
            self.assertEqual(transport.calls, before_limit + 2)
            self.assertEqual(
                before,
                {
                    p.name: p.read_bytes()
                    for p in (out.parent / "candles").glob("*.json")
                },
            )
            self.assertEqual(read(out)["series"]["gold"]["status"], "stale")
            stage(out.parent, root / "artifacts", "world", data)
            overlay(root / "artifacts", root / "published", root / "retained")
            self.assertEqual(len(list((root / "retained").glob("*.csv"))), 12)
            kept = root / "retained/CMD-WTI.csv"
            rows = read_csv(kept)
            later = date.fromisoformat(rows[-1][0]) + timedelta(days=1)
            save_csv(kept, rows + [[later.isoformat(), 1, 3, 0.5, 2, None]],
                     now=datetime.fromisoformat(later.isoformat()).replace(tzinfo=timezone.utc)+timedelta(days=2))
            with self.assertRaisesRegex(ValueError, "retained"):
                overlay(root / "artifacts", root / "published", root / "retained")

    def test_snapshot_never_contains_a_bar_the_record_deferred(self):
        """A completed London FX date can still be forming in New York futures."""
        import research_candles

        class Transport:
            def json(self, url):
                from urllib.parse import unquote

                crypto = crypto_response(url)
                if crypto is not None:
                    return crypto
                symbol = unquote(url.split("/chart/")[1].split("?")[0])
                p = payload(symbol)
                meta = p["chart"]["result"][0]["meta"]
                if symbol.endswith("=X"):
                    meta.update(instrumentType="CURRENCY", exchangeTimezoneName="Europe/London",
                                currency=next(v[3].split("/")[0] for v in ASSETS.values() if v[1] == symbol))
                return p

        stamps = payload()["chart"]["result"][0]["timestamp"]
        latest = datetime.fromtimestamp(max(stamps), timezone.utc).date().isoformat()
        def session_complete(day, symbol, now=None, zone=None):
            return not (str(day)[:10] == latest and zone == "America/New_York")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out, data = root / "research/world-assets.json", root / "data"
            with patch.object(research_candles.kline, "session_complete", session_complete), \
                 patch.object(research_candles.kline, "LOG_PATH", root / "log.json"):
                build_world_candles(out, data, Transport())
            for key, asset in ASSETS.items():
                record = read_csv(data / (asset[2] + ".csv"))
                bars = json.loads((out.parent / f"candles/{key}.json").read_text())["bars"]
                dates = [r[0] for r in record]
                is_fx_day = asset[2].startswith("FX-") and (
                    key != "usdcny" or cny_market_session(date.fromisoformat(latest))
                )
                self.assertEqual(latest in dates, is_fx_day, key)
                self.assertEqual(bars, record, key)

    def test_london_finished_session_invalid_latest_and_weekend_carry(self):
        # Monday night in New York is already Tuesday in the FX source timezone.
        def packet(ticker, zone, instrument, currency):
            body = payload(ticker)
            item = body["chart"]["result"][0]
            item["meta"].update(exchangeTimezoneName=zone, instrumentType=instrument, currency=currency)
            item["timestamp"] = [int(datetime.fromisoformat(day + "T12:00:00+00:00").timestamp())
                                 for day in ("2026-11-26", "2026-11-27", "2026-11-30")]
            return body

        from unittest.mock import Mock
        def response(url):
            if "TWD%3DX" in url:
                return packet("TWD=X", "Europe/London", "CURRENCY", "TWD")
            if "EURUSD%3DX" in url:
                body = packet("EURUSD=X", "Europe/London", "CURRENCY", "USD")
                body["chart"]["result"][0]["indicators"]["quote"][0]["high"][-1] = 1
                return body
            if "CL%3DF" in url:
                return packet("CL=F", "America/New_York", "FUTURE", "USD")
            raise SourceError("fixture source unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out, data = root / "research/world-assets.json", root / "records"
            http = Mock()
            http.json.side_effect = response
            build_world_candles(out, data, http, now=datetime(2026, 12, 1, 1, tzinfo=timezone.utc))
            series = read(out)["series"]
            self.assertEqual((series["usdtwd"]["asOf"], series["usdtwd"]["status"]), ("2026-11-30", "ok"))
            self.assertEqual((series["wti"]["asOf"], series["wti"]["status"]), ("2026-11-27", "ok"))
            self.assertEqual((series["eurusd"]["asOf"], series["eurusd"]["status"]), ("2026-11-27", "stale"))
            self.assertIn("2026-11-30", series["eurusd"]["missingReason"])
            self.assertEqual(series["usdjpy"]["status"], "unavailable")
            self.assertNotIn("latest", series["usdjpy"])
            http.json.side_effect = SourceError("fixture outage")
            build_world_candles(out, data, http, now=datetime(2026, 12, 2, 1, tzinfo=timezone.utc))
            retained = read(out)["series"]["usdtwd"]
            self.assertEqual(retained["status"], "stale")
            self.assertEqual((retained["asOf"], retained["latest"]), ("2026-11-30", 13))
            self.assertEqual(read(out)["series"]["usdjpy"]["status"], "unavailable")

    def test_all_committed_candles_have_real_bounds_and_matching_records(self):
        root = Path(__file__).resolve().parents[1]
        # main retains CSV evidence, not view snapshots. Rebuild offline in a
        # temporary directory; CI additionally validates its restored live tree.
        work = self.enterContext(tempfile.TemporaryDirectory())
        data = Path(work) / "data"
        shutil.copytree(root / "data/world", data)

        class RetainedSource:
            def json(self, url):
                from urllib.parse import unquote
                if "/exchangeInfo?" in url:
                    return crypto_response(url)
                if "/klines?" in url:
                    row = read_csv(data / "CRYPTO-BTCUSDT.csv")[-1]
                    opened = int(datetime.fromisoformat(row[0]).replace(tzinfo=timezone.utc).timestamp() * 1000)
                    return [[opened, *[str(v) for v in row[1:]], opened + 86_400_000 - 1]]
                ticker = unquote(url.split("/chart/")[1].split("?")[0])
                name, _, symbol, unit = next(a for a in ASSETS.values() if a[1] == ticker)
                row = read_csv(data / (symbol + ".csv"))[-1]
                packet = payload(ticker)
                item = packet["chart"]["result"][0]
                item["meta"].update(
                    instrumentType="CURRENCY" if symbol.startswith("FX-") else "FUTURE",
                    exchangeTimezoneName="UTC", currency=unit.split("/")[0], shortName=name,
                )
                item["timestamp"] = [int(datetime.fromisoformat(row[0]).replace(
                    hour=12, tzinfo=timezone.utc).timestamp())]
                item["indicators"]["quote"] = [dict(zip(
                    ("open", "high", "low", "close", "volume"), ([v] for v in row[1:]), strict=False
                ))]
                return packet

        research = Path(work) / "research"
        build_world_candles(research / "world-assets.json", data, RetainedSource())
        self.assertEqual(
            {p.name: p.read_bytes() for p in data.glob("*.csv")},
            {p.name: p.read_bytes() for p in (root / "data/world").glob("*.csv")},
        )
        if os.environ.get("RESEARCH_REPORT_DIR"):
            research = Path(os.environ["RESEARCH_REPORT_DIR"])
        index = read(research / "world-assets.json")
        for key, (_, ticker, symbol, unit) in ASSETS.items():
            a = index["series"][key]
            self.assertEqual(a["providerSymbol"], ticker)
            body = (research / a["candlePath"]).read_bytes()
            self.assertEqual(hashlib.sha256(body).hexdigest(), a["candleSha256"])
            rows = json.loads(body)["bars"]
            self.assertGreater(len(rows), 1000)
            archived = read_csv(root / "data/world" / (symbol + ".csv"))
            if key == "usdcny" and "stagnantDates" in a:
                # Source marks alter only the derived view, never the recorded CSV.
                self.assertEqual(rows, [r for r in archived if r[0] not in a["stagnantDates"]
                                        and cny_market_session(date.fromisoformat(r[0]))])
            else:
                self.assertEqual(rows, archived)
            for _, o, h, l, c, _ in rows:
                self.assertGreaterEqual(h, max(o, c, l))
                self.assertLessEqual(l, min(o, c, h))
            self.assertNotIn("history", a)
            self.assertEqual(a["unit"], unit)


if __name__ == "__main__":
    unittest.main()


class TaiwanReferenceQuoteTests(unittest.TestCase):
    def test_current_taipei_print_separate_from_completed_candle(self):
        now = datetime.fromisoformat("2026-12-15T13:40:00+08:00")
        traded = int(datetime.fromisoformat("2026-12-15T13:29:00+08:00").timestamp())
        info = {"regularMarketTime": traded, "regularMarketPrice": 31.21}
        self.assertEqual(research_candles.taiwan_fx_reference(info, now, "2026-12-14"), {
            "observedAt": "2026-12-15T13:29:00+08:00", "asOf": "2026-12-15", "price": 31.21})
        self.assertIsNone(research_candles.taiwan_fx_reference(info, now, "2026-12-15"))
        self.assertIsNone(research_candles.taiwan_fx_reference(info, now - timedelta(hours=1), "2026-12-14"))
        self.assertIsNone(research_candles.taiwan_fx_reference(info, now + timedelta(days=1), "2026-12-14"))
