"""
突破提醒的量能文字：與網站個股頁相同的「估量較昨／20日同期」。

- 演算法與常數逐項對應 supabase/functions/_shared/volumeEstimator.ts 與 marketSpecialDayCalendar.ts。
  tests/fixtures/volume-forecast/parity.json 由 TS 實作產生，兩邊測試共用；改其中一邊必須同時改另一邊。
- 只在真的要發提醒時才為該檔多抓一次 5 分 K；逾時或任何錯誤都回傳 None，不影響提醒是否發送。
- 美股：Yahoo 正式盤 5 分 K，與網站同來源、同條件。
- 台股：網站估量只用富果整股資料，授權僅限本人，監控不使用；
  收件人確認是本人時，由 user-settings/ownerVolume.ts 另外換上。Yahoo 台股 5 分 K 固定缺收盤集合競價
  （13:25 為空值），開盤集合競價（09:00）也時有時無，因此不能估全日量，也不能與昨日總量比較；
  09:05～13:25 的盤中各格完整，只用同一來源的相同時段算 20 日同期，並在文字註明範圍。
- 美股 ETF 與四大指數（標普、那斯達克、道瓊、那斯達克 100）同樣估量；費城半導體沒有成交量，以 SOXX 估並註明。
- 其他指數，以及美股讀不到估量時，沿用並標明昨日同時段量。
"""
import math
import re
import struct
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import median
from urllib.parse import quote
from zoneinfo import ZoneInfo

STEP = 300
WINDOW = 20
MIN_DAYS = 15
MAX_REF_DISTANCE = 5
MIN_PROGRESS = 1e-4
EARLY_PROGRESS = 0.08
# 與 TS 的 ESTIMATOR_CONFIG_BY_MARKET、STANDARD_SLOTS、MarketProfile 相同；min_median 單位為股。
CONFIG = {
    "TW": {"timezone": ZoneInfo("Asia/Taipei"), "calendar": "XTAI", "open": 540, "slots": 54,
           "gamma": 0.7, "eta": 0.25, "early_before": "09:15", "min_median": 100_000,
           "min_active": 0.50, "enforce_active": True},
    "US": {"timezone": ZoneInfo("America/New_York"), "calendar": "XNYS", "open": 570, "slots": 78,
           "gamma": 0.5, "eta": 0.25, "early_before": "09:45", "min_median": 0,
           "min_active": 0.70, "enforce_active": False},
}
ANNOUNCED_DATES = {"US": {"2026-12-11": "US_RUSSELL_RECONSTITUTION"}}
# 與 TS 的 US_VOLUME_INDICES、INDEX_VOLUME_PROXIES 相同。指數 5 分量加總少於公布的全日量，只能比較、不能當全日量。
US_INDICES = ("^GSPC", "^IXIC", "^DJI", "^NDX")
INDEX_PROXIES = {"^SOX": "SOXX"}
SUPPORTED = {"TW": re.compile(r"[1-9]\d{3}\.TWO?"),
             "US": re.compile(r"[A-Z][A-Z0-9]{0,6}(?:[.-][A-Z0-9]{1,2})?|" + "|".join(map(re.escape, US_INDICES)))}
# 官方收盤價在收盤後數秒到數分鐘才印出，指數更晚；與 volumeForecastFeed.ts 相同。
CLOSING_PRINT_SECONDS = 6 * 3600

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
HISTORY_DAYS = 56
CALENDAR_DAYS = 65
# 每檔最多等 4 秒、每次執行合計最多 12 秒；用完就直接發提醒，不再等量能。
READ_SECONDS = 4
RUN_BUDGET_SECONDS = 12


@dataclass
class VolumeForecast:
    status: str = "unavailable"
    special_reason: str | None = None
    time_key: str | None = None
    delay_minutes: int | None = None
    current_volume: int | None = None
    estimated_volume: float | None = None
    ref_date: str | None = None
    ref_volume: int | None = None
    ref_rolled_back: bool = False
    change_pct: float | None = None
    rvol20: float | None = None
    progress: float | None = None
    valid_days: int = 0
    market: str = "US"
    # 台股 Yahoo 只比 09:05～13:25 的盤中量，不是網站的整股全口徑
    continuous_only: bool = False
    close_volume_basis: str | None = None
    daily_calibration: dict | None = None


