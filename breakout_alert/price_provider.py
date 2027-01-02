import math
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

from breakout_alert.market_clock import (
    NEW_YORK_TIMEZONE, TW_CALENDAR_NAME, US_CALENDAR_NAME, get_exchange_session_times,
)
from breakout_alert.tw_names import fill_missing_names


TWSE_MIS_URL = (
    "https://mis.twse.com.tw/"
    "stock/api/getStockInfo.jsp"
)

TWSE_CLOSE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_CLOSE_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
TAIPEI = ZoneInfo("Asia/Taipei")

TWSE_INDEX_URL = (
    "https://mis.twse.com.tw/"
    "stock/index.jsp"
)

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 "
        "(Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 "
        "(KHTML, like Gecko) "
        "Chrome/120.0.0.0 "
        "Safari/537.36"
    ),
    "Accept": (
        "application/json,"
        "text/plain,*/*"
    ),
    "Referer": TWSE_INDEX_URL
}

YAHOO_CHUNK_SIZE = 20
TWSE_CHUNK_SIZE = 40
MONITOR_MAX_AGE_SECONDS = 20 * 60
# Yahoo documents 20 minutes for both .TW and .TWO. A Yahoo one-minute bar
# is labelled by bucket start, so allow only one additional completed bucket.
TW_YAHOO_DELAY_MINUTES = 20
TW_YAHOO_MAX_AGE_SECONDS = (TW_YAHOO_DELAY_MINUTES + 1) * 60


@dataclass(frozen=True)
class PriceQuote:
    ticker: str
    market: str
    price: float
    source: str
    quoted_at: str
    display_name: str = ""
    session_type: str = ""
    metadata: dict | None = None
    # Monitor-only observation; never replaces or gets serialized with the
    # exchange's own quoted_at.
    _batch_received_at: datetime | None = field(default=None, repr=False, compare=False)

    def to_dict(self):
        payload = asdict(self)
        del payload["_batch_received_at"]
        return payload


def safe_float(value, default=None):
    try:
        if value is None:
            return default

        if isinstance(value, str):
            value = (
                value.strip()
                .replace(",", "")
            )

            if value in {
                "",
                "-",
                "--",
                "null",
                "None"
            }:
                return default

        result = float(value)

        if not math.isfinite(result):
            return default

        if result <= 0:
            return default

        return result

    except (TypeError, ValueError):
        return default


def normalize_ticker(ticker, market):
    ticker = str(
        ticker or ""
    ).strip().upper()

    if market == "US":
        return ticker.replace(".", "-")

    return ticker


def utc_now():
    return datetime.now(timezone.utc)


def utc_now_string():
    return utc_now().isoformat()


def normalize_timestamp(index_value):
    try:
        timestamp = pd.Timestamp(
            index_value
        )

        if pd.isna(timestamp) or timestamp.tzinfo is None:
            return None
        return timestamp.tz_convert("UTC").isoformat()

    except (ValueError, TypeError, OverflowError):
        return None


def parse_twse_timestamp(item):
    # A missing time is not evidence of a current quote.
    dt = str(item.get("d") or "").strip()
    tm = str(item.get("t") or "").strip()
    if dt and tm:
        try:
            return datetime.strptime(f"{dt} {tm}", "%Y%m%d %H:%M:%S").replace(
                tzinfo=TAIPEI).astimezone(timezone.utc).isoformat()
        except ValueError:
            return None
    epoch = str(item.get("tlong") or "").strip()
    if len(epoch) != 13 or not epoch.isascii() or not epoch.isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(epoch) / 1000, tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def official_taiwan_day(value):
    if not isinstance(value, str):
        return None
    raw = value.strip().replace("/", "").replace("-", "")
    if len(raw) == 7 and raw.isascii() and raw.isdigit():  # ROC YYYYMMDD equivalent
        raw = str(int(raw[:3]) + 1911) + raw[3:]
    try:
        return datetime.strptime(raw, "%Y%m%d").date().isoformat() if len(raw) == 8 else None
    except ValueError:
        return None


