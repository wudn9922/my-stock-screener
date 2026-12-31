"""Exercise Atlas drawing extraction, persisted confirmation, and both delivery paths."""
import unittest
from datetime import date, datetime
from unittest.mock import patch

from breakout_alert import drawing_alerts as da
from breakout_alert.trend_levels import project_trend
from test_drawing_alerts import FakeNotifier, FakeStore, decision, horizontal, quote


def dt(value):
    return datetime.fromisoformat(value)


def stamp(value):
    return dt(value).timestamp()


def drawing(kind, t0, p0, t1, p1, tf="1D", span=1):
    return {
        **horizontal(kind, p0, timeframe=tf),
        "type": kind,
        "points": [
            {"price": p0, "time": stamp(t0), "logical": 24, "timeframe": tf},
            {"price": p1, "time": stamp(t1), "logical": 24 + span, "timeframe": tf},
        ],
    }


class RecordingNotifier(FakeNotifier):
    def __init__(self):
        super().__init__()
        self.pushes = []

    def push_drawing_alert(self, **payload):
        self.pushes.append(payload)


class DrawingProjectionTest(unittest.TestCase):
    fri = "2026-11-27T01:00:00+00:00"
    mon = "2026-11-30T01:00:00+00:00"
    tue = "2026-12-01T01:00:00+00:00"
    wed = "2026-12-02T01:00:00+00:00"
    thu = "2026-12-03T01:00:00+00:00"

    def setUp(self):
        self.notifier = RecordingNotifier()
        self.store = FakeStore()

    def step(self, d, price, when, valid_stamp=True):
        now = dt(when)
        q = quote(price)
        q.quoted_at = when if valid_stamp else None
        wl = da.build_watchlist([{"ticker": "2330.TW", "drawings": [d]}], now.timestamp())
        return da.DrawingAlertEngine(self.store, self.notifier).process(
            watchlist=wl, quotes={"2330.TW": q},
            due_decisions={"TW": decision(now.date().isoformat())}, now=now,
        )

    def test_box_top_and_bottom_deliver_correct_levels_and_chart(self):
        d = drawing("rectangle", self.fri, 100, self.mon, 110)
        for price, when in [(105, self.mon), (112, "2026-11-30T01:05:00+00:00"),
                            (113, "2026-11-30T01:10:00+00:00"),
                            (105, self.tue), (105, "2026-12-01T01:02:00+00:00"),
                            (99, "2026-12-01T01:05:00+00:00"),
                            (98, "2026-12-01T01:10:00+00:00")]:
            self.step(d, price, when)
        alerts = [(p["label"], p["level"], p["direction"]) for p in self.notifier.pushes]
        self.assertIn(("箱頂", 110, da.DIRECTION_UP), alerts)
        self.assertIn(("箱底", 100, da.DIRECTION_DOWN), alerts)
        self.assertTrue(any("向上突破 箱頂" in m and "2330.TW" in m for m in self.notifier.messages))

    def us_step(self, d, price, when, steps):
        now = dt(when)
        q = quote(price)
        q.quoted_at = when
        wl = da.build_watchlist([{"ticker": "KO", "drawings": [{**d, "symbol": "KO"}]}], now.timestamp())
        return da.DrawingAlertEngine(self.store, self.notifier, dividend_steps=steps).process(
            watchlist=wl, quotes={"KO": q},
            due_decisions={"US": decision(now.date().isoformat())}, now=now,
        )

    us_days = [f"2026-{day}T14:30:00+00:00" for day in ("11-27", "11-30", "12-01", "12-02", "12-03")]

    def test_us_trend_alert_uses_the_dividend_restored_line_shown_on_the_chart(self):
        fri, mon, tue, wed, thu = self.us_days
        d = drawing("trend", fri, 100, mon, 100)
        calls = []

        def steps(tickers, first_day):
            calls.append((tickers, first_day))
            return {"KO": [(date(2026, 11, 30), 0.9)]}

        bars = tuple(stamp(t) for t in self.us_days)
        with patch("breakout_alert.trend_levels.market_bars", return_value=(bars, {})):
            # Restored corners are 90 and 100, so the shown line keeps rising: 110 on Tuesday, 120 on Wednesday.
            self.assertEqual(self.us_step(d, 105, tue, steps)["baseline"], 1)
            self.us_step(d, 115, wed, steps)
            self.assertEqual(self.notifier.pushes, [])
            self.us_step(d, 122, "2026-12-02T14:35:00+00:00", steps)
            self.us_step(d, 122, "2026-12-02T14:40:00+00:00", steps)
        self.assertEqual(calls[0], (["KO"], date(2026, 11, 27)))
        self.assertEqual([(p["label"], round(p["level"], 6)) for p in self.notifier.pushes], [("趨勢線", 120)])

    def test_us_box_edges_follow_their_restored_corners(self):
        d = drawing("rectangle", self.us_days[0], 110, self.us_days[1], 100)
        steps = lambda tickers, first_day: {"KO": [(date(2026, 11, 30), 0.95)]}
        for price, minute in ((102, "30"), (106, "35"), (106, "40")):
            self.us_step(d, price, f"2026-12-01T14:{minute}:00+00:00", steps)
        self.assertEqual([(p["label"], round(p["level"], 6)) for p in self.notifier.pushes], [("箱頂", 104.5)])

    def test_switching_to_restored_levels_is_not_a_crossing_but_an_ex_date_keeps_the_side(self):
        d = drawing("rectangle", self.us_days[0], 110, self.us_days[1], 100)
        self.us_step(d, 106, "2026-12-01T14:30:00+00:00", None)
        ex = [(date(2026, 11, 30), 0.95)]
        self.assertEqual(self.us_step(d, 106, "2026-12-01T14:35:00+00:00", lambda *_: {"KO": ex})["baseline"], 1)
        later = [*ex, (date(2026, 12, 2), 0.99)]
        summary = self.us_step(d, 90, "2026-12-02T14:30:00+00:00", lambda *_: {"KO": later})
        self.assertEqual((summary.get("baseline", 0), summary["pending"]), (0, 2))

    def test_unreadable_dividends_skip_shapes_but_not_price_levels(self):
        def broken(*_args):
            raise RuntimeError("down")

        d = drawing("rectangle", self.us_days[0], 110, self.us_days[1], 100)
        self.assertEqual(self.us_step(d, 105, self.us_days[2], broken), {"skipped": 2})
        level = {**horizontal("h", 100), "points": d["points"][:1]}
        self.assertEqual(self.us_step(level, 105, self.us_days[2], broken)["baseline"], 1)

    def test_dynamic_levels_confirm_across_a_friday_monday_bar_gap(self):
        bars = tuple(stamp(t) for t in (self.fri, self.mon, self.tue, self.wed, self.thu))
        d = drawing("trend", self.fri, 100, self.mon, 110)
        with patch("breakout_alert.trend_levels.market_bars", return_value=(bars, {})):
            self.assertEqual(self.step(d, 108, self.mon)["baseline"], 1)
            self.assertEqual(self.step(d, 122, self.tue)["pending"], 1)
            self.assertEqual(self.step(d, 122, "2026-12-01T01:02:00+00:00", False)["skipped"], 1)
            self.assertEqual(self.step(d, 122, "2026-12-01T01:05:00+00:00")["pending"], 1)
            self.assertEqual(self.step(d, 123, "2026-12-01T01:10:00+00:00")["alert_sent"], 1)
            d["points"][0]["price"] = 102
            self.assertEqual(self.step(d, 142, self.thu)["baseline"], 1)
        self.assertEqual(len(self.notifier.pushes), 1)
        self.assertEqual(self.notifier.pushes[0]["level"], 120)
        self.assertEqual(self.notifier.pushes[0]["direction"], da.DIRECTION_UP)

    def test_intra_session_bucket_movement_is_not_an_edit(self):
        opens = [stamp(f"2026-11-30T01:{m:02}:00+00:00") for m in (0, 5, 10, 15, 20, 25)]
        d = drawing("trend", self.mon, 110, "2026-11-30T01:05:00+00:00", 105, "5m")
        closes = {dt(self.mon).date(): stamp("2026-11-30T01:27:00+00:00")}
        with patch("breakout_alert.trend_levels.market_bars", return_value=(opens, closes)):
            self.assertEqual(self.step(d, 106, "2026-11-30T01:05:00+00:00")["baseline"], 1)
            self.assertEqual(self.step(d, 96, "2026-11-30T01:10:00+00:00")["pending"], 1)
            self.assertEqual(self.step(d, 91, "2026-11-30T01:15:00+00:00")["alert_sent"], 1)
            self.assertEqual(self.step(d, 88, "2026-11-30T01:28:00+00:00")["skipped"], 1)
        self.assertEqual(self.notifier.pushes[0]["level"], 95)
        self.assertEqual(self.notifier.pushes[0]["direction"], da.DIRECTION_DOWN)

    def test_us_postmarket_keeps_local_daily_bar_for_both_anchor_conventions(self):
        for opening in ("T00:00:00+00:00", "T14:30:00+00:00"):
            with self.subTest(opening=opening):
                # Nov 26 was Thanksgiving. Next actual session after Fri 27 is Mon 30.
                days = ("2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01")
                bars = tuple(stamp(day + opening) for day in days)
                geometry = (bars[0], 100, bars[1], 110, 1)
                with patch("breakout_alert.trend_levels.market_bars", return_value=(bars, {})):
                    for when in ("2026-11-30T23:59:00+00:00", "2026-12-01T00:00:00+00:00",
                                 "2026-12-01T00:30:00+00:00"):
                        self.assertEqual(project_trend(geometry, "US", "1D", when), 130)
                    self.assertEqual(project_trend(geometry, "US", "1D", "2026-12-01T15:00:00+00:00"), 140)

    def test_us_month_end_does_not_send_false_postmarket_breakdown(self):
        d = drawing("trend", "2026-09-01T00:00:00+00:00", 100,
                    "2026-10-01T00:00:00+00:00", 110, "1M")
        d["symbol"] = "AAPL"
        wl = da.build_watchlist([{"ticker": "AAPL", "drawings": [d]}])

        def step_us(when, session_date, session_type):
            q = quote(125)
            q.quoted_at = when
            session = decision(session_date)
            session.session_type = session_type
            return da.DrawingAlertEngine(self.store, self.notifier).process(
                watchlist=wl, quotes={"AAPL": q}, due_decisions={"US": session}, now=dt(when))

        # All three quotes are Monday, Nov 30, New York. The November line is still 120.
        self.assertEqual(step_us("2026-11-30T23:30:00+00:00", "2026-11-30", "after_hours")["baseline"], 1)
        for when in ("2026-12-01T00:00:00+00:00", "2026-12-01T00:30:00+00:00"):
            self.assertEqual(step_us(when, "2026-11-30", "after_hours")["unchanged"], 1)
        self.assertFalse(self.notifier.pushes)
        # The threshold changes to 130 in the actual December session. Confirm exactly once.
        self.assertEqual(step_us("2026-12-01T14:30:00+00:00", "2026-12-01", "regular")["pending"], 1)
        self.assertEqual(step_us("2026-12-01T15:00:00+00:00", "2026-12-01", "regular")["alert_sent"], 1)
        self.assertEqual([(p["level"], p["direction"]) for p in self.notifier.pushes],
                         [(130, da.DIRECTION_DOWN)])

    def test_week_month_and_unknown_chart_grid(self):
        for tf, start, end, current in [
            ("1W", "2026-11-16", "2026-11-23", "2026-11-30"),
            ("1M", "2026-10-01", "2026-11-01", "2026-12-01"),
        ]:
            geometry = (stamp(start + "T00:00:00+00:00"), 100,
                        stamp(end + "T00:00:00+00:00"), 110, 1)
            at = current + "T17:23:00+00:00"
            self.assertEqual(project_trend(geometry, "US", tf, at), 120)
            self.assertIsNone(project_trend((*geometry[:-1], 2), "US", tf, at))
        self.assertIsNone(project_trend(geometry, "US", tf, "not-a-quote"))
