"""
全市場 universe：台股上市＋上櫃普通股、美股各交易所普通股與 ADR 的選股指標，寫入 docs/report/universe.json
（scope: "full"；指標與 main.py 的每日掃描名單同一套 report_metrics.build_universe，只是名單擴大、RS 百分位在擴大後的
名單內計算），並附加 sector / industry / marketCap 欄。

  python -u scripts/build_universe_full.py [--markets TW,US] [--budget 2400] [--cache-dir .cache/universe-full]

由 .github/workflows/universe-full.yml 在每日報告成功後執行；日 K 運算副本存在 Actions cache，
永久副本由 kline_archive.py 接入獨立 orphan 分支（不進 main／Pages）。
格式見 scripts/universe_cache.py。資料來源與解析見 scripts/universe_sources.py。

每次執行
1. 當日行情：台股 證交所 STOCK_DAY_ALL ＋ 櫃買 tpex_mainboard_daily_close_quotes（失敗時改用 Yahoo 批次報價）；
   美股 Yahoo v7 quote 批次（每批 QUOTE_BATCH 檔）。
2. 名單：台股 t187ap03_L ＋ mopsfin_t187ap03_O（失敗時用 LIST_MAX_AGE_DAYS 天內的上次名單，再不行由當日行情推出）；
   美股 NasdaqTrader nasdaqlisted／otherlisted（失敗時改用 Nasdaq screener，再不行用上次名單）；
   Nasdaq screener 另提供 sector / industry / 市值（失敗時用 PROFILE_MAX_AGE_DAYS 天內的上次資料）。
   名單數量低於 MIN_LIST（上市 800、上櫃 500、美股 3000）視為來源異常：不採用，改走退路；
   沒有可用名單的市場本次不寫入（universe.json 保留該市場原本的內容），並以錯誤結束。
3. 完整快取的股票直接接上當日 K；缺口、價格調整（除權、減資、分割）與還沒有完整歷史的股票逐檔向 Yahoo chart
   請求（REQUEST_DELAY 間隔、429 退避、總時間 --budget 秒），沒做完的下次繼續。
4. 只輸出有完整歷史、近 5 個交易日有 K、近 20 根不是全部零成交的股票；某市場名單中有完整歷史的比例低於
   PUBLISH_COVERAGE（冷啟動尚未補齊）時不寫入該市場（保留原內容，選股頁仍顯示 main.py 的每日掃描名單）。
5. 逐市場寫入 universe.json：只替換這次建好的市場，其他市場原樣保留；內容沒變時不改檔。
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
import pandas as pd
from collections import Counter
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for path in (ROOT, os.path.join(ROOT, "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from scripts import us_decision_cache, us_taxonomy  # noqa: E402
from scripts import held_kline_recovery as recovery  # noqa: E402
from scripts import us_revision_evidence as us_revision  # noqa: E402
from scripts import us_listed_equity as listed_equity  # noqa: E402
import archive_block_age as block_age  # noqa: E402
import report_metrics  # noqa: E402
from tpex_retry import tpex_read
import universe_cache as uc  # noqa: E402
import universe_sources as src  # noqa: E402
from universe_eligibility_policy import STALE_TRADING_DAYS  # noqa: E402
from scripts import us_market_cap_basis as cap_basis  # noqa: E402
import us_universe_quality as us_quality  # noqa: E402
import twii_volume  # noqa: E402
import yahoo_splits  # noqa: E402
import kline_integrity as kline  # noqa: E402
import kline_instruments as instruments  # noqa: E402
import market_sessions as sessions  # noqa: E402
import kline_archive_hold_diagnostics as hold_diag  # noqa: E402
from market_holds import AdjustmentHold, archive_blocks, revision_detail, retired_guard_recheck, US_REVISION_RECHECK  # noqa: E402

TWSE_COMPANIES_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_COMPANIES_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
TWSE_DAY_ALL_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_DAILY_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
NASDAQ_LISTED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_LISTED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
NASDAQ_SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
YAHOO_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"

BENCHMARKS = report_metrics.MARKET_BENCHMARKS
MIN_LIST = {"TWSE": 800, "TPEx": 500, "US": 3000}
# Each NasdaqTrader file is checked on its own: nasdaqlisted.txt alone exceeds the US total, so an
# empty otherlisted.txt (2026-11-02) once dropped every NYSE / NYSE American / Arca stock.
MIN_US_PARTS = {"NASDAQ": 2000, "OTHER": 1500}
PUBLISH_COVERAGE = 0.9
LIST_MAX_AGE_DAYS = 14
PROFILE_MAX_AGE_DAYS = 45
DEFAULT_BUDGET_SECONDS = 2400
RETAINED_HISTORY_SECONDS = 30
LEGACY_OHL_RECHECK_LIMIT = 12
SHARES_HOLD = "sharesHold"  # state：股數已跳升、等待換發的股票
REQUEST_DELAY = 0.3
QUOTE_BATCH = 200
TW_BATCH_FALLBACK_MIN = 51
QUOTE_DELAY = 0.5
VERIFY_PER_RUN = 400
RECENT_US_AFTER_ADJUSTMENTS = 3
RECENT_US_RESERVATION_LIMIT = 64
FULL_RANGE = "2y"
RECENT_RANGE = "3mo"
RATE_LIMIT_WAITS = (30, 60, 120)
MAX_CONSECUTIVE_ERRORS = 25
PRUNE_UNLISTED_DAYS = 30
FULL_FIELDS = list(report_metrics.UNIVERSE_FIELDS) + list(report_metrics.UNIVERSE_PROFILE_FIELDS)
FULL_QUALITY_FIELDS = list(report_metrics.UNIVERSE_FIELDS) + [us_quality.FLAG] + list(report_metrics.UNIVERSE_PROFILE_FIELDS)
BROWSER_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


# =========================================================================
# 網路
# =========================================================================
class HttpError(RuntimeError):
    def __init__(self, status, url):
        super().__init__(f"HTTP {status}（{url.split('?')[0]}）")
        self.status = status


class RateLimited(HttpError):
    pass


def _us_cash_symbol(symbol):
    return not symbol.startswith("^") and market_of(symbol) == "US"


class Network:
    """curl_cffi（模擬 Chrome；Yahoo 與 api.nasdaq.com 需要）；沒有安裝時退回 requests。"""

    def __init__(self):
        try:
            from curl_cffi import requests as curl_requests

            self.session = curl_requests.Session(impersonate="chrome")
        except ImportError:
            import requests

            self.session = requests.Session()
            self.session.headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
            )

        self.crumb = None

    def _plain_session(self):
        """HTTP/1.1 requests session: the fallback when curl_cffi's HTTP/2 stream is reset (seen on TPEx)."""
        if getattr(self, "plain", None) is None:
            import requests

            self.plain = requests.Session()
            self.plain.headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
            )
        return self.plain

    def get(self, url, params=None, headers=None, timeout=30):
        try:
            response = self.session.get(url, params=params, headers=headers, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - transport errors differ between curl_cffi and requests
            # A transport failure (no HTTP status at all, e.g. "HTTP/2 stream reset") gets one more try over
            # plain HTTP/1.1; HTTP errors and rate limits below are not retried here.
            print(f"↻ {url.split('?')[0]}：{type(exc).__name__}，改用 HTTP/1.1 重試一次")
            response = self._plain_session().get(url, params=params, headers=headers, timeout=timeout)

        if response.status_code == 429:
            raise RateLimited(429, url)

        if response.status_code != 200:
            raise HttpError(response.status_code, url)

        return response

    def get_json(self, url, params=None, headers=None, timeout=30):
        response = self.get(url, params, headers, timeout)

        try:
            return response.json()
        except ValueError as exc:
            raise src.SourceFormatError(
                f"{url.split('?')[0]}：回應不是 JSON（前 120 字：{response.text[:120]!r}）"
            ) from exc

    def get_text(self, url, params=None, headers=None, timeout=30):
        return self.get(url, params, headers, timeout).text

    # ---- Yahoo
    def connect_yahoo(self):
        self.session.get("https://fc.yahoo.com/", timeout=20)
        response = self.session.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=20)
        crumb = (response.text or "").strip()

        if response.status_code == 429:
            raise RateLimited(429, "getcrumb")

        if response.status_code != 200 or not crumb or "<" in crumb:
            raise HttpError(response.status_code, "getcrumb")

        self.crumb = crumb

    def chart(self, symbol, range_):
        params = {"range": range_, "interval": "1d", "events": "div,splits" if _us_cash_symbol(symbol) else "splits", "includePrePost": "false"}

        if self.crumb:
            params["crumb"] = self.crumb

        return self.get_json(YAHOO_CHART_URL.format(symbol=symbol), params, timeout=30)

    def chart_period(self, symbol, start, end):
        """Same Yahoo OHLC basis, exact bounded history for permanent-archive backfill."""
        params = {"period1": int(start.timestamp()), "period2": int(end.timestamp()),
                  "interval": "1d", "events": "div,splits" if _us_cash_symbol(symbol) else "splits", "includePrePost": "false"}
        if self.crumb:
            params["crumb"] = self.crumb
        return self.get_json(YAHOO_CHART_URL.format(symbol=symbol), params, timeout=30)

    def cash_chart(self, symbol):
        url = YAHOO_CHART_URL.format(symbol=symbol)
        response = self.session.get(url, params={"range": "10y", "interval": "1d",
                                                "events": "div,splits", "includePrePost": "false"}, timeout=30)
        if response.status_code == 429:
            raise RateLimited(429, url)
        if response.status_code != 200:
            raise HttpError(response.status_code, url)
        return response.json()

    def quote(self, symbols):
        params = {
            "symbols": ",".join(symbols),
            "fields": "symbol,quoteType,marketState,regularMarketTime,regularMarketOpen,regularMarketDayHigh,"
                      "regularMarketDayLow,regularMarketPrice,regularMarketVolume,regularMarketPreviousClose,"
                      "sharesOutstanding,marketCap,exchangeTimezoneName",
        }

        if any(_us_cash_symbol(s) for s in symbols):
            params["fields"] += ",exDividendDate"
        if self.crumb:
            params["crumb"] = self.crumb

        return self.get_json(YAHOO_QUOTE_URL, params, timeout=30)


def with_retries(action, label, log, attempts=3, sleep=time.sleep, waits=(3, 10)):
    """名單、行情等單一請求：失敗重試；全部失敗回傳 (None, 最後的錯誤訊息)。"""
    error = None

    for attempt in range(attempts):
        try:
            return action(), None
        except Exception as exc:  # noqa: BLE001 - every source failure is logged and handled by a fallback
            error = f"{type(exc).__name__}: {exc}"
            log(f"⚠️ {label} 失敗（{attempt + 1}/{attempts}）：{error}")

            if attempt + 1 < attempts:
                sleep(waits[min(attempt, len(waits) - 1)])

    return None, error


def market_of(symbol):
    return report_metrics.market_of(symbol)


# =========================================================================
# 名單
# =========================================================================
def _age_days(fetched_at, today):
    try:
        return (datetime.fromisoformat(today).date() - datetime.fromisoformat(fetched_at[:10]).date()).days
    except (TypeError, ValueError):
        return 10 ** 6


def cached_part(lists_cache, key, today, max_age):
    part = (lists_cache or {}).get(key)

    if not isinstance(part, dict) or not isinstance(part.get("items"), dict) or not part["items"]:
        return None

    if _age_days(part.get("fetchedAt"), today) > max_age:
        return None

    return part


def load_tw_exchange(exchange, fetch, lists_cache, snapshot, today, log, problems):
    """
    單一交易所（TWSE / TPEx）的公司名單：官方公司基本資料 → 上次名單（LIST_MAX_AGE_DAYS 天內）→ 當日行情推出。
    回傳 (items, source)；都不可用時 ({}, None)。
    """
    url = TWSE_COMPANIES_URL if exchange == "TWSE" else TPEX_COMPANIES_URL
    minimum = MIN_LIST[exchange]
    unknown = set()
    payload, error = fetch(url)

    if payload is not None:
        try:
            items = src.parse_tw_companies(payload, exchange, unknown)
        except src.SourceFormatError as exc:
            items, error = {}, str(exc)

        if unknown:
            log(f"⚠️ {exchange} 未知產業別代碼：{', '.join(sorted(unknown))}（產業別留空，請補 TW_INDUSTRY_NAMES）")

        if len(items) >= minimum:
            return items, url.rsplit("/", 1)[-1]

        if payload is not None and not error:
            error = f"只有 {len(items)} 檔（門檻 {minimum}）"

    problems.append(f"{exchange} 公司基本資料不可用：{error}")
    cached = cached_part(lists_cache, exchange, today, LIST_MAX_AGE_DAYS)

    if cached is not None:
        log(f"↩️ {exchange} 改用 {cached.get('fetchedAt')} 的名單（{len(cached['items'])} 檔）")
        return cached["items"], f"cache {cached.get('fetchedAt')}"

    derived = src.tw_companies_from_quotes(snapshot, exchange)

    if len(derived) >= minimum:
        log(f"↩️ {exchange} 改由當日行情推出名單（{len(derived)} 檔，沒有產業別與股數）")
        return derived, "daily quotes"

    return {}, None


def us_parts(items):
    """(Nasdaq, NYSE/other) counts; None when the list carries no exchange (Nasdaq screener)."""
    exchanges = Counter(item.get("exchange") for item in items.values())
    if not any(exchanges.get(key) for key in exchanges if key):
        return None
    return exchanges.get("NASDAQ", 0), sum(count for key, count in exchanges.items() if key and key != "NASDAQ")


def us_parts_missing(items):
    """Why an exchange-labelled US list is incomplete, or None."""
    parts = us_parts(items)
    if parts is None:
        return None
    nasdaq, other = parts
    if nasdaq < MIN_US_PARTS["NASDAQ"] or other < MIN_US_PARTS["OTHER"]:
        return f"Nasdaq {nasdaq} 檔、NYSE 等 {other} 檔（門檻 {MIN_US_PARTS['NASDAQ']}／{MIN_US_PARTS['OTHER']}）"
    return None


SEC_ISSUER_SCREEN = os.path.join("fundamentals", "us-market-progress.json")


