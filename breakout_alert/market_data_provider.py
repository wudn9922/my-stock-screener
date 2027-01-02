import math
import hashlib
import time

from breakout_alert import yahoo_cash
from breakout_alert.cash_dividend_basis import Basis
from breakout_alert.cash_evidence_reader import SymbolEvidence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

from breakout_alert.market_clock import (
    NEW_YORK_TIMEZONE,
    TAIPEI_TIMEZONE,
)
from breakout_alert.volume_forecast import closing_daily_print
from breakout_alert.price_provider import (
    extract_yfinance_ticker,
    normalize_ticker,
)


YAHOO_CHUNK_SIZE = 20
# Limit parallel network waits within one history batch. Never overlap
# batches, live quote validation, state writes or notifications.
HISTORY_WORKERS = 3


@dataclass(frozen=True)
class MarketAnalytics:
    ticker: str
    market: str
    ma_values: dict
    current_cumulative_volume: int | None
    previous_cumulative_volume: int | None
    volume_ratio: float | None
    volume_source: str | None
    current_session_date: str | None
    previous_session_date: str | None
    volume_cutoff_minute: int | None
    metadata: dict | None = None

    def to_dict(self):
        return asdict(self)


def safe_float(value, default=None):
    try:
        if value is None or pd.isna(value):
            return default

        result = float(value)

        if not math.isfinite(result):
            return default

        return result

    except (TypeError, ValueError):
        return default


def safe_int(value, default=None):
    try:
        if value is None or pd.isna(value):
            return default

        return int(float(value))

    except (TypeError, ValueError):
        return default


def get_market_timezone(market):
    market = str(
        market or ""
    ).strip().upper()

    if market == "TW":
        return TAIPEI_TIMEZONE

    if market == "US":
        return NEW_YORK_TIMEZONE

    raise ValueError(
        f"不支援的市場：{market}"
    )


def get_regular_open_minutes(market):
    market = str(
        market or ""
    ).strip().upper()

    if market == "TW":
        return 9 * 60

    if market == "US":
        return 9 * 60 + 30

    raise ValueError(
        f"不支援的市場：{market}"
    )


def normalize_local_datetime(
    local_time_value,
    market
):
    timezone_value = get_market_timezone(
        market
    )

    if isinstance(
        local_time_value,
        datetime
    ):
        result = local_time_value
    else:
        result = datetime.fromisoformat(
            str(local_time_value)
        )

    if result.tzinfo is None:
        result = result.replace(
            tzinfo=timezone_value
        )
    else:
        result = result.astimezone(
            timezone_value
        )

    return result


def get_minute_offset_from_open(
    local_datetime,
    market
):
    open_minutes = (
        get_regular_open_minutes(
            market
        )
    )

    current_minutes = (
        local_datetime.hour * 60
        + local_datetime.minute
    )

    return max(
        0,
        current_minutes - open_minutes
    )


def get_timestamp_local_date(
    timestamp_value,
    market
):
    timezone_value = get_market_timezone(
        market
    )

    timestamp = pd.Timestamp(
        timestamp_value
    )

    if pd.isna(timestamp):
        return None

    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(
            timezone_value
        )
    else:
        timestamp = timestamp.tz_convert(
            timezone_value
        )

    return timestamp.date()


def get_daily_download_period(max_ma):
    max_ma = max(
        int(max_ma or 1),
        1
    )

    if max_ma <= 120:
        return "1y"

    if max_ma <= 250:
        return "2y"

    if max_ma <= 500:
        return "5y"

    return "10y"


def dividend_steps(frame):
    closes = pd.to_numeric(frame["Close"], errors="coerce")
    cash = pd.to_numeric(frame["Dividends"], errors="coerce").fillna(0)
    before = closes.where(closes > 0).ffill().shift()
    return [
        (get_timestamp_local_date(stamp, "US"), 1 - float(cash[stamp]) / float(before[stamp]))
        for stamp in frame.index
        if cash[stamp] > 0 and before[stamp] > cash[stamp]
    ]


