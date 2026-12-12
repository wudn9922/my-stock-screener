"""Shared public research monitor policy. No pandas dependency in the watchdog."""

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
