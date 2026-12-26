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


def weekday_session(day):
    return day.weekday() < 5


# The CFETS interbank RMB FX market closes weekends and Chinese statutory
# holidays (not TARGET holidays or weekend makeup workdays):
# https://www.chinamoney.com.cn/english/prdfsmrfs/
# Published holiday blocks: State Council notices 2025 No. 7 / 2026 No. 10.
# https://www.beijing.gov.cn/cs/gncs/zcwj/202603/t20260327_4568275.html
# https://chinajob.mohrss.gov.cn/c/2026-11-09/635850.shtml
_CNY_CLOSED = {
    2026: ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)),
    2027: ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)),
}


def cny_market_session(day):
    mmdd = day.month * 100 + day.day
    return weekday_session(day) and not any(a <= mmdd <= b for a, b in _CNY_CLOSED.get(day.year, ()))


def world_expected_date(now, publish_hours=PUBLISH_HOURS, is_session=weekday_session):
    """Completed UTC session labels, with the supplied source's publication grace."""
    day = (now.astimezone(timezone.utc) - timedelta(hours=publish_hours)).date() - timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day.isoformat()


def world_next_session(day, is_session=weekday_session):
    """Next expected session label (not evidence a candle exists)."""
    day += timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def world_next_due(asof, sessions=1, is_session=weekday_session):
    """When the given number of newer candles is due under the monitor policy."""
    day = date.fromisoformat(asof)
    for _ in range(sessions):
        day = world_next_session(day, is_session)
    return datetime.combine(day + timedelta(days=1), time(PUBLISH_HOURS), tzinfo=timezone.utc)


def cny_stagnation_note(day):
    return f"美元／人民幣市場日 K 疑似停滯（截至 {day}），沿用最後有效報價。"


def world_pending_close_note(day):
    return f"來源尚未提供 {day} 收盤價。"