def with_split_events(frame):
    """Keep the split evidence for SEC comparisons and only ephemeral cash factors."""
    result = frame.drop(
        columns=["Dividends", "Stock Splits", "Capital Gains"],
        errors="ignore"
    )
    result.attrs = {yahoo_cash.ATTR: yahoo_cash.from_frame(frame)}

    if "Stock Splits" not in frame.columns:
        result.attrs["splitBasisUnknown"] = True
        return result

    splits = pd.to_numeric(
        frame["Stock Splits"],
        errors="coerce"
    ).dropna()

    result.attrs["splitEvents"] = [
        (get_timestamp_local_date(stamp, "US").isoformat(), float(ratio))
        for stamp, ratio in splits[splits != 0].items()
    ]
    return result


def _market_dates(index, market):
    """Convert a full Yahoo date index once, retaining order and missing rows."""
    if isinstance(index, pd.DatetimeIndex):
        zone = get_market_timezone(market)
        if index.tz is not None:
            return index.tz_convert(zone).date
        # Naive daily timestamps describe local exchange dates. Drop ambiguous
        # or nonexistent times just as the scalar conversion does.
        return index.tz_localize(zone, ambiguous="NaT", nonexistent="NaT").date

    days = []
    for stamp in index:
        try:
            days.append(get_timestamp_local_date(stamp, market))
        except Exception:
            days.append(None)
    return days


def clean_daily_close_series(
    df,
    market,
    current_session_date
):
    if (
        df is None
        or df.empty
        or "Close" not in df.columns
    ):
        return pd.Series(
            dtype="float64"
        )

    close_series = pd.to_numeric(
        df["Close"],
        errors="coerce"
    ).dropna()

    if close_series.empty:
        return close_series

    days = _market_dates(close_series.index, market)
    return close_series[[pd.notna(day) and day < current_session_date for day in days]]


def calculate_previous_day_ma(
    completed_closes,
    ma_period
):
    """
    計算截至前一個完整交易日的固定均線。

    只使用最近 N 個完整交易日的收盤價，
    不將今天即時價格納入均線計算。
    """
    try:
        ma_period = int(ma_period)
    except (TypeError, ValueError):
        return None

    if ma_period <= 0:
        return None

    if completed_closes is None:
        return None

    close_values = pd.to_numeric(
        completed_closes,
        errors="coerce"
    ).dropna()

    if len(close_values) < ma_period:
        return None

    ma_value = (
        close_values
        .tail(ma_period)
        .mean()
    )

    return safe_float(
        ma_value
    )


def normalize_minute_dataframe(
    df,
    market
):
    if df is None or df.empty:
        return pd.DataFrame()

    if "Volume" not in df.columns:
        return pd.DataFrame()

    result = pd.DataFrame(
        index=df.index.copy()
    )

    result["Volume"] = pd.to_numeric(
        df["Volume"],
        errors="coerce"
    ).fillna(0)

    result["Volume"] = (
        result["Volume"]
        .clip(lower=0)
    )

    timezone_value = get_market_timezone(
        market
    )

    normalized_index = pd.to_datetime(
        result.index,
        errors="coerce",
        utc=True
    )

    valid_mask = ~normalized_index.isna()

    result = result.loc[
        valid_mask
    ].copy()

    normalized_index = (
        normalized_index[valid_mask]
        .tz_convert(timezone_value)
    )

    result.index = normalized_index

    result = result[
        ~result.index.duplicated(
            keep="last"
        )
    ].sort_index()

    result["local_date"] = (
        result.index.date
    )

    result["minute_of_day"] = (
        result.index.hour * 60
        + result.index.minute
    )

    return result


