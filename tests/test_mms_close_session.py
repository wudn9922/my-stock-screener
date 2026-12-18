"""Exercise date conversion at the provider boundary; never mix post trades into regular bars."""
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from alpaca_bars import trading_day
from scripts.build_market_extras import extended_quote


class MMSMarketSessionTests(unittest.TestCase):
    def test_equal_prices_do_not_collapse_two_distinct_new_york_stamps(self):
        # Synthetic post payload matching the user report; no network/Alpaca access.
        payload = {"data": {"lastUpdateInfo": ["Data last updated Dec 15, 2026 07:30 PM ET."],
                            "tradeDetailTable": {"rows": [{"time": "19:30:00", "price": "$62.34"}]}}}
        now = datetime(2026, 12, 16, 0, 31, tzinfo=timezone.utc)
        post = extended_quote(payload, "MMS", "post", now)
        self.assertEqual(post["price"], 62.34)
        self.assertEqual(post["asOf"], "2026-12-16T00:30:00+00:00")
        self.assertEqual(extended_quote(payload, "MMS", "pre", now)["status"], "unavailable")
        close = "2026-12-15T21:00:00Z"
        self.assertEqual(trading_day(close).isoformat(), "2026-12-15")
        self.assertEqual(trading_day(post["asOf"]), trading_day(close))
        taipei = ZoneInfo("Asia/Taipei")
        self.assertEqual(datetime.fromisoformat(close.replace("Z", "+00:00")).astimezone(taipei)
                         .strftime("%m/%d %H:%M"), "12/16 05:00")