def load_sec_blank_checks(report_dir, log=print, operating=None):
    """SEC submissions SIC 6770 receipts; unreadable evidence adds no exclusion. operating (set) collects the other SICs."""
    if not report_dir:
        return {}
    path = os.path.join(report_dir, SEC_ISSUER_SCREEN)
    try:
        with open(path, encoding="utf-8") as handle:
            progress = json.load(handle)
        receipts = src.sec_blank_check_issuers(progress)
        if operating is not None:
            operating |= src.sec_operating_symbols(progress)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        log(f"   SEC 空白支票（SIC 6770）收據不可用（{type(exc).__name__}）：不另外排除")
        return {}
    log(f"   SEC 空白支票（SIC 6770）收據：{len(receipts):,} 個代號")
    return receipts


def load_us_list(fetch_text, fetch_json, lists_cache, today, log, problems, *, current_screener=None,
                 sec_blank_checks=None, sec_operating=None, class_lookup=None):
    """NasdaqTrader → Nasdaq screener → 上次名單。回傳 (items, source, excluded counts)。"""
    excluded = {}
    nasdaq, error_a = fetch_text(NASDAQ_LISTED_URL)
    other, error_b = fetch_text(OTHER_LISTED_URL)

    if nasdaq is not None and other is not None:
        try:
            proofs = class_lookup(src.listed_class_candidates(nasdaq, other, today)) if class_lookup else {}
            items = src.parse_us_listed(nasdaq, other, excluded, current_screener=current_screener, today=today,
                                        sec_blank_checks=sec_blank_checks, sec_operating=sec_operating,
                                        proved_classes=proofs)
        except src.SourceFormatError as exc:
            items, error_a = {}, str(exc)

        missing = us_parts_missing(items) if items else None

        if len(items) >= MIN_LIST["US"] and not missing:
            return items, "nasdaqtrader", excluded

        error_a = error_a or (f"名單不完整：{missing}" if missing else f"只有 {len(items)} 檔（門檻 {MIN_LIST['US']}）")

    problems.append(f"NasdaqTrader 名單不可用：{error_a or error_b}")
    screener = fetch_json(NASDAQ_SCREENER_URL)
    cached = cached_part(lists_cache, "US", today, LIST_MAX_AGE_DAYS)

    # The screener short name can describe an issuer instead of its listed
    # instrument. It may corroborate active names in the last complete
    # directory, never independently authorize new securities during an outage.
    if screener and cached and cached.get("source") == "nasdaqtrader" and not us_parts_missing(cached["items"]):
        items = {}
        excluded = {}

        for symbol, row in screener.items():
            if symbol not in cached["items"]:
                continue
            reason = src.us_exclusion_reason(row.get("name") or "")

            if reason:
                excluded[reason] = excluded.get(reason, 0) + 1
                continue

            items[symbol] = cached["items"][symbol]

        if len(items) >= MIN_LIST["US"] and not us_parts_missing(items):
            log(f"↩️ 美股名單以 Nasdaq screener 核對上次完整交易所名錄（{len(items)} 檔）；來源中斷不增列新股別")
            return items, "nasdaq screener", excluded

    stale = us_parts_missing(cached["items"]) if cached is not None else None

    if stale:
        problems.append(f"上次美股名單也不完整，不採用：{stale}")
    elif cached is not None and cached.get("source") == "nasdaqtrader":
        log(f"↩️ 美股改用 {cached.get('fetchedAt')} 的名單（{len(cached['items'])} 檔）")
        return cached["items"], f"cache {cached.get('fetchedAt')}", {}

    return {}, None, excluded


# =========================================================================
# 主流程
# =========================================================================
class AdjustmentTelemetry:
    """One-run observation of the US equities blocked before planning. Never used as a gate."""
    def __init__(self, entries, today):
        self.blocked = {s for s, e in entries.items() if e.get("archiveAdjustmentBlocked")
                        and src.US_SYMBOL.fullmatch(s)}
        self.due = {s for s in self.blocked if uc.can_retry(entries[s], today)}
        self.queued = set()
        self.due_not_in_listing = set()
        self.fetched = set()
        self.time_deferred = set()
        self.proofs = set()
        self.revalidated_without_minor_proof = set()
        self.holds = {}
        self.stop = None

    def summary(self):
        waiting = self.queued - self.fetched - self.time_deferred
        return {"blockedAtStart": len(self.blocked), "dueByToday": len(self.due),
                "queued": len(self.queued), "dueNotQueued": len(self.due - self.queued),
                "dueNotInListing": len(self.due_not_in_listing),
                "dueListedNotQueued": len(self.due - self.queued - self.due_not_in_listing),
                "dueNotInListingSamples": sorted(self.due_not_in_listing)[:10],
                "refetched": len(self.fetched), "proofsWritten": len(self.proofs),
                "revalidatedWithoutMinorProof": len(self.revalidated_without_minor_proof),
                "heldByReason": dict(sorted(Counter(self.holds.values()).items())),
                "notReachedTimeBudget": len(self.time_deferred) + (len(waiting) if self.stop == "time-budget" else 0),
                "notReachedRateLimit": len(waiting) if self.stop == "rate-limit" else 0,
                "notReachedOther": len(waiting) if self.stop not in ("time-budget", "rate-limit") else 0}


def chart_queue(tasks, recent_us_missing):
    """Give already-due US session gaps some slots without raising request limits.

    Retain the order within adjustments, reserved gaps and remaining work.
    Only explicit current-session gaps move. No candidate is added or attempted twice.
    """
    recent = iter([symbol for symbol in tasks["recent"] if symbol in recent_us_missing][:RECENT_US_RESERVATION_LIMIT])
    queue, reserved = [], set()
    for index, symbol in enumerate(tasks["adjusted"], 1):
        queue.append((symbol, "full", "adjusted"))
        if index % RECENT_US_AFTER_ADJUSTMENTS == 0:
            gap = next(recent, None)
            if gap is not None:
                queue.append((gap, "recent", "recent"))
                reserved.add(gap)
    queue.extend((symbol, "full", "quality") for symbol in tasks["quality"])
    queue.extend((symbol, "recent", "recent") for symbol in tasks["recent"] if symbol not in reserved)
    queue.extend((symbol, "full", "new") for symbol in tasks["full"])
    queue.extend((symbol, "recent", "verify") for symbol in tasks["verify"])
    return queue, len(reserved)


