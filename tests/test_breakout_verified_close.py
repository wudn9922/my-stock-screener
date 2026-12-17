from datetime import datetime
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from breakout_alert.market_clock import get_tw_market_decision, get_us_market_decision
from breakout_alert.price_provider import (
    PriceProvider, PriceQuote, parse_twse_timestamp, TWSE_CLOSE_URL, TPEX_CLOSE_URL, TWSE_MIS_URL,
)


def instant(text):
    return datetime.fromisoformat(text)


def response(values):
    reply = Mock()
    reply.json.return_value = values
    return reply


class VerifiedCloseTests(TestCase):
    def setUp(self):
        self.provider = PriceProvider()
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
        late = get_tw_market_decision(instant("2026-12-17T09:45:23+00:00"))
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
