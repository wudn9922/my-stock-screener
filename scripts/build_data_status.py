#!/usr/bin/env python3
"""Read-only freshness inventory. Only --output is written; source records stay untouched."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from functools import lru_cache
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import subprocess
from urllib.request import Request, urlopen

import exchange_calendars as xcals

if __package__:
    from . import (artifact_outcomes, data_status_history, financials_audit, ma_selector_health, market_holds, monthly_revenue_outcome,
                   statement_crosscheck, workflow_cadence, workflow_delivery_status)
    from . import index_turnover_schema as turnover
    from .insider_collection import PROGRESS as INSIDER_PROGRESS, collection_note
    from . import research_ecb_calendar as ecb
    from . import research_freshness as research
    from . import scheduled_workflow_guard as guard
    from .signal_outcome_coverage import MAX_VERIFICATION_SHARE
    from .universe_eligibility_policy import STALE_TRADING_DAYS
else:
    from insider_collection import PROGRESS as INSIDER_PROGRESS, collection_note
    import artifact_outcomes
    import index_turnover_schema as turnover
    import data_status_history
    import financials_audit
    import market_holds
    import ma_selector_health
    import monthly_revenue_outcome
    import research_ecb_calendar as ecb
    import research_freshness as research
    import scheduled_workflow_guard as guard
    import statement_crosscheck
    import workflow_cadence
    import workflow_delivery_status
    from signal_outcome_coverage import MAX_VERIFICATION_SHARE
    from universe_eligibility_policy import STALE_TRADING_DAYS

# The financial audit imports the Atlas generators from atlas/scripts.
import build_fundamentals_tw as tw_statements
import build_fundamentals_tw_finmind as finmind
from build_growth import parse_day

ROOT = Path(__file__).resolve().parents[1]
STATES = ("ok", "partial", "late", "stale", "missing", "retained")
FORMER_QUOTE_STALE_PERCENT = 20
FINMIND_CURRENT_PERCENT = 98
FINMIND_STALE_QUARTERS = 2


@dataclass(frozen=True)
class PublicationWindow:
    """UTC producer slot and delivery deadline, not a delay from market close."""

    slot: time
    deadline: time
    weekdays: frozenset[int]

    def due_at(self, close):
        day = close.astimezone(timezone.utc).date()
        for offset in range(8):
            candidate = day + timedelta(days=offset)
            slot = datetime.combine(candidate, self.slot, tzinfo=timezone.utc)
            if candidate.weekday() in self.weekdays and close <= slot:
                return datetime.combine(candidate, self.deadline, tzinfo=timezone.utc)
        raise ValueError("找不到下一個資料發布時段")


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    market: str
    path: str
    date_field: str
    normal_delay: int = 0
    stale_after: int = 3
    kind: str = "daily"
    calendar: str = "XTAI"
    publish_minutes: int = 120
    generated_field: str = "generatedAt"
    counts_field: str = ""
    source_status_field: str = ""
    weekly_observation: bool = False
    publication_window: PublicationWindow | None = None


# The daily report and full-market universe publish around 23:20-23:40 Taipei (15:20-15:40Z):
# Taiwan data for that day ~10h after the 13:30 close, and US data for the previous session
# ~20h after its close. Grace covers that schedule with slack, so normal timing is not "late".
TW_PIPELINE_MINUTES = 12 * 60
US_PIPELINE_MINUTES = 22 * 60
# schedule.yml: 08:47Z slot (external delivery 09:00Z); latest.json and
# themes.json published around 09:30-09:35Z (e.g. 52489119811, Dec 29).
# The independent schedule-us-saturday.yml refreshes US rows and themes
# only, so non-US indices wait for the next regular daily report.
DAILY_REPORT_DEADLINE_UTC = time(11, 0)
DAILY_REPORT_WINDOW = PublicationWindow(guard.DAILY.utc_time, DAILY_REPORT_DEADLINE_UTC, guard.DAILY.weekdays)
US_DAILY_REPORT_WINDOW = replace(DAILY_REPORT_WINDOW, weekdays=frozenset(range(7)))
# universe-full.yml follows successful daily publication; the Taiwan
# warning is normally published around 10:00Z (52267461662, Dec 28).
# Give the downstream run until 12:00Z, including a reasonable buffer.
TW_WARNING_WINDOW = replace(DAILY_REPORT_WINDOW, deadline=time(12, 0))
# Its Mon-Sat 03:17Z backup can already publish the previous US session:
# Dec 29 warning generated at 04:17Z, universe completed at 04:31Z.
# 06:00Z allows the 90-minute build plus delay; no need to wait until night.
US_WARNING_WINDOW = PublicationWindow(time(3, 17), time(6, 0), frozenset(range(6)))
# TPEx keeps the original 21:30 Taipei allowance. TWSE's same-day table
# was absent at 19:47 on 12/29 (run 52513759204). The exchange lists a
# second daily production around 21:30 for its foreign-holdings file, not
# a guarantee that the public endpoint is already populated at that time.
# Allow the TWSE-only later attempts a buffer through 22:30 Taipei.
CHIPS_PIPELINE_MINUTES = 8 * 60
TWSE_CHIPS_WINDOW = PublicationWindow(time(11, 41), time(14, 30), frozenset(range(5)))
# TDCC observes balances after the final business day of each week:
# https://www.tdcc.com.tw/portal/zh/smWeb/qryStock
# Atlas runs Taiwan Chips at 19:41 Taipei Mon-Fri with a 45-minute budget.
# Allow 109 minutes (until 21:30 normally); this is our capture deadline,
# not a claim about TDCC's official publication time.
TDCC_FETCH_START = time(19, 41)
TDCC_FETCH_GRACE_MINUTES = 109
TDCC_STALE_AFTER_WEEKS = 2

# All cadence, date selectors, publication grace and thresholds live in this table.
# MOPS monitors refresh coverage; FinMind separately checks its producer's due season.
TURNOVER_WINDOW = PublicationWindow(time(15, 35), time(16, 35), frozenset(range(7)))  # data-status.yml, 23:35 Taipei
SOURCES = (
    Source("report", "每日報告", "無", "latest.json", "reportDate", publish_minutes=TW_PIPELINE_MINUTES),
    *(Source(f"index-turnover-{venue}", f"{name}官方每日成交金額", "TW", f"index-turnover/{venue}.json", "asOf",
             normal_delay=1, stale_after=3, publication_window=TURNOVER_WINDOW)
      for venue, name in (("twse", "上市"), ("tpex", "上櫃"))),
    Source("universe-tw", "全市場台股", "TW", "universe.json", "markets.TW.asOf", publish_minutes=TW_PIPELINE_MINUTES, counts_field="markets.TW.counts"),
    Source("universe-us", "全市場美股", "US", "universe.json", "markets.US.asOf", calendar="XNYS", publish_minutes=US_PIPELINE_MINUTES, counts_field="markets.US.counts"),
    Source("breakouts-tw", "台股突破", "TW", "breakouts.json", "markets.tw.asOf|asOf", 6, 7, "weekly", publish_minutes=TW_PIPELINE_MINUTES),
    Source("breakouts-us", "美股突破", "US", "breakouts.json", "markets.us.asOf|asOf", 6, 7, "weekly", calendar="XNYS", publish_minutes=US_PIPELINE_MINUTES),
    Source("breadth-tw", "台股市場寬度", "TW", "breadth.json", "markets.tw.asOf", publish_minutes=TW_PIPELINE_MINUTES),
    Source("breadth-us", "美股市場寬度", "US", "breadth.json", "markets.us.asOf", calendar="XNYS", publish_minutes=US_PIPELINE_MINUTES),
    Source("themes-us", "美股題材", "US", "themes.json", "asOf",
           calendar="XNYS", publication_window=US_DAILY_REPORT_WINDOW),
    Source("nightly-market-slices", "晚間市場指標（寬度／突破／RS）", "TW", "nightly-market-slices.json", "asOf",
           publish_minutes=4 * 60 + 30),
    Source("breakout-warning-tw", "台股突破達成率警示", "TW", "breakout-warning.json", "markets.tw.asOf",
           publication_window=TW_WARNING_WINDOW),
    Source("breakout-warning-us", "美股突破達成率警示", "US", "breakout-warning.json", "markets.us.asOf",
           calendar="XNYS", publication_window=US_WARNING_WINDOW),
    Source("themes-tw", "台股題材", "TW", "themes-tw.json", "asOf", publish_minutes=TW_PIPELINE_MINUTES),
    # FRED posts a session's yields after the next close; the site reads them in the runs of the following UTC morning
    Source("rates", "利率（FRED）", "全球", "rates.json", "asOf", 1, 3, calendar="XNYS", publish_minutes=12 * 60),
    Source("jp-band", "日債殖利率帶（月度擬合）", "全球", "jp-rates.json", "monthlyFit.asOf",
           26, 32, "monthly", "XTKS", source_status_field="monthlyFit.status"),
    *(Source("index-" + key, label, "全球", "latest.json", f"worldIndices.{symbol}.asOf",
             calendar=cal, publication_window=US_DAILY_REPORT_WINDOW if cal == "XNYS" else DAILY_REPORT_WINDOW)
      for key, label, symbol, cal in (
                 ("us-sp500", "美國標普 500", "^GSPC", "XNYS"), ("us-nasdaq", "美國那斯達克", "^IXIC", "XNYS"),
                 ("us-dow", "美國道瓊工業", "^DJI", "XNYS"), ("uk-ftse", "英國富時 100", "^FTSE", "XLON"),
                 ("de-dax", "德國 DAX", "^GDAXI", "XETR"), ("fr-cac", "法國 CAC 40", "^FCHI", "XPAR"),
                 ("jp", "日經 225", "^N225", "XTKS"), ("kr", "KOSPI", "^KS11", "XKRX"),
                 ("hk", "恒生指數", "^HSI", "XHKG"), ("au", "澳洲 ASX 200", "^AXJO", "XASX"))),
    *(Source("world-" + key, label + "（Yahoo 市場日 K）" if key == "usdcny" else label, "全球", research.WORLD_PATH, f"series.{key}.asOf",
             research.ASSET_LAG, 3, calendar="24/7" if key == "btcusdt" else "24/5",
             publish_minutes=research.PUBLISH_HOURS * 60, generated_field="",
             source_status_field=f"series.{key}.status") for key, label in research.ASSET_NAMES.items()),
    Source("sec-radar", "SEC 雷達", "US", research.RADAR_PATH, "asOf",
           research.RADAR_LAG, 4, calendar="XNYS", publish_minutes=0, generated_field="",
           source_status_field="status"),
    Source("chips-twse", "公開台股籌碼 TWSE（上市外資）", "TW", "tw-chips.json", "sources.twse.asOf",
           generated_field="", source_status_field="sources.twse.status", publication_window=TWSE_CHIPS_WINDOW),
    Source("chips-tpex", "台股籌碼 TPEx（上櫃外資）", "TW", "tw-chips.json", "sources.tpex.asOf",
           publish_minutes=CHIPS_PIPELINE_MINUTES, generated_field="", source_status_field="sources.tpex.status"),
    Source("chips-tdcc", "台股籌碼 TDCC（集保股東）", "TW", "tw-chips.json", "sources.tdcc.asOf",
           kind="weekly", generated_field="", source_status_field="sources.tdcc.status", weekly_observation=True),
    Source("growth", "成長財務彙整", "無", "growth.json", "generatedAt", 1, 3),
    Source("ma-selector", "建議均線（分批覆蓋）", "無", "ma-selector/index.json", "referenceAsof", 27, 42, "monthly"),
    Source("sec", "美股財報（SEC）", "US", "fundamentals/us-sec.json", "asOf", 5, 10, "weekly", "XNYS", 360),
    Source("financial-basis-review", "財報數值一致性檢核", "無", "financials/index.json",
           "financialBasisDiagnostics.checkedOn", 1, 4, "weekly", generated_field=""),
    Source("us-sec-market-rotation", "美股全市場財報輪替", "US", "financials/index.json",
           "usSecMarketRotation.checkedOn", 1, 4, calendar="XNYS", publish_minutes=8 * 60,
           generated_field=""),
    Source("us-insider-buys", "美股內部人買進（SEC Form 4）", "US", "insider-buys-us.json", "asOf",
           1, 3, calendar="XNYS", publish_minutes=18 * 60),
    Source("tw-financials", "台股財報（MOPS）", "TW", "fundamentals/tw.json", "fetch.latest-season.at", 65, 85, "quarterly", generated_field="fetch.latest-season.at"),
    Source("tw-finmind", "台股財報（FinMind）", "TW", "fundamentals/tw-finmind.json", "fetch.*.1", kind="quarterly", generated_field=""),
    Source("extended-quotes", "美股延長盤報價", "US", "extended-quotes-status.json", "generatedAt",
           1, 3, calendar="XNYS", publish_minutes=360, counts_field="counts"),
    Source("trending", "熱門股", "US", "trending-stocks.json", "fetchedAt", calendar="XNYS", publish_minutes=360, generated_field="fetchedAt"),
    Source("news-shot-wsj", "WSJ 新聞截圖", "US", "../news/state.json", "WSJ", kind="screenshot"),
    Source("news-shot-barrons", "Barron's 新聞截圖", "US", "../news/state.json", "Barron's", kind="screenshot"),
    Source("signal-prices-tw", "台股訊號績效所需價格", "TW", "signal-outcomes.json", "markets.TW.observedThrough",
           publish_minutes=TW_PIPELINE_MINUTES),
    Source("archive-holds", "K 線暫停更新", "全球", "universe.json", "markets", kind="archive-holds"),
    Source("archive-tw", "台股 K 線封存（市場最新）", "TW", "@archive", "markets.tw.lastDate", publish_minutes=TW_PIPELINE_MINUTES),
    Source("archive-us", "美股 K 線封存（市場最新）", "US", "@archive", "markets.us.lastDate", calendar="XNYS", publish_minutes=US_PIPELINE_MINUTES),
)
# A finite launch boundary, not a rolling grace period for missed quarterly runs.
SATURDAY = "schedule-us-saturday.yml"
KNOWN_FIRST_SCHEDULE = {
    "breadth-calibration.yml": datetime(2027, 1, 1, 8, tzinfo=timezone.utc),
    # First slot after c03be676 (#741), which added the workflow at 12/12 16:38:17 UTC.
    SATURDAY: datetime(2026, 12, 19, 8, 47, tzinfo=timezone.utc),
}
WORKFLOWS = {
    "schedule.yml": "每日報告", "universe-full.yml": "全市場資料／K 線封存",
    "financials.yml": "財報歷史", "fundamentals.yml": "官方財報",
    "tw-chips.yml": "台股籌碼", "themes-tw.yml": "台股題材",
    "research-data.yml": "研究資料", "refresh-us-rates.yml": "美國利率",
    "nightly-market-slices.yml": "晚間市場指標（寬度／突破／RS）",
    **{filename: label for filename, (label, _) in workflow_cadence.SCHEDULES.items()},
}


def parsed_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.+)?", value):
        raise ValueError("日期欄位不是有效的 ISO 日期或時間")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result


@lru_cache(maxsize=16)
def calendar_for(name, year):
    # Explicit bounds, like market_clock.get_exchange_calendar; don't silently
    # substitute weekdays when the exchange calendar is absent/out of range.
    return xcals.get_calendar(name, start=f"{year - 10}-01-01", end=f"{year + 1}-12-31")


def expected_date(source, now):
    if source.calendar == "TARGET":
        return ecb.ecb_due_day(now).isoformat()
    if source.path == research.WORLD_PATH and source.calendar == "24/5":
        is_session = research.cny_market_session if source.id == "world-usdcny" else research.weekday_session
        return research.world_expected_date(now, source.publish_minutes / 60, is_session)
    return exchange_expectation(source, now)[0]


def exchange_expectation(source, now):
    """Expected exchange session and actual close-to-deadline grace in minutes."""
    cal = calendar_for(source.calendar, now.year)
    today = now.astimezone(cal.tz).date()
    sessions = cal.sessions_in_range(today - timedelta(days=40), today)
    for session in reversed(sessions):
        close = cal.session_close(session).to_pydatetime()
        available = (source.publication_window.due_at(close) if source.publication_window
                     else close + timedelta(minutes=source.publish_minutes))
        if available <= now:
            return session.date().isoformat(), (available - close) // timedelta(minutes=1)
    raise ValueError("交易日曆找不到已過發布寬限的交易日")


def due_weekly_observations(source, now):
    """Last session of each exchange week whose capture deadline has passed."""
    cal = calendar_for(source.calendar, now.year)
    today = now.astimezone(cal.tz).date()
    # Include the rest of this week: Wednesday must not look like the last
    # business day merely because Thursday/Friday have not happened yet.
    week_end = today + timedelta(days=6 - today.weekday())
    last_sessions = {}
    for session in cal.sessions_in_range(today - timedelta(days=40), week_end):
        day = session.date()
        monday = day - timedelta(days=day.weekday())
        last_sessions[monday] = session
    due = []
    for session in last_sessions.values():
        close = cal.session_close(session).to_pydatetime()
        run_day = session.date()
        # If a special session falls outside the regular workflow schedule,
        # wait for the first scheduled weekday run after its close.
        while True:
            scheduled = datetime.combine(run_day, TDCC_FETCH_START, tzinfo=cal.tz)
            if run_day.weekday() < 5 and scheduled >= close:
                break
            run_day += timedelta(days=1)
        deadline = scheduled + timedelta(minutes=TDCC_FETCH_GRACE_MINUTES)
        if deadline <= now:
            due.append(session.date().isoformat())
    if not due:
        raise ValueError("交易日曆找不到已過擷取期限的每週觀測日")
    return due


def lag_days(source, data_date, expected):
    if data_date >= expected:
        return 0
    if source.calendar == "TARGET":
        start, end = date.fromisoformat(data_date), date.fromisoformat(expected)
        return sum(ecb.target_session(start + timedelta(days=i)) for i in range(1, (end - start).days + 1))
    cal = calendar_for(source.calendar, date.fromisoformat(expected).year)
    sessions = cal.sessions_in_range(date.fromisoformat(data_date) + timedelta(days=1), expected)
    if source.id == "world-usdcny":
        return sum(research.cny_market_session(day.date()) for day in sessions)
    return len(sessions)


def select(document, field):
    for alternative in field.split("|"):
        if alternative.startswith("worldIndices."):
            _, symbol, column = alternative.split(".")
            rows = [row for row in document.get("worldIndices", [])
                    if isinstance(row, dict) and row.get("symbol") == symbol]
            if len(rows) != 1 or not rows[0].get(column):
                raise ValueError(f"{symbol} 指數資料日缺少或重複")
            return rows[0][column]
        if alternative == "fetch.latest-season.at":
            fetch = document.get("fetch", {})
            seasons = sorted(k for k in fetch if re.fullmatch(r"\d{4}Q[1-4]", k))
            values = [part.get("at") for part in fetch[seasons[-1]].values() if isinstance(part, dict)] if seasons else []
            # Old final fiscal periods are intentionally immutable. Check every
            # exchange of the newest collected period, not the newest timestamp alone.
            if not values or any(not isinstance(v, str) for v in values):
                raise ValueError("最新季別 fetch.at 缺少或無效")
            return min(values)
        value = document
        for key in alternative.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if value is not None:
            return value
    raise ValueError(f"找不到日期欄位 {field}")


def _verified_signal_price_window(signal, pending):
    """Use only an affected cohort's published, finite and actually matured outcomes."""
    try:
        window = signal["windows"]["6"]
        horizon = window["horizons"]["1"]
        unverified = window["unverifiable"]["count"]
        pending_count = pending["count"]
        samples = window["samples"]
        mature, open_samples = horizon["mature"], horizon["pending"]
        excluded = pending_count + unverified
        return (window["pendingVerification"] == pending
                and all(type(n) is int and n >= 0 for n in (unverified, pending_count, samples, mature, open_samples))
                and 0 < mature <= samples and mature + open_samples == samples
                # Don't count archive gaps or other unusable observations as verification.
                and excluded <= MAX_VERIFICATION_SHARE * (samples + excluded)
                and all(type(horizon[key]) in (int, float) and math.isfinite(horizon[key])
                        for key in ("mean", "median", "benchmarkMean")))
    except (KeyError, TypeError, OverflowError):
        return False