def valid_monitor_trade(quote, checked_at, session_date, *, regular_window=None):
    if quote.source == "yahoo_fast_info" or not checked_at.tzinfo:
        return False
    try:
        stamp = datetime.fromisoformat(quote.quoted_at)
    except (TypeError, ValueError):
        return False
    if not stamp.tzinfo or stamp.astimezone(checked_at.tzinfo).date().isoformat() != session_date:
        return False
    if regular_window is not None and not regular_window[0] <= stamp < regular_window[1]:
        return False
    if checked_at.date().isoformat() != session_date:
        return False
    max_age = TW_YAHOO_MAX_AGE_SECONDS if quote.market == "TW" and quote.source == "yahoo_1m" else MONITOR_MAX_AGE_SECONDS
    return 0 <= (checked_at - stamp).total_seconds() <= max_age


def get_twse_channel(ticker):
    ticker = str(
        ticker or ""
    ).strip().upper()

    if ticker.endswith(".TWO"):
        code = ticker[:-4]

        if code:
            return f"otc_{code}.tw"

    if ticker.endswith(".TW"):
        code = ticker[:-3]

        if code:
            return f"tse_{code}.tw"

    return None


def extract_yfinance_ticker(
    downloaded_data,
    ticker
):
    if (
        downloaded_data is None
        or downloaded_data.empty
    ):
        return pd.DataFrame()

    # Slice first, then isolate just this symbol instead of copying the
    # entire market batch once per ticker. Flat/fallback frames still own data.
    df = downloaded_data

    if not isinstance(
        df.columns,
        pd.MultiIndex
    ):
        return df.copy()

    ticker = str(ticker)

    level_0 = [
        str(value)
        for value in df.columns.get_level_values(0)
    ]

    level_1 = [
        str(value)
        for value in df.columns.get_level_values(1)
    ]

    if ticker in level_1:
        return df.xs(
            ticker,
            level=1,
            axis=1
        ).copy()

    if ticker in level_0:
        return df.xs(
            ticker,
            level=0,
            axis=1
        ).copy()

    df = df.copy()
    price_fields = {
        "Open",
        "High",
        "Low",
        "Close",
        "Adj Close",
        "Volume"
    }

    if price_fields.intersection(
        set(level_0)
    ):
        df.columns = (
            df.columns.get_level_values(0)
        )

        return df

    if price_fields.intersection(
        set(level_1)
    ):
        df.columns = (
            df.columns.get_level_values(1)
        )

        return df

    return pd.DataFrame()