def calculate_same_time_volume(
    minute_df,
    market,
    local_datetime
):
    minute_df = normalize_minute_dataframe(
        minute_df,
        market
    )

    if minute_df.empty:
        return {
            "current_volume": None,
            "previous_volume": None,
            "volume_ratio": None,
            "current_date": None,
            "previous_date": None,
            "cutoff_minute": None
        }

    current_date = (
        local_datetime.date()
    )

    open_minute = (
        get_regular_open_minutes(
            market
        )
    )

    elapsed_minutes = (
        get_minute_offset_from_open(
            local_datetime,
            market
        )
    )

    cutoff_minute = (
        open_minute
        + elapsed_minutes
    )

    if market == "TW":
        regular_close_minute = (
            13 * 60 + 30
        )
    else:
        regular_close_minute = (
            16 * 60
        )

    regular_rows = minute_df[
        (
            minute_df["minute_of_day"]
            >= open_minute
        )
        & (
            minute_df["minute_of_day"]
            < regular_close_minute
        )
    ].copy()

    if regular_rows.empty:
        return {
            "current_volume": None,
            "previous_volume": None,
            "volume_ratio": None,
            "current_date": (
                current_date.isoformat()
            ),
            "previous_date": None,
            "cutoff_minute": (
                elapsed_minutes
            )
        }

    available_dates = sorted(
        set(regular_rows["local_date"])
    )

    previous_dates = [
        date_value
        for date_value in available_dates
        if date_value < current_date
    ]

    if not previous_dates:
        return {
            "current_volume": None,
            "previous_volume": None,
            "volume_ratio": None,
            "current_date": (
                current_date.isoformat()
            ),
            "previous_date": None,
            "cutoff_minute": (
                elapsed_minutes
            )
        }

    previous_date = previous_dates[-1]

    current_rows = regular_rows[
        (
            regular_rows["local_date"]
            == current_date
        )
        & (
            regular_rows["minute_of_day"]
            <= cutoff_minute
        )
    ]

    previous_rows = regular_rows[
        (
            regular_rows["local_date"]
            == previous_date
        )
        & (
            regular_rows["minute_of_day"]
            <= cutoff_minute
        )
    ]

    if (
        current_rows.empty
        or previous_rows.empty
    ):
        return {
            "current_volume": None,
            "previous_volume": None,
            "volume_ratio": None,
            "current_date": (
                current_date.isoformat()
            ),
            "previous_date": (
                previous_date.isoformat()
            ),
            "cutoff_minute": (
                elapsed_minutes
            )
        }

    current_volume = safe_int(
        current_rows["Volume"].sum()
    )

    previous_volume = safe_int(
        previous_rows["Volume"].sum()
    )

    volume_ratio = None

    if (
        current_volume is not None
        and current_volume > 0
        and previous_volume is not None
        and previous_volume > 0
    ):
        volume_ratio = (
            current_volume
            / previous_volume
        )

    return {
        "current_volume": current_volume,
        "previous_volume": previous_volume,
        "volume_ratio": volume_ratio,
        "current_date": (
            current_date.isoformat()
        ),
        "previous_date": (
            previous_date.isoformat()
        ),
        "cutoff_minute": elapsed_minutes
    }


