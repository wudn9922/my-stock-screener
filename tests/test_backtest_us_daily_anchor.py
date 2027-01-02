"""Synthetic snapshots only: verify the real offline replay never sees the future."""
import gzip
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from breakout_alert.volume_forecast import STEP, market_open
from scripts import backtest_us_daily_anchor as replay


def example_calendar():
    first = date(2026, 10, 1)
    days = [
        (first + timedelta(days=i)).isoformat()
        for i in range(35) if (first + timedelta(days=i)).weekday() < 5
    ]
    sessions = {
        key: {"open": market_open("US", key), "close": market_open("US", key) + 78 * STEP, "earlyClose": False}
        for key in days
    }
    return {"sessions": sessions, "validFrom": days[0], "validTo": days[-1]}


def native_response(interval, rows):
    columns = list(zip(*rows, strict=True))
    return {"chart": {"result": [{
        "meta": {"symbol": "AAPL", "currency": "USD", "exchangeTimezoneName": "America/New_York",
                 "dataGranularity": interval, "instrumentType": "EQUITY"},
        "timestamp": columns[0],
        "indicators": {"quote": [dict(zip(("open", "high", "low", "close", "volume"), columns[1:], strict=True))]},
    }]}}


class BacktestUsDailyAnchorTest(TestCase):
    def test_cli_and_no_lookahead(self):
        calendar = example_calendar()
        dates = sorted(calendar["sessions"])
        target = dates[21]
        intraday = []
        daily = []
        for day, session in calendar["sessions"].items():
            for slot in range(78):
                # Same-day after 15:30 and next-day volume cannot leak into forecasts.
                volume = 10_000 if day > target or (day == target and slot >= 72) else 100
                intraday.append((session["open"] + STEP * slot, 1, 1, 1, 1, volume))
            daily.append((session["open"], 1, 1, 1, 1, 15_600 if day < target else 999_000))
        observed = calendar["sessions"][dates[-1]]["close"] + 86400
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            # Exercise both JSON and compressed snapshot formats.
            (folder / "AAPL.5m.json").write_text(json.dumps(native_response("5m", intraday)), encoding="utf-8")
            with gzip.open(folder / "AAPL.1d.json.gz", "wt", encoding="utf-8") as out:
                json.dump(native_response("1d", daily), out)
            actual = replay.forecast_volume

            def audit(**kwargs):
                self.assertTrue(all(t + STEP <= kwargs["now"] for t, _ in kwargs["bars"]))
                self.assertTrue(all(day < kwargs["day"] for day in kwargs.get("daily_totals", {})))
                return actual(**kwargs)

            with patch.object(replay, "forecast_volume", side_effect=audit) as probe, \
                    patch.object(replay, "trading_calendar", return_value=calendar), \
                    patch.object(replay, "STOCKS", ("AAPL",)), patch.object(replay, "ETFS", ()), \
                    patch.object(replay, "INDICES", ()), patch.object(replay, "CONTROLS", ()), \
                    patch("sys.argv", ["replay", temp, "--start", target, "--end", target,
                                       "--retrieved-at", datetime.fromtimestamp(observed, UTC).isoformat()]), \
                    patch("builtins.print") as output:
                replay.main()
                self.assertEqual(probe.call_count, 6)
            report = json.loads(output.call_args.args[0])
            for clock in replay.TIMES:
                row = report["groups"]["stocks"]["times"][clock]
                self.assertEqual(row["pairs"], 1)
                self.assertEqual(row["dailyAnchorApplied"], 1)
                # Intraday bars predict 7,800; calibrated 15,600; target is solely an
                # ex-post score, not a reference input or an inferred earlier volume.
                self.assertAlmostEqual(row["beforeMedianAbsPctError"], (1 - 7800 / 999000) * 100)
                self.assertAlmostEqual(row["afterMedianAbsPctError"], (1 - 15600 / 999000) * 100)

    def test_daily_same_day_requires_final_matching_print_and_correct_utc_date(self):
        calendar = example_calendar()
        day = max(calendar["sessions"])
        session = calendar["sessions"][day]
        midnight = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())
        row = (midnight, 1, 1, 1, 1, 15_600)
        meta = {"regularMarketTime": session["close"], "regularMarketPrice": 1, "regularMarketVolume": 15_600}
        after = session["close"] + 60
        self.assertEqual(replay.daily_targets([row], meta, calendar, after), {day: 15600})
        self.assertEqual(replay.daily_targets([row], meta, calendar, session["close"] - 60), {})
        self.assertEqual(replay.daily_targets([row], {**meta, "regularMarketVolume": 15599}, calendar, after), {})
        self.assertEqual(replay.daily_targets([row], {**meta, "regularMarketPrice": 0.99}, calendar, after), {})
        self.assertEqual(replay.daily_targets([row], {**meta, "postMarketTime": session["close"]}, calendar, after), {})
        self.assertEqual(replay.daily_targets([row, row], meta, calendar, after), {})