def tw_signal_price_warning(document, through, today, now):
    """Assess every affected cohort; another strategy's outcomes can't validate it."""
    signals = document["markets"]["TW"]["signals"]
    if not isinstance(signals, dict) or not signals:
        raise ValueError("台股訊號資料不完整")
    affected = []
    usable = []
    for kind, name in (("ambush-v1", "潛伏 v1"), ("ambush-v2", "潛伏 v2"), ("daily-scan-v1", "每日掃描"), ("daily-scan-v2", "每日掃描（新版）")):
        if kind not in signals:
            continue
        pending = signals[kind]["pendingVerification"]
        reasons = pending["reasons"]
        count = reasons.get("nonpositive-or-nonfinite-price", 0)
        if type(count) is not int or count < 0:
            raise ValueError("訊號待查證價格筆數錯誤")
        if count:
            total = pending["count"]
            if type(total) is not int or not 0 < count <= total:
                raise ValueError("訊號待查證價格筆數與發布窗口不符")
            usable.append(_verified_signal_price_window(signals[kind], pending))
            # Symbols are a capped union. Never attribute a mixed-reason list
            # to one price issue or total stocks across overlapping strategies.
            symbols = pending.get("symbols")
            label = f"{name} {count} 檔"
            if (len(reasons) == 1 and isinstance(symbols, list) and len(symbols) == count <= 5
                    and all(isinstance(x, str) and re.fullmatch(r"[0-9][A-Z0-9]{3,5}\.TW(?:O)?", x) for x in symbols)):
                label += f"（{'、'.join(symbols)}）"
            affected.append(label)
    if not affected:
        return "", False
    anchor = document["markets"]["TW"].get("asOf")
    valid_session = (type(document.get("version")) is int and document["version"] == 1
                     and isinstance(anchor, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", anchor)
                     and through <= date.fromisoformat(anchor).isoformat() <= today
                     and parsed_time(document["generatedAt"]) <= now)
    return "、".join(affected), bool(valid_session and all(usable))


def sec_rotation_receipt(document):
    """A recent index date alone cannot prove that the rotation could run."""
    receipt = document.get("usSecMarketRotation")
    if document.get("version") != 1 or not isinstance(receipt, dict):
        raise ValueError("尚無可驗證的 SEC 財報輪替紀錄")
    state = receipt.get("status")
    listed, requested, updated, held = (receipt.get(key) for key in ("listed", "requested", "updated", "held"))
    day = receipt.get("checkedOn")
    if (not isinstance(day, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day)
            or state not in ("checked", "no-request", "source-hold", "no-contact")
            or not all(type(n) is int and n >= 0 for n in (listed, requested, updated, held))
            or listed == 0 or updated > listed or held > listed
            or (state == "checked" and requested == 0)
            or (state in ("no-request", "no-contact") and (requested or updated))):
        raise ValueError("SEC 財報輪替紀錄缺少可驗證的執行狀態或覆蓋資訊")
    return state, requested, updated, held


def normal_window_reason(row):
    return f"已達正常更新範圍；正常容許 {row['normalDelayTradingDays']} 個交易日。"


def explain_issue(row, cause):
    # Coverage may override a recent date. Keep independent details (including
    # a genuinely old date), but not the date-only verdict it superseded.
    row["reason"] = cause + row["reason"].removeprefix(normal_window_reason(row))


def fred_pending_reason(source, document, row, now):
    """Separate a verified FRED release lag from an old or failed fetch."""
    trace = document.get("fredDgs10Observation")
    expected = row["expectedDate"]
    if row["status"] not in ("late", "stale") or not isinstance(trace, dict):
        return None
    generated = row["generatedAt"]
    if not generated or "T" not in generated or trace.get("latestUsable") != row["dataDate"]:
        return None
    checked = parsed_time(generated)
    observed = trace.get("latestObservation")
    try:
        if (not isinstance(observed, str) or date.fromisoformat(observed).isoformat() != observed
                or checked > now or expected_date(source, checked) != expected):
            return None
    except ValueError:
        return None  # Invalid optional evidence must not change the date-only verdict.
    checked_day = checked.astimezone(calendar_for(source.calendar, checked.year).tz).date().isoformat()
    if not row["dataDate"] <= observed <= checked_day:
        return None
    return f"上次成功查詢時，FRED 來源尚未公布 {expected} 的 10 年期公債殖利率。"



def incomplete_form4_reason(report, day):
    # New reports count distinct unavailable filings. Legacy reports have
    # disjoint counts for malformed and notFound; index days are not filings.
    coverage = report.get("filterCoverage")
    count = coverage.get("unavailableFilings") if isinstance(coverage, dict) else None
    if type(count) is not int or count < 0:
        skipped = report.get("filingsSkipped")
        counts = [skipped.get(k, 0) for k in ("notFound", "malformed")] if isinstance(skipped, dict) else []
        count = sum(counts) if all(type(n) is int and n >= 0 for n in counts) else 0
    pending = report.get("pendingFilings")
    # A transport-deferred filing can turn up in another counter. Describe
    # the pending list separately rather than summing overlapping counts.
    pending_count = len({p["accession"] for p in pending if isinstance(p, dict)
                         and isinstance(p.get("accession"), str) and p["accession"]}) if isinstance(pending, list) else 0
    index_gap = ((isinstance(coverage, dict) and (coverage.get("reason") == "index-gap" or coverage.get("missingIndexDates")))
                 or (isinstance(report.get("coverage"), dict) and report["coverage"].get("partialWindow") is True))
    filing_only = bool(count or pending_count) and not index_gap
    if count:
        cause = f"部分 Form 4 申報尚未取得（已知缺 {count} 筆）"
        if pending_count:
            cause += f"，待補名單有 {pending_count} 筆"
    elif pending_count:
        cause = f"部分 Form 4 申報尚未取得（待補 {pending_count} 筆）"
    elif ((isinstance(coverage, dict) and coverage.get("reason") == "index-gap")
          or (isinstance(report.get("coverage"), dict) and report["coverage"].get("partialWindow") is True)):
        cause = "部分交易日的 Form 4 索引尚未完成核對"
    else:
        cause = "部分 Form 4 申報尚未核實"
    return f"{cause}，已核實資料更新至 {date.fromisoformat(day):%m/%d}；未列出不代表沒有買進。", filing_only


def cny_reference_series(document, now):
    """Select the same usable, dated reference series as the quote card; never trust a bare asOf."""
    series = document.get("series") if isinstance(document, dict) else None
    asset = series.get("usdcny") if isinstance(series, dict) else None
    ref = asset.get("cnyReference") if isinstance(asset, dict) else None
    if (not isinstance(ref, dict) or ref.get("methodVersion") != "research-v1"
            or ref.get("basis") != ecb.ECB_METHOD or ref.get("unit") != "CNY/USD"
            or ref.get("status") not in ("ok", "stale")):
        return None
    history = ref.get("history")
    if not isinstance(history, list) or not 1 <= len(history) <= 91:
        return None
    prev = ""
    try:
        for row in history:
            if not isinstance(row, list) or len(row) != 2:
                return None
            day, price = row
            if (not isinstance(day, str) or type(price) not in (float, int)
                    or not math.isfinite(price) or price <= 0 or day <= prev):
                return None
            observation = date.fromisoformat(day)
            if observation.isoformat() != day or not ecb.target_session(observation):
                return None
            prev = day
    except (ValueError, OverflowError):
        return None
    return asset if prev == ref.get("asOf") and prev <= ecb.ecb_due_day(now).isoformat() else None


def evaluate_turnover(source, document, now, result, history, monitoring_from=None):
    from_source = source.id.removeprefix("index-turnover-")
    if document is None:
        # First scheduled publication may not have run yet. Persist the actual
        # onboarding date, never invent a last-good row or fetch timestamp.
        first = turnover.iso_day(monitoring_from)
        document = turnover.empty(from_source, first)
        result["turnoverMonitoringFrom"] = first
    else:
        turnover.validate(document, from_source)
        if parsed_time(document["generatedAt"]) > now:
            raise ValueError("成交金額擷取時間在未來")
    if __package__:
        from .market_sessions import exchange_sessions, verified_closures
    else:
        from market_sessions import exchange_sessions, verified_closures
    until = result["expectedDate"]
    # Only count sessions after this collector started, not pre-launch history.
    # If a day is backfilled after a later day, consecutive internal gaps also count.
    start = min(until, document["firstCheckedSession"])
    days = sorted(d for d in exchange_sessions("tw", start, until) - verified_closures("tw", strict=True).keys()
                  if start <= d <= until and d >= document["firstCheckedSession"])
    good = {r["date"] for r in document["rows"]}
    run = longest = 0
    for day in days:
        run = 0 if day in good else run + 1
        longest = max(longest, run)
    state = "ok" if longest < 2 else "late" if longest == 2 else "stale"
    result.update(status=state, lagTradingDays=run, dataDate=document["asOf"], generatedAt=document["generatedAt"])
    reason = ("官方成交金額已與同日封存收盤核對。" if not longest else
              f"等待官方量值與同日封存收盤核對；連續 {longest} 個交易日待補，不填零。")
    if document["pending"]:
        latest = max(document["pending"])
        why = {"source-unavailable": "來源未回應", "invalid-month": "月份或格式不符",
               "missing-official-day": "當日尚未出表", "archive-unavailable": "封存收盤待確認",
               "close-mismatch": "收盤指數不符"}
        reason += f" 待補 {len(document['pending'])} 日；{latest}：{why[document['pending'][latest]]}。"
    if not document["generatedAt"]:
        reason = "尚無可驗證的官方成交金額；" + (f"已連續 {longest} 個交易日待補。" if longest else "等待首次排程。")
    result["reason"] = reason
    if history is not None:
        history.append({"kind": "source", "id": source.id, "status": state,
                        "reasonCode": {"ok": "within-window", "late": "late-source", "stale": "stale-source"}[state],
                        "lastSuccessAt": document["asOf"]})
    return result


def evaluate_finmind(document, now, result, codes, error, history):
    """Check the same active roster and report deadline as the FinMind producer."""
    # The producer schedules by the UTC date; age of the fetch itself is not a gap.
    today = now.astimezone(UTC).date()
    due = tw_statements.parse_season(finmind.due_season(today))
    result.update(dataSeason=None, expectedDate=tw_statements.quarter_end(*due).isoformat())
    for key in ("normalDelayTradingDays", "staleAfterTradingDays", "publishGraceMinutes"):
        result.pop(key)
    fetch = document.get("fetch") if isinstance(document, dict) else None
    data = document.get("data") if isinstance(document, dict) else None
    success = None
    if error or not codes:
        reason_code = "input-unavailable"
        result["reason"] = error or "無法確認現行台股名單。"
    elif not isinstance(document, dict) or document.get("version") != finmind.VERSION or not isinstance(fetch, dict) or not isinstance(data, dict):
        reason_code = "invalid-input"
        result["reason"] = "FinMind 財報或擷取紀錄格式無效。"
    else:
        target = tw_statements.season_number(*due)
        current = behind = long_behind = no_data = unverified = 0
        latest = None
        for code in codes:
            receipt = fetch.get(code)
            if not isinstance(receipt, list) or len(receipt) != 3:
                unverified += 1
                continue
            checked, season, count = receipt
            day = parse_day(checked)
            if day is None or day > today or type(count) is not int or count < 0:
                unverified += 1
                continue
            if season is None and count == 0 and not data.get(code):
                # A successful empty answer is distinct from a missing/invalid receipt.
                no_data += 1
                continue
            period = tw_statements.parse_season(season)
            if not period or period[0] < 1 or tw_statements.quarter_end(*period) > today:
                unverified += 1
                continue
            gap = target - tw_statements.season_number(*period)
            current += gap <= 0
            behind += gap > 0
            long_behind += gap >= FINMIND_STALE_QUARTERS
            latest = max(latest or period, period)
            success = max(success or day, day)
        expected = len(codes) - no_data
        if latest is None:
            reason_code = "upstream-unavailable"
        else:
            if current * 100 >= expected * FINMIND_CURRENT_PERCENT:
                result["status"], reason_code = "ok", "within-window"
            elif long_behind * 100 > expected * (100 - FINMIND_CURRENT_PERCENT):
                result["status"], reason_code = "stale", "stale-source"
            else:
                result["status"], reason_code = "late", "late-source"
            result.update(dataSeason=tw_statements.season_key(*latest),
                          dataDate=tw_statements.quarter_end(*latest).isoformat())
        coverage = (f"已達 {current:,}/{expected:,} 檔（正常門檻 {FINMIND_CURRENT_PERCENT}%）。"
                    if expected else "沒有可納入比例的股票。")
        old = f"（其中 {long_behind:,} 檔落後至少 {FINMIND_STALE_QUARTERS} 季）" if long_behind else ""
        result["reason"] = (
            f"應有 {due[0]} 年第 {due[1]} 季；{coverage}"
            f"未到應有季別 {behind:,} 檔{old}，尚無有效擷取紀錄 {unverified:,} 檔；"
            f"已查但 FinMind 無財報 {no_data:,} 檔，另計、不納入比例。"
            "季別已到不代表每個財報欄位都齊全。"
        )
    if history is not None:
        history.append({"kind": "source", "id": result["id"], "status": result["status"],
                        "reasonCode": reason_code, "lastSuccessAt": success.isoformat() if success else None})
    return result


def evaluate(source, document, now, *, archive_generated=None, error=None, history=None, turnover_monitoring_from=None,
             finmind_codes=None):
    cny_asset = cny_reference_series(document, now) if source.id == "world-usdcny" and not error else None
    if cny_asset is not None:
        source = replace(source, name="USD/CNY（ECB 參考價）", date_field="series.usdcny.cnyReference.asOf",
                         calendar="TARGET", publish_minutes=0, source_status_field="")
    result = {"id": source.id, "name": source.name, "market": source.market,
              "path": source.path, "dateField": source.date_field, "type": source.kind,
              "normalDelayTradingDays": source.normal_delay, "staleAfterTradingDays": source.stale_after,
              "calendar": source.calendar, "publishGraceMinutes": source.publish_minutes,
              "dataDate": None, "generatedAt": None, "expectedDate": None,
              "lagTradingDays": None, "status": "missing", "reason": ""}
    if source.id == "tw-finmind":
        return evaluate_finmind(document, now, result, finmind_codes, error, history)
    if source.weekly_observation:
        # Calendar age is display-only; missed due observations determine status.
        result.pop("normalDelayTradingDays")
        result.pop("staleAfterTradingDays")
        result.pop("publishGraceMinutes")
        result.update(ageCalendarDays=None, lagWeeklyObservationsAtLeast=None,
                      staleAfterWeeklyObservations=TDCC_STALE_AFTER_WEEKS,
                      weeklyFetchStartLocal=TDCC_FETCH_START.isoformat(timespec="minutes"),
                      weeklyFetchGraceMinutes=TDCC_FETCH_GRACE_MINUTES)
    reason_code = "calendar-unavailable"
    try:
        if source.weekly_observation:
            due = due_weekly_observations(source, now)
            result["expectedDate"] = due[-1]
        elif source.publication_window:
            result["expectedDate"], result["publishGraceMinutes"] = exchange_expectation(source, now)
        else:
            result["expectedDate"] = expected_date(source, now)
        if source.id.startswith("index-turnover-") and turnover_monitoring_from and document is None:
            return evaluate_turnover(source, None, now, result, history, turnover_monitoring_from)
        if error:
            reason_code = "input-unavailable"
            raise ValueError(error)
        reason_code = "invalid-input"
        if not isinstance(document, dict):
            raise ValueError("資料不是 JSON 物件")
        if source.id.startswith("index-turnover-"):
            return evaluate_turnover(source, document, now, result, history)
        rotation = sec_rotation_receipt(document) if source.id == "us-sec-market-rotation" else None
        # Date-only fields are source session labels. Timestamp-only sources use
        # their exchange timezone; a fresh collection is not a new fiscal period.
        if source.source_status_field.startswith("sources.") and "sources" not in document:
            raise ValueError("舊版籌碼快照未提供各來源日期及狀態；不能以整包 generatedAt 推定已更新")
        value = select(document, source.date_field)
        if (source.source_status_field or source.id == "signal-prices-tw") and (not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
            raise ValueError("來源 asOf 必須是有效的 ISO 日期")
        timestamp = parsed_time(value)
        zone = ecb.ECB_ZONE if source.calendar == "TARGET" else calendar_for(source.calendar, now.year).tz
        day = timestamp.date().isoformat() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else timestamp.astimezone(zone).date().isoformat()
        today = now.astimezone(zone).date().isoformat()
        # us-sec.asOf was the UTC extraction date, not an exchange session label.
        # Disambiguate only when the actual producer timestamp confirms it.
        if source.id == "sec" and "T" not in value:
            produced = parsed_time(document.get("generatedAt"))
            if (produced <= now and produced.astimezone(timezone.utc).date().isoformat() == day
                    and "T" in document["generatedAt"]):
                day = produced.astimezone(calendar_for(source.calendar, now.year).tz).date().isoformat()
        result["dataDate"] = day
        # The rotation records its UTC check date, not an NYSE trading session.
        observed_today = now.astimezone(timezone.utc).date().isoformat() if rotation is not None else today
        if day > observed_today:
            reason_code = "future-data"
            if source.source_status_field:
                result["dataDate"] = None
            raise ValueError("來源日期在未來，無法判定更新狀態")
        generated = archive_generated if source.path == "@archive" else select(document, source.generated_field) if source.generated_field else None
        # A fetch date has no time-of-day; don't invent midnight UTC / 08:00 TW.
        if generated:
            generated_time = parsed_time(generated)
            result["generatedAt"] = generated if re.fullmatch(r"\d{4}-\d{2}-\d{2}", generated) else generated_time.isoformat()
        if source.weekly_observation:
            result["ageCalendarDays"] = (date.fromisoformat(today) - date.fromisoformat(day)).days
            # Only the latest two due observations are needed to classify freshness.
            # Do not claim an exact count for arbitrarily old data.
            missed = sum(observation > day for observation in due[-TDCC_STALE_AFTER_WEEKS:])
            result["lagWeeklyObservationsAtLeast"] = missed
            result["status"] = "ok" if missed == 0 else "stale" if missed >= TDCC_STALE_AFTER_WEEKS else "late"
            lag_text = f"至少 {missed}" if missed >= TDCC_STALE_AFTER_WEEKS else str(missed)
            result["reason"] = (f"每週最後營業日觀測；已到擷取期限的最近觀測日 {result['expectedDate']}，"
                                f"落後 {lag_text} 次週觀測。日曆天數僅供參考。")
        else:
            lag = lag_days(source, day, result["expectedDate"])
            result["lagTradingDays"] = lag
            result["status"] = "ok" if lag <= source.normal_delay else "stale" if lag >= source.stale_after else "late"
            lag_reason = f"落後 {lag} 個交易日；正常容許 {source.normal_delay} 個交易日。"
            result["reason"] = normal_window_reason(result) if result["status"] == "ok" else f"最後有效資料日 {day}，{lag_reason}"
        history_reason = {"ok": "within-window", "late": "late-source",
                          "stale": "stale-source"}[result["status"]]
        if source.id == "rates":
            pending = fred_pending_reason(source, document, result, now)
            if pending:
                explain_issue(result, pending)
        if rotation is not None:
            state, requested, updated, held = rotation
            result["reason"] += (f"本輪 SEC 查詢 {requested:,} 檔，新增已驗證季度 {updated:,} 檔，"
                                 f"{held:,} 檔過期或未取得；輪替日期不代表全市場財報已齊。")
            if state in ("source-hold", "no-contact"):
                explain_issue(result, "SEC 來源中斷，本輪保留既有資料。" if state == "source-hold"
                              else "本輪未能連線 SEC，沒有新的 SEC 查詢。")
                if result["status"] == "ok":
                    result["status"] = "late"
                history_reason = "upstream-unavailable"
        if source.source_status_field:
            # The producer may have retained old data after this source failed,
            # even if a different source advanced the enclosing file timestamp.
            upstream = select(document, source.source_status_field)
            if upstream in ("stale", "unavailable") and not source.weekly_observation:
                result["reason"] = f"最後有效資料日 {day}，{lag_reason}"
                if source.path == research.WORLD_PATH:
                    # Retention preserves this asset's own success time, not the bundle clock.
                    series = document["series"][source.id.removeprefix("world-")]
                    fetched = series.get("fetchedAt")
                    if fetched and series.get("checkedAt") and parsed_time(fetched) <= now:
                        result["reason"] += f"最後成功擷取日 {parsed_time(fetched).astimezone(data_status_history.TAIPEI):%Y-%m-%d}（台北）。"
            if upstream == "stale":
                history_reason = "upstream-retained"
                if source.id == "sec-radar" and result["status"] == "ok":
                    result["status"] = "retained"
                    result["reason"] = (f"本次更新失敗，沿用有效資料（落後 {lag} 個交易日，"
                                        f"正常容許 {source.normal_delay} 個交易日）。")
                else:
                    result["status"] = "stale"
                    if source.id == "world-usdcny" and not series.get("checkedAt"):
                        stalled = series.get("stalledThrough")
                    else:
                        stalled = None
                    if isinstance(stalled, str) and day < stalled <= today and date.fromisoformat(stalled).isoformat() == stalled:
                        result["reason"] = research.cny_stagnation_note(stalled) + result["reason"]
                    else:
                        result["reason"] = "來源本次更新失敗，沿用舊資料；" + result["reason"]
            elif upstream == "unavailable":
                history_reason = "upstream-unavailable"
                result["status"] = "missing"
                result["reason"] = "來源暫時無法取得；" + result["reason"]
            elif upstream != "ok":
                raise ValueError("來源未提供可辨識的更新狀態")
            elif source.path == research.WORLD_PATH and source.calendar == "24/5":
                pending = document["series"][source.id.removeprefix("world-")].get("pendingClose")
                if pending is not None:
                    pending_day = pending.get("date") if isinstance(pending, dict) else None
                    if (not isinstance(pending_day, str) or date.fromisoformat(pending_day).isoformat() != pending_day
                            or not day < pending_day <= today):
                        raise ValueError("來源待補收盤價日期無效")
                    # This is a source observation, not a collection failure. Keep
                    # the same trading-day freshness and history code as oil/gold.
                    result["reason"] = research.world_pending_close_note(pending_day) + result["reason"]
            result["reason"] += "依各來源有效資料日判定，整包快照時間不代表該來源更新時間。"
        if cny_asset is not None:
            result["reason"] += "依 ECB 參考價及 TARGET 營業日判定。"
            stalled = cny_asset.get("stalledThrough")
            # An optional Yahoo diagnostic is not an input to ECB freshness.
            try:
                if (isinstance(stalled, str) and date.fromisoformat(stalled).isoformat() == stalled
                        and isinstance(cny_asset.get("asOf"), str) and cny_asset["asOf"] < stalled <= today):
                    result["reason"] += "附註（Yahoo）：" + research.cny_stagnation_note(stalled)
            except ValueError:
                pass
        if source.id == "signal-prices-tw":
            affected, usable = tw_signal_price_warning(document, day, today, now)
            if affected:
                warning = f"缺少有效價格（非正數或非有限值），仍待查證：{affected}。"
                if usable:
                    result["reason"] += f"已排除缺價訊號，其餘已核實資料照常統計；{warning} 資料日為績效觀察截止日。"
                else:
                    result["status"] = "missing"
                    history_reason = "invalid-input"
                    result["reason"] = f"受影響組別仍無法確認足夠的有效績效價格；{warning} 資料日為績效觀察截止日。"
        if source.id == "chips-twse":
            cal = calendar_for(source.calendar, now.year)
            if (result["status"] == "ok" and day == result["expectedDate"] < today
                    and cal.is_session(today) and cal.session_close(today).to_pydatetime() <= now):
                result["reason"] += "今日資料約晚上公布，22:30（台北時間）後才判定是否落後。"
            result["reason"] += "此列只監測公開 TWSE 籌碼快照；個股圖表的授權 FinMind 來源獨立，不可由此日期推定。"
        if source.id == "jp-band":
            fit = document["monthlyFit"]
            if fit.get("reason") == "waiting":
                result["reason"] = "FRED 尚未公布較新的完整月份，沿用上次擬合。" + f"最後有效資料日 {day}，{lag_reason}"
            elif fit.get("reason") == "failed":
                result["reason"] += "月度樣本不完整或擬合失敗，沿用上次參數。"
            review = document.get("policyReview")
            if isinstance(review, dict):
                verified, due = review.get("verifiedThrough"), review.get("reviewOn")
                def dated(value):
                    return isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                if dated(verified) and dated(due) and verified < due <= today:
                    result["status"], history_reason = "stale", "upstream-retained"
                    explain_issue(result, f"日銀政策利率需複核（上次確認 {verified}，{due} 起不應視為最新）。")
            else:
                result["reason"] += "日銀政策利率快照未提供複核日期，無法確認是否為最新。"
        if source.id in ("breakouts-tw", "breakouts-us"):
            result["reason"] += "每週更新一次（週六），平日沿用上次有效報表。"
        if source.kind == "quarterly":
            result["reason"] += "此日期為涵蓋範圍內最早擷取日，不代表財報季度。"
        elif source.date_field in ("generatedAt", "fetchedAt"):
            result["reason"] += "此日期為擷取或彙整日，不保證每筆內容均已更新。"
        if source.path == "@archive":
            result["reason"] += "只檢查市場最新 K 線日期，不代表每檔均已補齊。"
        if source.counts_field:
            counts = select(document, source.counts_field)
            if source.id == "extended-quotes":
                hours = document.get("maxUnattemptedHours", 48)  # documents before the field: 48 h
                if (document.get("version") != 1 or not isinstance(counts, dict)
                        or any(type(counts.get(key)) is not int or counts[key] < 0 for key in ("stale", "missing"))
                        or type(hours) not in (int, float) or not 0 < hours <= 24 * 30):
                    raise ValueError("延長盤快照涵蓋率無效")
                # Former symbols are retained for 30 days and refreshed only when
                # the active roster leaves room. Keep their coverage separate.
                if "formerSymbols" in document or "formerStale" in document:
                    former, expired = document.get("formerSymbols"), document.get("formerStale")
                    if type(former) is not int or type(expired) is not int or not 0 <= expired <= former:
                        raise ValueError("延長盤保留名單涵蓋率無效")
                    if former:
                        high = expired * 100 > former * FORMER_QUOTE_STALE_PERCENT
                        if high and result["status"] == "ok":
                            result["status"], history_reason = "late", "late-source"
                            result["reason"] = f"快照日期 {day}，保留名單過期比例超過 {FORMER_QUOTE_STALE_PERCENT}%。"
                        result["reason"] += f"已離開關注名單的保留報價過期 {expired}/{former} 檔（{expired / former:.1%}）。"
                ipo_state = (document.get("ipo") or {}).get("state")
                if ipo_state == "retained":
                    result["reason"] += " IPO 行事曆來源暫時未更新，沿用前版。"
                elif ipo_state == "missing":
                    result["reason"] += " IPO 行事曆暫無可驗證的前版。"
                if document.get("rosterValidated") is not True:
                    result["reason"] += "目前清單未通過完整性檢查，涵蓋數僅供參考。"
                result["reason"] += f"過期或落後指任一延長時段逾 {hours:g} 小時未嘗試擷取或缺少嘗試紀錄，不是最後成交的時間。關注名單："
            result["counts"] = {k: counts.get(k) for k in ("stale", "missing")}
            if source.id in ("universe-tw", "universe-us"):
                result["reason"] += (
                    f"未列入選股名單：近 {STALE_TRADING_DAYS} 個交易日無日 K {counts.get('stale', '未知')} 檔、"
                    f"歷史日 K 不完整 {counts.get('missing', '未知')} 檔。這兩項不含已列入、但資料日較早的股票。"
                )
                if source.id == "universe-us":
                    exits = document["markets"]["US"].get("quotedRosterExits") or []
                    if isinstance(exits, list) and all(isinstance(s, str) for s in exits) and exits:
                        result["reason"] += (" 原名單近期成交額高、目前仍有成交但不在名單的股票："
                                             + "、".join(sorted(set(exits))) + "。")
                    check = document["markets"]["US"].get("sameDayCheck")
                    if isinstance(check, dict):
                        off, samples = check.get("closeOff"), check.get("samples")
                        if (type(off) is int and type(samples) is int and 0 < off <= samples
                                and off * 5 > samples):
                            result["reason"] += (f"同日收盤比對警示：抽查 {samples} 檔中有 {off} 檔收盤差逾 0.5%，"
                                                 "超過樣本的 20%。日期是否新鮮與價格是否相符是兩件事；"
                                                 "這是抽樣警示，不代表全市場有同比例錯價。若差異影響交易判斷，先核對個股收盤。")
                            # Quote agreement is separate from publication lag.
                            result["name"] += f"（收盤差異警示 {off}/{samples}）"
            else:
                result["reason"] += f"個股落後 {counts.get('stale', '未知')} 檔、缺少 {counts.get('missing', '未知')} 檔。"
        reason_code = history_reason
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        result["status"], result["reason"] = "missing", f"無法判定：{exc}。"
    if history is not None:
        success = None
        if reason_code in {"within-window", "late-source", "stale-source", "upstream-retained"}:
            # The bundle may refresh without this individual source succeeding.
            # Its validated as-of date is the only source-local evidence here.
            success = (result["dataDate"] if source.source_status_field
                       else result["generatedAt"] or result["dataDate"])
        history.append({"kind": "source", "id": source.id, "status": result["status"],
                        "reasonCode": reason_code, "lastSuccessAt": success})
    return result


def evaluate_screenshot(source, document, now, root, history=None):
    """Track the immutable public JPEG and its capture, not the bundle's publication time."""
    result = dict(id=source.id, name=source.name, market=source.market, path=source.path,
                  dataDate=None, generatedAt=None, expectedDate=None, lagTradingDays=None,
                  status="missing", reason="尚無可驗證的新聞截圖。")
    code = "input-unavailable"
    try:
        entry = document["sources"][source.date_field]
        streak = entry["failStreak"]
        if document["version"] != 1 or type(streak) is not int or streak < 0:
            raise ValueError
        if streak:
            detail = {"connection-reset": "連線重設", "timeout": "連線逾時", "replay-url": "回放網址不符",
                      "archive-too-old": "沒有 36 小時內合格的公開存檔", "archive-unavailable": "沒有可用的公開存檔",
                      "access-denied": "來源未開放擷取"}.get(entry.get("failureCode"), "擷取失敗")
            result["reason"] = f"連續 {streak} 次截圖失敗（{detail}）；尚無可驗證的截圖。"
        filename = entry["file"]
        prefix = source.id.removeprefix("news-shot-")
        if not re.fullmatch(rf"docs/news/{prefix}-\d{{8}}-[a-f0-9]{{12}}\.jpg", filename) or not (Path(root) / filename).is_file():
            raise ValueError
        sent = data_status_history.timestamp(entry["sentAt"])
        captured = data_status_history.timestamp(entry["snapshot"]) if "snapshot" in entry else sent
        if max(sent, captured) > now:
            code = "future-data"
            raise ValueError
        result.update(generatedAt=sent.isoformat(), dataDate=captured.astimezone(data_status_history.TAIPEI).date().isoformat())
        age = now - captured
        label = "存檔" if "snapshot" in entry else "直接截圖"
        result["reason"] = f"{label}距今 {age.total_seconds() / 3600:.1f} 小時，超過 36 小時視為過期。"
        if streak:
            result["reason"] = f"連續 {streak} 次截圖失敗（{detail}），沿用舊圖。" + result["reason"]
            result["status"], code = "stale", "upstream-retained"
        elif age > timedelta(hours=36):
            result["status"], code = "stale", "stale-source"
        else:
            result["status"], code = "ok", "within-window"
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        pass
    if history is not None:
        history.append(dict(kind="source", id=source.id, status=result["status"],
                            lastSuccessAt=result["generatedAt"], reasonCode=code))
    return result


def evaluate_archive(source, document, now, generated, error, universe, history=None):
    if __package__:
        from . import archive_block_age as block_age
    else:
        import archive_block_age as block_age

    row = evaluate(source, document, now, archive_generated=generated, error=error, history=history)
    if isinstance(universe, dict):
        age = block_age.validated(universe.get("markets"), source.market)
        if age is not None:
            row[block_age.FIELD] = age
    return row


def github_json(path, repository, token, accept="application/vnd.github+json"):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("未設定有效的 GITHUB_REPOSITORY")
    headers = {"Accept": accept, "User-Agent": "Atlas-data-status", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(f"https://api.github.com/repos/{repository}/{path}", headers=headers), timeout=15) as response:
        return json.load(response)


RUN_STATUSES = frozenset({"completed", "queued", "in_progress", "requested", "waiting", "pending"})
RUN_CONCLUSIONS = frozenset({"success", "failure", "cancelled", "skipped", "timed_out",
                             "action_required", "neutral", "startup_failure", "stale"})


def public_run_time(value):
    try:
        if not isinstance(value, str) or "T" not in value:
            return None
        return parsed_time(value).astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def valid_success_times(runs, now):
    for run in runs:
        if not isinstance(run, dict):
            raise ValueError("Invalid Actions run")
        if run.get("status") == "completed" and run.get("conclusion") == "success":
            value = datetime.fromisoformat(public_run_time(run.get("updated_at")) or "")
            if value > now:
                # The run finished after the report cutoff (including --now replays).
                continue
            yield value


def saturday_publications(result):
    # The preview deliberately has no publication step. It must neither mask
    # a missed slot nor count as a successful refresh.
    runs = result["workflow_runs"]
    if not isinstance(runs, list) or any(not isinstance(run, dict) for run in runs):
        raise ValueError("Invalid Saturday run metadata")
    publications = [run for run in runs if run.get("display_title") != "Saturday US preview"]
    if not publications and result.get("total_count", len(runs)) > len(runs):
        raise ValueError("Saturday history truncated")
    return publications


def workflow_status(repository, token, request=github_json, now=None, history=None, previous=None):
    now = now or datetime.now(timezone.utc)
    cached_rows = previous.get("workflows", ()) if isinstance(previous, dict) and previous.get("version") == 1 else ()
    cached = {row.get("file"): row.get("delivery") for row in cached_rows if isinstance(row, dict)} if isinstance(
        cached_rows, list) else {}
    def describe(item):
        filename, name = item
        row = {"file": filename, "name": name, "status": "unknown", "conclusion": None,
               "startedAt": None, "updatedAt": None, "url": f"https://github.com/{repository}/actions/workflows/{filename}"}
        endpoint = f"actions/workflows/{filename}/runs?branch=main"
        listed, runs = False, []
        try:
            result = request(f"{endpoint}&per_page=10", repository, token)
            runs = saturday_publications(result) if filename == SATURDAY else result["workflow_runs"]
            if not isinstance(runs, list):
                raise ValueError("Invalid Actions runs")
            if runs:
                run = runs[0]
                if not isinstance(run, dict):
                    raise ValueError("Invalid latest Actions run")
                status, conclusion = run.get("status"), run.get("conclusion")
                row.update(status=status if isinstance(status, str) and status in RUN_STATUSES else "unknown",
                           conclusion=conclusion if isinstance(conclusion, str) and conclusion in RUN_CONCLUSIONS else None,
                           startedAt=public_run_time(run.get("run_started_at")),
                           updatedAt=public_run_time(run.get("updated_at")))
                # Build a public link from a numeric id instead of publishing
                # arbitrary upstream URLs or actor/trigger metadata.
                if isinstance(run.get("id"), int) and run["id"] > 0:
                    row["url"] = f"https://github.com/{repository}/actions/runs/{run['id']}"
            else:
                row["reason"] = "沒有執行紀錄"
            listed = True
        except (HTTPException, OSError, ValueError, KeyError, TypeError) as exc:
            # Never serialize request URLs/headers or secrets in public reports.
            row["reason"] = f"無法取得執行紀錄（{type(exc).__name__}）"
        success = None
        if filename in workflow_cadence.SCHEDULES:
            _, cron = workflow_cadence.SCHEDULES[filename]
            success, available = None, listed
            if listed:
                try:
                    success = max(valid_success_times(runs, now), default=None)
                    if success is None and runs:
                        result = request(f"{endpoint}&status=success&per_page=10", repository, token)
                        successes = saturday_publications(result) if filename == SATURDAY else result["workflow_runs"]
                        if not isinstance(successes, list):
                            raise ValueError("Invalid Actions successes")
                        success = max(valid_success_times(successes, now), default=None)
                        if successes and success is None:
                            raise ValueError("Missing successful run metadata")
                except HTTPException as exc:
                    row["reason"] = f"無法取得最近成功紀錄（{type(exc).__name__}）"
                    available = False
                except (OSError, ValueError, KeyError, TypeError):
                    available = False
            try:
                row["cadence"] = workflow_cadence.cadence(cron, now, success, available)
                first = KNOWN_FIRST_SCHEDULE.get(filename)
                if available and first and now < first and (filename == SATURDAY or not runs):
                    if not runs:
                        first_day = first.astimezone(data_status_history.TAIPEI).date()
                        row.update(status="not_due", reason=f"尚未到首次排程（下次 {first_day}）")
                    row["cadence"]["status"] = "not_due"
                elif available and not runs and first and now >= first and filename != SATURDAY:
                    row["reason"] = (f"已到首次排程（{first.astimezone(data_status_history.TAIPEI):%Y-%m-%d %H:%M} 台北），"
                                     "仍未找到執行紀錄。")
                elif available and filename == SATURDAY and first and now >= first:
                    slot = guard.CronClock(cron).containing_slot(now)
                    created = public_run_time(runs[0].get("created_at")) if runs else None
                    if not runs or (created and parsed_time(created) < slot - guard.EARLY_DISPATCH):
                        row.update(status="late", conclusion=None, startedAt=None, updatedAt=None,
                                   url=f"https://github.com/{repository}/actions/workflows/{filename}",
                                   reason=f"{slot:%Y-%m-%d %H:%M} UTC 時段逾期／未執行（預覽不算交付）")
                        row["cadence"]["status"] = "late"
            except ValueError:
                # One unrepresentable schedule must not discard the Actions inventory.
                row["cadence"] = {"cron": list(cron), "expectedIntervalMinutes": None,
                                  "lastSuccessAt": success.isoformat() if success else None,
                                  "status": "unknown"}
            row["delivery"] = workflow_delivery_status.observe(
                lambda path: request(path, repository, token), filename, now, cached.get(filename))
        elif history is not None and listed:
            # For non-scheduled workflows the existing list suffices; do not
            # add requests solely for the history. Unknown prior success stays unknown.
            try:
                success = max((dt for dt in valid_success_times(runs, now) if dt <= now), default=None)
            except ValueError:
                pass
        if filename == "data-status.yml":
            # The inventory is writing this very check. Do not display the
            # current workflow's inevitably in-progress Actions state or
            # invent a completed workflow result before publishing.
            row.update(status="self_check", conclusion=None, startedAt=now.isoformat(), updatedAt=now.isoformat())
        reason_code = ("runs-unavailable" if not listed else
                       "schedule-" + row["cadence"]["status"] if "cadence" in row else
                       "run-observed" if runs else "no-runs")
        return row, {"kind": "workflow", "id": filename, "status": row["conclusion"] or row["status"],
                     "lastSuccessAt": success.isoformat() if success else None, "reasonCode": reason_code}

    # Read-only and bounded. An Actions outage must not spend this job's
    # entire budget waiting for each workflow's error serially.
    with ThreadPoolExecutor(max_workers=4) as pool:
        pairs = list(pool.map(describe, WORKFLOWS.items()))
    if history is not None:
        history.extend(record for _, record in pairs)
    return [row for row, _ in pairs]


def held_inputs(universe, report_dir, now):
    def read(relative):
        try:
            return json.loads((report_dir / relative).read_text())
        except (OSError, ValueError):
            return None

    markets = universe.get("markets") if isinstance(universe, dict) else None
    observations = {}
    for market in ("TW", "US"):
        entry = markets.get(market) if isinstance(markets, dict) else None
        part = entry.get("archiveAdjustmentBlocks") if isinstance(entry, dict) and entry.get("scope") == "full" else None
        observations["archive" + market] = market_holds.archive_observation(part, now)
    observations["financialCurrency"] = market_holds.currency_observation(read("financials/index.json"), now)
    previous = read("data-status.json")
    last_valid = previous.get("heldInputLastValid") if isinstance(previous, dict) and previous.get("version") == 1 else None
    diagnostics, checkpoints = {}, {}
    for key, current in observations.items():
        before = last_valid.get(key) if isinstance(last_valid, dict) else None
        diagnostics[key], checkpoint = market_holds.compare_observation(current, before, now)
        if checkpoint is not None:
            checkpoints[key] = checkpoint
    return diagnostics, checkpoints


def archive_hold_health(markets, held_inputs, now):
    """Report observed holds separately from each archive's newest market-wide candle."""
    if __package__:
        from . import archive_block_age as age
    else:
        import archive_block_age as age
    details, stamps, reasons, status = {}, [], [], "ok"
    for code, label in (("TW", "台股"), ("US", "美股")):
        part = (markets or {}).get(code, {}) if isinstance(markets, dict) else {}
        ages = age.validated(markets, code)
        observed = (held_inputs or {}).get("archive" + code)
        count = maximum = stamp = None
        unknown = 0
        if ages and isinstance(part, dict) and part.get("scope") == "full":
            stamp = market_holds.observed_stamp(ages["observedAt"], now)
            if "heldCount" in ages:
                count, maximum, unknown = ages["heldCount"], ages["maxKnownSessions"], ages["unknownAgeCount"]
            elif observed and stamp:
                # Legacy producer stamped total near run start and age near run end.
                # Never pair unrelated generations, or mistreat a missing sample as zero.
                total_stamp = market_holds.observed_stamp(observed["observedAt"], now)
                if total_stamp and abs(stamp - total_stamp) < timedelta(hours=6):
                    count, unknown = observed["count"], ages["unknownAgeCount"]
                    if ages["overdueCount"] + unknown <= count:
                        maximum = max((s["overdueSessions"] for s in ages["samples"]), default=None)
                    else:
                        count = None
        if count is None or stamp is None:
            reasons.append(f"{label}尚無可核對的暫停統計")
            if status == "ok": status = "missing"
            continue
        stamps.append(stamp)
        details[code] = {"count": count, "maxKnownSessions": maximum, "unknownAgeCount": unknown,
                         "observedAt": stamp.isoformat()}
        duration = (f"自首次記錄暫停起，已知最久 {maximum} 個交易日" if maximum is not None else "天數未確認")
        reasons.append(f"{label} {count} 檔" + (f"（{duration}" + (f"，另 {unknown} 檔起始時間不明" if unknown else "") + "）" if count else ""))
        if count >= 10 and maximum is not None and maximum > 5:
            status = "late"
        elif count and (unknown or maximum is None) and status == "ok":
            status = "missing"
    oldest = min(stamps) if stamps else None
    return {"id": "archive-holds", "name": "K 線暫停更新", "market": "全球",
            "path": "universe.json", "type": "archive-holds", "dataDate": None,
            "generatedAt": oldest.isoformat() if oldest else None,
            "expectedDate": None, "lagTradingDays": None, "status": status, "markets": details,
            "reason": "；".join(reasons) + "。依封存查核當時已收盤的交易日計算，不代表停牌或下市。"}


def previous_status(report):
    """The data-status.json being replaced: the audits keep their history in it."""
    try:
        previous = json.loads((report / "data-status.json").read_text())
    except (OSError, ValueError):
        return {}
    return previous if isinstance(previous, dict) else {}


def statement_audit(report, now, previous):
    """financials_audit for this moment."""
    rotation = next(source for source in SOURCES if source.id == "us-sec-market-rotation")
    # fundamentals.yml starts at 19:37 UTC on the day of the 05:30 UTC close.
    sources = {"tw": replace(rotation, calendar="XTAI", publish_minutes=18 * 60)}

    def sessions_behind(lane, day):
        source = sources.get(lane, rotation)
        return lag_days(source, day, expected_date(source, now))

    return financials_audit.audit(report, now, sessions_behind, previous.get("financialsAudit"))


def upcoming_warning(report, now):
    """A failed event refresh is not a new trading day or a fresh event snapshot."""
    try:
        receipt = json.loads((report / "upcoming-events-status.json").read_text())
        if receipt["version"] != 1 or receipt["status"] not in ("kept", "refused", "partial"):
            return None
        checked = artifact_outcomes.utc_timestamp(receipt["checkedAt"])
        if checked > now:
            return None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if receipt["status"] == "partial":
        try:
            report_doc = json.loads((report / "upcoming-events.json").read_text())
            source = receipt["sourceUpdate"]
            if (receipt["reason"] != "tpex-notice"
                    or report_doc["generatedAt"] != receipt["artifactGeneratedAt"]
                    or report_doc["alertSourceUpdates"]["TWO:notice"] != source
                    or artifact_outcomes.utc_timestamp(report_doc["generatedAt"]) > checked
                    or source["status"] not in ("retained", "unavailable")):
                return None
            retained = source["status"] == "retained"
            day = date.fromisoformat(source["through"]).isoformat() if retained else None
        except (OSError, ValueError, TypeError, KeyError):
            return None
        status, due, lag = "stale", None, None
        reason = "櫃買注意股來源未核實，本次不列；其他事件已更新。"
        if retained:
            # Use the actual last XTAI close, including on weekends and holidays.
            calendar = Source("upcoming-events", "", "TW", "", "", publish_minutes=0)
            try:
                due = expected_date(calendar, now)
                built_day = parsed_time(report_doc["generatedAt"]).astimezone(data_status_history.TAIPEI).date().isoformat()
                if day <= built_day:
                    lag = lag_days(calendar, day, due)
                    if lag == 0:
                        status = "partial"
            except (KeyError, ValueError, OverflowError):
                pass  # A missing calendar cannot prove this retained portion is current.
            reason = f"今天的櫃買注意股公告未能核實，沿用至 {date.fromisoformat(day):%m/%d} 的已驗證資料；其他事件已更新。"
        return dict(id="upcoming-events", name="未來 14 天事件（部分更新）",
                    market="全球", dataDate=day, generatedAt=report_doc["generatedAt"],
                    expectedDate=due, lagTradingDays=lag, status=status, reason=reason)
    stamp = None
    if receipt["status"] == "kept":
        try:
            prior = json.loads((report / "upcoming-events.json").read_text())
            if (prior["generatedAt"] == receipt["artifactGeneratedAt"]
                    and artifact_outcomes.utc_timestamp(prior["generatedAt"]) <= checked):
                stamp = prior["generatedAt"]
        except (OSError, ValueError, TypeError, KeyError):
            pass
    reason = ("官方注意／處置公告未通過完整性檢查。" if receipt.get("reason") == "official-alert"
              else "事件資料來源未通過檢查。")
    return dict(id="upcoming-events", name="未來 14 天事件" + ("（沿用舊檔）" if stamp else "（尚未取得）"),
                market="全球", dataDate=None, generatedAt=stamp, expectedDate=None, lagTradingDays=None,
                status="stale" if stamp else "missing", reason=reason + (
                    "保留上次成功的事件檔，近期公告可能尚未收錄。" if stamp else "尚無可核對的事件檔。"))


# First observed natural scheduler attempt, not a fabricated last successful date:
# https://github.com/wudn9922/my-stock-screener/actions/runs/50585428418
MEXC_CATALOG_FIRST_ATTEMPT = date(2026, 12, 20)


def mexc_catalog_status(report, now):
    today = now.astimezone(data_status_history.TAIPEI).date()
    base = dict(id="mexc-equity-catalog", name="MEXC 圖表對照", market="全球",
                generatedAt=None, expectedDate=None, lagTradingDays=None)
    try:
        doc = json.loads((report / 'mexc-equity-catalog.json').read_text())
        if doc.get('version') != 1 or not isinstance(doc.get('rows'), list) or not doc['rows']:
            raise ValueError
        day = date.fromisoformat(doc['asOf'])
        if day > today:
            raise ValueError
        age = (today - day).days
        details = []
        delayed = False
        for market, label in [('spot', '現貨'), ('futures', '合約')]:
            item = doc.get('partitions', {}).get(market, {})
            if item.get('status') in ('held', 'partial'):
                stamp = item.get('oldestRetained') or item.get('asOf')
                held_age = (today - date.fromisoformat(stamp)).days if stamp else None
                if held_age is not None and held_age < 0:
                    raise ValueError
                if item.get('status') == 'partial':
                    label += '部分'
                if held_age is None:
                    # No initial verified row in this partition: another partition's
                    # newer publication is not its last success. Count from the first
                    # observed scheduled attempt and label that distinction.
                    age_since_attempt = max(0, (today - MEXC_CATALOG_FIRST_ATTEMPT).days)
                    details.append(f'{label}尚未發布（自首次排程已 {age_since_attempt} 天）')
                    delayed = delayed or age_since_attempt >= 2
                else:
                    details.append(f'{label}對照已 {held_age} 天未更新')
                    delayed = delayed or held_age >= 2
        reason = f'MEXC 圖表對照已 {age} 天未更新' if age >= 2 else f'最近可核實的公開對照：{day.isoformat()}'
        if details:
            reason += '；' + '、'.join(details)
        # Catalogues before 2026-12-26 have no list of gaps. A gap is information, not a late publication.
        if gaps := [row['pair'] for row in doc.get('unlinked') or [] if isinstance(row, dict) and isinstance(row.get('pair'), str)]:
            reason += f'；{len(gaps)} 個股票或商品類合約還沒有本站圖表（' + '、'.join(gaps[:5]) + ('…' if len(gaps) > 5 else '') + '）'
        return dict(base, dataDate=day.isoformat(), status='stale' if age >= 2 or delayed else (
            'retained' if details else 'ok'), reason=reason + '。')
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        if today < MEXC_CATALOG_FIRST_ATTEMPT:
            return None  # Historical snapshots before this product existed.
        days = (today - MEXC_CATALOG_FIRST_ATTEMPT).days
        reason = (f'MEXC 圖表對照已 {days} 天未更新（自首次排程起算；尚無可驗證的發布）。' if days >= 2
                  else '尚無可驗證的 MEXC 圖表對照發布。')
        return dict(base, dataDate=None, status='missing', reason=reason)


def build(root=ROOT, now=None, archive=None, archive_generated=None, archive_error=None, workflows=(), history=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    report, previous = Path(root) / "docs/report", previous_status(Path(root) / "docs/report")
    prior_sources = previous.get("sources")
    prior_rows = {r.get("id"): r for r in prior_sources if isinstance(r, dict)} if isinstance(prior_sources, list) else {}
    loaded, sources = {}, []
    holds = checkpoints = {}
    for source in SOURCES:
        if source.path == "@archive":
            error = archive_error or (None if archive else "無法讀取 kline-archive manifest.json")
            universe, _ = loaded.get("universe.json", (None, None))
            sources.append(evaluate_archive(source, archive, now, archive_generated, error, universe, history))
            continue
        else:
            if source.path not in loaded:
                try:
                    loaded[source.path] = (json.loads((Path(root) / "docs/report" / source.path).read_text()), None)
                except (OSError, ValueError) as exc:
                    loaded[source.path] = (None, f"檔案無法讀取 {source.path}（{type(exc).__name__}）")
            doc, error = loaded[source.path]
        if source.kind == "archive-holds":
            holds, checkpoints = held_inputs(doc, Path(root) / "docs/report", now)
            row = archive_hold_health(doc.get("markets") if isinstance(doc, dict) else None, holds, now)
            sources.append(row)
            if history is not None:
                history.append({"kind": "source", "id": source.id, "status": row["status"],
                                "reasonCode": {"ok": "within-window", "late": "late-source",
                                               "missing": "input-unavailable"}[row["status"]],
                                "lastSuccessAt": row["generatedAt"] if row["status"] != "missing" else None})
            continue
        if source.kind == "screenshot":
            sources.append(evaluate_screenshot(source, doc, now, root, history))
            continue
        start = None
        if source.id.startswith("index-turnover-") and error and "FileNotFoundError" in error:
            # If the entire report store is unreadable, retain normal missing-input diagnostics.
            primary = loaded.get("latest.json", (None,))[0]
            if isinstance(primary, dict) and primary.get("reportDate"):
                prior = prior_rows.get(source.id, {})
                start = prior.get("turnoverMonitoringFrom") or prior.get("dataDate") or now.astimezone(data_status_history.TAIPEI).date().isoformat()
        codes = None
        if source.id == "tw-finmind":
            try:
                codes = finmind.universe_codes(loaded.get("universe.json", (None,))[0])
            except (AttributeError, TypeError, ValueError):
                pass  # Unreadable roster cannot establish market coverage.
        sources.append(evaluate(source, doc, now, archive_generated=archive_generated, error=error, history=history,
                                turnover_monitoring_from=start, finmind_codes=codes))
    events_warning = upcoming_warning(Path(root) / "docs/report", now)
    if events_warning:
        sources.append(events_warning)
    if hold := monthly_revenue_outcome.verified_hold(Path(root) / "docs/report", now):
        tz = data_status_history.TAIPEI
        observed = parsed_time(hold["checkedAt"]).astimezone(tz)
        current = now.astimezone(tz)
        expected = monthly_revenue_outcome.previous_calendar_month(current, tz=tz)
        status = "stale" if current.day >= 16 and hold["month"] < expected else "retained"
        sources.append(dict(id="tw-monthly-revenue-held", name="上櫃月營收沿用",
                            market="TW", dataDate=None, generatedAt=hold["generatedAt"],
                            expectedDate=None, lagTradingDays=None, status=status,
                            reason=f"資料月 {hold['month']}。{observed:%m/%d %H:%M} 台北查核："
                                   "上櫃來源暫時無法取得，上市與上櫃月營收仍保留上次可驗證的整份快照，"
                                   "這不是新的月營收交付。"))
    if mexc := mexc_catalog_status(Path(root) / 'docs/report', now):
        sources.append(mexc)
    by_id = {row["id"]: row for row in sources}
    ma = by_id.get("ma-selector")
    if ma:
        indexed, _ = loaded.get("ma-selector/index.json", (None, None))
        today = now.astimezone(data_status_history.TAIPEI).date()
        audit = ma_selector_health.inspect(indexed, Path(root) / "docs/report/ma-selector", today)
        if audit is not None:
            ma["maCoverage"] = audit
            if not (audit["v2"] or audit["v3"]):
                ma["status"] = "missing"
            elif ma["status"] == "ok" and (audit["missing"] or audit["invalid"] or audit["staleIndividual"]):
                ma["status"] = "retained"
            if ma["status"] in ("retained", "missing"):
                explain_issue(ma, ma_selector_health.reason(audit))
            else:
                ma["reason"] += " " + ma_selector_health.reason(audit)
            if history is not None:
                observed = next((item for item in reversed(history)
                                 if item.get("kind") == "source" and item.get("id") == "ma-selector"), None)
                if observed is not None:
                    observed["status"] = ma["status"]
                    if ma["status"] == "retained":
                        observed["reasonCode"] = "upstream-retained"
                    elif ma["status"] == "missing":
                        observed.update(reasonCode="invalid-input", lastSuccessAt=None)
        else:
            ma["reason"] += " 無法核對個股覆蓋，不能以最新基準日視作全部已更新。"
    insider = by_id.get("us-insider-buys")
    if insider and insider["status"] == "missing":
        insider["reason"] = "尚未取得可驗證的 SEC Form 4 資料，不代表沒有買進。" + insider["reason"]
        workflow = next((row for row in workflows if row["file"] == "insider-buys-us.yml"), None)
        if workflow and workflow.get("conclusion") in ("failure", "timed_out"):
            insider["reason"] += ("最近 SEC Form 4 收集未成功，尚無可驗證的正常輸出。"
                                  "請查看下方工作流程的失敗步驟；失敗不代表本期沒有申報。")
    insider_report, _ = loaded.get("insider-buys-us.json", (None, None))
    if insider:
        initial_status = insider["status"]
        incomplete = isinstance(insider_report, dict) and insider_report.get("incomplete") is True and initial_status != "missing"
        filing_only = False
        if incomplete:
            detail, filing_only = incomplete_form4_reason(insider_report, insider["dataDate"])
            explain_issue(insider, detail)
        try:
            progress = json.loads((Path(root) / "docs/report" / INSIDER_PROGRESS).read_text())
        except (OSError, ValueError):
            progress = None
        note = collection_note(progress, insider_report if isinstance(insider_report, dict) else None,
                               now.astimezone(data_status_history.TAIPEI).date())
        if note:
            if initial_status == "ok" and not incomplete:
                explain_issue(insider, note.strip())
            else:
                insider["reason"] += note
        if initial_status == "ok" and (incomplete or note):
            pending_only = bool(note) and progress.get("state") == "pending-filings"
            only_filings = (not incomplete or filing_only) and (not note or pending_only)
            insider["status"] = "partial" if insider["lagTradingDays"] == 0 and only_filings else "late"
            if history is not None:
                observed = next(r for r in reversed(history) if r["kind"] == "source" and r["id"] == insider["id"])
                observed.update(status=insider["status"], reasonCode="partial-input" if insider["status"] == "partial" else "late-source")
    skipped = insider_report.get("permanentlySkipped404") if isinstance(insider_report, dict) else None
    if insider and isinstance(skipped, list) and skipped:
        insider["reason"] += f"有 {len(skipped)} 份 Form 4 申報超過 7 天仍回傳 404，已永久略過；未列出不代表沒有買進。"
    report_index, _ = loaded.get("financials/index.json", (None, None))
    basis_row = by_id.get("financial-basis-review")
    basis = report_index.get("financialBasisDiagnostics") if isinstance(report_index, dict) else None
    if basis_row and isinstance(basis, dict):
        counts = (basis.get("counts") or {}).get("annual") or {}
        ratio, held = (counts.get(key, 0) for key in ("epsRatioReview", "heldForComparison"))
        if all(type(n) is int and n >= 0 for n in (ratio, held)):
            audit = (basis.get("reconciliation") or {}).get("annual") or {}
            done, pending = audit.get("reconciled"), audit.get("pending")
            proven = (audit.get("flagged") == ratio and type(done) is int and type(pending) is int
                      and min(done, pending) >= 0 and done + pending == ratio)
            detail = (f"已依申報欄位核對 {done:,} 筆，尚有 {pending:,} 筆待核對" if proven
                      else "列待核對")
            basis_row["reason"] += (f"年度資料有 {held:,} 筆不採為比較基準，"
                                    f"{ratio:,} 筆稀釋 EPS 與淨利換算值差逾兩倍，{detail}；原報表未改寫。")
    warning = by_id.get("breakout-warning-us")
    archive_us = by_id.get("archive-us")
    if warning and warning["status"] in ("late", "stale") and archive_us and archive_us["status"] != "missing":
        through = archive_us["dataDate"]
        if through < warning["expectedDate"]:
            warning["reason"] += f"等待美股 K 線封存（市場最新日期 {through}）。"
        else:
            warning["reason"] += f"美股市場封存最新日期已至 {through}，等待個股與指數資料齊備後重建警示。"
    result = {"version": 1, "generatedAt": now.isoformat(), "summary": {state: sum(row["status"] == state for row in sources) for state in STATES}, "sources": sources, "workflows": list(workflows)}
    result["summary"]["late"] += sum(run["status"] == "late" for run in result["workflows"])
    universe = loaded.get("universe.json", (None, None))[0]
    result["archiveStaleUS"] = market_holds.stale_us_observation(universe, now)
    result["heldInputs"], result["heldInputLastValid"] = holds, checkpoints
    result["financialsAudit"] = statement_audit(report, now, previous)
    result["statementCrossCheck"] = statement_crosscheck.check(report, now, previous.get("statementCrossCheck"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/report/data-status.json")
    parser.add_argument("--archive-dir", type=Path, help="Optional local read-only checkout for Taiwan archive quality")
    parser.add_argument("--archive-ref", help="Read local git ref:manifest.json; never checkout or mutate the archive")
    parser.add_argument("--now", help="ISO UTC time for deterministic verification")
    parser.add_argument("--offline", action="store_true", help="No GitHub requests")
    parser.add_argument("--stock-digest-outcome", type=Path, help="Read the stock digest build receipt from this job")
    args = parser.parse_args()
    now = parsed_time(args.now) if args.now else datetime.now(timezone.utc)
    repository = os.environ.get("GITHUB_REPOSITORY", "wudn9922/my-stock-screener")
    token = os.environ.get("GITHUB_TOKEN", "")
    archive, generated, error = None, None, None
    try:
        if args.archive_ref:
            archive = json.loads(subprocess.check_output(["git", "show", f"{args.archive_ref}:manifest.json"], cwd=args.root))
            generated = subprocess.check_output(["git", "show", "-s", "--format=%cI", args.archive_ref], cwd=args.root).decode().strip()
        elif not args.offline:
            # Per-symbol/year hashes can exceed Contents API's 1 MB base64-envelope limit.
            # Raw media remains authenticated at api.github.com and supports larger manifests.
            archive = github_json("contents/manifest.json?ref=kline-archive", repository, token, accept="application/vnd.github.raw+json")
            commits = github_json("commits?sha=kline-archive&path=manifest.json&per_page=1", repository, token)
            generated = commits[0]["commit"]["committer"]["date"]
    except (OSError, ValueError, KeyError, IndexError, subprocess.CalledProcessError) as exc:
        error = f"無法讀取 kline-archive（{type(exc).__name__}）"
    try:
        previous = json.loads(args.output.read_text())
    except (OSError, ValueError):
        previous = None
    history = []
    workflows = () if args.offline else workflow_status(repository, token, now=now, history=history, previous=previous)
    result = build(args.root, now, archive, generated, error, workflows, history)
    if (args.stock_digest_outcome is None and isinstance(previous, dict)
            and isinstance(previous.get("artifactOutcomes"), dict)):
        result["artifactOutcomes"] = previous["artifactOutcomes"]
    if args.stock_digest_outcome is not None:
        result["artifactOutcomes"] = {"stockDigest": artifact_outcomes.read_digest_outcome(args.stock_digest_outcome, now)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".json.tmp")
    if args.archive_dir is not None:
        if __package__:
            from . import archive_health
        else:
            import archive_health
        result["archiveHealth"] = archive_health.measure(args.archive_dir, now, args.root / "docs/report/market-closures.json")
        archive_health.warn(result["archiveHealth"])
    temporary.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary.replace(args.output)
    print(f"Data status: {result['summary']}; {args.output.stat().st_size:,} bytes")
    try:
        invalid = data_status_history.update(args.output.with_name(data_status_history.FILENAME), now, history)
        if invalid:
            print(f"::warning::Data status history ignored {invalid} unreadable record(s)")
    except (OSError, ValueError, OverflowError) as exc:
        print(f"::warning::Data status history not updated ({type(exc).__name__}); primary snapshot retained")


if __name__ == "__main__":
    main()
