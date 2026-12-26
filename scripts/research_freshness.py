"""Shared public research monitor policy. No pandas dependency in the watchdog."""

from datetime import date, datetime, time, timedelta, timezone

WORLD_PATH = "research/world-assets.json"
RADAR_PATH = "research/sec-radar.json"
ASSET_NAMES = {
    "wti": "WTI 原油", "brent": "Brent 原油", "gas": "天然氣",
    "gold": "黃金", "silver": "白銀", "copper": "銅",
    "usdtwd": "USD/TWD", "usdjpy": "USD/JPY", "eurusd": "EUR/USD",
    "usdcny": "USD/CNY", "usdkrw": "USD/KRW", "btcusdt": "BTC/USDT",
}
# Allow the next collection after the completed UTC day. An explicit
# producer failure overrides this grace, even when the previous date is recent.
PUBLISH_HOURS = 8
ASSET_LAG = 1
RADAR_LAG = 2  # filing dates can predate the most recent successful collection


def world_expected_date(now, publish_hours=PUBLISH_HOURS):
    """UTC 24/5 session labels: Mon–Fri, close at the next midnight, then grace."""
    day = (now.astimezone(timezone.utc) - timedelta(hours=publish_hours)).date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day.isoformat()


def world_next_due(asof):
    """When a newer weekday candle first becomes due under the same policy."""
    day = date.fromisoformat(asof) + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day + timedelta(days=1), time(PUBLISH_HOURS), tzinfo=timezone.utc)


def world_pending_close_note(day):
    return f"來源尚未提供 {day} 收盤價。"