class PriceProvider:
    def __init__(self, *, clock=utc_now):
        self._clock = clock
        self.http = requests.Session()

        self.http.headers.update(
            HTTP_HEADERS
        )

        self._twse_session_primed = False

    def _prime_twse_session(self):
        if self._twse_session_primed:
            return

        try:
            self.http.get(
                TWSE_INDEX_URL,
                timeout=10
            )

        except requests.RequestException:
            # 首頁 Cookie 取得失敗時仍可直接呼叫 API。
            pass

        self._twse_session_primed = True

    def get_twse_mis_quotes(
        self,
        tickers,
        session_type="regular",
        now=None,
        max_age=300,
    ):
        quotes = {}

        ticker_to_channel = {}

        for raw_ticker in tickers:
            ticker = normalize_ticker(
                raw_ticker,
                "TW"
            )

            channel = get_twse_channel(
                ticker
            )

            if channel:
                ticker_to_channel[
                    ticker
                ] = channel

        if not ticker_to_channel:
            return quotes

        self._prime_twse_session()

        ticker_items = list(
            ticker_to_channel.items()
        )

        for start in range(
            0,
            len(ticker_items),
            TWSE_CHUNK_SIZE
        ):
            chunk = ticker_items[
                start:start + TWSE_CHUNK_SIZE
            ]

            channels = "|".join(
                channel
                for _, channel in chunk
            )

            try:
                response = self.http.get(
                    TWSE_MIS_URL,
                    params={
                        "ex_ch": channels,
                        "json": "1",
                        "delay": "0",
                        "_": str(
                            int(time.time() * 1000)
                        )
                    },
                    timeout=15
                )

                response.raise_for_status()

                payload = response.json()
                received_at = now if now is not None else self._clock()
                if not received_at.tzinfo:
                    continue

                msg_array = payload.get(
                    "msgArray",
                    []
                )

                if not isinstance(
                    msg_array,
                    list
                ):
                    continue

                for item in msg_array:
                    if not isinstance(item, dict):
                        continue

                    code = str(
                        item.get("c") or ""
                    ).strip()

                    exchange_code = str(
                        item.get("ex") or ""
                    ).strip().lower()

                    if not code or exchange_code not in {"otc", "tse"}:
                        continue

                    ticker = f"{code}.TWO" if exchange_code == "otc" else f"{code}.TW"
                    parsed_time = parse_twse_timestamp(item)
                    if not parsed_time or ticker not in {candidate for candidate, _ in chunk}:
                        continue
                    stamp = datetime.fromisoformat(parsed_time)
                    if stamp > received_at or stamp.astimezone(TAIPEI).date() != received_at.astimezone(TAIPEI).date():
                        continue
                    # Don't let an old MIS row suppress the existing delayed backup.
                    if (received_at - stamp).total_seconds() > max_age:
                        continue

                    price = safe_float(
                        item.get("z")
                    )

                    # 無最新成交價時，不使用委買／委賣價
                    # 假裝成成交價，直接交給 Yahoo 備援。
                    if price is None:
                        continue

                    display_name = str(
                        item.get("n") or ""
                    ).strip()

                    quotes[ticker] = PriceQuote(
                        ticker=ticker,
                        market="TW",
                        price=price,
                        source="twse_mis",
                        quoted_at=parsed_time,
                        display_name=display_name,
                        session_type=session_type,
                        metadata={
                            "exchange": (
                                exchange_code
                            ),
                            "reference_price": (
                                safe_float(
                                    item.get("y")
                                )
                            )
                        }
                    )

            except requests.RequestException as exc:
                print(
                    "⚠️ TWSE MIS 請求失敗："
                    f"{type(exc).__name__}"
                )

            except ValueError:
                print(
                    "⚠️ TWSE MIS 回傳格式錯誤"
                )

            except Exception as exc:
                print(
                    "⚠️ TWSE MIS 處理失敗："
                    f"{type(exc).__name__}: {exc}"
                )

        return quotes

    def get_yahoo_minute_quotes(
        self,
        tickers,
        market,
        session_type
    ):
        quotes = {}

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

        if not normalized_tickers:
            return quotes

        include_prepost = (
            market == "US"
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
                    prepost=include_prepost,
                    progress=False,
                    threads=False,
                    auto_adjust=False,
                    group_by="column",
                    timeout=20
                )
                # Observe this response before parsing rows or waiting for any
                # later batch, fast_info, or display-name enrichment.
                batch_received_at = self._clock()

            except Exception as exc:
                print(
                    "⚠️ Yahoo 1分鐘K批次下載失敗："
                    f"{type(exc).__name__}: {exc}"
                )

                continue

            if downloaded.empty:
                continue

            for ticker in chunk:
                try:
                    df = extract_yfinance_ticker(
                        downloaded,
                        ticker
                    )

                    if (
                        df.empty
                        or "Close" not in df.columns
                    ):
                        continue

                    close_values = pd.to_numeric(
                        df["Close"],
                        errors="coerce"
                    )

                    valid_close = (
                        close_values.dropna()
                    )

                    if valid_close.empty:
                        continue

                    latest_index = (
                        valid_close.index[-1]
                    )
                    quoted_at = normalize_timestamp(latest_index)
                    if quoted_at is None:
                        continue

                    latest_price = safe_float(
                        valid_close.iloc[-1]
                    )

                    if latest_price is None:
                        continue

                    latest_volume = None

                    if "Volume" in df.columns:
                        volume_values = pd.to_numeric(
                            df["Volume"],
                            errors="coerce"
                        )

                        if latest_index in volume_values.index:
                            raw_volume = volume_values.loc[
                                latest_index
                            ]

                            if not pd.isna(raw_volume):
                                latest_volume = float(
                                    raw_volume
                                )

                    quotes[ticker] = PriceQuote(
                        ticker=ticker,
                        market=market,
                        price=latest_price,
                        source="yahoo_1m",
                        quoted_at=quoted_at,
                        session_type=session_type,
                        metadata={
                            "prepost": (
                                include_prepost
                            ),
                            "minute_volume": (
                                latest_volume
                            ),
                            **({"provider_delay_minutes": TW_YAHOO_DELAY_MINUTES} if market == "TW" else {}),
                        },
                        _batch_received_at=batch_received_at,
                    )

                except Exception as exc:
                    print(
                        f"⚠️ {ticker} Yahoo 1分鐘K"
                        f"解析失敗："
                        f"{type(exc).__name__}: {exc}"
                    )

        return quotes

    def get_fast_info_quote(
        self,
        ticker,
        market,
        session_type
    ):
        ticker = normalize_ticker(
            ticker,
            market
        )

        try:
            fast_info = yf.Ticker(
                ticker
            ).fast_info

            price = safe_float(
                fast_info.get(
                    "last_price"
                )
            )

            if price is None:
                price = safe_float(
                    fast_info.get(
                        "regular_market_price"
                    )
                )

            if price is None:
                return None

            return PriceQuote(
                ticker=ticker,
                market=market,
                price=price,
                source="yahoo_fast_info",
                quoted_at=utc_now_string(),
                session_type=session_type,
                metadata={
                    "fallback": True
                }
            )

        except Exception as exc:
            print(
                f"⚠️ {ticker} fast_info "
                f"取得失敗："
                f"{type(exc).__name__}: {exc}"
            )

            return None

    def get_market_quotes(
        self,
        tickers,
        market,
        session_type
    ):
        market = str(
            market or ""
        ).strip().upper()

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

        quotes = {}

        if market == "TW":
            mis_quotes = (
                self.get_twse_mis_quotes(
                    normalized_tickers,
                    session_type=session_type
                )
            )

            quotes.update(
                mis_quotes
            )

        unresolved = [
            ticker
            for ticker in normalized_tickers
            if ticker not in quotes
        ]

        if unresolved:
            yahoo_quotes = (
                self.get_yahoo_minute_quotes(
                    unresolved,
                    market,
                    session_type
                )
            )

            quotes.update(
                yahoo_quotes
            )

        unresolved = [
            ticker
            for ticker in normalized_tickers
            if ticker not in quotes
        ]

        for ticker in unresolved:
            fast_info_quote = (
                self.get_fast_info_quote(
                    ticker,
                    market,
                    session_type
                )
            )

            if fast_info_quote:
                quotes[ticker] = (
                    fast_info_quote
                )

        # MIS 沒有成交價而改用 Yahoo 時沒有中文名稱，
        # 這裡用證交所／櫃買公開資料補上。
        if market == "TW":
            try:
                quotes = fill_missing_names(
                    self.http,
                    quotes
                )
            except Exception as exc:
                print(
                    "⚠️ 補台股中文名稱失敗，已略過："
                    f"{type(exc).__name__}: {exc}"
                )

        return quotes

    def get_completed_close_quotes(self, tickers, market, decision):
        close_at = datetime.fromisoformat(decision.regular_close_at)
        if datetime.fromisoformat(decision.local_time) <= close_at:
            return {}
        day = close_at.date().isoformat()
        stamp = close_at.astimezone(timezone.utc).isoformat()
        quotes = {}

        if market == "TW":
            for suffix, url, labels in (
                (".TW", TWSE_CLOSE_URL, ("Code", "ClosingPrice", "Name", "TradeVolume", "twse_official_day")),
                (".TWO", TPEX_CLOSE_URL, ("SecuritiesCompanyCode", "Close", "CompanyName", "TradingShares", "tpex_official_day")),
            ):
                wanted = {s for s in tickers if s.endswith(suffix)}
                if not wanted:
                    continue
                try:
                    response = self.http.get(url, timeout=10)
                    response.raise_for_status()
                    items = response.json()
                    if not isinstance(items, list):
                        continue
                except (requests.RequestException, ValueError):
                    continue
                code, close, name, volume, source = labels
                duplicate = set()
                for row in items:
                    if not isinstance(row, dict) or official_taiwan_day(row.get("Date")) != day:
                        continue
                    ticker = f"{row.get(code)}{suffix}"
                    if ticker not in wanted or ticker in duplicate:
                        continue
                    if ticker in quotes:
                        duplicate.add(ticker)
                        del quotes[ticker]
                        continue
                    price = safe_float(row.get(close))
                    if price is None or safe_float(row.get(volume)) is None:
                        continue
                    quotes[ticker] = PriceQuote(ticker, market, price, source, stamp,
                                                str(row.get(name) or ""), "regular",
                                                {"completed_close": True})
            # MIS can prove the auction before the two exchanges publish daily files.
            # Never use a pre-auction print or odd-lot/after-hours endpoint here.
            remaining = [ticker for ticker in tickers if ticker not in quotes]
            for ticker, q in self.get_twse_mis_quotes(remaining, max_age=960).items():
                if datetime.fromisoformat(q.quoted_at) == close_at:
                    quotes[ticker] = PriceQuote(ticker, market, q.price, "twse_mis_closing_print",
                                                q.quoted_at, q.display_name, "regular", {"completed_close": True})
            return quotes

        if market != "US":
            return {}
        for start in range(0, len(tickers), YAHOO_CHUNK_SIZE):
            chunk = tickers[start:start + YAHOO_CHUNK_SIZE]
            try:
                packet = yf.download(tickers=chunk, period="5d", interval="1d", prepost=False,
                                     progress=False, threads=False, auto_adjust=False, group_by="column", timeout=15)
            except Exception:
                # A missed close attempt is retried on the next bounded slot.
                continue
            for ticker in chunk:
                if not isinstance(packet.columns, pd.MultiIndex):
                    if len(chunk) != 1:
                        continue  # plain OHLCV columns cannot authenticate a ticker in a batch
                elif not any(ticker in packet.columns.get_level_values(level) for level in range(packet.columns.nlevels)):
                    continue
                rows = extract_yfinance_ticker(packet, ticker)
                if rows.empty or "Close" not in rows or rows.index[-1].date().isoformat() != day:
                    continue
                price = safe_float(rows["Close"].iloc[-1])
                volume = safe_float(rows["Volume"].iloc[-1]) if "Volume" in rows else None
                if price is not None and (volume is not None or ticker.startswith("^")):
                    quotes[ticker] = PriceQuote(ticker, market, price, "yahoo_completed_day", stamp,
                                                session_type="regular", metadata={"completed_close": True})
        return quotes

    def get_due_quotes(
        self,
        monitor_configs,
        due_decisions
    ):
        all_quotes = {}

        for market, decision in (
            due_decisions.items()
        ):
            market_tickers = []

            for config in monitor_configs:
                if config.get("market") != market:
                    continue

                ticker = normalize_ticker(
                    config.get("ticker"),
                    market
                )

                if (
                    ticker
                    and ticker not in market_tickers
                ):
                    market_tickers.append(
                        ticker
                    )

            if not market_tickers or not decision.should_run:
                continue

            if getattr(decision, "regular_close_at", None):
                market_quotes = self.get_completed_close_quotes(market_tickers, market, decision)
            else:
                decision_at = datetime.fromisoformat(decision.local_time)
                if not decision_at.tzinfo:
                    continue
                regular_window = None
                if market == "TW":
                    regular_window = get_exchange_session_times(TW_CALENDAR_NAME, decision_at.date(), TAIPEI)
                elif market == "US" and decision.session_type == "regular":
                    # A due request may finish after XNYS closes. An extended 1m
                    # timestamp is not a regular trade, even if just received.
                    regular_window = get_exchange_session_times(US_CALENDAR_NAME, decision_at.date(), NEW_YORK_TIMEZONE)
                candidates = self.get_market_quotes(market_tickers, market, decision.session_type)
                checked_at = self._clock()
                market_quotes = {}
                for ticker, quote in candidates.items():
                    # Missing Yahoo response evidence must never fall back to
                    # a later market-wide completion time.
                    received_at = quote._batch_received_at if quote.source == "yahoo_1m" else checked_at
                    if received_at is None or received_at.utcoffset() is None or received_at < decision_at:
                        continue
                    received_at = received_at.astimezone(decision_at.tzinfo)
                    if valid_monitor_trade(quote, received_at, decision.session_date, regular_window=regular_window):
                        market_quotes[ticker] = quote

            all_quotes.update(
                market_quotes
            )

        return all_quotes

    def close(self):
        self.http.close()