def market_open(market, day):
    config = CONFIG[market]
    local = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=config["timezone"])
    return int(local.replace(hour=config["open"] // 60, minute=config["open"] % 60).timestamp())


def trading_calendar(market, day):
    """網站 market-calendar.json 的同一份 exchange-calendars 資料，只取估量需要的範圍。"""
    # 通知模組也會載入本檔；日曆（pandas）只在真的要估量時才載入
    from breakout_alert.market_clock import get_exchange_calendar

    config = CONFIG[market]
    today = date.fromisoformat(day)
    first, last = today - timedelta(days=CALENDAR_DAYS), today + timedelta(days=31)
    exchange = get_exchange_calendar(config["calendar"])
    sessions = {}
    for label in exchange.sessions_in_range(first.isoformat(), last.isoformat()):
        opened, closed = (int(value.timestamp()) for value in (exchange.session_open(label), exchange.session_close(label)))
        key = label.date().isoformat()
        sessions[key] = {"open": opened, "close": closed,
                         "earlyClose": closed < market_open(market, key) + config["slots"] * STEP}
    return {"validFrom": first.isoformat(), "validTo": last.isoformat(), "sessions": sessions}


def _covered(calendar, day):
    return calendar["validFrom"] <= day <= calendar["validTo"]


def classify_day(market, day, calendar, observed):
    """回傳 (normal／special／closed／unknown, 特殊日代碼)。"""
    session = calendar["sessions"].get(day)
    if session is None and _covered(calendar, day):
        return "closed", None
    if session is None and not observed:
        return "unknown", None
    if session:
        seconds = session["close"] - session["open"]
        if market == "US" and seconds == 42 * STEP and session["close"] == market_open(market, day) + 42 * STEP:
            return "special", "US_HALF_DAY"
        if session["earlyClose"] or seconds < CONFIG[market]["slots"] * STEP * 0.8:
            return "special", f"{market}_ABNORMAL_SHORT_SESSION"
    value = date.fromisoformat(day)
    weekday = value.isoweekday()
    third_friday = weekday == 5 and 15 <= value.day <= 21
    if market == "US" and not session and (
        (value.month, value.day) in {(7, 3), (12, 24)}
        or (value.month == 11 and weekday == 5 and 23 <= value.day <= 29)
    ):
        return "special", "US_HALF_DAY"
    announced = ANNOUNCED_DATES.get(market, {}).get(day)
    if announced:
        return "special", announced
    if market == "US":
        if third_friday and value.month % 3 == 0:
            return "special", "US_QUADRUPLE_WITCHING"
        if value.month == 6 and weekday == 5 and (value + timedelta(days=7)).month != 6:
            return "special", "US_RUSSELL_RECONSTITUTION"
    else:
        if third_friday and value.month % 3 == 0:
            return "special", "TW_FTSE_REBALANCE"
        if value.month % 3 == 2:
            # 該月最後一個「交易日」，不是最後一個平日；之後的日曆不明時不能當作休市。
            unknown = later_open = False
            following = value + timedelta(days=1)
            while following.month == value.month:
                key = following.isoformat()
                if key in calendar["sessions"]:
                    later_open = True
                    break
                unknown = unknown or not _covered(calendar, key)
                following += timedelta(days=1)
            if not later_open:
                return ("unknown", None) if unknown else ("special", "TW_MSCI_REBALANCE")
    return ("normal", None) if session else ("unknown", None)


def group_bars(bars, market, until, untrusted=()):
    """每日 {時段: 量}。缺格不補零；重複、空值或不合理的量記為 None。"""
    days, opens = {}, {}
    for stamp, volume in bars:
        if stamp <= 0 or stamp + STEP > until:
            continue
        # 兩地正式盤都落在同一個 UTC 日期內
        day = datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
        if day not in opens:
            opens[day] = market_open(market, day)
        slot, rest = divmod(stamp - opens[day], STEP)
        if rest or not 0 <= slot < CONFIG[market]["slots"]:
            continue
        values = days.setdefault(day, {})
        if day in untrusted:
            continue
        values[slot] = volume if slot not in values and type(volume) is int and volume >= 0 else None
    return days


def cumulative(values, first, end):
    """[first, end) 逐格累計；任何一格缺漏即 None。"""
    total, result = 0, []
    for slot in range(first, end):
        if values.get(slot) is None:
            return None
        total += values[slot]
        result.append(total)
    return result


def estimate_full_day(volume, ref, median_volume, progress, gamma, eta):
    if ref <= 0 or median_volume <= 0 or not MIN_PROGRESS <= progress <= 1:
        return None
    clipped = max(0.5 * median_volume, min(3 * median_volume, ref))
    prior = math.exp((1 - eta) * math.log(median_volume) + eta * math.log(clipped))
    ratio = max(0.1, min(15, volume / (prior * progress)))
    return max(volume, volume + prior * (1 - progress) * ratio ** (progress ** gamma))


def _prepare(result, market, day, now, calendar, groups, first=0):
    """今日特殊日判斷與已完成的連續累計；回傳 (可否繼續, 今日量, 最後一格)。"""
    kind, reason = classify_day(market, day, calendar, day in groups)
    session = calendar["sessions"].get(day)
    opened = market_open(market, day)
    slots = CONFIG[market]["slots"]
    limit = slots
    if session:
        limit = min(slots, (session["close"] - opened) // STEP)
    elif reason == "US_HALF_DAY":
        limit = 42
    values = groups.get(day) or {}
    end = min(max(values, default=-1) + 1, limit)
    observed = cumulative(values, first, end) if end > first else None
    if observed and kind != "closed":
        result.current_volume = observed[-1]
        minutes = CONFIG[market]["open"] + end * 5
        result.time_key = f"{minutes // 60:02d}:{minutes % 60:02d}"
        closed = session["close"] if session else opened + slots * STEP
        result.delay_minutes = max(0, int(min(now, closed) - opened - end * STEP) // 60)
    if kind == "special":
        result.status, result.special_reason = "special_day_skipped", reason
    standard = session and session["open"] == opened and session["close"] == opened + slots * STEP
    return kind == "normal" and bool(standard and observed), result.current_volume, end - 1


def _previous_days(day, calendar):
    if not _covered(calendar, day):
        return []
    return sorted((key for key in calendar["sessions"] if key < day), reverse=True)


def _daily_correction(history_days, history, ref, daily_totals):
    if not ref or not daily_totals:
        return None
    pairs = [(key, daily_totals[key], daily_totals[key] / cum[-1])
             for key, cum in zip(history_days, history, strict=True)
             if _valid_daily_total(daily_totals.get(key))]
    if len(pairs) < MIN_DAYS:
        return None
    typical = median(ratio for _, _, ratio in pairs)
    pairs = [(key, daily, ratio) for key, daily, ratio in pairs
             if typical / 3 < ratio < typical * 3]
    if len(pairs) < MIN_DAYS or not any(key == ref[0] for key, _, _ in pairs):
        return None
    return median(ratio for _, _, ratio in pairs), median(total for _, total, _ in pairs), len(pairs)


def _valid_daily_total(value):
    # Share counts must be exact positive integers in both JavaScript and Python.
    return type(value) is int and 0 < value <= 2**53 - 1


def closing_daily_print(share_count, price, session, observed_at, meta):
    """Match a daily row to the independently reported native regular close."""
    printed_at = meta.get("regularMarketTime")
    regular_price = meta.get("regularMarketPrice")
    # As on the website, the index's regular closing print may be much later
    # than an ordinary stock or ETF (including the SOXX proxy).
    close_window = CLOSING_PRINT_SECONDS if meta.get("symbol") in US_INDICES else 900
    if (not _valid_daily_total(share_count) or type(price) not in (int, float)
            or type(regular_price) not in (int, float) or not math.isfinite(price)
            or not math.isfinite(regular_price) or price <= 0 or regular_price <= 0
            or not _valid_daily_total(meta.get("regularMarketVolume"))
            or meta["regularMarketVolume"] != share_count or type(printed_at) is not int
            or printed_at in (meta.get("preMarketTime"), meta.get("postMarketTime"))
            or not session["close"] <= printed_at <= min(observed_at, session["close"] + close_window)):
        return False
    # Yahoo's OHLC row can be float32 while its regular print is a decimal value.
    if price == regular_price:
        return True
    try:
        return price == struct.unpack("f", struct.pack("f", regular_price))[0]
    except OverflowError:
        return False


def forecast_volume(*, market, day, now, bars, completed_through, calendar, untrusted=(),
                    daily_totals=None, symbol=None):
    """VolumeEstimator.forecastVolume 的對應實作（不含停牌與歷史讀取失敗的旗標）。"""
    config, slots = CONFIG[market], CONFIG[market]["slots"]
    result = VolumeForecast(market=market)
    if datetime.fromtimestamp(now, config["timezone"]).date().isoformat() != day:
        return result
    groups = group_bars(bars, market, min(now, completed_through), untrusted)
    ready, volume, slot = _prepare(result, market, day, now, calendar, groups)
    if result.status == "special_day_skipped" or classify_day(market, day, calendar, day in groups)[0] != "normal":
        return result

    history, history_days, ref, ref_open, skipped = [], [], None, True, False
    density_days = positive = 0
    dates = _previous_days(day, calendar)
    quarantined = market == "TW" and bool(dates) and dates[0] in untrusted
    for index, key in enumerate(dates):
        if len(history) >= WINDOW:
            break
        kind = classify_day(market, key, calendar, key in groups)[0]
        values = groups.get(key) or {}
        known = [value for value in values.values() if value is not None]
        if density_days < WINDOW and kind == "normal" and known:
            density_days += 1
            positive += sum(value > 0 for value in known)
        cum = cumulative(values, 0, slots) if kind == "normal" else None
        valid = bool(cum and cum[-1] > 0)
        if valid:
            history.append(cum)
            history_days.append(key)
        if quarantined or ref or index >= MAX_REF_DISTANCE or not ref_open:
            continue
        if kind == "special":
            skipped = True
        elif valid:
            ref = (key, cum)
        elif not (kind == "normal" and skipped):
            # 前一個正常交易日缺資料時，不能拿更早的日子當「昨日」。
            ref_open = False

    result.valid_days = len(history)
    if ref:
        result.ref_date, result.ref_volume, result.ref_rolled_back = ref[0], ref[1][-1], skipped
    correction = (_daily_correction(history_days, history, ref, daily_totals)
                  if market == "US" and symbol != "^NDX" else None)
    if correction:
        result.ref_volume = daily_totals[ref[0]]
        result.daily_calibration = {"factor": correction[0], "days": correction[2]}
    session = calendar["sessions"][day]
    closed = now >= session["close"]

    def compare(total):
        result.estimated_volume = total
        if result.ref_volume:
            result.change_pct = (total / result.ref_volume - 1) * 100

    # An independently confirmed same-source daily observation does not require
    # a completed final five-minute bucket.
    confirmed = correction and closed and _valid_daily_total(daily_totals.get(day))
    if not ready:
        if confirmed:
            result.status, result.close_volume_basis = "post_close", "daily"
            compare(daily_totals[day])
        return result
    if history:
        progress = MIN_PROGRESS
        for index in range(slot + 1):
            progress = max(progress, min(1, median(cum[index] / cum[-1] for cum in history)))
        result.progress = 1 if slot == slots - 1 else progress
        typical = median(cum[slot] for cum in history)
        result.rvol20 = volume / typical if typical > 0 else None

    if closed:
        if confirmed:
            compare(daily_totals[day])
            result.status, result.close_volume_basis = "post_close", "daily"
        elif slot == slots - 1:
            compare(volume * correction[0] if correction else volume)
            result.status = "post_close"
            if correction:
                result.close_volume_basis = "estimated"
        return result
    median_volume = median(cum[-1] for cum in history) if history else 0
    thin = density_days and positive / (density_days * slots) < config["min_active"]
    if len(history) < MIN_DAYS or median_volume < config["min_median"] or (thin and config["enforce_active"]):
        result.status = "insufficient_liquidity"
        return result
    if not ref:
        return result
    model_volume = volume * correction[0] if correction else volume
    model_median = correction[1] if correction else median_volume
    estimate = estimate_full_day(model_volume, result.ref_volume, model_median, result.progress, config["gamma"], config["eta"])
    if estimate is None:
        return result
    compare(estimate)
    early = result.time_key < config["early_before"] or result.progress < EARLY_PROGRESS
    result.status = "early_noise" if early else "ok"
    return result


def continuous_same_time(*, day, now, bars, completed_through, calendar, untrusted=()):
    """台股 Yahoo：略過開盤與收盤集合競價兩格，只比各日 09:05 至同一時間的盤中量。"""
    market = "TW"
    result = VolumeForecast(market=market, continuous_only=True)
    if datetime.fromtimestamp(now, CONFIG[market]["timezone"]).date().isoformat() != day:
        return result
    groups = group_bars(bars, market, min(now, completed_through), untrusted)
    for values in groups.values():
        values.pop(CONFIG[market]["slots"] - 1, None)
    ready, volume, slot = _prepare(result, market, day, now, calendar, groups, first=1)
    if not ready:
        return result
    totals = []
    for key in _previous_days(day, calendar):
        if len(totals) >= WINDOW:
            break
        if classify_day(market, key, calendar, key in groups)[0] == "normal":
            cum = cumulative(groups.get(key) or {}, 1, slot + 1)
            if cum:
                totals.append(cum[-1])
    result.valid_days = len(totals)
    typical = median(totals) if totals else 0
    result.rvol20 = volume / typical if typical > 0 else None
    return result


def yahoo_evidence(payload, ticker, market, now):
    """驗證 Yahoo v8 回覆並整理成 forecast_volume 的輸入（對應 volumeForecastFeed.ts）。"""
    result = payload["chart"]["result"][0]
    meta, quotes = result["meta"], result["indicators"]["quote"][0]
    expected = ("USD", "America/New_York") if market == "US" else ("TWD", "Asia/Taipei")
    kinds = ("INDEX",) if ticker in US_INDICES else ("EQUITY", "ETF") if market == "US" else ("EQUITY",)
    if (meta.get("symbol") != ticker or (meta.get("currency"), meta.get("exchangeTimezoneName")) != expected
            or meta.get("instrumentType") not in kinds or meta.get("dataGranularity") != "5m"):
        raise ValueError("Unexpected chart identity")
    slots = CONFIG[market]["slots"]
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    today = datetime.fromtimestamp(now, CONFIG[market]["timezone"]).date().isoformat()
    opened = market_open(market, today)
    closed = opened + slots * STEP
    if regular.get("start") == opened and opened < regular.get("end", 0) < closed:
        closed = regular["end"]
    stamp, cap, price = (meta.get(key) for key in ("regularMarketTime", "regularMarketVolume", "regularMarketPrice"))

    bars, untrusted, seen, through = {}, set(), set(), 0
    volumes = quotes.get("volume") or [None] * len(result["timestamp"])
    rows = zip(result["timestamp"], quotes["open"], quotes["high"], quotes["low"], quotes["close"], volumes, strict=True)
    for at, first, high, low, last, volume in rows:
        day = datetime.fromtimestamp(at, timezone.utc).date().isoformat()
        begin = market_open(market, day)
        end = closed if day == today else begin + slots * STEP
        if at > now or not begin <= at < end or (at - begin) % STEP:
            # 收盤時刻另有一列平盤零量，代表 Yahoo 已送完前面各格；它本身不是第 79 根。
            if (at == end == closed and stamp and end <= stamp < end + CLOSING_PRINT_SECONDS and now >= end and result["timestamp"].count(at) == 1
                    and volume == 0 and last and price and first == high == low == last
                    and math.isclose(last, price, rel_tol=1e-6)):
                through = max(through, end)
            continue
        if at in seen:
            untrusted.add(day)
        seen.add(at)
        if None in (first, high, low, last) or not 0 < low <= min(first, last) <= max(first, last) <= high:
            continue
        bars[at] = volume
        # 看到下一格開始，才能確定前一格已完成。
        through = max(through, at)

    if stamp and cap and opened <= stamp <= min(now, closed):
        known = [(at, volume) for at, volume in bars.items() if opened <= at and at + STEP <= stamp]
        total = sum(volume or 0 for _, volume in known)
        if total > cap:
            untrusted.add(today)
        elif (total == cap and (stamp - opened) % STEP == 0 and len(known) == (stamp - opened) // STEP
                and all(volume is not None for _, volume in known)):
            through = max(through, stamp)
    return {"bars": sorted(bars.items()), "completed_through": through, "untrusted": untrusted}


def fetch_five_minute(ticker, now, timeout):
    # yfinance 的相依套件。yfinance 本身會把空量補成 0，所以直接讀原始回覆。
    from curl_cffi import requests as browser

    response = browser.get(CHART_URL + quote(ticker, safe=""), impersonate="chrome", timeout=timeout, params={
        "interval": "5m", "period1": now - HISTORY_DAYS * 86400, "period2": now, "includePrePost": "false"})
    response.raise_for_status()
    return response.json()


class VolumeForecastReader:
    """單次監控執行使用；同一檔多條均線或多個清單只讀一次。"""

    def __init__(self, fetch=fetch_five_minute, clock=time.time, daily_lookup=None):
        self._fetch = fetch
        self._clock = clock
        self._daily_lookup = daily_lookup
        self._cache = {}
        self._remaining = RUN_BUDGET_SECONDS

    def read(self, ticker, market):
        """任何問題都回傳 None；絕不丟出例外。"""
        ticker = INDEX_PROXIES.get(ticker, ticker)
        if ticker not in self._cache:
            self._cache[ticker] = None
            pattern = SUPPORTED.get(market)
            if pattern and pattern.fullmatch(ticker) and self._remaining > 0:
                try:
                    self._cache[ticker] = self._read_with_deadline(ticker, market)
                except Exception as exc:  # noqa: BLE001 - 例如無法建立執行緒；提醒照發
                    print(f"ℹ️ {ticker} 量能估算略過：{type(exc).__name__}")
        return self._cache[ticker]

    def _read_with_deadline(self, ticker, market):
        # 連線套件的 timeout 不涵蓋解析等步驟，改由執行緒限制最長等待。
        answer = {}
        wait = min(READ_SECONDS, self._remaining)

        def work():
            try:
                self._build(ticker, market, wait, answer)
            except Exception as exc:  # noqa: BLE001 - 量能是附加資訊，不能影響提醒
                answer["error"] = type(exc).__name__

        started = time.monotonic()
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(wait)
        self._remaining -= time.monotonic() - started
        if "value" not in answer:
            print(f"ℹ️ {ticker} 量能估算略過：{answer.get('error', '逾時')}")
        return answer.get("value")

    def _build(self, ticker, market, timeout, answer):
        payload = self._fetch(ticker, int(self._clock()), timeout)
        now = int(self._clock())
        day = datetime.fromtimestamp(now, CONFIG[market]["timezone"]).date().isoformat()
        inputs = dict(day=day, now=now, calendar=trading_calendar(market, day),
                      **yahoo_evidence(payload, ticker, market, now))
        forecast = continuous_same_time(**inputs) if market == "TW" else forecast_volume(market=market, symbol=ticker, **inputs)
        # Publish the usable fallback before entering the optional daily lookup. The caller's
        # deadline includes both phases, even when the optional lookup or parser hangs.
        alert_volume_text(ticker, None, forecast, detailed=True)
        answer["value"] = forecast
        if market == "US" and ticker != "^NDX" and self._daily_lookup and forecast.ref_date and forecast.valid_days >= MIN_DAYS:
            # Only the existing daily batch is eligible, including the mapped SOXX proxy
            # (never ^SOX's own volume). Cloud Run workers have no durable daily request
            # reservation, so do not add even an alert-triggered network request here.
            daily = self._daily_lookup(ticker, now, inputs["calendar"], payload["chart"]["result"][0]["meta"])
            if not daily:
                return
            corrected = forecast_volume(market=market, symbol=ticker, daily_totals=daily, **inputs)
            alert_volume_text(ticker, None, corrected, detailed=True)
            answer["value"] = corrected


def _signed_percent(value):
    # 與 TS formatPercent 相同：十進位四捨五入到一位，零不帶正負號
    tenths = math.floor(abs(float(f"{value}e1" if "e" not in f"{value}" else value * 10)) + 0.5)
    if not tenths:
        return "0.0%"
    return f"{'+' if value > 0 else '-'}{tenths // 10}.{tenths % 10}%"


def volume_headline(forecast):
    """與網站 volumeForecastText.ts 的 volumeComparison() 相同順序；都算不出來時回傳 None。"""
    f = forecast
    if f.status == "special_day_skipped":
        return "特殊日略過估量"
    ref = f"較 {f.ref_date[5:].replace('-', '/')}" if f.ref_rolled_back and f.ref_date else "較昨"
    if f.status == "post_close":
        text = f"收盤量{ref} {_signed_percent(f.change_pct)}" if f.change_pct is not None else f"收盤量 {f.current_volume:,} 股"
        return text + ("（估計）" if f.close_volume_basis == "estimated" else "")
    if f.status in {"ok", "early_noise"} and f.change_pct is not None:
        return f"估量{ref} {_signed_percent(f.change_pct)}"
    if f.rvol20 is not None:
        return _same_time_text(f)
    # 台股 Yahoo 的累計缺開盤集合競價，不能當作今日累計量
    if f.current_volume is not None and not f.continuous_only:
        return f"累計 {f.current_volume:,} 股"
    return None


def _same_time_text(f):
    return f"20日同期 {f.rvol20:.2f} 倍" + (f"（有效 {f.valid_days} 日）" if f.valid_days < WINDOW else "")


def alert_volume_text(ticker, volume_ratio, forecast, detailed=False):
    """提醒用的量能文字；沒有可靠數字時回傳 None。detailed 另附 20 日同期（Discord）。"""
    # 估量讀不到時，標明是昨日同時段；Yahoo 台股延遲約 20 分鐘，與昨日比會偏低，不顯示
    index = ticker.startswith("^")
    comparable = forecast and (forecast.status == "special_day_skipped" or forecast.change_pct is not None or forecast.rvol20 is not None)
    if (index and not comparable) or (forecast is None and not ticker.endswith((".TW", ".TWO"))):
        ratio = volume_ratio if isinstance(volume_ratio, (int, float)) and math.isfinite(volume_ratio) else 0
        return f"昨日同時段 {ratio:.2f} 倍" if ratio > 0 else None
    text = volume_headline(forecast) if forecast else None
    if text is None or forecast.status == "special_day_skipped":
        return text
    notes = [f"以 {INDEX_PROXIES[ticker]} 估"] if ticker in INDEX_PROXIES else []
    if forecast.close_volume_basis != "daily" and forecast.delay_minutes is not None and forecast.delay_minutes >= 5:
        notes.append(f"至 {forecast.time_key} {'台北' if forecast.market == 'TW' else 'ET'}")
    if forecast.continuous_only:
        notes.append("不含集合競價")
    if forecast.status == "early_noise":
        settled = forecast.time_key >= CONFIG[forecast.market]["early_before"]
        notes.append("量能進度偏低" if settled else "早盤波動大")
    if notes:
        note = "，".join(notes)
        text = f"{text[:-1]}，{note}）" if text.endswith("）") else f"{text}（{note}）"
    if detailed and forecast.change_pct is not None and forecast.rvol20 is not None:
        text += f"｜{_same_time_text(forecast)}"
    return text