class Run:
    def __init__(self, args, net=None, now=None, clock=time.monotonic, sleep=time.sleep, log=print):
        self.args = args
        self.net = net
        self.now = now or datetime.now(timezone.utc)
        self.today = self.now.date().isoformat()
        self.clock = clock
        self.sleep = sleep
        self.log = log
        self.split_rewrites = set()
        self.started = clock()
        self.deadline = self.started + args.budget
        self.cache_dir = args.cache_dir
        self.cash = us_decision_cache.Update(self.cache_dir)
        self.state = uc.load_state(self.cache_dir)
        if getattr(args, "archive_dir", None) and not getattr(args, "offline", False):
            # Legacy blocks have no original timestamp. Start observing them now;
            # retryAfter/full/last describe other events and cannot date this block.
            for symbol, entry in self.state["symbols"].items():
                if market_of(symbol) in args.markets and entry.get("archiveAdjustmentBlocked"):
                    entry.setdefault(block_age.BLOCKED_AT, block_age.stamp(self.now))
        self.lists_cache = uc.read_json(os.path.join(self.cache_dir, "lists.json"), {}) or {}
        self.problems = []
        self.warnings = []
        self.markets = [market for market in ("TW", "US") if market in args.markets]
        self.listing = {}
        self.list_info = {}
        self.stale_us = {}
        self.stale_us_observation = {}
        self.snapshots = {}
        self.twse_lag = None
        self.twse_fallback = {}
        self.tw_custody = None
        self.tw_published_close = {}
        self.calendars = {}
        self.bench = {}
        self.us_profiles = {}
        self.us_profiles_date = None
        self.quote_extra = {}
        self.proved_us_classes = {}
        self.roster_watch = {}
        self.quoted_roster_exits = []
        self.pending = {}
        self.stats = Counter()
        self.yahoo_ready = False
        self.yahoo_connect_stop = None
        self.chart_stopped = None
        self.adjustment_telemetry = AdjustmentTelemetry({}, self.today)
        self.agreement = []
        self.closures = {}

    # ---- helpers
    def time_left(self):
        return self.deadline - self.clock()

    def observed_at(self):
        return self.now + timedelta(seconds=max(0, self.clock() - self.started))

    def closed_dates(self, market):
        key = market.lower()
        if key not in self.closures:
            known = sessions.read_policy(os.path.join(self.cache_dir,sessions.POLICY_FILE)).get(key,{})
            primary = sessions.archive_primary(getattr(self.args,'archive_dir',None) or '',key,self.now)
            stats = sessions.snapshot_statistics((self.snapshots.get(market) or {}).get('bars',{}),self.listing.get(market) or {})
            prior_reviews = sessions.read_trading_policy(os.path.join(self.cache_dir,sessions.POLICY_FILE)).get(key,{})
            reviews = dict(prior_reviews)
            missing = {}
            evidence = sessions.classify_closures(stats,primary,known,trading=prior_reviews,reviews=reviews,
                market=key,missing=missing,official=sessions.archive_official_days(getattr(self.args,'archive_dir',None) or '',key,self.now))
            for day in set(evidence) & set(known):
                if not evidence[day]['observedSymbols']:
                    evidence[day] = known[day]
            self.closures[key] = evidence
            for day, item in evidence.items():
                if item['observedSymbols']:
                    self.log(f'市場休市 {market} {day}: {item["reasons"]}, 零量平盤 {item["flatZeroSymbols"]}/{item["eligibleSymbols"]}')
            policy = uc.read_json(os.path.join(self.cache_dir,sessions.POLICY_FILE),{}) or {}
            policy.update(version=1,generatedAt=self.now.isoformat(),threshold=sessions.CLOSURE_SHARE,method='calendar-session-guard-v3')
            part = policy.setdefault('markets',{}).setdefault(key,{})
            if primary:
                part['primary'] = {k:v for k,v in primary.items() if k != 'dates'}
            part['closedSessions'] = list(evidence.values())
            part['indexGapsWithTrading'] = list(reviews.values())
            part['missingSessions'] = list(missing.values())
            uc.write_json(os.path.join(self.cache_dir,sessions.POLICY_FILE),policy)
        return frozenset(self.closures[key])

    def fetch_json(self, url, params=None, headers=None, label=None):
        if url in (TPEX_DAILY_URL, TPEX_COMPANIES_URL):
            from requests import exceptions as http
            try:
                return tpex_read(lambda target: self.net.get_json(target, params, headers, timeout=60), url,
                                 wait=self.sleep, delays=(3, 10), extra=(http.Timeout, http.ConnectionError),
                                 retry_origin_5xx=True), None
            except (HttpError, OSError, src.SourceFormatError) as exc:
                # Report only the provider class; an invalid body or 429 is not retried.
                message = f"{type(exc).__name__}, status={getattr(exc, 'status', None) or '-'}"
                self.log(f"⚠️ {label or 'TPEx'} 失敗：{message}")
                return None, message
        return with_retries(lambda: self.net.get_json(url, params, headers, timeout=60), label or url, self.log,
                            sleep=self.sleep)

    def fetch_text(self, url, label=None):
        return with_retries(lambda: self.net.get_text(url, timeout=60), label or url, self.log, sleep=self.sleep)

    def entry(self, symbol):
        return uc.entry_of(self.state, symbol)

    def save(self):
        uc.save_state(self.cache_dir, self.state)
        uc.write_json(os.path.join(self.cache_dir, "lists.json"), self.lists_cache)

    # ---- 1. 當日行情（台股官方）
    def load_tw_snapshot(self):
        bars = {}
        dates = []
        sources = []
        loaded = []

        for url, parse, label in (
            (TWSE_DAY_ALL_URL, src.parse_twse_day_all, "證交所 STOCK_DAY_ALL"),
            (TPEX_DAILY_URL, src.parse_tpex_daily_quotes, "櫃買 daily_close_quotes"),
        ):
            payload, error = self.fetch_json(url, label=label)

            if payload is None:
                self.warnings.append(f"{label} 取得失敗：{error}")
                continue

            try:
                snapshot = parse(payload)
            except src.SourceFormatError as exc:
                self.warnings.append(str(exc))
                self.log(f"⚠️ {exc}")
                continue

            if not uc.session_done(snapshot["date"], "TW", self.now):
                self.log(f"⏳ {label} {snapshot['date']} 尚未收盤，略過")
                continue

            loaded.append((label, snapshot))
            self.log(f"📥 {label}：{len(snapshot['bars'])} 檔，資料日 {snapshot['date']}")

        # Both exchanges trade the same sessions: a feed older than the other one is stale (e.g. TWSE
        # STOCK_DAY_ALL still serving 10/22 on 10/27). Its stocks count as missing, so the Yahoo quote
        # fallback or per-stock recent history fills the session instead of silently keeping old bars.
        latest = max((snapshot["date"] for _, snapshot in loaded), default=None)
        for label, snapshot in loaded:
            if snapshot["date"] != latest:
                if snapshot["source"] == "TWSE STOCK_DAY_ALL":
                    self.twse_lag = (snapshot["date"], latest)
                message = f"{label} 資料日 {snapshot['date']} 落後 {latest}，視為未更新，嘗試備援"
                self.warnings.append(message)
                self.log(f"⚠️ {message}")
                continue
            bars.update(snapshot["bars"])
            dates.append(snapshot["date"])
            sources.append(label)

        self.snapshots["TW"] = {"bars": bars, "date": max(dates) if dates else None, "sources": sources}

    # ---- 2. 名單
    def load_lists(self):
        if "TW" in self.markets:
            fetch = lambda url: self.fetch_json(url, label=url.rsplit("/", 1)[-1])  # noqa: E731
            listing = {}
            info = {}

            for exchange in ("TWSE", "TPEx"):
                items, source = load_tw_exchange(
                    exchange, fetch, self.lists_cache, self.snapshots.get("TW"), self.today, self.log, self.warnings
                )
                info[exchange] = {"count": len(items), "source": source}

                if source and not source.startswith("cache") and source != "daily quotes":
                    self.lists_cache[exchange] = {"fetchedAt": self.today, "source": source, "items": items}

                listing.update(items)

            if not info["TWSE"]["count"]:
                self.problems.append("台股上市名單完全不可用（公司基本資料、近期名單與當日行情都沒有）：本次不更新台股")
                listing = {}
            elif not info["TPEx"]["count"]:
                # Like the US Nasdaq-only guard: a TWSE-only listing would pass the 90% check against itself
                # and publish a Taiwan market without any OTC stock.
                self.problems.append("台股上櫃名單完全不可用（公司基本資料、近期名單與當日行情都沒有）：本次不更新台股")
                listing = {}

            self.listing["TW"] = listing
            self.list_info["TW"] = info
            self.log(f"📋 台股名單：上市 {info['TWSE']['count']:,}（{info['TWSE']['source']}）、"
                     f"上櫃 {info['TPEx']['count']:,}（{info['TPEx']['source']}）")

            for exchange in ("TWSE", "TPEx"):
                items = [item for item in listing.values() if item.get("exchange") == exchange]
                with_industry = sum(1 for item in items if item.get("industry"))
                with_shares = sum(1 for item in items if item.get("shares"))
                info[exchange].update({"industry": with_industry, "shares": with_shares})
                self.log(f"   {exchange}：有產業別 {with_industry:,}、有已發行股數 {with_shares:,} / {len(items):,}")

                if items and with_shares < len(items) * 0.8:
                    self.warnings.append(
                        f"{exchange} 公司基本資料只有 {with_shares}/{len(items)} 檔取得已發行股數（欄位名稱可能改了），市值多為 null"
                    )

        if "US" in self.markets:
            screener = self.load_us_profiles() or {}
            sec_operating = set()
            items, source, excluded = load_us_list(
                lambda url: self.fetch_text(url, label=url.rsplit("/", 1)[-1]),
                lambda url: screener, self.lists_cache, self.today, self.log, self.warnings,
                current_screener=screener,  # never the cached profiles fallback
                sec_blank_checks=load_sec_blank_checks(getattr(self.args, "report_dir", None), self.log, sec_operating),
                sec_operating=sec_operating,
                class_lookup=self.load_us_classes,
            )

            if source == "nasdaqtrader" and getattr(self.args, "report_dir", None):
                prior = report_metrics.read_universe_json(self.args.report_dir)
                self.roster_watch = listed_equity.watch_candidates(
                    prior, report_metrics.fields_of(prior), items, self.today)

            if source == "nasdaqtrader":
                self.lists_cache["US"] = {"fetchedAt": self.today, "source": source, "items": items}

            if not items:
                self.problems.append("美股名單完全不可用（NasdaqTrader、Nasdaq screener 與近期名單都沒有）：本次不更新美股")

            self.listing["US"] = items
            exchanges = Counter(item.get("exchange") or "?" for item in items.values())
            self.list_info["US"] = {"count": len(items), "source": source, "excluded": excluded,
                                    "exchanges": dict(exchanges)}
            self.log(f"📋 美股名單：{len(items):,} 檔（{source}；交易所 {dict(exchanges)}；排除 {excluded}）")

        for market in self.markets:
            for symbol in self.listing.get(market, {}):
                self.entry(symbol)["seen"] = self.today

    def load_us_classes(self, candidates):
        self.proved_us_classes = listed_equity.resolve(
            candidates, self.today, uc.read_json(listed_equity.CACHE, {}) or {}, None)
        return self.proved_us_classes

    def load_us_profiles(self):
        """Nasdaq screener → {symbol: row}；同時更新 sector / industry / 股數的快取。"""
        payload, error = self.fetch_json(
            NASDAQ_SCREENER_URL,
            {"tableonly": "true", "download": "true", "limit": "0"},
            BROWSER_HEADERS,
            label="Nasdaq screener",
        )
        rows = {}

        if payload is not None:
            try:
                rows = src.parse_nasdaq_screener(payload)
            except src.SourceFormatError as exc:
                error = str(exc)

        if len(rows) >= MIN_LIST["US"]:
            profiles = {
                symbol: {
                    "sector": row["sector"],
                    "industry": row["industry"],
                    "shares": src.implied_shares(row["marketCap"], row["lastSale"]),
                    "cap": row["marketCap"],
                }
                for symbol, row in rows.items()
            }
            self.lists_cache["USProfiles"] = {"fetchedAt": self.today, "items": profiles}
            self.us_profiles = profiles
            self.us_profiles_date = self.today
            self.log(f"📥 Nasdaq screener：{len(rows)} 檔（sector／industry／市值）")
            return rows

        self.warnings.append(f"Nasdaq screener 不可用（{error or f'只有 {len(rows)} 檔'}）")
        cached = cached_part(self.lists_cache, "USProfiles", self.today, PROFILE_MAX_AGE_DAYS)

        if cached is not None:
            self.us_profiles = cached["items"]
            self.us_profiles_date = cached.get("fetchedAt")
            self.log(f"↩️ 美股產業與市值改用 {self.us_profiles_date} 的資料")
        else:
            self.log("⚠️ 美股產業與市值本次留空")

        return None

    # ---- 3. Yahoo：基準與報價
    def connect_yahoo(self):
        for number, wait in enumerate((0,) + RATE_LIMIT_WAITS):
            if wait:
                self.sleep(wait)

            try:
                self.net.connect_yahoo()
                self.yahoo_ready = True
                return True
            except Exception as exc:  # noqa: BLE001
                self.yahoo_connect_stop = "rate-limit" if isinstance(exc, RateLimited) else "source-unavailable"
                self.log(f"⚠️ Yahoo 連線失敗（{number + 1}）：{type(exc).__name__}: {exc}")

            if self.time_left() < 300:
                break

        self.warnings.append("Yahoo 無法連線：本次不抓日 K 歷史與美股報價")
        return False

    def load_benchmarks(self):
        for market in self.markets:
            symbol = BENCHMARKS[market]
            path = uc.bars_path(self.cache_dir, symbol)
            frame = uc.read_bars(path)

            if self.yahoo_ready:
                try:
                    payload = self.net.chart(symbol, FULL_RANGE)
                    rows, _, _ = src.parse_yahoo_chart(payload, symbol)
                    if market == "US":
                        self.cash.chart(symbol, payload, full=True)
                    if symbol == '^TWII':
                        rows = twii_volume.fill_yahoo_rows(symbol, rows, self.net.get_json, self.log)
                    fresh = uc.drop_unfinished(uc.frame_from_rows(rows), market, self.now)

                    if len(fresh) >= report_metrics.BENCH_MIN_BARS:
                        frame = uc.write_bars(path, fresh, keep=600, exclude_dates=self.closed_dates(market))
                except Exception as exc:  # noqa: BLE001
                    self.warnings.append(f"基準 {symbol} 下載失敗：{type(exc).__name__}: {exc}")

                self.sleep(REQUEST_DELAY)

            if market == "US" and not frame.empty:
                report_metrics.attach_benchmark(frame, self.cash.records.get(symbol))
            self.bench[market] = {"symbol": symbol, "close": frame["Close"] if not frame.empty else None}
            self.calendars[market] = uc.TradingCalendar(
                [day.strftime("%Y-%m-%d") for day in frame.index] if not frame.empty else []
            )

            if frame.empty:
                self.warnings.append(f"基準 {symbol} 沒有資料：相對強弱與 RS 百分位為 null，交易日以平日推算")

    def quote_bars(self, symbols, label):
        bars = {}
        failures = 0

        for start in range(0, len(symbols), QUOTE_BATCH):
            if self.time_left() < 60:
                self.warnings.append(f"{label}：時間不足，報價未取完")
                break

            batch = symbols[start:start + QUOTE_BATCH]

            try:
                response = self.net.quote(batch)
                bars.update(src.parse_yahoo_quotes(response, market_of))
                self.cash.quotes(response)
                failures = 0
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self.log(f"⚠️ {label} 第 {start // QUOTE_BATCH + 1} 批失敗：{type(exc).__name__}: {exc}")

                if failures >= 3:
                    self.warnings.append(f"{label} 連續失敗，停止取報價")
                    break

                self.sleep(RATE_LIMIT_WAITS[0] if isinstance(exc, RateLimited) else 3)

            self.sleep(QUOTE_DELAY)

        return bars

    def load_quote_snapshots(self):
        if not self.yahoo_ready:
            return

        if "US" in self.markets and self.listing.get("US"):
            names = sorted(self.listing["US"])
            # Pool at most 25 lookups with the normal snapshot (at most one
            # extra batch). Advance a whole page, not one name, per UTC date.
            watch = getattr(self, "roster_watch", {})
            offset = (25 * self.now.toordinal()) % len(watch) if watch else 0
            rotating = sorted(watch)
            extra = (rotating[offset:] + rotating[:offset])[:25]
            retrieved = self.quote_bars(names + extra, "Yahoo 美股報價")
            bars = {key: bar for key, bar in retrieved.items() if key in self.listing["US"]}
            self.quote_extra = {symbol: bar for symbol, bar in bars.items()}
            usable = {
                symbol: bar for symbol, bar in bars.items()
                if bar.get("quoteType") in (None, "EQUITY") and uc.session_done(bar["date"], "US", self.now)
            }
            dates = Counter(bar["date"] for bar in usable.values())
            as_of = dates.most_common(1)[0][0] if dates else None
            self.quoted_roster_exits = listed_equity.still_quoted(watch, retrieved, as_of)
            self.snapshots["US"] = {
                "bars": {symbol: bar for symbol, bar in usable.items() if bar["date"] == as_of},
                "date": as_of,
                "sources": ["Yahoo quote"],
            }
            self.log(f"📥 Yahoo 美股報價：{len(usable)} 檔可用，資料日 {as_of}")

        tw = self.snapshots.get("TW") or {}

        if "TW" in self.markets and self.listing.get("TW"):
            missing = sorted(symbol for symbol in self.listing["TW"] if symbol not in tw.get("bars", {}))

            if len(missing) >= TW_BATCH_FALLBACK_MIN:
                bars = self.quote_bars(missing, "Yahoo 台股報價（官方行情的退路）")
                usable = {s: b for s, b in bars.items() if uc.session_done(b["date"], "TW", self.now)}

                if usable:
                    merged = dict(tw.get("bars") or {})
                    merged.update(usable)
                    dates = Counter(bar["date"] for bar in merged.values())
                    self.snapshots["TW"] = {
                        "bars": merged,
                        "date": dates.most_common(1)[0][0],
                        "sources": (tw.get("sources") or []) + ["Yahoo quote"],
                    }

    # ---- 4. 套用當日行情、排出逐檔請求
    def plan(self):
        tasks = {"adjusted": [], "quality": [], "recent": [], "full": [], "verify": []}
        recent_us_missing = set()
        legacy_ohl_candidates = []
        self.early_ohl_rechecks = set()
        self.long_held = set()
        self.tail_reviews = set()
        if "US" in self.markets and getattr(self.args, "archive_dir", None):
            self.adjustment_telemetry = AdjustmentTelemetry(self.state["symbols"], self.today)
        suspect_us = set()
        orphan_candidates = {p.stem for p in (Path(self.cache_dir) / us_revision.PROOF_DIR).glob("*.json")}
        if "US" in self.markets:
            previous = report_metrics.read_universe_json(self.args.report_dir)
            candidates = us_quality.previous_candidates(previous, report_metrics.fields_of(previous))
            suspect_us = set(sorted(
                (symbol for symbol in candidates.intersection(self.listing.get("US") or {})
                 if uc.can_retry(self.entry(symbol), self.today)
                 and uc.verify_due({"verified": self.entry(symbol).get(us_quality.LAST_REVIEW)}, self.today)),
                key=lambda symbol: (self.entry(symbol).get("verified") or "", symbol),
            )[:VERIFY_PER_RUN])

        for market in self.markets:
            snapshot = self.snapshots.get(market) or {}
            calendar = self.calendars.get(market) or uc.TradingCalendar()
            closed = self.closed_dates(market)
            if snapshot.get('date') in closed:
                snapshot = {**snapshot,'bars':{},'date':None}

            if snapshot.get("date"):
                calendar.add(snapshot["date"])

            latest = snapshot.get("date")
            completed_us = (market == "US" and latest and uc.session_done(latest, "US", self.now)
                            and latest in sessions.exchange_sessions("us", latest, latest))
            listing = self.listing.get(market) or {}
            review_pool = set()
            if getattr(self.args, "archive_dir", None) and market in block_age.CALENDARS:
                # Age runs on the exchange clock, not the file timestamp or the last quote.
                held = {sym: self.entry(sym) for sym in listing if
                        self.state["symbols"].get(sym, {}).get("archiveAdjustmentBlocked")}
                aged, _ = block_age.overdue_entries(held, market, self.now, closed)
                self.long_held.update(sym for age, sym, _ in aged if age > 10)
                # One early review per block, then respect normal backoff. Only
                # consume a slot for a listed name with no outstanding proof.
                reasons = ({"us-source-revision"} if market == "US"
                           else {"inconsistent-history", "incomplete-history"})
                candidates = []
                # A new completed quote can trigger a bounded re-observation even
                # during a per-symbol *quality* cooldown. It is a queue hint, never
                # a candle or permission to clear a hold. No transport retry bypass.
                if market == "US" and completed_us:
                    for sym, entry in held.items():
                        bar = (snapshot.get("bars") or {}).get(sym) or {}
                        if (entry.get("archiveAdjustmentBlockReason") != "us-source-revision"
                                or not recovery.quality_recheck(entry, latest, bar)
                                or sym in orphan_candidates or entry.get(us_revision.STATE_KEY)
                                or entry.get(us_revision.MARK)
                                or (Path(self.cache_dir) / "archive-adjustments" / (sym + ".json")).exists()):
                            continue
                        review_pool.add(sym)
                        last = block_age.parsed_stamp(entry.get(recovery.ATTEMPT))
                        started = block_age.parsed_stamp(entry.get(block_age.BLOCKED_AT))
                        candidates.append((last or started or self.now, sym))
                for _, sym, started in aged:
                    entry = held[sym]
                    if ((entry.get("archiveAdjustmentBlockReason") in reasons or recovery.ATTEMPT in entry)
                            and sym not in orphan_candidates and not entry.get(us_revision.STATE_KEY)
                            and not entry.get(us_revision.MARK)
                            and not (Path(self.cache_dir) / "archive-adjustments" / (sym + ".json")).exists()):
                        review_pool.add(sym)
                        last = block_age.parsed_stamp(entry.get(recovery.ATTEMPT))
                        if (sym in self.long_held and not last) or uc.can_retry(entry, self.today):
                            candidates.append((last or started, sym))
                self.tail_reviews.update(list(dict.fromkeys(sym for _, sym in sorted(candidates)))[:recovery.LIMIT[market]])
            order = sorted(listing)

            if market == "US":
                order.sort(key=lambda symbol: -((self.us_profiles.get(symbol) or {}).get("cap") or 0))

            for symbol in order:
                entry = self.entry(symbol)
                archive_dir = getattr(self.args, "archive_dir", None)
                receipt_path = os.path.join(self.cache_dir, "archive-adjustments", symbol + ".json")
                has_proof = symbol in orphan_candidates
                if archive_dir and (has_proof or entry.get(us_revision.MARK) or entry.get(us_revision.STATE_KEY)
                                    or (entry.get(us_revision.RECOVERY) is True
                                        and not entry.get("archiveAdjustmentBlocked"))):
                    if us_revision.acknowledged(self.cache_dir, symbol, entry.get(us_revision.STATE_KEY),
                                                has_proof, self.applied_us_revisions()):
                        us_revision.proof_path(self.cache_dir, symbol).unlink(missing_ok=True)
                        entry.pop(us_revision.STATE_KEY, None)
                        entry.pop(us_revision.MARK, None)
                        if not entry.get("archiveAdjustmentBlocked"):
                            entry.pop(us_revision.RECOVERY, None)
                    else:
                        # A pending batch is sticky until that proof (not just the
                        # same ticker's older receipt) has reached the archive.
                        # A marker alone may be left by an older producer. Schedule
                        # full verification, but never promote it into proof.
                        if has_proof or entry.get(us_revision.STATE_KEY):
                            entry[us_revision.MARK] = True
                        if uc.can_retry(entry, self.today):
                            tasks["adjusted"].append(symbol)
                        continue
                if archive_dir and entry.get("archiveAdjustmentBlocked"):
                    if symbol in self.tail_reviews:
                        tasks["adjusted"].append(symbol)
                    elif symbol in review_pool:
                        continue  # wait for a bounded review slot
                    elif uc.can_retry(entry, self.today):
                        tasks["adjusted"].append(symbol)
                        if symbol in (snapshot.get("bars") or {}):
                            self.pending[symbol] = snapshot["bars"][symbol]
                    elif (market == "US" and symbol in getattr(self, "stale_us", {})
                          and retired_guard_recheck(entry, self.today)):
                        legacy_ohl_candidates.append(symbol)
                    continue
                if archive_dir and os.path.exists(receipt_path):
                    import kline_archive as archive
                    if archive.pending_adjustment(archive_dir, self.cache_dir, symbol):
                        if recovery.SPLIT in (uc.read_json(receipt_path) or {}):
                            # Restage the verified correction unchanged until acknowledged.
                            self.split_rewrites.add(symbol)
                            continue
                        if uc.can_retry(entry, self.today):
                            tasks["adjusted"].append(symbol)
                            if symbol in (snapshot.get("bars") or {}):
                                self.pending[symbol] = snapshot["bars"][symbol]
                        continue
                    # Only disposable cache receipts are retired, never archive records.
                    os.remove(receipt_path)
                    os.remove(receipt_path.removesuffix(".json") + ".csv")

                # A fresh listing can return after a long absence. An old archive
                # can also have no active hold (e.g. a rejected v7 snapshot).
                # Do not let an invalid snapshot's early continue or the verify
                # budget starve these. Recheck one complete Yahoo packet on the
                # ordinary adjusted lane, never clear cooldown or append a quote.
                # Bootstrap marks a copied stale CSV "verified" today; only
                # archiveAdjustmentChecked proves an actual full source check.
                if (market == "US" and archive_dir and symbol in getattr(self, "stale_us", {})
                        and uc.can_retry(entry, self.today) and entry.get("archiveAdjustmentChecked") != self.today):
                    tasks["adjusted"].append(symbol)
                    self.stats["US.staleRechecks"] += 1
                    continue

                if market == "US" and symbol in suspect_us:
                    # Give known outliers the ordinary chart evidence path first;
                    # its rate, time, archive proof and cooldown limits still apply.
                    # No ratio is inferred here, even if the split source is absent.
                    tasks["quality"].append(symbol)
                    if symbol in (snapshot.get("bars") or {}):
                        self.pending[symbol] = snapshot["bars"][symbol]
                    continue

                if uc.is_complete(entry) and not os.path.exists(uc.bars_path(self.cache_dir, symbol)):
                    entry.pop("full", None)  # 快取檔不見了：重建完整歷史

                if not uc.is_complete(entry):
                    if uc.can_retry(entry, self.today):
                        tasks["full"].append(symbol)
                    if symbol in (snapshot.get("bars") or {}):
                        self.pending[symbol] = snapshot["bars"][symbol]
                    continue

                bar = (snapshot.get("bars") or {}).get(symbol)

                if bar is not None:
                    # Validate before snapshot_action can normalize or append a quote.
                    if kline.violation({k: bar.get(k.lower()) for k in uc.PRICE_COLUMNS}):
                        raw = pd.DataFrame(
                            [{k: bar.get(k.lower()) for k in uc.PRICE_COLUMNS}],
                            index=pd.to_datetime([bar['date']]))
                        checked = kline.accept_frame(raw, symbol,
                            refetch=lambda symbol=symbol: (self.fetch_raw_chart_once(symbol, RECENT_RANGE),
                                             'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol, kline.utcnow()), now=self.now,
                            source_url='https://query1.finance.yahoo.com/v7/finance/quote',
                            retained_path=uc.bars_path(self.cache_dir, symbol))
                        if checked.empty:
                            continue
                        bar = dict(bar, quoteRepaired=True,
                                   **{k.lower():float(checked.iloc[-1][k]) for k in uc.PRICE_COLUMNS})
                    action, detail = uc.snapshot_action(entry, bar, calendar, market)

                    if action == "append":
                        path = uc.bars_path(self.cache_dir, symbol)
                        frame = uc.append_row(uc.read_bars(path), detail)
                        uc.record_frame(self.state, symbol, uc.write_bars(
                            path, frame, refetch=lambda symbol=symbol: self.fetch_raw_chart_once(symbol, RECENT_RANGE), now=self.now,
                            exclude_dates=closed), self.today)
                        self.stats[f"{market}.appended"] += 1
                        if market == "TW":
                            self.record_twse_quote(symbol, bar)
                    elif action == "adjusted":
                        self.log(f"🔁 {symbol}：{detail} → 整檔重抓")
                        self.pending[symbol] = bar
                        uc.mark_suspect(entry, self.today)
                        if uc.can_retry(entry, self.today):
                            tasks["adjusted"].append(symbol)
                        self.stats[f"{market}.adjusted"] += 1
                        continue
                    elif action == "gap":
                        self.pending[symbol] = bar
                        if uc.can_retry(entry, self.today):
                            tasks["recent"].append(symbol)
                            if completed_us and bar["date"] == latest and entry.get("last", "") < latest:
                                recent_us_missing.add(symbol)
                        self.stats[f"{market}.gap"] += 1
                        continue
                elif latest and entry.get("last", "") < latest and uc.can_retry(entry, self.today):
                    tasks["recent"].append(symbol)
                    if completed_us:
                        recent_us_missing.add(symbol)
                    self.stats[f"{market}.noSnapshot"] += 1
                    continue

                if not uc.can_retry(entry, self.today):
                    continue
                if uc.suspect(entry, self.today):
                    tasks["recent"].append(symbol)
                elif uc.verify_due(entry, self.today):
                    tasks["verify"].append(symbol)

        # Only already-eligible entries reach this queue. Work oldest observed
        # blocks first, preserving market/cap order on ties and for new requests.
        def adjustment_priority(symbol):
            # Existing holds keep their order. Proven stale dates sort ahead
            # of new adjustments instead of being lost at the budget boundary.
            entry = self.entry(symbol)
            started = block_age.parsed_stamp(entry.get(block_age.BLOCKED_AT)) if entry.get("archiveAdjustmentBlocked") else None
            stale_date = getattr(self, "stale_us", {}).get(symbol)
            if started:
                # Fair within the existing due queue: repeated failures on one very old
                # symbol cannot monopolize every new budget. No cooldown is shortened.
                last_try = block_age.parsed_stamp(entry.get("archiveFullReviewAttemptedAt"))
                return (0, max(started, last_try) if symbol in self.long_held and last_try else started)
            return (1, stale_date) if stale_date else (2, "")

        tasks["adjusted"].sort(key=adjustment_priority)
        # Keep ordinary due jobs ahead of the optional migration check. The
        # existing request budget and recent-US reservation still apply.
        early = sorted(legacy_ohl_candidates, key=adjustment_priority)[:LEGACY_OHL_RECHECK_LIMIT]
        self.early_ohl_rechecks = set(early)
        tasks["adjusted"].extend(early)
        if early:
            self.stats["US.legacyOhlQueued"] = len(early)
            self.log(f"US archive legacy OHL guard: {len(early)} bounded early rechecks queued (no hold cleared)")
        tasks["verify"].sort(key=lambda symbol: self.entry(symbol).get("verified") or "")
        tasks["quality"].sort(key=lambda symbol: self.entry(symbol).get("verified") or "")
        tasks["verify"] = tasks["verify"][:max(0, VERIFY_PER_RUN - len(tasks["quality"]))]
        queue, reserved_recent = chart_queue(tasks, recent_us_missing)
        self.log(
            f"🧮 逐檔請求：調整 {len(tasks['adjusted'])}、指標異常查證 {len(tasks['quality'])}、補近期 {len(tasks['recent'])}、"
            f"建完整歷史 {len(tasks['full'])}、輪流驗證 {len(tasks['verify'])}；"
            f"其中美股已收盤缺口取得 {reserved_recent} 個優先位置（總時限與冷卻不變）"
        )
        metrics = self.adjustment_telemetry
        metrics.queued = metrics.due.intersection(s for s, _, _ in queue)
        metrics.due_not_in_listing = (metrics.due - metrics.queued) - set(self.listing.get("US") or {})
        self.save()
        return queue

    # ---- 5. 逐檔請求
    def fetch_raw_chart_once(self, symbol, range_):
        # Explicit session bounds use the same 1d endpoint as the archive backfill.
        if isinstance(range_, tuple):
            payload = self.net.chart_period(symbol, *range_)
        else:
            payload = self.net.chart(symbol, range_)
        rows, events, meta = src.parse_yahoo_chart(
            payload, symbol, require_unique_daily=symbol == instruments.SYDNEY_INDEX)
        if meta.get("dataGranularity") not in (None, "1d") or (
            isinstance(range_, tuple) and meta.get("dataGranularity") != "1d"
        ):
            raise src.SourceFormatError(f"Yahoo chart {symbol}: expected daily bars")
        if isinstance(range_, tuple) and meta.get("symbol") != symbol:
            raise src.SourceFormatError(f"Yahoo chart {symbol}: retained history identity mismatch")
        if symbol in (instruments.SHANGHAI_INDEX, instruments.SYDNEY_INDEX) and rows:
            profile = instruments.INDEX_METADATA[symbol]
            if (meta.get('symbol') != symbol or meta.get('instrumentType') != 'INDEX'
                    or meta.get('exchangeTimezoneName') != profile['timezone']
                    or meta.get('currency') != profile['currency']):
                raise src.SourceFormatError(f'Yahoo chart {symbol}: index identity or venue mismatch')
        if _us_cash_symbol(symbol):
            self.cash.chart(symbol, payload, full=range_ != RECENT_RANGE)
        if market_of(symbol) == "US" and events:
            # Only the named stock can supply split evidence. Chart close is
            # already adjusted in the normal case; ambiguous inputs stay as-is.
            if meta.get("symbol") != symbol or meta.get("exchangeTimezoneName") != "America/New_York":
                raise src.SourceFormatError(f"Yahoo chart {symbol}: split event identity mismatch")
            events = [event for event in events if uc.session_done(event[0], "US", self.now)]
            rows, applied = yahoo_splits.reassess_rows(rows, events)
            for day, new, old in applied:
                self.log(f"Yahoo US split source: {symbol} {day} {new}:{old}, normalized pre-event prices")
        frame = pd.DataFrame([row[1:] for row in rows], index=pd.to_datetime([row[0] for row in rows]), columns=uc.PRICE_COLUMNS)
        if market_of(symbol) == "US" and range_ != RECENT_RANGE:
            frame.attrs[us_revision.ATTR] = us_revision.source_packet(payload,symbol)
        if symbol in getattr(self, "tail_reviews", ()):
            if market_of(symbol) == "TW":
                frame.attrs[us_revision.ATTR] = us_revision.source_packet(payload, symbol, taiwan=True)
            frame.attrs["splitEvents"] = events
        return frame

    def fetch_chart(self, symbol, range_, *, completed_market=None):
        """→ DataFrame；429 依 RATE_LIMIT_WAITS 退避重試，仍失敗丟 RateLimited。"""
        for wait in (0,) + RATE_LIMIT_WAITS:
            if wait:
                if self.time_left() < wait + 30:
                    break
                self.log(f"⏳ Yahoo 限流，等待 {wait} 秒")
                self.sleep(wait)

            try:
                market = completed_market or market_of(symbol)
                if (market == 'CN') != (symbol == instruments.SHANGHAI_INDEX):
                    raise ValueError('The Shanghai session policy requires the exact archive index')
                if (market == 'AU') != (symbol == instruments.SYDNEY_INDEX):
                    raise ValueError('The Sydney session policy requires the exact archive index')
                raw = self.fetch_raw_chart_once(symbol, range_)
                if symbol == '^TWII' and not raw.empty:
                    # Index-only archive refresh uses the chart, not Yahoo's v7 quote.
                    # The official conversion is a second line of defense for v8 zeros.
                    observations = [(day.strftime('%Y-%m-%d'), *values)
                                    for day, values in zip(raw.index, raw.itertuples(index=False, name=None), strict=False)]
                    filled = twii_volume.fill_yahoo_rows(
                        symbol, observations, lambda url: self.net.get_json(url), self.log)
                    if filled is not observations:
                        raw = pd.DataFrame([row[1:] for row in filled],
                            index=pd.to_datetime([row[0] for row in filled]), columns=uc.PRICE_COLUMNS)
                retry_packet = None

                def refetch():
                    nonlocal retry_packet
                    retry = self.fetch_raw_chart_once(symbol, range_)
                    retry_packet = retry.attrs.get(us_revision.ATTR)
                    return retry

                checked = kline.accept_frame(raw, symbol, refetch=refetch, now=self.now,
                    source_url='https://query1.finance.yahoo.com/v8/finance/chart/' + symbol,
                    retained_path=uc.bars_path(self.cache_dir, symbol))
                # CN is the exact Shanghai archive instrument, never a US stock cohort.
                if instruments.INDEX_METADATA.get(symbol, {}).get('bucket') == 'global' and market not in ('CN', 'AU'):
                    from scripts.recent_daily_sessions import completed_recent_frame, completed_sessions, foreign_index_exchange
                    days = completed_sessions(foreign_index_exchange(symbol), self.now, settle_minutes=30)
                    observed = sessions.analysis_prices(completed_recent_frame(checked, days), ())
                else:
                    closed = () if market in ('CN', 'AU') else self.closed_dates(market)
                    observed = sessions.analysis_prices(uc.drop_unfinished(checked, market, self.now), closed)
                if us_revision.ATTR in raw.attrs:
                    observed.attrs[us_revision.ATTR] = raw.attrs[us_revision.ATTR]
                if "splitEvents" in raw.attrs:
                    observed.attrs["splitEvents"] = raw.attrs["splitEvents"]
                if retry_packet is not None:
                    observed.attrs[us_revision.REFETCH_ATTR] = retry_packet
                return observed
            except RateLimited:
                continue

        raise RateLimited(429, symbol)

    def record_twse_quote(self, symbol, bar):
        # When STOCK_DAY_ALL was discarded, only the Yahoo batch can supply a .TW
        # snapshot. A carried close or a repair is not the original quote.
        if (self.twse_lag and symbol.endswith(".TW") and bar["date"] == self.twse_lag[1]
                and bar.get("close") and not bar.get("quoteRepaired")):
            self.twse_fallback[symbol] = "quote"

    def apply_pending(self, symbol, frame, *, daily=None):
        """逐檔抓完後，若官方／報價的當日 K 比 Yahoo 新就接上去。"""
        bar = self.pending.pop(symbol, None)

        if bar is None or frame.empty:
            return frame

        market = market_of(symbol)
        if market == "US" and not uc.session_done(bar["date"], market, self.now):
            return frame
        # Never compare a replacement quote to its own repair source.
        repaired = bool(kline.violation({k:bar.get(k.lower()) for k in uc.PRICE_COLUMNS}))
        if repaired:
            raw = pd.DataFrame([{k:bar.get(k.lower()) for k in uc.PRICE_COLUMNS}], index=pd.to_datetime([bar['date']]))
            checked = kline.accept_frame(raw, symbol, now=self.now,
                refetch=lambda: (frame, 'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol, kline.utcnow()),
                source_url='https://query1.finance.yahoo.com/v7/finance/quote')
            if checked.empty:
                return frame
            bar = dict(bar, **{k.lower():float(checked.iloc[-1][k]) for k in uc.PRICE_COLUMNS})

        # Compare the actual v8 daily Close (not Adj Close or cached rows) to
        # the v7 regularMarketPrice. Neither side includes extended trading.
        source = frame if daily is None or market != "US" else daily
        if (not (market == "US" and (repaired or bar.get("quoteRepaired"))) and bar.get("close")
                and bar["date"] in source.index.strftime("%Y-%m-%d")):
            yahoo = uc._volume_source_frame(source).loc[bar["date"]]
            difference = abs(bar["close"] / float(yahoo["Close"]) - 1)
            self.agreement.append((
                market, difference,
                (bar["volume"] / float(yahoo["Volume"])) if bar.get("volume") is not None and float(yahoo["Volume"]) > 0 else None,
            ))
            if market == "US" and difference > uc.PRICE_TOLERANCE:
                self.log(f"US sameDayCheck {symbol} {bar['date']}: regularMarketPrice={bar['close']} "
                         f"dailyClose={float(yahoo['Close'])} gap={difference:.3%} "
                         f"regularMarketTime={bar.get('regularMarketTime')} observedAt={self.observed_at().isoformat()}")

        summary = uc.summarize(frame)
        action, detail = uc.snapshot_action(
            summary, bar, self.calendars.get(market) or uc.TradingCalendar(), market, check_reference=False
        )

        if action == "append":
            if market == "TW" and not repaired:
                self.record_twse_quote(symbol, bar)
            return uc.append_row(frame, detail)

        return frame

    def applied_us_revisions(self):
        """Exact proof IDs acknowledged by the archive checked out for this run."""
        import kline_archive as archive
        if not hasattr(self, "_applied_us_revisions"):
            records = [e for e in kline.read_log(Path(self.args.archive_dir) / archive.LOG)["events"]
                       if e.get("reason") == us_revision.REASON]
            self._applied_us_revisions = {e["proofSha256"]: e["symbol"] for e in records}
        return self._applied_us_revisions

    def adjustment_source(self, symbol, frame):
        """Return a complete observed daily source and, only if proved, an archive correction."""
        import kline_archive as archive
        entry = self.entry(symbol)
        us_equity = market_of(symbol) == "US" and src.US_SYMBOL.fullmatch(symbol)
        pending = us_equity and (entry.get(us_revision.STATE_KEY) or us_revision.proof_path(self.cache_dir,symbol).exists())
        revision_held = us_equity and (entry.get(us_revision.RECOVERY) is True
            or (entry.get("archiveAdjustmentBlocked") is True
                and entry.get("archiveAdjustmentBlockReason") == "us-source-revision"))
        early = symbol in getattr(self, "early_ohl_rechecks", ())
        recovering_revision = pending or revision_held or early
        if recovering_revision:
            # A later missing/invalid packet may change the displayed hold code,
            # but cannot turn a source-revision retry into an archive rewrite.
            entry[us_revision.RECOVERY] = True

        long_held = symbol in getattr(self, "long_held", ())
        retained = archive.symbol_rows(self.args.archive_dir, symbol)
        if not retained:
            if long_held or symbol in getattr(self, "tail_reviews", ()):
                raise AdjustmentHold("archive-unusable", "No retained prefix for long-held recovery")
            if recovering_revision:
                raise AdjustmentHold("archive-unusable", "No retained prefix for a source-revision recovery")
            return frame, None  # nothing permanent to rewrite
        closed = self.closed_dates(market_of(symbol))
        archived = {row[0]: row for row in retained if row[0] not in closed}
        if not archived:
            raise AdjustmentHold("archive-unusable", "No trading sessions in retained archive")

        def observed(source):
            return {row[0]: row for row in archive.frame_rows(source)}

        def diagnosed(reason, message, old, source, *, comparison="archive/source"):
            # Build details only after a pre-existing hold decision; diagnostics cannot change it.
            error = AdjustmentHold(reason, message)
            try:
                error.diagnostic = hold_diag.compare(old, source() if callable(source) else source, comparison, reason)
            except Exception:
                error.diagnostic = None
            return error

        fresh = observed(frame)
        review = symbol in getattr(self, "tail_reviews", ())
        split_retry = False
        witness = entry.get("archiveRejectedClose")

        def safe_tail(packet, accepted):
            proof, tail = us_revision.checked_safe_tail(
                symbol, retained, packet, self.now, accepted=accepted, rejected_close=witness
            )
            receipt = proof["receipt"]
            self.log(f"US archive safe tail {symbol}: {receipt['closeMatch']}; "
                     f"{receipt['changedDays']}/{receipt['comparedDays']} retained sessions differ, "
                     f"preserved; appending {receipt['appendFrom']}..{receipt['appendThrough']}")
            return proof, tail

        if review and not pending:
            packet = frame.attrs.get(us_revision.ATTR)
            accepted = list(fresh.values())
            try:
                if us_equity:
                    gap = bool(us_revision.interior_dates(retained, self.now))
                    try:
                        if witness and not us_revision.policy.rejected_close_resolved(witness, archived, packet):
                            raise ValueError("close-mismatch")
                        proof, tail = us_revision.checked_candidate(
                            symbol, retained, packet, self.now, accepted=accepted,
                            version=us_revision.GAP_PROOF if gap else us_revision.RECENT_PROOF)
                        if revision_detail(entry) == "close-mismatch":
                            us_revision.policy.check_legacy_closes(archived, packet)
                    except ValueError as exc:
                        if gap or str(exc) not in ("close-mismatch", "ohl-outside-tolerance"):
                            raise
                        try:
                            proof, tail = safe_tail(packet, accepted)
                        except (ArithmeticError, KeyError, TypeError, ValueError) as rejected:
                            # An original OHL hold can still use the existing full
                            # history check. A failure of the new proof alone
                            # never authorizes a split rewrite or a gap fill.
                            if str(exc) == "ohl-outside-tolerance" and str(rejected) != "split-in-range":
                                raise exc from None
                            raise AdjustmentHold("us-source-revision", f"US source revision held: {rejected}") from rejected
                else:
                    tail = recovery.taiwan_tail(symbol, retained, packet, accepted, self.now, closed)
                    proof = None
                return uc.frame_from_rows(sorted(retained + tail)), proof
            except AdjustmentHold:
                raise
            except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                if not us_equity:
                    reason = "incomplete-history" if not fresh or max(fresh) <= max(archived) else "inconsistent-history"
                    raise diagnosed(reason, "Unverified Taiwan daily tail", archived, fresh) from exc
                if str(exc) not in ("split-in-range", "ohl-outside-tolerance"):
                    raise AdjustmentHold("us-source-revision", f"US source revision held: {exc}") from exc
                # Recheck OHL-only differences under the existing full proof.
                # A split requires a full history and a second observation.
                split_retry = str(exc) == "split-in-range"
                recovering_revision = True
                entry[us_revision.RECOVERY] = True
                long_held = True
        if archived.keys() - fresh.keys() or long_held:
            if self.time_left() < RETAINED_HISTORY_SECONDS:
                raise AdjustmentHold("insufficient-budget", "Insufficient budget for retained daily history")
            # range=max can omit individual sessions. Request the exact retained period once;
            # pad the leading UTC boundary to include the exchange-local opening session.
            first = min(min(archived), min(fresh)) if long_held and fresh else min(archived)
            start = datetime.fromisoformat(first).replace(tzinfo=timezone.utc) - timedelta(days=1)
            try:
                complete = self.fetch_chart(symbol, (start, self.now))
            except RateLimited:
                raise
            except Exception as exc:  # transport exceptions may contain query credentials
                raise AdjustmentHold("history-unavailable", f"Retained daily history unavailable ({type(exc).__name__})") from exc
            self.sleep(REQUEST_DELAY)
            if complete.empty:
                raise AdjustmentHold("history-unavailable", "Empty retained daily history")
            overlap = uc.compare_overlap(frame, complete)
            if overlap is None or not overlap["ok"] or complete.index[-1] < frame.index[-1]:
                raise diagnosed("inconsistent-history", "Daily history endpoints disagree or are stale",
                                fresh, lambda: observed(complete), comparison="source/period")
            frame, fresh = complete, observed(complete)
        missing = archived.keys() - fresh.keys()
        yahoo_dates = fresh.keys() & archived.keys()
        yahoo_complete = not missing  # no retained session needed an official fill-in
        if missing and market_of(symbol) == "TW":
            import tw_retained_official as official_gap
            if not hasattr(self, "_official_gap"):
                self._official_gap = official_gap.Source(self.args.archive_dir,
                    lambda url, **kw: self.net.get_json(url, **kw), self.time_left)
            try:
                extra, proofs = self._official_gap.recover(symbol, missing, archived, fresh, archive.normalize)
            except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, OSError) as exc:
                reason = str(exc) if isinstance(exc, official_gap.EvidenceError) else type(exc).__name__
                raise diagnosed("incomplete-history", f"Daily source missing {len(missing)} retained sessions "
                                     f"(first {min(missing)}); official evidence: {reason}", archived, fresh) from exc
            if extra:
                part = pd.DataFrame([[float(x) for x in r[1:]] for r in extra],
                                    index=pd.to_datetime([r[0] for r in extra]), columns=uc.PRICE_COLUMNS)
                frame = uc.clean(pd.concat([uc._volume_source_frame(frame), part]))
                frame.attrs[official_gap.ATTR] = proofs
                fresh = observed(frame)
                missing = archived.keys() - fresh.keys()
        if missing:
            raise diagnosed("incomplete-history", f"Daily source missing {len(missing)} retained sessions (first {min(missing)})", archived, fresh)

        if long_held:
            # A named full-range source that merely repeats the old last bar is not a
            # recovery. Demand the entire confirmed tail, without zero fills or inferring
            # delisting. Existing split, overlap and US revision proof checks still follow.
            market = market_of(symbol).lower()
            tip = max(archived)
            last = sessions.latest_completed_session(market, self.now, settle_minutes=15)
            required = {d for d in sessions.exchange_sessions(market, min(tip, last), last)
                        if tip < d <= last and d not in closed}
            if tip > last or not required <= fresh.keys():
                raise diagnosed("incomplete-history", "Long-held retry lacks completed daily sessions", archived, fresh)

        # Never reuse the old receipt's close or infer a split multiple. Read the original
        # close from permanent history and the replacement from the actual transport.
        day = max((d for d in archived if d in yahoo_dates), key=lambda d: abs(float(fresh[d][4]) / float(archived[d][4]) - 1))
        old, new = float(archived[day][4]), float(fresh[day][4])
        # An unchanged overlap normally needs no revision receipt. On a stale
        # rescue, still require an identified full Yahoo packet and a continuous
        # completed tail: a filtered row must not masquerade as a healed gap.
        if us_equity and symbol in getattr(self, "stale_us", {}):
            packet = frame.attrs.get(us_revision.ATTR)
            if not packet:
                raise AdjustmentHold("verification-required", "Missing named US daily source")
            tip = max(archived)
            required = [d for d in us_revision.completed(tip, self.now) if d > tip]
            if not required or sorted(d for d in fresh if d > tip) != required:
                raise AdjustmentHold("incomplete-history", "Missing or incomplete US daily tail")
        minor_source = us_equity and us_revision.policy.minor_overlap(archived, fresh)
        exact_recheck = recovering_revision and all(fresh[d] == row for d, row in archived.items())
        if split_retry:
            split = recovery.split_observation(symbol, retained, frame.attrs.get(us_revision.ATTR),
                                               frame.attrs.get("splitEvents", ()), list(fresh.values()), self.now, entry)
            if not split or len(self.split_rewrites) >= recovery.MAX_SPLITS:
                raise AdjustmentHold("us-source-revision", "US source revision held: split-in-range")
            frame = uc.frame_from_rows([r for r in fresh.values() if r[0] >= retained[0][0]])
            frame.attrs[recovery.SPLIT] = split
            return frame, archive.adjustment_comparison({"date": day, "oldClose": old, "newClose": new})
        if recovering_revision and not (minor_source or exact_recheck):
            # Neither cooldown expiry nor a Yahoo split indication authorizes
            # historical changes in this append-only lane. An official
            # adjustment workflow can separately provide rewrite evidence.
            packet = frame.attrs.get(us_revision.ATTR) or {}
            cause = ("split-in-range" if any(max(archived) < d for d in packet.get("splitDays", ()))
                     else "close-mismatch")
            raise AdjustmentHold("us-source-revision", f"US source revision held: {cause}")
        if minor_source or exact_recheck:
            version = us_revision.EXACT_PROOF if exact_recheck else us_revision.MINOR_PROOF
            accepted = archive.frame_rows(frame)
            def check(packet):
                try:
                    return us_revision.checked_candidate(
                        symbol, retained, packet, self.now, accepted=accepted, version=version
                    )
                except us_revision.policy.CloseMismatch:
                    if not (recovering_revision or symbol in getattr(self, "stale_us", {})):
                        raise
                    return safe_tail(packet, accepted)

            try:
                proof, tail = check(frame.attrs.get(us_revision.ATTR))
            except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                retry_packet = frame.attrs.get(us_revision.REFETCH_ATTR)
                # The ordinary integrity check repairs only the latest session. A
                # refetch may supply its proof, but only as one complete packet
                # matching every accepted retained/tail row, never a stitched proof.
                if not (retry_packet and accepted
                        and isinstance(exc, us_revision.policy.InvalidRevisionRow)
                        and exc.detail["scope"] == "source"
                        and exc.detail.get("date") == accepted[-1][0]):
                    raise AdjustmentHold("us-source-revision", f"US source revision held: {exc}") from exc
                try:
                    proof, tail = check(retry_packet)
                except (ArithmeticError, KeyError, TypeError, ValueError):
                    raise AdjustmentHold("us-source-revision", f"US source revision held: {exc}") from exc
                self.log(f"US archive source revision proven by complete Yahoo refetch {symbol}: {accepted[-1][0]}")
            if proof["version"] == us_revision.SAFE_TAIL_PROOF:
                return uc.frame_from_rows(retained + tail), proof
            if review:
                try:
                    us_revision.check_transition(retained, tail)
                except ValueError as exc:
                    raise AdjustmentHold("us-source-revision", f"US source revision held: {exc}") from exc
            receipt = proof["receipt"]
            if receipt.get("ohlBeyondMinor"):
                self.log(f"Archive OHL-only revision kept {symbol}: {receipt['changedDays']} retained sessions differ, "
                         f"closes within one tick; appending {receipt['appendFrom']}..{receipt['appendThrough']}")
            keep_earlier = [r for r in archive.frame_rows(frame) if r[0] < retained[0][0]]
            return uc.frame_from_rows(keep_earlier + retained + tail), proof
        if abs(new / old - 1) > uc.PRICE_TOLERANCE:
            return frame, archive.adjustment_comparison({"date": day, "oldClose": old, "newClose": new})
        changed = [d for d, row in archived.items() if fresh[d] != row]
        if changed and yahoo_complete and market_of(symbol) == "TW" and all(fresh[d][:5] == archived[d][:5] for d in changed):
            # Yahoo revises Taiwan session volume a few days later (e.g. without odd lots) while
            # OHLC stays identical. That is not a price adjustment: keep the permanent rows as
            # they are (no correction is returned) and stop holding the symbol for it. Histories
            # completed with official fill-ins still require an exact match.
            self.log(f"Archive volume-only revision kept {symbol}: {len(changed)} retained sessions "
                     f"({min(changed)}..{max(changed)})")
            return frame, None
        if changed:
            raise diagnosed("inconsistent-history", "Retained OHLCV differs without a price adjustment witness", archived, fresh)
        return frame, None  # stale receipt or corrupt rolling cache; source already matches archive

    def execute(self, queue):
        errors_in_row = 0
        done = 0
        metrics = self.adjustment_telemetry
        failed_minor = set()  # a rejected candidate cannot take another lane in this batch
        invalid_rows_logged = 0

        deferred = 0
        for index, (symbol, kind, reason) in enumerate(queue):
            if self.time_left() <= 0:
                metrics.stop = "time-budget"
                self.chart_stopped = f"時間預算用完，尚餘 {len(queue) - index} 檔下次繼續"
                break

            if symbol in failed_minor:
                continue
            entry = self.entry(symbol)
            # Leave the tail of the budget to ordinary updates. Starting another
            # blocked history check here would create a new cooldown for no fault
            # of the source, pushing the oldest names back for up to two weeks.
            if (reason == "adjusted"
                    and (entry.get("archiveAdjustmentBlocked") or symbol in getattr(self, "stale_us", {}))
                    and self.time_left() < RETAINED_HISTORY_SECONDS):
                if symbol in metrics.queued:
                    metrics.time_deferred.add(symbol)
                deferred += 1
                continue
            path = uc.bars_path(self.cache_dir, symbol)
            old = uc.read_bars(path)
            pending_minor = (entry.get(us_revision.MARK) or entry.get(us_revision.STATE_KEY) or
                             (market_of(symbol) == "US" and src.US_SYMBOL.fullmatch(symbol)
                              and us_revision.proof_path(self.cache_dir,symbol).exists()))
            requires_proof = reason == "adjusted" or pending_minor
            if pending_minor:
                kind = "full"  # a pending proof cannot take an ordinary incremental write

            tracked = symbol in metrics.queued
            if tracked:
                metrics.fetched.add(symbol)
            early_ohl = symbol in getattr(self, "early_ohl_rechecks", ())
            if early_ohl:
                # Persist only attempted requests, not unserved queue positions.
                # A transport failure leaves the earlier ordinary retry intact.
                if not retired_guard_recheck(entry, self.today):
                    continue
                entry[US_REVISION_RECHECK] = self.today
                self.save()
                self.stats["US.legacyOhlAttempted"] += 1
            if symbol in getattr(self, "tail_reviews", ()):
                entry[recovery.ATTEMPT] = block_age.stamp(self.observed_at())
            if reason == "adjusted" and symbol in getattr(self, "long_held", ()):
                entry["archiveFullReviewAttemptedAt"] = block_age.stamp(self.observed_at())
            try:
                frame = self.fetch_chart(symbol, FULL_RANGE if kind == "full" else RECENT_RANGE)
                errors_in_row = 0
            except RateLimited:
                metrics.stop = "rate-limit"
                if tracked:
                    metrics.holds[symbol] = "rate-limit"
                self.chart_stopped = f"Yahoo 持續限流（HTTP 429），尚餘 {len(queue) - index} 檔下次繼續"
                break
            except Exception as exc:  # noqa: BLE001 - one bad symbol never stops the run
                errors_in_row += 1
                if tracked:
                    metrics.holds[symbol] = "fetch-error"
                if not early_ohl:
                    uc.record_failure(self.state, symbol, self.today, f"{type(exc).__name__}: {exc}")
                self.stats["chart.failed"] += 1

                if errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                    self.chart_stopped = f"連續 {errors_in_row} 檔失敗（最後：{exc}），停止逐檔請求"
                    break

                self.sleep(REQUEST_DELAY)
                continue

            self.sleep(REQUEST_DELAY)

            if frame.empty:
                if tracked:
                    metrics.holds[symbol] = "empty-response"
                if not early_ohl:
                    uc.record_failure(self.state, symbol, self.today, "Yahoo 沒有日 K")
                self.stats["chart.empty"] += 1
                continue

            if kind == "recent" and old.empty:
                # 快取檔不見或損壞：近期資料不夠，整檔重抓
                try:
                    frame = self.fetch_chart(symbol, FULL_RANGE)
                    kind = "full"
                except Exception as exc:  # noqa: BLE001
                    uc.record_failure(self.state, symbol, self.today, f"{type(exc).__name__}: {exc}")
                    if isinstance(exc, RateLimited):
                        metrics.stop = "rate-limit"
                        self.chart_stopped = "Yahoo 持續限流（HTTP 429）"
                        break
                    continue
                self.sleep(REQUEST_DELAY)
            elif kind == "recent":
                check = uc.compare_overlap(old, frame)

                if check is not None and not check["ok"]:
                    self.log(f"🔁 {symbol}：{check['date']} 收盤差 {check['worst']:.2%} → 整檔重抓")
                    uc.mark_suspect(self.entry(symbol), self.today)
                    self.stats["chart.adjusted"] += 1
                    requires_proof = True

                    try:
                        frame = self.fetch_chart(symbol, FULL_RANGE)
                    except Exception as exc:  # noqa: BLE001
                        uc.record_failure(self.state, symbol, self.today, f"{type(exc).__name__}: {exc}")
                        if isinstance(exc, RateLimited):
                            metrics.stop = "rate-limit"
                            self.chart_stopped = "Yahoo 持續限流（HTTP 429）"
                            break
                        continue

                    self.sleep(REQUEST_DELAY)
                    kind = "full"
                elif check is None and uc.summarize(old)["last"] < uc.summarize(frame)["first"]:
                    # 缺口比近期資料還長：近期資料接不上，整檔重抓
                    try:
                        frame = self.fetch_chart(symbol, FULL_RANGE)
                        kind = "full"
                    except Exception as exc:  # noqa: BLE001
                        uc.record_failure(self.state, symbol, self.today, f"{type(exc).__name__}: {exc}")
                        continue
                    self.sleep(REQUEST_DELAY)

            archive_adjustment = None
            bound = False
            archive_dir = getattr(self.args, "archive_dir", None)
            comparison = uc.compare_overlap(old, frame)
            pending_receipt = uc.read_json(os.path.join(self.cache_dir, "archive-adjustments", symbol + ".json")) if archive_dir else None
            repairing = archive_dir and kind == "full" and (
                requires_proof or (comparison and not comparison["ok"])
                or pending_receipt or self.entry(symbol).get("archiveAdjustmentBlocked")
            )
            if repairing:
                import kline_archive as archive
                try:
                    frame, archive_adjustment = self.adjustment_source(symbol, frame)
                    bound = symbol in getattr(self, "tail_reviews", ())
                    if bound or (archive_adjustment and "packet" in archive_adjustment):
                        expected = archive.frame_rows(frame)[-uc.KEEP_BARS:]

                        def exact_rows(accepted, expected=expected, serialize=archive.frame_rows, symbol=symbol):
                            if serialize(accepted) != expected:
                                raise AdjustmentHold("us-source-revision" if market_of(symbol) == "US" else "inconsistent-history",
                                                     "Verified source changed at cache acceptance")

                        written = uc.write_bars(path, frame, now=self.now, verify_accepted=exact_rows,
                                                exclude_dates=self.closed_dates(market_of(symbol)))
                except (ValueError, RuntimeError, OSError) as exc:
                    if (isinstance(exc, AdjustmentHold) and exc.reason == "insufficient-budget"
                            and entry.get("archiveAdjustmentBlocked")):
                        # Budget ran out between the initial and retained-period requests.
                        if tracked:
                            metrics.holds[symbol] = exc.reason
                        deferred += 1
                        continue
                    if isinstance(exc, AdjustmentHold) and exc.reason == "us-source-revision":
                        failed_minor.add(symbol)
                    if not self.entry(symbol).get("archiveAdjustmentBlocked"):
                        self.entry(symbol)[block_age.BLOCKED_AT] = block_age.stamp(self.observed_at())
                    uc.record_failure(self.state, symbol, self.today, str(exc))
                    if symbol in getattr(self, "tail_reviews", ()):
                        # A transient malformed tail should not cost another two weeks.
                        entry["retryAfter"] = min(entry["retryAfter"], (self.now + timedelta(days=2)).date().isoformat())
                    self.entry(symbol)["archiveAdjustmentBlocked"] = True
                    self.entry(symbol)["archiveAdjustmentBlockReason"] = (
                        exc.reason if isinstance(exc, AdjustmentHold) else
                        "history-unavailable" if isinstance(exc, RateLimited) else "verification-required"
                    )
                    if self.entry(symbol)["archiveAdjustmentBlockReason"] == "us-source-revision":
                        self.entry(symbol)[us_revision.RECOVERY] = True
                    # No old details on a different/new hold without a fresh comparison.
                    entry.pop(hold_diag.KEY, None)
                    detail = hold_diag.project(getattr(exc, "diagnostic", None), entry["archiveAdjustmentBlockReason"])
                    if detail is not None:
                        entry[hold_diag.KEY] = detail
                        self.log(f"Archive hold detail {symbol}: {json.dumps(detail, allow_nan=False)}")
                    invalid = exc.__cause__
                    if isinstance(invalid, us_revision.policy.CloseMismatch):
                        entry["archiveRejectedClose"] = invalid.witness
                        self.log(f"US archive close mismatch {symbol}: {json.dumps(invalid.witness)}")
                    if (entry["archiveAdjustmentBlockReason"] == "us-source-revision"
                            and isinstance(invalid, us_revision.policy.InvalidRevisionRow)
                            and src.US_SYMBOL.fullmatch(symbol)):
                        if invalid_rows_logged < 128:
                            self.log(f"US archive invalid row {symbol}: {json.dumps(invalid.detail, sort_keys=True)}")
                        elif invalid_rows_logged == 128:
                            self.log("US archive invalid row details capped at 128; hold counts are unchanged")
                        invalid_rows_logged += 1
                    if tracked:
                        reason_code = self.entry(symbol)["archiveAdjustmentBlockReason"]
                        detail = str(exc.__cause__ or "")
                        if reason_code == "us-source-revision" and detail and all(
                            ch in "abcdefghijklmnopqrstuvwxyz-" for ch in detail
                        ):
                            reason_code += ":" + detail
                        metrics.holds[symbol] = reason_code
                    self.warnings.append(f"{symbol} 永久封存調整延後：{exc}")
                    if isinstance(exc, RateLimited):
                        metrics.stop = "rate-limit"
                        self.chart_stopped = "Yahoo 持續限流（永久封存歷史調整），停止逐檔請求"
                        break
                    continue
            minor = archive_adjustment and "packet" in archive_adjustment
            if minor or bound:
                # Do not merge unverified pending/rolling rows into the tail or use another packet.
                self.pending.pop(symbol, None)
            else:
                merged = uc.merge_full(old, frame) if kind == "full" else uc.merge_incremental(old, frame)
                merged = self.apply_pending(symbol, merged, daily=frame)
                written = uc.write_bars(path, merged, refetch=lambda symbol=symbol: self.fetch_raw_chart_once(symbol, RECENT_RANGE), now=self.now,
                                        exclude_dates=self.closed_dates(market_of(symbol)))
            uc.record_frame(self.state, symbol, written, self.today, full=kind == "full", verified=True)
            if (self.twse_lag and symbol.endswith(".TW") and not frame.empty
                    and frame.index[-1].strftime("%Y-%m-%d") == self.twse_lag[1]):
                # A successful daily recheck supersedes an earlier batch append;
                # an older chart, on the other hand, did not supply the latest bar.
                self.twse_fallback[symbol] = "daily"
            if reason == "quality":
                self.entry(symbol)[us_quality.LAST_REVIEW] = self.today
            if minor:
                archive.json_write(us_revision.proof_path(self.cache_dir, symbol), archive_adjustment)
                self.entry(symbol)[us_revision.STATE_KEY] = us_revision.object_id(archive_adjustment)
                self.entry(symbol)[us_revision.MARK] = True  # only after persisting the proof
                if early_ohl:
                    self.stats["US.legacyOhlProofs"] += 1
                if archive_adjustment["version"] == us_revision.EXACT_PROOF:
                    self.stats["US.exactOverlapProofs"] += 1
                if tracked:
                    metrics.proofs.add(symbol)
            elif archive_adjustment:
                archive.stage_adjustment(self.cache_dir, symbol, frame, archive_adjustment, self.now)
                if recovery.SPLIT in frame.attrs:
                    self.split_rewrites.add(symbol)
                    entry.pop(us_revision.RECOVERY, None)
            if repairing:
                if not minor:
                    self.entry(symbol).pop(us_revision.MARK, None)  # fully revalidated marker-only residue
                entry.pop(recovery.ATTEMPT, None)
                entry.pop(recovery.SPLIT, None)
                entry.pop("archiveRejectedClose", None)
                self.entry(symbol).pop("archiveFullReviewAttemptedAt", None)
                self.entry(symbol).pop(block_age.BLOCKED_AT, None)
                self.entry(symbol).pop("archiveAdjustmentBlocked", None)
                self.entry(symbol).pop("archiveAdjustmentBlockReason", None)
                self.entry(symbol).pop(hold_diag.KEY, None)
                self.entry(symbol)["archiveAdjustmentChecked"] = self.today
                if (minor or not archive_adjustment) and pending_receipt:
                    receipt_path = Path(self.cache_dir) / "archive-adjustments" / (symbol + ".json")
                    receipt_path.unlink(missing_ok=True)
                    receipt_path.with_suffix(".csv").unlink(missing_ok=True)
                if tracked and not minor:
                    # The normal accept/clear path completed, possibly with a regular adjustment.
                    metrics.revalidated_without_minor_proof.add(symbol)
            self.stats[f"chart.{reason}"] += 1
            done += 1

            if done % 200 == 0:
                self.save()
                self.log(f"… 已完成 {done}/{len(queue)} 檔（剩 {self.time_left():.0f} 秒）")

        self.stats["chart.adjustmentBlocked"] = sum(
            bool(entry.get("archiveAdjustmentBlocked")) for entry in self.state["symbols"].values()
        )
        self.log(f"永久封存調整待復原：{self.stats['chart.adjustmentBlocked']} 檔（含冷卻中）")
        if deferred:
            self.warnings.append(f"封存查核時間預算不足：延後 {deferred} 檔，保留原冷卻期限")
        if self.chart_stopped:
            self.warnings.append(self.chart_stopped)

        self.save()

    # ---- 6. 輸出
    def tw_shares(self, symbol, item, close):
        """
        已發行股數。面額變更登記後，公司基本資料的股數會比新股換發早好幾天跳升；換發前股價仍是舊面額，
        直接相乘會讓市值膨脹數倍。集保總股數（獨立來源）仍是舊股數時沿用舊股數，直到股價反向變動、
        官方分割事件生效或集保更新。集保每週才更新，所以換發日記在快取，不必等集保。
        """
        listed = item.get("shares")
        if self.tw_custody is None:
            document = uc.read_json(os.path.join(self.args.report_dir, "tw-chips.json"))
            self.tw_custody = src.custody_shares(document)
            published = report_metrics.read_universe_json(self.args.report_dir) or {}
            fields = report_metrics.fields_of(published) if published else []
            rows = ((published.get("markets") or {}).get("TW") or {}).get("rows") or []
            self.tw_published_close = {row[0]: row[fields.index("close")] for row in rows} if "close" in fields else {}
        custody_day, custody = self.tw_custody.get(symbol, (None, None))
        multiple = src.pending_split_multiple(listed, custody, item.get("par"))
        entry = self.entry(symbol)
        if multiple is None or not close:
            if multiple is None:
                entry.pop(SHARES_HOLD, None)
            return listed
        hold = entry.get(SHARES_HOLD) or {}
        before = hold.get("close") or self.tw_published_close.get(symbol)
        effective = any(event["effectiveDate"] > custody_day and abs(event["priceFactor"] * multiple - 1) <= 0.02
                        for event in kline.tw_price_factors().get(symbol, ()))
        if hold.get("applied") or effective or (before and close * multiple ** 0.5 <= before):
            entry[SHARES_HOLD] = {"applied": hold.get("applied") or self.today}
            return listed
        entry[SHARES_HOLD] = {"close": close}
        self.log(f"台股股數待換發 {symbol}：公司基本資料 {listed:,}、集保 {custody_day} {custody:,}，"
                 f"市值沿用 1/{multiple:g} 的舊股數")
        return int(round(listed / multiple))

    def profile(self, market, symbol, close):
        if market == "TW":
            item = self.listing["TW"].get(symbol) or {}
            shares = self.tw_shares(symbol, item, close)
            return [None, item.get("industry"), int(round(shares * close)) if shares and close else None]

        profile = self.us_profiles.get(symbol) or {}
        shares = profile.get("shares") or (self.quote_extra.get(symbol) or {}).get("shares")
        cap = int(round(shares * close)) if shares and close else None
        return [profile.get("sector"), profile.get("industry"), cap]

    def vouched_us_movers(self, records):
        """Big 63-session movers re-fetched in full within VERIFY_DAYS and free of split-sized jumps."""
        vouched = set()
        for record in records:
            symbol = record["symbol"]
            entry = self.state["symbols"].get(symbol) or {}
            if ("r63" in us_quality.anomaly_fields(record["metrics"])
                    and not uc.verify_due({"verified": entry.get(us_quality.LAST_REVIEW)}, self.today)
                    and us_quality.steady_path(uc.read_bars(uc.bars_path(self.cache_dir, symbol))["Close"])):
                vouched.add(symbol)
        return vouched

    def build_market(self, market):
        listing = self.listing.get(market) or {}

        if not listing:
            return None

        entries = {symbol: self.state["symbols"].get(symbol) or {} for symbol in listing}
        complete = [symbol for symbol, entry in entries.items() if uc.is_complete(entry)]
        coverage = len(complete) / len(listing)

        if coverage < PUBLISH_COVERAGE:
            self.warnings.append(
                f"{market} 冷啟動中：完整歷史 {len(complete):,}/{len(listing):,} 檔（{coverage:.0%}，"
                f"門檻 {PUBLISH_COVERAGE:.0%}），本次不寫入，保留原本的名單"
            )
            return None

        as_of = Counter(entries[symbol]["last"] for symbol in complete).most_common(1)[0][0]
        calendar = self.calendars.get(market) or uc.TradingCalendar()
        cutoff = calendar.nth_last(as_of, STALE_TRADING_DAYS)
        reasons = Counter()
        eligible = []

        for symbol in sorted(listing):
            reason = uc.eligibility(entries[symbol], cutoff)

            if reason:
                reasons[reason] += 1
            else:
                eligible.append(symbol)

        names = {symbol: (item.get("name") or "") for symbol, item in listing.items()}
        universe = report_metrics.build_universe(
            eligible, market, uc.bars_dir(self.cache_dir), self.bench.get(market),
            name_fn=lambda symbol: names.get(symbol, ""), rank_listed=len(listing),
            cash_cache_dir=self.cache_dir,
        )
        records = universe["records"]
        reasons["other"] += len(eligible) - len(records)
        anomalies = (us_quality.guard(records, report_metrics.assign_rs_rank, report_metrics.RS_SCORE_FIELD,
                                      vouched=self.vouched_us_movers(records))
                     if market == "US" else {})
        rank_meta = universe.get("rsLiquidity")
        rank_warning = None
        if rank_meta is not None:
            report_metrics.apply_liquid_ranks(records)
            rank_day = universe["asOf"]
            eligible = sum(r["asOf"] == rank_day and r["metrics"]["rsRank"] is not None for r in records)
            denominator = report_metrics.liquidity.validate_coverage(rank_meta, len(listing), market.lower(),
                                                                      rank_day, eligible)
            publish_ranks = report_metrics.sufficient_rs_coverage(eligible, denominator)
            # The market snapshot may still carry valid chart/price rows. Do
            # not publish ranks belonging to an unverified or different session.
            for record in records:
                if not publish_ranks or record["asOf"] != rank_day:
                    record["metrics"]["rsRank"] = None
            rank_meta["evaluated"] = eligible if publish_ranks else 0
            if not publish_ranks:
                rank_warning = f"RS 百分位同日樣本 {eligible:,}/{denominator:,}，未達 90% 覆蓋或最少 {report_metrics.RS_RANK_MIN_COUNT} 檔，暫不發布排名。"
                self.log(f"{market} {rank_warning}")
        rows = [
            report_metrics.record_to_row(record) + ([anomalies.get(record["symbol"])] if anomalies else [])
            + self.profile(market, record["symbol"], record["close"])
            for record in records
        ]
        cap_reviews = {}
        taxonomy = None
        if market == "US":
            state = uc.read_json(listed_equity.CACHE) or {}
            prior = report_metrics.read_universe_json(self.args.report_dir) or {}
            previous = ((prior.get("markets") or {}).get("US") or {}).get("profileTaxonomy")
            taxonomy = us_taxonomy.apply(rows, FULL_QUALITY_FIELDS if anomalies else FULL_FIELDS,
                                         state.get(us_taxonomy.CACHE_KEY) or {}, previous)
            covers = uc.read_json(Path(ROOT) / cap_basis.CACHED_FILE) or {}
            if covers.get("issuers"):
                progress = uc.read_json(Path(self.args.report_dir) / "fundamentals/us-market-progress.json") or {}
                securities = {r["symbol"]: (r["close"], row[-1], r["asOf"]) for r, row in zip(records, rows, strict=True)}
                cap_reviews = cap_basis.reconcile(securities, covers, progress.get("tickerMap") or {})
                for r, row in zip(records, rows, strict=True):
                    decision = cap_reviews.get(r["symbol"]) or {}
                    if cap_basis.confirmed(decision, decision.get("marketCap"), r["close"], r["asOf"]):
                        row[-1] = decision["marketCap"]
        info = self.list_info.get(market) or {}
        label, note = describe(market, info, len(listing), len(rows), reasons, self.us_profiles_date)
        if rank_meta is not None:
            note += " RS 百分位：" + report_metrics.liquidity.description(rank_meta)
            if rank_warning is not None:
                note += " " + rank_warning
        if market == "TW" and self.twse_lag:
            old_day, target = self.twse_lag
            # Intersect with the final records: neither a successful HTTP response
            # nor a pre-existing cache hit is evidence of a published fallback.
            paths = Counter(self.twse_fallback.get(r["symbol"]) for r in records
                            if r["symbol"].endswith(".TW") and r["asOf"] == target)
            detail = (f"上市 STOCK_DAY_ALL 資料日 {old_day}，落後 {target}。"
                      f"本輪列出的 {target} 上市日線：Yahoo 批次報價 {paths['quote']:,} 檔、"
                      f"Yahoo 日 K 核驗流程 {paths['daily']:,} 檔、快取或其他核驗 {paths[None]:,} 檔。")
            note += " " + detail
            self.log(detail)
        if anomalies:
            note += f" {len(anomalies):,} 檔指標異常，暫不列入篩選或排名。"
        self.log(f"📊 {market} 全市場：名單 {len(listing):,}、輸出 {len(rows):,}、排除 {dict(reasons)}")

        # This is a snapshot of held adjustments for this listed cohort, not a
        # claim that every symbol was fetched or that any new bars were published.
        archive_dir = getattr(self.args, "archive_dir", None)
        manifest = uc.read_json(Path(archive_dir) / "manifest.json") if archive_dir else None
        archive_markets = manifest.get("markets") if isinstance(manifest, dict) else None
        blocks = (archive_blocks(entries, self.now.astimezone(timezone.utc).isoformat())
                  if isinstance(archive_markets, dict) and isinstance(archive_markets.get(market.lower()), dict) else None)
        return {
            **({"profileTaxonomy": taxonomy} if taxonomy else {}),
            **({"marketCapReview": cap_reviews} if cap_reviews else {}),
            **({"archiveAdjustmentBlocks": blocks} if blocks is not None else {}),
            **report_metrics.cash_statuses({"records": records}),
            **({"listedClassEvidence": {
                sym: {key: proof[key] for key in ("kind", "cik", "accession", "form", "filed", "checked",
                                                   "fileNumber", "title", "exchange")}
                for sym, proof in self.proved_us_classes.items() if sym in listing}}
               if market == "US" and getattr(self, "proved_us_classes", {}) else {}),
            **({"rosterWatch": self.roster_watch, "quotedRosterExits": self.quoted_roster_exits}
               if market == "US" and getattr(self, "roster_watch", None) else {}),
            **({"archiveStaleUS": self.stale_us_observation} if market == "US" and getattr(self, "stale_us_observation", None) else {}),
            "benchmark": universe["benchmark"],
            "asOf": universe["asOf"],
            "universe": label,
            "scope": "full",
            **({"rsLiquidity": rank_meta} if rank_meta is not None else {}),
            **({"profileTaxonomy": {"source": "TWSE / TPEx", "levels": ["industry"],
                                    "reason": "臺灣交易所原始產業別是單一層級，sector 留空並非分類遺失。"}} if market == "TW" else {}),
            "note": note + (" 產業分類採 TWSE／TPEx 官方單層產業別，無上層 sector。" if market == "TW" else ""),
            "counts": {
                "listed": len(listing),
                "rows": len(rows),
                "stale": reasons["stale"],
                "noVolume": reasons["noVolume"],
                "missing": reasons["missing"],
                "other": reasons["other"],
                **({"anomalies": len(anomalies)} if market == "US" else {}),
            },
            "rows": rows,
        }

    def prune(self):
        listed = set()

        for market in self.markets:
            listed.update(self.listing.get(market) or {})

        if not listed:
            return

        cutoff = (self.now - timedelta(days=PRUNE_UNLISTED_DAYS)).date().isoformat()

        for symbol, entry in list(self.state["symbols"].items()):
            if symbol in listed or market_of(symbol) not in self.markets:
                continue

            if (entry.get("seen") or "") < cutoff:
                path = uc.bars_path(self.cache_dir, symbol)
                archive_dir = getattr(self.args, "archive_dir", None)
                if archive_dir and os.path.exists(path):
                    import kline_archive as archive
                    retained = {r[0] for r in archive.symbol_rows(archive_dir, symbol)}
                    current = archive.read_rows(path)
                    if any(r[0] not in retained for r in current):
                        self.stats["pruneDeferredUntilArchived"] += 1
                        continue
                    receipt = os.path.join(self.cache_dir, "archive-adjustments", symbol + ".json")
                    if os.path.exists(receipt) and archive.pending_adjustment(archive_dir, self.cache_dir, symbol):
                        continue

                if os.path.exists(path):
                    os.remove(path)

                del self.state["symbols"][symbol]
                self.stats["pruned"] += 1


def agreement_summary(samples):
    """官方行情／Yahoo 報價與 Yahoo 日 K 同一天的收盤差與成交量比（中位數），供 Actions 日誌確認口徑一致。"""
    result = {}

    for market in ("TW", "US"):
        rows = [sample for sample in samples if sample[0] == market]

        if not rows:
            continue

        closes = sorted(sample[1] for sample in rows)
        volumes = sorted(sample[2] for sample in rows if sample[2] is not None)
        result[market] = {
            "samples": len(rows),
            "closeOff": sum(1 for value in closes if value > uc.PRICE_TOLERANCE),
            "volumeRatioMedian": round(volumes[len(volumes) // 2], 3) if volumes else None,
        }

    return result


def describe(market, info, listed, rows, reasons, profiles_date):
    """市場說明（顯示在選股頁）：範圍與檔數、排除了哪些。"""
    excluded = []

    if reasons.get("stale"):
        excluded.append(f"近 {STALE_TRADING_DAYS} 個交易日無 K 線（停牌、暫停交易等）{reasons['stale']:,} 檔")
    if reasons.get("noVolume"):
        excluded.append(f"近 20 日零成交 {reasons['noVolume']:,} 檔")
    if reasons.get("missing"):
        excluded.append(f"歷史日 K 尚未取得 {reasons['missing']:,} 檔")
    if reasons.get("other"):
        excluded.append(f"指標無法計算 {reasons['other']:,} 檔")

    tail = f"；排除{'、'.join(excluded)}" if excluded else ""

    if market == "TW":
        twse = (info.get("TWSE") or {}).get("count") or 0
        tpex = (info.get("TPEx") or {}).get("count") or 0
        label = (
            f"台股上市＋上櫃普通股（上市 {twse:,}、上櫃 {tpex:,} 檔）" if tpex
            else f"台股上市普通股（{twse:,} 檔；上櫃名單暫缺）"
        )
        note = (
            f"名單 {listed:,} 檔、列出 {rows:,} 檔{tail}。不含 ETF、TDR、特別股、權證與興櫃。"
            "產業別：證交所／櫃買中心公司基本資料；市值＝已發行普通股數×收盤價。"
        )
        return label, note

    label = f"美股 NYSE／NASDAQ／NYSE American 等交易所普通股與 ADR（{listed:,} 檔）"
    profile = "產業分類與市值：Nasdaq 股票篩選器；分類缺漏時依 SEC 同公司股別或明確產業代碼補上"

    if profiles_date:
        profile += f"，{profiles_date} 更新"
    else:
        profile += "，本次無資料"

    note = (
        f"名單 {listed:,} 檔、列出 {rows:,} 檔{tail}。不含 ETF、基金、權證、權利、單位、特別股、債券與 SPAC。"
        f"{profile}。相對強弱以 SPY（ETF）為基準；訊號事後表現比較同期 S&P 500 價格指數（^GSPC）。"
    )
    return label, note


def write_markets(report_dir, built, today, *, ages=None):
    """保留未建立市場的行情；封存阻擋診斷可獨立更新，內容沒變不改檔。"""
    existing = report_metrics.read_universe_json(report_dir)
    existing_fields = report_metrics.fields_of(existing) if existing else list(report_metrics.UNIVERSE_FIELDS)
    parts = {}

    for market in report_metrics.MARKET_BENCHMARKS:
        if market in built:
            entry = built[market]
            fields = FULL_QUALITY_FIELDS if (entry.get("counts") or {}).get("anomalies") else FULL_FIELDS
            parts[market] = (entry, fields)
        elif existing and isinstance((existing.get("markets") or {}).get(market), dict):
            parts[market] = (existing["markets"][market], existing_fields)

    if not parts:
        return None
    for market, age in (ages or {}).items():
        if market in parts:
            entry, fields = parts[market]
            parts[market] = ({**entry, block_age.FIELD: age}, fields)

    report_date = (existing or {}).get("reportDate") or max(
        (entry.get("asOf") or "" for entry, _ in parts.values()), default=None
    ) or today
    document = report_metrics.combine_universe_markets(parts, report_date=report_date)

    if existing:
        same = {key: value for key, value in existing.items() if key != "generatedAt"}
        new = {key: value for key, value in report_metrics._clean_json(document).items() if key != "generatedAt"}

        if json.dumps(same, sort_keys=True, ensure_ascii=False) == json.dumps(new, sort_keys=True, ensure_ascii=False):
            print("universe.json 內容沒有變動，不改檔")
            return None

    return report_metrics.write_universe_json(document, report_dir)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--markets", default="TW,US", help="TW,US（預設兩者）")
    parser.add_argument("--budget", type=float,
                        default=float(os.environ.get("UNIVERSE_BUDGET_SECONDS") or DEFAULT_BUDGET_SECONDS),
                        help="網路請求的總時間預算（秒）")
    parser.add_argument("--cache-dir", default=os.environ.get("UNIVERSE_CACHE_DIR") or os.path.join(ROOT, ".cache", "universe-full"))
    parser.add_argument("--report-dir", default=os.environ.get("ATLAS_REPORT_DIR") or os.path.join(ROOT, "docs", "report"))
    parser.add_argument("--offline", action="store_true", help="不連網路，只用快取（lists.json、bars/）重建輸出")
    parser.add_argument("--archive-dir", help="永久日 K 封存唯讀 checkout；調整時在原 Yahoo 預算內涵蓋舊年度")
    args = parser.parse_args(argv)
    args.markets = [part.strip().upper() for part in args.markets.split(",") if part.strip()]
    return args


def run(args, net=None, now=None, clock=time.monotonic, sleep=time.sleep, log=print):
    """→ (exit code, Run)。"""
    job = Run(args, net=net, now=now, clock=clock, sleep=sleep, log=log)
    os.makedirs(uc.bars_dir(job.cache_dir), exist_ok=True)

    if args.offline:
        for market in job.markets:
            key_items = {}
            if market == "TW":
                for exchange in ("TWSE", "TPEx"):
                    part = (job.lists_cache.get(exchange) or {}).get("items") or {}
                    key_items.update(part)
                job.list_info["TW"] = {
                    exchange: {"count": len((job.lists_cache.get(exchange) or {}).get("items") or {}), "source": "cache"}
                    for exchange in ("TWSE", "TPEx")
                }
            else:
                key_items = (job.lists_cache.get("US") or {}).get("items") or {}
                job.list_info["US"] = {"count": len(key_items), "source": "cache"}
                cached = job.lists_cache.get("USProfiles") or {}
                job.us_profiles = cached.get("items") or {}
                job.us_profiles_date = cached.get("fetchedAt")
            job.listing[market] = key_items
            frame = uc.read_bars(uc.bars_path(job.cache_dir, BENCHMARKS[market]))
            if market == "US" and not frame.empty:
                report_metrics.attach_benchmark(frame, job.cash.records.get(BENCHMARKS[market]))
            job.bench[market] = {"symbol": BENCHMARKS[market], "close": frame["Close"] if not frame.empty else None}
            job.calendars[market] = uc.TradingCalendar([day.strftime("%Y-%m-%d") for day in frame.index])
    else:
        net = job.net = net or Network()

        if "TW" in job.markets:
            job.load_tw_snapshot()

        job.load_lists()
        if getattr(args, "archive_dir", None) and job.listing.get("US"):
            from scripts.us_archive_staleness import report
            try:
                job.stats["archive.staleUS"] = report(
                    args.archive_dir, job.listing["US"], job.state["symbols"],
                    kline.read_log(), job.now, job.log, args.report_dir,
                    observation=job.stale_us_observation, recovery=job.stale_us)
            except (ImportError, OSError, ValueError) as exc:
                job.log(f"::warning::US archive freshness unavailable ({type(exc).__name__})")
        job.connect_yahoo()
        job.load_quote_snapshots()
        # Form the full cohort before any benchmark/stock cache write.
        job.load_benchmarks()
        queue = job.plan()

        if job.yahoo_ready:
            job.execute(queue)
            if "US" in job.markets:
                try:
                    job.cash.finish(job, REQUEST_DELAY, RateLimited)
                except Exception as exc:
                    job.log(f"US cash cache unavailable ({type(exc).__name__})")
        else:
            job.adjustment_telemetry.stop = job.yahoo_connect_stop
            job.save()

        job.prune()
        job.save()

    built = {}

    for market in job.markets:
        try:
            entry = job.build_market(market)
        except Exception as exc:  # noqa: BLE001 - one market failing keeps the other
            job.problems.append(f"{market} 輸出失敗：{type(exc).__name__}: {exc}")
            continue

        if entry is not None:
            built[market] = entry

    if not args.offline:
        job.save()  # the pending share-swap notes are written while building the TW rows

    ages = {}
    if getattr(args, "archive_dir", None) and not args.offline:
        at = job.observed_at()
        for market in job.markets:
            entries = {symbol: entry for symbol, entry in job.state["symbols"].items()
                       if market_of(symbol) == market}
            ages[market] = block_age.measure(entries, market, at, job.closed_dates(market))
            if ages[market]["overdueCount"]:
                job.warnings.append(f"{market} 永久 K 線封存：{ages[market]['overdueCount']} 檔阻擋超過 "
                                    f"{block_age.THRESHOLD_SESSIONS} 個交易日（個股請見步驟摘要）"
                                    + "：" + "、".join(row["symbol"] for row in ages[market]["samples"]))
        if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary_path, "a", encoding="utf-8") as stream:
                stream.write(block_age.markdown(ages))
        if "US" in job.markets:
            line = "US archive adjustment (pre-run blocked cohort): " + json.dumps(
                job.adjustment_telemetry.summary(), sort_keys=True)
            log(line)
            if summary_path:
                with open(summary_path, "a", encoding="utf-8") as stream:
                    stream.write("\n" + line + "\n")

    agreement = agreement_summary(job.agreement)
    if "US" in built and "US" in agreement:
        built["US"]["sameDayCheck"] = agreement["US"]
    if ages:
        write_markets(args.report_dir, built, job.today, ages=ages)
    elif built:
        write_markets(args.report_dir, built, job.today)

    summary = {
        "built": {market: entry["counts"] for market, entry in built.items()},
        "sameDayCheck": agreement,
        "lists": job.list_info,
        "stats": dict(job.stats),
        "warnings": job.warnings,
        "problems": job.problems,
    }
    log(json.dumps(summary, ensure_ascii=False, default=str))

    for warning in job.warnings:
        log(f"::warning::{warning}")

    for problem in job.problems:
        log(f"::error::{problem}")

    return (1 if job.problems else 0), job


def main(argv=None):
    with kline.batched_journal():
        code, _ = run(parse_args(argv))
    return code


if __name__ == "__main__":
    sys.exit(main())
