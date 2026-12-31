import io
import re
from datetime import date
import time

import pandas as pd
import requests

from screener_common import register_tw_stock_name
from scripts.report_run_status import record_skip
from screener_config import HTTP_HEADERS, REPORT_DIR
from scripts.tpex_retry import tpex_read


# =========================================================================
# 台美股清單
# =========================================================================
TPEX_LIST_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
# Allow the daily quote file more than the former 20 s; no more than three calls.
TPEX_LIST_TIMEOUT = (10, 45)
TPEX_LIST_BACKOFF = (3, 8)


class DirectoryHTTPError(ValueError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"HTTP {status}")


def _tpex_roster(url):
    response = requests.get(url, headers=HTTP_HEADERS, timeout=TPEX_LIST_TIMEOUT)
    if response.status_code != 200:
        raise DirectoryHTTPError(response.status_code)
    items = response.json()
    if not isinstance(items, list):
        raise ValueError("上櫃名單格式不符")
    result = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("上櫃名單列格式不符")
        code = str(item.get("SecuritiesCompanyCode", "")).strip()
        if re.fullmatch(r"[0-9]{4}", code):
            name = next((str(item[k]).strip() for k in (
                "CompanyName", "SecuritiesCompanyName", "SecuritiesName", "公司名稱", "證券名稱"
            ) if item.get(k)), "")
            result[code + ".TWO"] = name
    if not result:
        raise ValueError("上櫃名單沒有可辨識的股票")
    return result


def saved_tpex_roster(report_dir, day):
    """Candidates only. A previous price or a long-dormant CSV is never today's bar."""
    from report_metrics import fresh_full_market, read_universe_json

    document = read_universe_json(report_dir)
    market = fresh_full_market(document, "TW", today=day)
    fields = (document or {}).get("fields")
    if not market or not isinstance(fields, list) or any(fields.count(k) != 1 for k in ("symbol", "name", "asOf")):
        return {}, None
    stamp = market["asOf"]
    try:
        if date.fromisoformat(stamp).isoformat() != stamp or stamp > day:
            return {}, None
    except (TypeError, ValueError):
        return {}, None
    symbol_i, name_i, day_i = (fields.index(k) for k in ("symbol", "name", "asOf"))
    # Full-market snapshots retain some stale rows (halted/delisted). Require
    # this symbol's own observation on the snapshot date, not just its suffix.
    result = {r[symbol_i]: r[name_i] for r in market["rows"]
              if isinstance(r, list) and len(r) > max(symbol_i, name_i, day_i)
              and isinstance(r[symbol_i], str) and re.fullmatch(r"[0-9]{4}\.TWO", r[symbol_i])
              and r[day_i] == stamp and isinstance(r[name_i], str)}
    return result, stamp


def get_tw_tickers(*, day=None, market_updates=None, report_dir=REPORT_DIR):
    tickers = []

    twse_url = (
        "https://www.twse.com.tw/"
        "exchangeReport/STOCK_DAY_ALL"
        "?response=open_data"
    )

    for attempt in range(3):
        try:
            response = requests.get(
                twse_url,
                headers=HTTP_HEADERS,
                timeout=20
            )

            if response.status_code != 200:
                print(
                    "⚠️ TWSE HTTP 狀態："
                    f"{response.status_code}"
                )
                time.sleep(2)
                continue

            df_twse = pd.read_csv(
                io.StringIO(response.text)
            )

            code_col = (
                "證券代號"
                if "證券代號" in df_twse.columns
                else df_twse.columns[0]
            )

            name_col = (
                "證券名稱"
                if "證券名稱" in df_twse.columns
                else None
            )

            for _, row in df_twse.iterrows():
                ticker = "?"
                try:
                    code = str(
                        row[code_col]
                    ).strip()

                    if (
                        len(code) != 4
                        or not code.isdigit()
                        or code.startswith("0")
                    ):
                        continue

                    ticker = f"{code}.TW"

                    if name_col:
                        register_tw_stock_name(
                            ticker,
                            row.get(name_col, "")
                        )

                    tickers.append(ticker)

                except Exception as exc:
                    record_skip("twse-list", ticker, exc)
                    continue

            break

        except Exception as exc:
            print(
                "⚠️ TWSE 讀取失敗 "
                f"({attempt + 1}/3)：{exc}"
            )
            time.sleep(2)

    try:
        otc = tpex_read(_tpex_roster, TPEX_LIST_URL, wait=time.sleep, delays=TPEX_LIST_BACKOFF,
                        extra=(requests.Timeout, requests.ConnectionError), retry_origin_5xx=True)
    except (ValueError, requests.RequestException) as exc:
        # The usual full-universe publisher already persists a separately
        # checked constituent list. No new fetch, cache or publication owner.
        from scripts.report_line_delivery import intended_day
        otc, stamp = saved_tpex_roster(report_dir, day or intended_day().isoformat())
        if otc:
            note = f"上櫃名單沿用 {stamp.replace('-', '/')}（{len(otc)} 檔），價格仍須通過本期掃描"
            print(f"⚠️ TPEx 名單取得失敗（{type(exc).__name__}）；{note}")
            if market_updates is not None:
                market_updates["TW"] = {"status": "updated", "rosterAsOf": stamp, "rosterCount": len(otc),
                                        "rosterSource": "universe-full", "rosterNote": note}
        else:
            print(f"⚠️ TPEx 名單取得失敗（{type(exc).__name__}），沒有可核對的近期上櫃名單")
    for ticker, name in otc.items():
        try:
            register_tw_stock_name(ticker, name)
        except (TypeError, ValueError) as exc:
            # The verified symbol is usable even if its display name is not.
            record_skip("tpex-list-name", ticker, exc)
        tickers.append(ticker)

    tickers = sorted(set(tickers))

    if not tickers:
        print(
            "⚠️ 無法取得台股清單，"
            "改用預設股票"
        )

        return [
            "2330.TW",
            "2317.TW",
            "2454.TW",
            "2603.TW",
            "0050.TW"
        ]

    print(
        f"📋 台股候選清單："
        f"{len(tickers)} 檔"
    )

    return tickers


def get_us_tickers():
    try:
        url = (
            "https://en.wikipedia.org/wiki/"
            "List_of_S%26P_500_companies"
        )

        response = requests.get(
            url,
            headers=HTTP_HEADERS,
            timeout=20
        )

        response.raise_for_status()

        table = pd.read_html(
            io.StringIO(response.text)
        )[0]

        tickers = [
            str(ticker)
            .strip()
            .upper()
            .replace(".", "-")
            for ticker in table[
                "Symbol"
            ].tolist()
        ]

        tickers = sorted(set(tickers))

        print(
            f"📋 美股候選清單："
            f"{len(tickers)} 檔"
        )

        return tickers

    except Exception as exc:
        print(
            f"⚠️ 美股清單取得失敗：{exc}"
        )

        return [
            "AAPL",
            "MSFT",
            "NVDA"
        ]