class MarketDataProvider:
    def __init__(self, *, cash_reader=None):
        # Injected once by the Cloud Run entrypoint. Unit tests and non-monitor
        # callers do not contact any new service as a side effect of construction.
        self.cash_reader = cash_reader
        self._volume_daily_frames = {}
        self._volume_daily_observed_at = 0

    def set_cash_evidence(self, reader):
        self.cash_reader = reader

    def get_daily_frames(
        self,
        ticker_configs,
        market
    ):
        frames = {}

        if not ticker_configs:
            return frames

        max_ma = max(
            max(config.get("ma_list") or [1])
            for config in ticker_configs
        )

        period = get_daily_download_period(
            max_ma
        )

        tickers = []

        for config in ticker_configs:
            ticker = normalize_ticker(
                config.get("ticker"),
                market
            )

            if ticker and ticker not in tickers:
                tickers.append(ticker)

        for start in range(
            0,
            len(tickers),
            YAHOO_CHUNK_SIZE
        ):
            chunk = tickers[
                start:start + YAHOO_CHUNK_SIZE
            ]

            try:
                downloaded = yf.download(
                    tickers=chunk,
                    period=period,
                    interval="1d",
                    progress=False,
                    threads=HISTORY_WORKERS if len(chunk) > 1 else False,
                    auto_adjust=False,
                    actions=market == "US",
                    group_by="column",
                    timeout=25
                )

            except Exception as exc:
                print(
                    "⚠️ Yahoo 日K批次下載失敗："
                    f"{type(exc).__name__}: {exc}"
                )
                continue

            if downloaded.empty:
                continue

            for ticker in chunk:
                try:
                    frame = (
                        extract_yfinance_ticker(
                            downloaded,
                            ticker
                        )
                    )

                    if (
                        frame is not None
                        and not frame.empty
                    ):
                        if market == "US":
                            frame = with_split_events(
                                frame
                            )
                        frames[ticker] = frame

                except Exception as exc:
                    print(
                        f"⚠️ {ticker} 日K解析失敗："
                        f"{type(exc).__name__}: {exc}"
                    )

        return frames

    def get_volume_daily_totals(self, ticker, now, calendar, meta):
        """Reuse this run's Yahoo daily fetch, not another request.

        A historical volume is a final session observation. The daily frame for today
        is still forming until independently corroborated by Yahoo's regular closing
        timestamp and total after the session closed. Never turn a pre-close snapshot
        into a closing receipt simply by waiting.
        """
        frame = self._volume_daily_frames.get(ticker)
        if frame is None or frame.empty or "Volume" not in frame:
            return {}
        day = datetime.fromtimestamp(now, NEW_YORK_TIMEZONE).date().isoformat()
        observed = self._volume_daily_observed_at
        if not 0 < observed <= now or datetime.fromtimestamp(observed, NEW_YORK_TIMEZONE).date().isoformat() != day:
            return {}
        totals, seen = {}, set()
        for stamp, value in frame["Volume"].tail(65).items():
            key = get_timestamp_local_date(stamp, "US")
            key = key.isoformat() if key is not None else None
            if key not in calendar["sessions"] or key > day:
                continue
            if key in seen:
                totals.pop(key, None)
                continue
            seen.add(key)
            value = safe_float(value)
            if value is None or not value.is_integer() or not 0 < value <= 2**53 - 1:
                continue
            if key == day:
                price = safe_float(frame.loc[stamp, "Close"]) if "Close" in frame else None
                if not closing_daily_print(int(value), price, calendar["sessions"][key], observed, meta):
                    continue
            totals[key] = int(value)
        return totals

    def get_dividend_steps(self, tickers, first_day):
        """
        美股每次現金股利的還原係數：1 − 股利 ÷ 除息前一日收盤（富途前復權的算法）。

        回傳 {代號: [(除息日, 係數)]}；沒有配息是空清單，讀不到的代號不列入。
        只給畫線位置用，不寫入 K 線存檔，也不公開。
        """
        found = {}
        for start in range(0, len(tickers), YAHOO_CHUNK_SIZE):
            chunk = tickers[start:start + YAHOO_CHUNK_SIZE]
            try:
                downloaded = yf.download(
                    tickers=chunk, start=(first_day - timedelta(days=10)).isoformat(), interval="1d",
                    progress=False, threads=False, auto_adjust=False, actions=True,
                    group_by="column", timeout=25,
                )
            except Exception as exc:
                print(f"⚠️ 畫線用的美股配息下載失敗：{type(exc).__name__}")
                continue
            for ticker in chunk:
                frame = None if downloaded.empty else extract_yfinance_ticker(downloaded, ticker)
                if frame is not None and {"Close", "Dividends"} <= set(frame.columns) and frame["Close"].notna().any():
                    found[ticker] = dividend_steps(frame)
        return found

    def get_minute_frames(
        self,
        tickers,
        market
    ):
        frames = {}

        normalized_tickers = []

        for ticker in tickers:
            normalized_ticker = (
                normalize_ticker(
                    ticker,
                    market
                )
            )

            if (
                normalized_ticker
                and normalized_ticker
                not in normalized_tickers
            ):
                normalized_tickers.append(
                    normalized_ticker
                )

        for start in range(
            0,
            len(normalized_tickers),
            YAHOO_CHUNK_SIZE
        ):
            chunk = normalized_tickers[
                start:start + YAHOO_CHUNK_SIZE
            ]

            try:
                downloaded = yf.download(
                    tickers=chunk,
                    period="5d",
                    interval="1m",
                    prepost=False,
                    progress=False,
                    threads=HISTORY_WORKERS if len(chunk) > 1 else False,
                    auto_adjust=False,
                    group_by="column",
                    timeout=25
                )

            except Exception as exc:
                print(
                    "⚠️ Yahoo 成交量1分鐘K"
                    "批次下載失敗："
                    f"{type(exc).__name__}: {exc}"
                )
                continue

            if downloaded.empty:
                continue

            for ticker in chunk:
                try:
                    frame = (
                        extract_yfinance_ticker(
                            downloaded,
                            ticker
                        )
                    )

                    if (
                        frame is not None
                        and not frame.empty
                    ):
                        frames[ticker] = frame

                except Exception as exc:
                    print(
                        f"⚠️ {ticker} 成交量1分鐘K"
                        f"解析失敗："
                        f"{type(exc).__name__}: {exc}"
                    )

        return frames

    def build_analytics(
        self,
        monitor_configs,
        quotes,
        due_decisions
    ):
        analytics = {}
        self._volume_daily_frames = {}
        self._volume_daily_observed_at = 0

        for market, decision in (
            due_decisions.items()
        ):
            market_configs = [
                config
                for config in monitor_configs
                if config.get("market") == market
            ]

            if not market_configs:
                continue

            unique_configs = {}
            combined_ma_lists = {}

            for config in market_configs:
                ticker = normalize_ticker(
                    config.get("ticker"),
                    market
                )

                # The engine skips a symbol without a verified quote. Filter
                # before downloading either history, using the same symbol key.
                if not ticker or not quotes.get(ticker):
                    continue

                unique_configs[ticker] = config

                combined_ma_lists.setdefault(
                    ticker,
                    set()
                )

                combined_ma_lists[ticker].update(
                    config.get("ma_list") or []
                )

            if not unique_configs:
                continue

            daily_request_configs = []

            for ticker, config in (
                unique_configs.items()
            ):
                daily_request_configs.append(
                    {
                        **config,
                        "ticker": ticker,
                        "ma_list": sorted(
                            combined_ma_lists[ticker]
                        )
                    }
                )

            daily_started_at = int(time.time())
            daily_frames = (
                self.get_daily_frames(
                    daily_request_configs,
                    market
                )
            )

            if market == "US":
                self._volume_daily_frames = daily_frames
                self._volume_daily_observed_at = daily_started_at

            minute_frames = {}

            if decision.session_type == "regular":
                minute_frames = (
                    self.get_minute_frames(
                        list(unique_configs),
                        market
                    )
                )

            local_datetime = (
                normalize_local_datetime(
                    decision.local_time,
                    market
                )
            )

            current_session_date = (
                local_datetime.date()
            )

            for ticker, _config in (
                unique_configs.items()
            ):
                daily_frame = daily_frames.get(
                    ticker
                )

                completed_closes = (
                    clean_daily_close_series(
                        daily_frame,
                        market,
                        current_session_date
                    )
                )

                ma_values = {}
                cash_info = {}
                cash_evidence = None
                days = []
                reader = getattr(self, "cash_reader", None)
                read_cash = getattr(reader, {"TW": "read", "US": "read_us"}.get(market, ""), None)
                if ((read_cash is not None or market == "US") and not ticker.startswith("^")
                        and not completed_closes.empty):
                    days = _market_dates(completed_closes.index, market)
                    if all(d is not None for d in days):
                        if market == "US":
                            first = min(days)
                            record = daily_frame.attrs.get(yahoo_cash.ATTR)
                            if "Dividends" in daily_frame:
                                record = yahoo_cash.from_frame(daily_frame)
                            factors, missing = yahoo_cash.select(record, first, current_session_date)
                            cash_evidence = SymbolEvidence(
                                Basis(current_session_date, first, tuple(sorted(factors.items())), tuple(missing)),
                                None, "Yahoo",
                            )
                            if read_cash:
                                try:
                                    sec = read_cash(ticker, local_datetime, first, frame=daily_frame)
                                    if sec:
                                        yahoo_cash.compare(ticker, factors, sec.basis.events)
                                except Exception as exc:
                                    print(f"US cash comparison unavailable: {ticker} ({type(exc).__name__})")
                        else:
                            cash_evidence = read_cash(ticker, local_datetime, min(days))
                decision_closes = completed_closes
                if cash_evidence is not None and cash_evidence.basis.events:
                    decision_closes = pd.Series(
                        [cash_evidence.basis.price(d, p) for d, p in zip(days, completed_closes, strict=True)],
                        index=completed_closes.index, dtype="float64")

                for ma_period in sorted(
                    combined_ma_lists[ticker]
                ):
                    ma_value = (
                        calculate_previous_day_ma(
                            decision_closes,
                            ma_period
                        )
                    )

                    key = str(int(ma_period))
                    ma_values[key] = ma_value
                    if cash_evidence is not None and len(days) >= int(ma_period) > 0:
                        info = cash_evidence.on(days[-int(ma_period)])
                        if market == "US":
                            # No raw factors or distribution schedule in persisted alert state.
                            tag = info["tag"]
                            info["tag"] = hashlib.sha256(tag.encode()).hexdigest() if tag else ""
                            info["status"] = "除息未確認" if info.pop("pending") else "已核實現金除息"
                        info["previousSession"] = days[-1].isoformat()
                        info["previousToCurrent"] = str(cash_evidence.basis.factor(days[-1]))
                        cash_info[key] = info

                volume_data = {
                    "current_volume": None,
                    "previous_volume": None,
                    "volume_ratio": None,
                    "current_date": (
                        current_session_date
                        .isoformat()
                    ),
                    "previous_date": None,
                    "cutoff_minute": None
                }

                if decision.session_type == "regular":
                    minute_frame = (
                        minute_frames.get(
                            ticker
                        )
                    )

                    if minute_frame is not None:
                        volume_data = (
                            calculate_same_time_volume(
                                minute_frame,
                                market,
                                local_datetime
                            )
                        )

                analytics[ticker] = (
                    MarketAnalytics(
                        ticker=ticker,
                        market=market,
                        ma_values=ma_values,
                        current_cumulative_volume=(
                            volume_data[
                                "current_volume"
                            ]
                        ),
                        previous_cumulative_volume=(
                            volume_data[
                                "previous_volume"
                            ]
                        ),
                        volume_ratio=(
                            volume_data[
                                "volume_ratio"
                            ]
                        ),
                        volume_source=(
                            "yahoo_1m"
                            if decision.session_type
                            == "regular"
                            else None
                        ),
                        current_session_date=(
                            volume_data[
                                "current_date"
                            ]
                        ),
                        previous_session_date=(
                            volume_data[
                                "previous_date"
                            ]
                        ),
                        volume_cutoff_minute=(
                            volume_data[
                                "cutoff_minute"
                            ]
                        ),
                        metadata={
                            **({"cashDecision": cash_info} if cash_info else {}),
                            "ma_method": (
                                "previous_completed_"
                                "trading_day_closes"
                            ),
                            "session_type": (
                                decision.session_type
                            )
                        }
                    )
                )

        return analytics
