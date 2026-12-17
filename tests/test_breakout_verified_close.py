from datetime import datetime
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breakout_alert.market_clock import get_tw_market_decision, get_us_market_decision
from breakout_alert.price_provider import (
    PriceProvider, PriceQuote, parse_twse_timestamp, valid_monitor_trade,
    TWSE_CLOSE_URL, TPEX_CLOSE_URL, TWSE_MIS_URL,
)


def instant(text):
    return datetime.fromisoformat(text)


def response(values):
    reply = Mock()
    reply.json.return_value = values
    return reply


class VerifiedCloseTests(TestCase):
    def setUp(self):
        self.now = instant("2026-12-17T05:35:23+00:00")
        self.provider = PriceProvider(clock=lambda: self.now)
        self.provider.http = Mock()
        self.provider._twse_session_primed = True

    def test_mis_prioritizes_a_current_requested_trade_and_rejects_malformed_stamp(self):
        now = instant("2026-12-17T05:15:00+00:00")
        self.provider.http.get.return_value = response({"msgArray": [
            {"c": "2330", "ex": "tse", "d": "20261217", "t": "13:14:50", "z": "998"},
            {"c": "6488", "ex": "otc", "d": "20261216", "t": "13:30:00", "z": "801"},
            {"c": "2337", "ex": "tse", "z": "150"},
            {"c": "1101", "ex": "tse", "d": "20261217", "t": "13:16:00", "z": "50"},
            {"c": "2882", "ex": "tse", "d": "20261217", "t": "13:14:55", "z": "-"},
            {"c": "2454", "ex": "tse", "d": "20261217", "t": "13:14:55", "z": "1260"},
        ]})
        quotes = self.provider.get_twse_mis_quotes(
            ["2330.TW", "6488.TWO", "2337.TW", "1101.TW", "2882.TW"], now=now)
        self.assertEqual(set(quotes), {"2330.TW"})
        self.assertEqual(quotes["2330.TW"].quoted_at, "2026-12-17T05:14:50+00:00")
        self.assertEqual(quotes["2330.TW"].source, "twse_mis")
        self.assertIsNone(parse_twse_timestamp({"d": "20261217", "t": "not-a-clock"}))
        self.assertEqual(self.provider.http.get.call_args.args[0], TWSE_MIS_URL)

    def test_tw_late_official_close_requires_exact_exchange_session(self):
        self.now = instant("2026-12-17T09:45:23+00:00")
        late = get_tw_market_decision(self.now)
        self.assertTrue(late.should_run)
        self.assertEqual(late.regular_close_at, "2026-12-17T13:30:00+08:00")
        rows = {
            TWSE_CLOSE_URL: response([
                {"Code": "2330", "Date": "20261217", "ClosingPrice": "1001", "TradeVolume": "1002000"},
                {"Code": "1101", "Date": "20261216", "ClosingPrice": "35", "TradeVolume": "3000"},
            ]),
            TPEX_CLOSE_URL: response([
                {"SecuritiesCompanyCode": "6488", "Date": "115/12/17", "Close": "702", "TradingShares": "1000"},
                {"SecuritiesCompanyCode": "3105", "Date": "115/12/17", "Close": "28", "TradingShares": "0"},
            ]),
            TWSE_MIS_URL: response({"msgArray": []}),
        }
        self.provider.http.get.side_effect = lambda url, **kw: rows[url]
        quotes = self.provider.get_completed_close_quotes(["2330.TW","1101.TW","6488.TWO","3105.TWO"], "TW", late)
        self.assertEqual({symbol: q.price for symbol,q in quotes.items()}, {"2330.TW":1001, "6488.TWO":702})
        self.assertTrue(all(q.quoted_at == "2026-12-17T05:30:00+00:00" for q in quotes.values()))
        self.assertFalse(get_tw_market_decision(instant("2026-12-17T05:32:23+00:00")).should_run)
        self.assertFalse(get_tw_market_decision(instant("2026-12-19T05:35:23+00:00")).should_run)

    def test_first_tw_close_slot_accepts_auction_not_1325_and_not_prior_day(self):
        decision = get_tw_market_decision(instant("2026-12-17T05:35:23+00:00"))
        self.provider.http.get.side_effect = lambda url, **kw: response(
            [] if url != TWSE_MIS_URL else {"msgArray":[
                {"c":"2330","ex":"tse","d":"20261217","t":"13:30:00","z":"1007"},
                {"c":"2454","ex":"tse","d":"20261217","t":"13:25:00","z":"1700"},
            ]})
        quotes = self.provider.get_completed_close_quotes(["2330.TW","2454.TW"],"TW",decision)
        self.assertEqual(set(quotes), {"2330.TW"})
        self.assertEqual(quotes["2330.TW"].source, "twse_mis_closing_print")

    def test_us_close_uses_xnys_short_session_and_today_regular_daily_bar(self):
        early = get_us_market_decision(instant("2026-11-27T18:15:00+00:00"))
        self.assertEqual(early.regular_close_at, "2026-11-27T13:00:00-05:00")
        rows = pd.DataFrame({"Close":[63.1,65.08],"Volume":[5000,4000]}, index=pd.to_datetime(["2026-11-25", "2026-11-27"]))
        late = get_us_market_decision(instant("2026-11-27T22:15:00+00:00"))
        self.assertFalse(late.should_run)
        with patch("breakout_alert.price_provider.yf.download", return_value=rows) as fetch:
            q = self.provider.get_completed_close_quotes(["MMS"],"US",early)
            self.assertEqual(q["MMS"].quoted_at, "2026-11-27T18:00:00+00:00")
            self.assertEqual(q["MMS"].price, 65.08)
            self.assertEqual(fetch.call_args.kwargs["interval"], "1d")
            self.assertFalse(fetch.call_args.kwargs["prepost"])
            fetch.return_value = rows.iloc[:1]
            self.assertEqual(self.provider.get_completed_close_quotes(["MMS"],"US",early), {})

    def test_reject_previous_day_or_fetch_time_only_in_normal_monitor(self):
        self.now = instant("2026-12-17T05:15:06+00:00")
        session = get_tw_market_decision(instant("2026-12-17T05:15:00+00:00"))
        codes = ["2330.TW", "2308.TW", "2317.TW", "2454.TW"]
        timed = [
            ("twse_mis", "2026-12-17T05:14:50+00:00"),
            ("yahoo_fast_info", "2026-12-17T05:15:00+00:00"),
            ("yahoo_1m", "2026-12-16T05:30:00+00:00"),
            ("yahoo_1m", "2026-12-17T04:49:00+00:00"),
        ]
        self.provider.get_market_quotes = Mock(return_value={
            code:PriceQuote(code,"TW",200,source,stamp)
            for code,(source,stamp) in zip(codes,timed,strict=True)
        })
        result = self.provider.get_due_quotes([{"ticker":code,"market":"TW"} for code in codes], {"TW":session})
        self.assertEqual(set(result), {"2330.TW"})


    def test_mis_trade_between_decision_and_receipt_drives_monitor(self):
        decision_time = instant("2026-12-17T02:15:00+00:00")
        self.now = decision_time
        session = get_tw_market_decision(decision_time)
        reply = Mock()

        def payload():
            self.now = instant("2026-12-17T02:15:06+00:00")
            return {"msgArray": [
                {"c": "2330", "ex": "tse", "d": "20261217", "t": "10:15:04", "z": "998"},
                {"c": "1101", "ex": "tse", "d": "20261217", "t": "10:15:07", "z": "50"},
                {"c": "6488", "ex": "otc", "d": "20261216", "t": "13:29:59", "z": "801"},
            ]}

        reply.json.side_effect = payload
        self.provider.http.get.return_value = reply
        self.provider.get_yahoo_minute_quotes = Mock(return_value={})
        self.provider.get_fast_info_quote = Mock(return_value=None)
        configs = [{"ticker": code, "market": "TW"} for code in ("2330.TW", "1101.TW", "6488.TWO")]
        with patch("breakout_alert.price_provider.fill_missing_names", side_effect=lambda http, quotes: quotes):
            quotes = self.provider.get_due_quotes(configs, {"TW": session})
        self.assertEqual(set(quotes), {"2330.TW"})
        self.assertEqual(quotes["2330.TW"].quoted_at, "2026-12-17T02:15:04+00:00")
        self.assertEqual(quotes["2330.TW"].source, "twse_mis")
        self.provider.get_yahoo_minute_quotes.assert_called_once_with(["1101.TW", "6488.TWO"], "TW", "regular")

    def test_tw_yahoo_delayed_bucket_bound_and_regular_hours(self):
        session = get_tw_market_decision(instant("2026-12-17T02:15:00+00:00"))
        self.now = instant("2026-12-17T02:15:35+00:00")
        stamps = {
            "2330.TW":"2026-12-17T01:55:00+00:00",  # 20m35s: within one labelled minute
            "2308.TW":"2026-12-17T01:54:34+00:00",  # 21m01s: outside the hard cap
            "2454.TW":"2026-12-17T02:15:36+00:00",
            "6488.TWO":"2026-12-16T02:15:35+00:00",
        }
        self.provider.get_market_quotes = Mock(return_value={
            symbol:PriceQuote(symbol,"TW",200,"yahoo_1m",stamp) for symbol,stamp in stamps.items()
        })
        quotes = self.provider.get_due_quotes([{"ticker":s,"market":"TW"} for s in stamps], {"TW":session})
        self.assertEqual(set(quotes), {"2330.TW"})
        # A small delayed-TW allowance doesn't expand US or MIS tolerance.
        us = PriceQuote("MMS","US",65,"yahoo_1m",stamps["2330.TW"])
        mis = PriceQuote("2330.TW","TW",200,"twse_mis",stamps["2330.TW"])
        self.assertFalse(valid_monitor_trade(us,self.now,"2026-12-17"))
        self.assertFalse(valid_monitor_trade(mis,self.now,"2026-12-17"))
        stamps = {"2330.TW":"2026-12-17T00:59:59+00:00"}
        self.provider.get_market_quotes.return_value = {
            "2330.TW": PriceQuote("2330.TW","TW",200,"twse_mis",stamps["2330.TW"])
        }
        self.now = instant("2026-12-17T01:00:04+00:00")
        configs = [{"ticker":"2330.TW","market":"TW"}]
        self.assertEqual(self.provider.get_due_quotes(configs, {"TW":get_tw_market_decision(self.now)}), {})
        self.provider.get_market_quotes.reset_mock()
        closed = get_tw_market_decision(instant("2026-12-19T02:15:00+00:00"))
        self.assertEqual(self.provider.get_due_quotes(configs, {"TW":closed}), {})
        self.provider.get_market_quotes.assert_not_called()

    def test_yahoo_preserves_provider_time_marks_delay_and_never_fakes_timestamp(self):
        prices = pd.DataFrame({"Close":[949], "Volume":[1000]},
                              index=pd.DatetimeIndex(["2026-12-17T01:55:00+00:00"]))
        with patch("breakout_alert.price_provider.yf.download", return_value=prices) as fetch:
            q = self.provider.get_yahoo_minute_quotes(["2330.TW"], "TW", "regular")
            self.assertEqual(q["2330.TW"].quoted_at, "2026-12-17T01:55:00+00:00")
            self.assertEqual(q["2330.TW"].metadata["provider_delay_minutes"], 20)
            prices.index = prices.index.tz_localize(None)
            fetch.return_value = prices
            self.assertEqual(self.provider.get_yahoo_minute_quotes(["2330.TW"], "TW", "regular"), {})
