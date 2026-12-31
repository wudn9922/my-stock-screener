#!/usr/bin/env python3
"""
台股籌碼（只含兩項）：外資及陸資持股比率、集保戶股權分散表總股東人數 → docs/report/tw-chips.json。

使用者明確只要這兩項，其他籌碼（三大法人買賣超、融資券、大戶持股級距…）都不做。

== 資料來源與「未能驗證」清單 ==
容器連不到下列任何官方網站，所以以下端點與欄位格式都是依記憶寫成「欄位名稱導向、容錯」的解析器，
**尚未用真實回應驗證**。第一次在 GitHub Actions 跑時，請對照日誌：欄位找不到時，解析器會把實際看到的
欄位名稱印出來（`::warning::` 與 step summary），照著調整 FIELD_* 常數或端點即可。

1. 上市外資持股（TWSE，未能驗證）
   https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date=YYYYMMDD&selectType=ALLBUT0999&response=json
   預期：{"stat":"OK","date":"YYYYMMDD","fields":[證券代號, 證券名稱, 國際證券辨識號碼, 發行股數,
   外資及陸資尚可投資股數, 全體外資及陸資持有股數, 外資及陸資尚可投資比率, 全體外資及陸資持股比率, ...],"data":[[...]]}
   `stat` 不是 OK（假日 / 未出表：「很抱歉，沒有符合條件的資料」）視為「該日無資料」，不是錯誤。
   取「全體外資及陸資持股比率」欄（標頭含「持股比率」且不含「尚可」「上限」）；找不到時退而用 持有股數 / 發行股數。
2. 上櫃外資持股（TPEx，未能驗證，最不確定的一項）
   依序嘗試的端點（可用環境變數 TPEX_QFII_URL 或 --tpex-url 加入自己的範本，範本可用
   {roc}=114/10/14、{ymd}=20251014、{slash}=2025/10/14、{iso}=2025-10-14）：
     a. https://www.tpex.org.tw/web/stock/3insti/qfii/qfii_result.php?l=zh-tw&o=json&d={roc}
        舊版格式：{"reportDate":"114/10/14","aaData":[[代號,名稱,發行股數,尚可投資股數,持有股數,尚可投資比率,持股比率,...]]}
        （沒有欄位名稱，改用「位置」並以 持有/發行 交叉驗算，驗算不過就判定格式不符）
     b. https://www.tpex.org.tw/www/zh-tw/insti/qfii?type=Daily&date={slash}&id=&response=json
        新版格式的純猜測：{"stat":"ok","date":"20251014","tables":[{"fields":[...],"data":[...]}]}
   全部失敗時：上櫃個股的 foreign 欄位不輸出、sources.tpex.status 標 unavailable（有舊資料則保留舊資料並標 stale），
   **不影響上市與股東人數**。
3. 總股東人數（集保結算所開放資料，未能驗證）
   https://opendata.tdcc.com.tw/getOD.ashx?id=1-5
   CSV（可能帶 BOM）：資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%
   持股分級 17 為合計列，其「人數」即總股東人數（第 16 級為差異數調整，不計入）。只提供最新一週；歷史靠每次
   執行把新的一週加進既有 tw-chips.json 累積（同一週重跑不會重複）。只取最新資料日期。該週完全沒有第 17 級時，
   每檔限第 1~15 級人數各有一筆且均有效才加總，並印出警告。

== 輸出格式（version 1）==
{
  "version": 1,
  "generatedAt": "2026-10-14T11:40:00+00:00",     # 內容有變動時才更新；內容沒變就不改寫檔案
  "sources": {                                     # 各來源的最新狀態
    "twse": {"label":"證交所","asOf":"2026-10-14","status":"ok|stale|unavailable","message":null|"說明"},
    "tpex": {"label":"櫃買中心", ...},
    "tdcc": {"label":"集保結算所", ...}            # asOf = 最新一週的資料日期
  },
  "axes": {                                        # 共用日期軸（舊→新，個股序列與之等長，缺值為 null）
    "foreign": {"twse":["2026-04-20",...], "tpex":[...]},   # 最多約 120 個交易日
    "holders": ["2025-10-17",...]                           # 最多 52 週
  },
  "stocks": {                                      # 只含有任一項資料的個股，key 為 data/ 檔名的代號
    "2330.TW": {
      "foreign": {"pct":72.51,"asOf":"2026-10-14",
                  "d1":-0.03,"d1Date":"2026-10-13",   # 較前一個有資料的交易日（百分點）
                  "m1":0.2,"m1Date":"2026-09-12",     # 較「30 天前（含）以前最近一日」（百分點；歷史不夠長為 null）
                  "series":[72.4,...]},               # 對齊 axes.foreign.<twse|tpex>
      "holders": {"count":1234567,"asOf":"2026-10-10",
                  "wow":-1234,"wowDate":"2026-10-03", # 較上一週（人）
                  "series":[...]}                     # 對齊 axes.holders
    }
  }
}
檔案以「每檔一行」輸出（合法 JSON，git diff 較好讀）。

== 範圍 ==
data/ 的 {4碼, 非 0 開頭}.TW.csv / .TWO.csv 與 docs/report/financials/ 的同名 .json 聯集（普通股；0 開頭的 ETF 不收）。

== 行為保證 ==
- 抓取層：timeout、重試（指數退避）、請求間隔、User-Agent；單一來源失敗保留舊檔該來源的欄位，其餘照更新。
- 輸出前驗證（涵蓋率、比率 0–100、人數為非負整數、序列長度）；不合格就不覆蓋舊檔。
- 單一來源失敗不讓 workflow 變紅：以 `::warning::` 提示並寫入 step summary；程式本身的 bug 才會非零結束。

用法：python scripts/build_tw_chips.py [--lookback-days 10] [--dry-run]
首次建檔想一次補約 120 個交易日的外資歷史：--lookback-days 200（約 140 個工作日 × 2 市場，請求間隔下需 10 分鐘以上）。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import tempfile
import time
from bisect import insort
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time as wall_time, timedelta, timezone

CHIPS_JSON_VERSION = 1
FOREIGN_HISTORY_DAYS = 120
# Public latest-day snapshot: https://data.gov.tw/dataset/20214 (Open Government Data License 1.0).
TPEX_FOREIGN_SHARES_URL = "https://www.tpex.org.tw/openapi/v1/tpex_3insti_qfii"
MAX_SAFE_SHARES = 2**53 - 1
TPEX_SHARES_BACKFILL_PER_RUN = 8  # Bounded free public Historical QFII reads per ordinary run.
FOREIGN_REFILL_PER_RUN = 10  # Older sessions re-read per market and run for stocks that joined the list later.
TPEX_SHARES_HISTORY_DAYS = 160  # Cover Atlas's default 150 daily candles plus a small margin.
TPEX_SHARES_MAX_CALENDAR_DAYS = 280  # Bound the older-session search without adding jobs.
HOLDER_HISTORY_WEEKS = 53  # 52-week delta needs the baseline plus 52 observations
# 單日或單次下載解析出的股票數，至少要涵蓋名單中該市場股票的這個比例，否則視為格式或內容有問題
MIN_COVERAGE = 0.5
REFILL_COVERAGE = 0.95  # An older session with fewer stocks than this share of the latest one is read again.
# 最終輸出至少要有名單的這個比例的個股有資料
MIN_STOCK_RATIO = 0.3
# 一天內被剔除的異常列（比率超出 0–100 等）超過這個比例就整天不採用
MAX_DROPPED_RATIO = 0.02
LOOKBACK_DAYS_DEFAULT = 10
M1_DAYS = 30
M1_TOLERANCE_DAYS = 10
WOW_MAX_GAP_DAYS = 21
CONSECUTIVE_FAILURE_LIMIT = 2
# The first same-day lookup may predate TWSE's late-evening table. Keep
# the normal early publication, and touch only this source in the extra pass.
TWSE_RETRY_START = wall_time(21, 40)
TWSE_RETRY_DEADLINE = wall_time(22, 30)
TWSE_RETRY_GAP = timedelta(minutes=20)
TWSE_RETRY_ATTEMPTS = 3

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA_DIR = os.path.join(REPO_ROOT, "data")
DEFAULT_FINANCIALS_DIR = os.path.join(REPO_ROOT, "docs", "report", "financials")
DEFAULT_OUT = os.path.join(REPO_ROOT, "docs", "report", "tw-chips.json")

TAIPEI = timezone(timedelta(hours=8))
USER_AGENT = "Mozilla/5.0 (compatible; my-stock-screener-chips/1.0; +https://github.com/wudn9922/my-stock-screener)"

TWSE_URL = "https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date={ymd}&selectType=ALLBUT0999&response=json"
TPEX_URLS = (
    "https://www.tpex.org.tw/web/stock/3insti/qfii/qfii_result.php?l=zh-tw&o=json&d={roc}",
    "https://www.tpex.org.tw/www/zh-tw/insti/qfii?type=Daily&date={slash}&id=&response=json",
)
TDCC_URL = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"

SOURCE_LABELS = {"twse": "證交所", "tpex": "櫃買中心", "tdcc": "集保結算所", "tpexShares": "櫃買中心外資及陸資總持股"}

UNIVERSE_PATTERN = re.compile(r"^([1-9]\d{3})\.(TWO?)\.(?:csv|json)$")
SYMBOL_PATTERN = re.compile(r"^([1-9]\d{3})\.(TWO?)$")

# --- 欄位名稱（標頭正規化後以「包含」比對；改欄位名稱只需動這裡）---
FIELD_CODE = (("證券代號",), ("股票代號",), ("代號",), ("securitiescompanycode",), ("stockno",), ("code",))
FIELD_FOREIGN_PCT = (("全體", "持股比"), ("外資", "持股比"), ("持股比",))
FIELD_PCT_EXCLUDE = ("尚可", "上限")
FIELD_ISSUED = (("發行股數",), ("已發行股數",))
FIELD_HELD = (("全體", "持有股數"), ("外資", "持有股數"), ("持有股數",))
HELD_EXCLUDE = ("尚可",)
# 沒有欄位名稱時的位置推測：(代號, 發行股數, 持有股數, 持股比率)，依序以交叉驗算挑出可用者
POSITIONAL_LAYOUTS = ((0, 2, 4, 6), (0, 3, 5, 7))
TDCC_DATE = (("資料日期",), ("日期",), ("date",))
TDCC_CODE = (("證券代號",), ("代號",), ("code",))
TDCC_LEVEL = (("持股分級",), ("分級",), ("level",))
TDCC_PEOPLE = (("人數",), ("people",), ("holders",))
TDCC_TOTAL_LEVEL = 17

NODATA_PATTERN = re.compile(r"沒有符合|無符合|無資料|查無|尚無|尚未|查詢日期大於可查詢最大日期|no data", re.IGNORECASE)
BLANK_VALUES = {"", "-", "--", "---", "—", "－", "n/a", "na", "x", "null", "none", "nan", "不適用", "無"}


# ---------------------------------------------------------------- 純函式：解析 ----------------------------------------------------------------


@dataclass
class ParseResult:
    status: str  # "ok" | "nodata" | "error"
    date: str | None = None
    rows: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    message: str = ""


def to_number(value):
    """寬鬆轉數字：千分位逗號、%、全形空白；`--`、空字串、N/A 等回傳 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = re.sub(r"<[^>]*>", "", str(value)).replace("　", " ").strip()
    text = text.replace(",", "").replace("，", "").replace("%", "").replace("％", "").strip()
    if text.lower() in BLANK_VALUES:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def decode_payload(data) -> str:
    """bytes / str → str；去 BOM；UTF-8 失敗時退回 Big5（舊版 CSV）。"""
    if isinstance(data, str):
        return data.lstrip("﻿")
    for encoding in ("utf-8-sig", "big5hkscs", "cp950"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_date(value) -> str | None:
    """YYYYMMDD、YYYY-MM-DD、YYYY/MM/DD、民國 1141014、114/10/14、114年10月14日 → YYYY-MM-DD；不合法回傳 None。"""
    if value is None:
        return None
    text = str(value).strip()
    candidates = []
    match = re.search(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
    if match:
        candidates.append((int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3))))
    match = re.fullmatch(r"(\d{4})[-/.]?(\d{2})[-/.]?(\d{2})", text)
    if match:
        candidates.append((int(match.group(1)), int(match.group(2)), int(match.group(3))))
    match = re.fullmatch(r"(\d{2,3})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        candidates.append((int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3))))
    match = re.fullmatch(r"(\d{3})(\d{2})(\d{2})", text)
    if match:
        candidates.append((int(match.group(1)) + 1911, int(match.group(2)), int(match.group(3))))
    for year, month, day in candidates:
        try:
            parsed = date(year, month, day)
        except ValueError:
            continue
        if parsed.year >= 1990:
            return parsed.isoformat()
    return None


def _norm(header) -> str:
    return re.sub(r"\s+", "", re.sub(r"<[^>]*>", "", str(header))).lower()


def _find_column(headers, alternatives, exclude=()):
    """回傳第一個符合的欄位 index；alternatives 依優先序，每一組內的關鍵字都要包含。"""
    for keywords in alternatives:
        for index, header in enumerate(headers):
            if all(keyword in header for keyword in keywords) and not any(bad in header for bad in exclude):
                return index
    return None


def _clean_code(value) -> str | None:
    text = re.sub(r"<[^>]*>", "", str(value if value is not None else "")).strip().strip('="').strip()
    text = text.replace("　", "").upper()
    return text if re.fullmatch(r"[0-9A-Z]{4,8}", text) else None


def _decode_json(data):
    if isinstance(data, (dict, list)):
        return data
    text = decode_payload(data).strip()
    if not text:
        raise ValueError("回應是空的")
    if text.startswith("<"):
        raise ValueError(f"回應是 HTML 而不是 JSON（可能被擋或網址改了）：{text[:100]!r}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失敗（{exc}）：{text[:100]!r}") from exc


def _tables_from_dict(table):
    rows = None
    for key in ("data", "aaData", "rows"):
        if isinstance(table.get(key), list):
            rows = table[key]
            break
    if rows is None:
        return []
    if rows and all(isinstance(row, dict) for row in rows):
        return _tables_from_list(rows)
    fields = None
    for key in ("fields", "columns", "header", "headers"):
        candidate = table.get(key)
        if isinstance(candidate, list) and candidate and all(isinstance(item, str) for item in candidate):
            fields = candidate
            break
    return [(fields, rows)]


def _tables_from_list(items):
    if items and all(isinstance(item, dict) for item in items):  # OpenAPI 風格：[{欄位: 值}, ...]
        fields = []
        for item in items:
            for key in item:
                if key not in fields:
                    fields.append(key)
        return [(fields, [[item.get(name) for name in fields] for item in items])]
    if items and all(isinstance(item, list) for item in items):
        return [(None, items)]
    return []


def extract_tables(obj):
    """從已知的回應形狀取出 [(欄位名稱 list 或 None, 資料列 list)]。"""
    if isinstance(obj, list):
        return _tables_from_list(obj)
    tables = []
    if isinstance(obj, dict):
        for sub in obj.get("tables") or []:
            if isinstance(sub, dict):
                tables.extend(_tables_from_dict(sub))
        tables.extend(_tables_from_dict(obj))
    return tables


def _response_date(obj) -> str | None:
    if not isinstance(obj, dict):
        return None
    for key in ("date", "Date", "reportDate", "資料日期", "title", "reportTitle"):
        parsed = parse_date(obj.get(key))
        if parsed:
            return parsed
    for sub in obj.get("tables") or []:
        if isinstance(sub, dict):
            parsed = _response_date(sub)
            if parsed:
                return parsed
    return None


def _positional_layout(rows):
    """沒有欄位名稱時，挑一個「持有 / 發行 ≈ 持股比率」的位置組合；都不過回傳 None。"""
    for layout in POSITIONAL_LAYOUTS:
        _, issued_i, held_i, pct_i = layout
        testable = agree = 0
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) <= max(layout):
                continue
            issued, held, pct = to_number(row[issued_i]), to_number(row[held_i]), to_number(row[pct_i])
            if issued and issued > 0 and held is not None and pct is not None:
                testable += 1
                if abs(held / issued * 100 - pct) <= 1.0:
                    agree += 1
        if testable and agree / testable >= 0.9:
            return layout
    return None


def _qfii_rows(fields, rows):
    """單一表格 → ({代號: 比率}, dropped, notes)；欄位找不到時 notes 內含實際欄位名稱，rows 為 None。"""
    notes = []
    if fields is not None:
        headers = [_norm(name) for name in fields]
        code_i = _find_column(headers, FIELD_CODE)
        pct_i = _find_column(headers, FIELD_FOREIGN_PCT, FIELD_PCT_EXCLUDE)
        issued_i = _find_column(headers, FIELD_ISSUED)
        held_i = _find_column(headers, FIELD_HELD, HELD_EXCLUDE)
        if code_i is None:
            return None, 0, [f"找不到「證券代號」欄位；實際欄位：{list(fields)}"]
        if pct_i is None and (issued_i is None or held_i is None):
            return None, 0, [f"找不到「全體外資及陸資持股比率」欄位（也無法用 持有股數/發行股數 推算）；實際欄位：{list(fields)}"]
        if pct_i is None:
            notes.append(f"找不到持股比率欄位，改用 持有股數/發行股數 推算；實際欄位：{list(fields)}")
    else:
        layout = _positional_layout(rows)
        if layout is None:
            sample = next((row for row in rows if isinstance(row, (list, tuple))), None)
            return None, 0, [f"沒有欄位名稱，且位置推測驗算失敗（持有/發行 與 持股比率 不吻合）；第一列範例：{sample}"]
        code_i, issued_i, held_i, pct_i = layout
        notes.append(f"沒有欄位名稱，依位置推測 代號/發行/持有/比率 = 第 {layout} 欄（未驗證）")

    out, dropped, mismatched, testable = {}, 0, 0, 0
    needed = max(index for index in (code_i, pct_i, issued_i, held_i) if index is not None)
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) <= needed:
            dropped += 1
            continue
        code = _clean_code(row[code_i])
        if code is None:
            continue  # 合計列、備註列等
        issued = to_number(row[issued_i]) if issued_i is not None else None
        held = to_number(row[held_i]) if held_i is not None else None
        computed = round(held / issued * 100, 2) if issued and issued > 0 and held is not None else None
        pct = to_number(row[pct_i]) if pct_i is not None else None
        if pct is None:
            pct = computed
        elif computed is not None:
            testable += 1
            if abs(computed - pct) > 1.0:
                mismatched += 1
        if pct is None:
            continue  # `--` / 空值：該檔沒有資料
        if not 0 <= pct <= 100:
            dropped += 1
            continue
        out[code] = round(pct, 2)
    if testable and mismatched / testable > 0.2:
        notes.append(f"警告：{mismatched}/{testable} 列的「持股比率」與 持有股數/發行股數 差超過 1 個百分點，欄位可能抓錯；實際欄位：{fields}")
    return out, dropped, notes


def parse_qfii(data, label: str = "外資持股") -> ParseResult:
    """TWSE / TPEx 外資及陸資持股比率回應 → ParseResult（rows: {證券代號: 持股比率 %}）。"""
    try:
        obj = _decode_json(data)
    except ValueError as exc:
        return ParseResult("error", message=f"{label}：{exc}")
    if isinstance(obj, dict) and obj.get("stat") is not None and str(obj["stat"]).strip().upper() != "OK":
        stat = str(obj["stat"]).strip()
        if NODATA_PATTERN.search(stat):
            return ParseResult("nodata", date=_response_date(obj), message=f"{label}：{stat}")
        return ParseResult("error", message=f"{label}：stat={stat!r}")
    tables = extract_tables(obj)
    if not tables:
        keys = list(obj.keys()) if isinstance(obj, dict) else type(obj).__name__
        return ParseResult("error", message=f"{label}：回應中找不到資料表（頂層欄位：{keys}）")
    notes, saw_rows = [], False
    for fields, rows in tables:
        if not rows:
            continue
        saw_rows = True
        parsed, dropped, table_notes = _qfii_rows(fields, rows)
        notes.extend(table_notes)
        if parsed is None:
            continue
        if parsed and dropped > MAX_DROPPED_RATIO * (len(parsed) + dropped):
            return ParseResult("error", notes=notes, message=f"{label}：{dropped} 列的比率超出 0–100 或欄位不足，整天不採用")
        if parsed:
            return ParseResult("ok", date=_response_date(obj), rows=parsed, notes=notes)
    if not saw_rows:
        return ParseResult("nodata", date=_response_date(obj), message=f"{label}：資料表是空的")
    return ParseResult("error", notes=notes, message=f"{label}：" + ("；".join(notes) or "找不到可用欄位"))


def parse_tdcc_distribution(data, wanted=None) -> ParseResult:
    """Official inventory denominator; levels 12–15 (>400k), 15 (>1m), never 16.

    Require complete grades and reconcile rounded published percentages (0.03pp
    per grade); malformed stocks are omitted, never represented as zero.
    """
    groups = {}
    for row in csv.DictReader(io.StringIO(decode_payload(data))):
        code = _clean_code(row.get('證券代號'))
        day = parse_date(row.get('資料日期'))
        level = to_number(row.get('持股分級'))
        if not code or not day or level is None or (wanted is not None and code not in wanted):
            continue
        group = groups.setdefault((day, code), {})
        if level in group:
            return ParseResult('error', message='TDCC duplicate grade')
        group[int(level)] = (to_number(row.get('人數')), to_number(row.get('股數')), to_number(row.get('占集保庫存數比例%')))
    if not groups:
        return ParseResult('error', message='TDCC distribution headers/data unavailable')
    latest = max(day for day, _ in groups)
    rows = {}
    for (day, code), grades in groups.items():
        if day != latest or not all(i in grades for i in [*range(1, 16), 17]):
            continue
        total_people, total_shares, _ = grades[17]
        if total_people is None or total_shares is None or total_people < 0 or total_people != int(total_people) or total_shares <= 0:
            continue
        if any(p is None or s is None or pct is None or p < 0 or s < 0 or p != int(p) or s != int(s) or not 0 <= pct <= 100
               for i, (p, s, pct) in grades.items() if i in range(1, 16)):
            continue
        if sum(grades[i][0] for i in range(1, 16)) != total_people:
            continue
        result = dict(date=day, count=int(total_people), totalShares=int(total_shares))
        good = True
        for key, levels in [('over400', range(12, 16)), ('over1000', [15])]:
            shares = sum(grades[i][1] for i in levels)
            pct = shares / total_shares * 100
            published = sum(grades[i][2] for i in levels)
            if not 0 <= pct <= 100 or abs(pct - published) > .03 * len(levels):
                good = False
            result[key] = dict(pct=round(pct, 6), people=int(sum(grades[i][0] for i in levels)), shares=int(shares), publishedPct=published)
        if good:
            rows[code] = result
    return ParseResult('ok' if rows else 'error', date=latest, rows=rows, message='' if rows else 'TDCC distribution validation failed')


def parse_tdcc_holders(data, wanted=None) -> ParseResult:
    """集保戶股權分散表 CSV → ParseResult（rows: {證券代號: 總股東人數}，date: 資料日期）。"""
    text = decode_payload(data)
    if not text.strip():
        return ParseResult("error", message="集保股權分散表：檔案是空的")
    reader = csv.reader(io.StringIO(text))
    header = next((row for row in reader if any(cell.strip() for cell in row)), None)
    if header is None:
        return ParseResult("error", message="集保股權分散表：檔案沒有標頭列")
    headers = [_norm(cell) for cell in header]
    date_i = _find_column(headers, TDCC_DATE)
    code_i = _find_column(headers, TDCC_CODE)
    level_i = _find_column(headers, TDCC_LEVEL)
    people_i = _find_column(headers, TDCC_PEOPLE)
    missing = [name for name, index in (("資料日期", date_i), ("證券代號", code_i), ("持股分級", level_i), ("人數", people_i)) if index is None]
    if missing:
        return ParseResult("error", message=f"集保股權分散表：找不到欄位 {missing}；實際欄位：{[cell.strip() for cell in header]}")
    needed = max(date_i, code_i, level_i)
    weeks, dates, bad_rows = {}, Counter(), 0
    for row in reader:
        if len(row) <= needed:
            if any(cell.strip() for cell in row):
                bad_rows += 1
            continue
        code = _clean_code(row[code_i])
        if code is None or (wanted is not None and code not in wanted):
            continue
        day = parse_date(row[date_i])
        if not day:
            bad_rows += 1
            continue
        dates[day] += 1
        grades = weeks.setdefault(day, {}).setdefault(code, {})
        level = to_number(row[level_i])
        if level is None or not level.is_integer() or not 1 <= level <= TDCC_TOTAL_LEVEL:
            bad_rows += 1
            continue
        level = int(level)
        if level == 16:  # 差異數調整，不計入
            continue
        people = to_number(row[people_i]) if len(row) > people_i else None
        if level in grades or people is None or not people.is_integer() or people < 0:
            # 記住無效或重複的級別，避免後來的列覆蓋，或把無效合計當成沒有合計。
            grades[level] = None
            bad_rows += 1
            continue
        grades[level] = int(people)
    notes = []
    if bad_rows:
        notes.append(f"{bad_rows} 列欄位不足、分級重複或數值無法解析，已略過")
    if not weeks:
        return ParseResult("error", notes=notes, message="集保股權分散表：沒有可用的資料日期")
    latest = max(weeks)
    if len(dates) > 1:
        notes.append(f"警告：檔案內有多個資料日期 {dict(dates)}，只採用最新日期 {latest}")
    stocks = weeks[latest]
    if any(TDCC_TOTAL_LEVEL in grades for grades in stocks.values()):
        rows = {code: grades[TDCC_TOTAL_LEVEL] for code, grades in stocks.items()
                if grades.get(TDCC_TOTAL_LEVEL) is not None}
    else:
        levels = range(1, 16)
        rows = {code: sum(grades[i] for i in levels) for code, grades in stocks.items()
                if all(grades.get(i) is not None for i in levels)}
        notes.append("警告：最新一週沒有第 17 級（合計）列，只採用第 1~15 級完整且不重複的加總；請確認格式是否改版")
    if not rows:
        return ParseResult("error", notes=notes, message=f"集保股權分散表：{latest} 沒有有效合計或完整分級")
    return ParseResult("ok", date=latest, rows=rows, notes=notes)


# ---------------------------------------------------------------- 純函式：歷史與輸出 ----------------------------------------------------------------


class History:
    """日期軸 + {代號: {日期: 值}}；加入同一天是覆寫（冪等），超過上限時丟掉最舊的日期。"""

    def __init__(self):
        self.dates: list[str] = []
        self.values: dict[str, dict[str, float]] = {}

    def add(self, day: str, rows: dict):
        if day not in self.dates:
            insort(self.dates, day)
        for code, value in rows.items():
            self.values.setdefault(code, {})[day] = value

    def trim(self, keep: int):
        if len(self.dates) <= keep:
            return
        dropped = set(self.dates[:-keep])
        self.dates = self.dates[-keep:]
        for code in list(self.values):
            self.values[code] = {day: value for day, value in self.values[code].items() if day not in dropped}
            if not self.values[code]:
                del self.values[code]

    def series(self, code: str):
        per_day = self.values.get(code, {})
        return [per_day.get(day) for day in self.dates]


def history_from_payload(axis, stocks, section, symbol_ok, clean=to_number):
    """從舊的 tw-chips.json 還原 History；形狀不對的個股略過。symbol_ok(symbol) 決定哪些個股屬於這個軸。"""
    history = History()
    if not isinstance(axis, list) or not all(isinstance(day, str) for day in axis):
        return history
    history.dates = sorted(set(axis))
    if history.dates != list(axis):
        return History()
    for symbol, entry in (stocks or {}).items():
        match = SYMBOL_PATTERN.match(str(symbol))
        if not match or not symbol_ok(symbol) or not isinstance(entry, dict):
            continue
        series = (entry.get(section) or {}).get("series") if isinstance(entry.get(section), dict) else None
        if not isinstance(series, list) or len(series) != len(axis):
            continue
        for day, value in zip(axis, series, strict=False):
            number = clean(value)
            if number is not None:
                history.values.setdefault(match.group(1), {})[day] = number
    return history


def _round_change(value, digits):
    return round(value, digits) if digits else int(round(value))


def _latest_and_changes(dates, series, *, digits, m1=False, gap_limit=None):
    """最新值與變化。回傳 dict 或 None（序列全空）。"""
    # Only observations with both a date and a value can be used.
    present = [(day, value) for day, value in zip(dates, series, strict=False) if value is not None]
    if not present:
        return None
    day, value = present[-1]
    out = {"value": value, "asOf": day, "prev": None, "month": None}
    if len(present) >= 2:
        prev_day, prev_value = present[-2]
        gap = (date.fromisoformat(day) - date.fromisoformat(prev_day)).days
        if gap_limit is None or gap <= gap_limit:
            out["prev"] = (_round_change(value - prev_value, digits), prev_day)
    if m1:
        target = date.fromisoformat(day) - timedelta(days=M1_DAYS)
        older = [(d, v) for d, v in present[:-1] if date.fromisoformat(d) <= target]
        if older and (target - date.fromisoformat(older[-1][0])).days <= M1_TOLERANCE_DAYS:
            out["month"] = (_round_change(value - older[-1][1], digits), older[-1][0])
    return out


def foreign_entry(dates, series):
    info = _latest_and_changes(dates, series, digits=2, m1=True)
    if info is None:
        return None
    return {
        "pct": info["value"],
        "asOf": info["asOf"],
        "d1": info["prev"][0] if info["prev"] else None,
        "d1Date": info["prev"][1] if info["prev"] else None,
        "m1": info["month"][0] if info["month"] else None,
        "m1Date": info["month"][1] if info["month"] else None,
        "series": series,
    }


def holders_entry(dates, series):
    info = _latest_and_changes(dates, series, digits=0, gap_limit=WOW_MAX_GAP_DAYS)
    if info is None:
        return None
    return {
        "count": int(info["value"]),
        "asOf": info["asOf"],
        "wow": info["prev"][0] if info["prev"] else None,
        "wowDate": info["prev"][1] if info["prev"] else None,
        "series": [None if value is None else int(value) for value in series],
    }


def safe_shares(value):
    return value if type(value) is int and 0 <= value <= MAX_SAFE_SHARES else None


def parse_snapshot_shares(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    return safe_shares(value)


def latest_share_point(axis, series):
    return next(((day, count) for day, count in zip(reversed(axis), reversed(series), strict=True) if count is not None), None)


def build_payload(universe, foreign, holders, sources, generated_at, foreign_shares=None):
    """foreign: {"twse": History, "tpex": History}；holders: History（以 4 碼代號為 key）。"""
    stocks = {}
    for symbol in sorted(universe):
        match = SYMBOL_PATTERN.match(symbol)
        code, suffix = match.group(1), match.group(2)
        entry = {}
        market = "twse" if suffix == "TW" else "tpex"
        found = foreign_entry(foreign[market].dates, foreign[market].series(code))
        if found:
            entry["foreign"] = found
        found = holders_entry(holders.dates, holders.series(code))
        if found:
            entry["holders"] = found
        if suffix == "TWO" and foreign_shares:
            series = foreign_shares.series(code)
            latest = latest_share_point(foreign_shares.dates, series)
            if latest:
                entry["foreignShares"] = {"count": latest[1], "asOf": latest[0], "series": series}
        if entry:
            stocks[symbol] = entry
    return {
        "version": CHIPS_JSON_VERSION,
        "generatedAt": generated_at,
        "sources": sources,
        "axes": {
            "foreign": {"twse": foreign["twse"].dates, "tpex": foreign["tpex"].dates},
            "holders": holders.dates,
            **({"foreignShares": foreign_shares.dates} if foreign_shares is not None else {}),
        },
        "stocks": stocks,
    }


def _iso_ok(value):
    try:
        date.fromisoformat(value)
        return True
    except (TypeError, ValueError):
        return False


def validate_payload(payload, universe_size):
    """回傳問題清單；空 list 代表可以寫檔。"""
    problems = []
    if not isinstance(payload, dict) or payload.get("version") != CHIPS_JSON_VERSION:
        return ["version 不正確"]
    axes = payload.get("axes") or {}
    foreign_axes = axes.get("foreign") or {}
    holders_axis = axes.get("holders") or []
    share_axis = axes.get("foreignShares", [])
    for name, axis in [("axes.foreignShares", share_axis), ("axes.foreign.twse", foreign_axes.get("twse")), ("axes.foreign.tpex", foreign_axes.get("tpex")), ("axes.holders", holders_axis)]:
        if not isinstance(axis, list) or not all(_iso_ok(day) for day in axis) or axis != sorted(set(axis)):
            problems.append(f"{name} 不是遞增的 ISO 日期")
    stocks = payload.get("stocks") or {}
    if not stocks:
        problems.append("沒有任何個股資料")
    elif len(stocks) < MIN_STOCK_RATIO * universe_size:
        problems.append(f"只有 {len(stocks)} 檔有資料，少於名單 {universe_size} 檔的 {int(MIN_STOCK_RATIO * 100)}%")
    for symbol, entry in stocks.items():
        match = SYMBOL_PATTERN.match(symbol)
        if not match:
            problems.append(f"{symbol} 代號格式不對")
            continue
        foreign = entry.get("foreign")
        if foreign is not None:
            axis = foreign_axes.get("twse" if match.group(2) == "TW" else "tpex") or []
            series = foreign.get("series") or []
            if len(series) != len(axis):
                problems.append(f"{symbol} foreign.series 長度 {len(series)} ≠ 日期軸 {len(axis)}")
            if any(v is not None and not (isinstance(v, (int, float)) and 0 <= v <= 100) for v in series) or not 0 <= foreign.get("pct", -1) <= 100:
                problems.append(f"{symbol} 外資持股比率超出 0–100")
        holders = entry.get("holders")
        if holders is not None:
            series = holders.get("series") or []
            if len(series) != len(holders_axis):
                problems.append(f"{symbol} holders.series 長度 {len(series)} ≠ 日期軸 {len(holders_axis)}")
            if any(v is not None and not (isinstance(v, int) and v >= 0) for v in series) or not (isinstance(holders.get("count"), int) and holders["count"] >= 0):
                problems.append(f"{symbol} 股東人數不是非負整數")
        shares = entry.get("foreignShares")
        if shares is not None:
            series = shares.get("series") if isinstance(shares, dict) else None
            if (
                match.group(2) != "TWO" or not isinstance(share_axis, list)
                or not isinstance(series, list) or len(series) != len(share_axis)
                or any(value is not None and safe_shares(value) is None for value in series)
            ):
                problems.append(f"{symbol} 外資及陸資總持股序列不正確")
            else:
                latest = latest_share_point(share_axis, series)
                if safe_shares(shares.get("count")) is None or latest != (shares.get("asOf"), shares.get("count")):
                    problems.append(f"{symbol} 外資及陸資總持股的最後日期或股數不符")
        if len(problems) >= 10:
            problems.append("（問題太多，省略其餘）")
            break
    return problems


def serialize_payload(payload) -> str:
    """合法 JSON，但每檔一行，git diff 比較好讀。"""

    def dump(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    stock_lines = ",\n".join(f"{dump(symbol)}:{dump(entry)}" for symbol, entry in payload["stocks"].items())
    head = ",".join(f'{dump(key)}:{dump(payload[key])}' for key in ("version", "generatedAt", "sources", "axes", "distributionMethod") if key in payload)
    return "{" + head + ',"stocks":{\n' + stock_lines + "\n}}\n"


def write_text_atomic(path, text):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    file_descriptor, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def load_universe(data_dir, financials_dir):
    """data/ 與 financials/ 檔名的聯集（4 碼、非 0 開頭的 .TW / .TWO）。"""
    symbols = set()
    for directory in (data_dir, financials_dir):
        if not os.path.isdir(directory):
            continue
        for name in os.listdir(directory):
            match = UNIVERSE_PATTERN.match(name)
            if match:
                symbols.add(f"{match.group(1)}.{match.group(2)}")
    return sorted(symbols)


def weekday_targets(today: date, lookback_days: int, existing: list[str]):
    """今天往前 lookback_days 天內、尚未在日期軸上的平日，舊→新。假日會被重試（便宜），不另外記錄。"""
    have = set(existing)
    days = []
    for offset in range(lookback_days, -1, -1):
        day = today - timedelta(days=offset)
        if day.weekday() < 5 and day.isoformat() not in have:
            days.append(day)
    return days


def refill_targets(history):
    """已在日期軸上、但很多股票沒有值的交易日（那天之後才加入名單），新→舊，每次最多補 FOREIGN_REFILL_PER_RUN 天。"""
    count = Counter(day for per_day in history.values.values() for day in per_day)
    if not history.dates:
        return []
    enough = REFILL_COVERAGE * count[history.dates[-1]]
    return [date.fromisoformat(day) for day in reversed(history.dates) if count[day] < enough][:FOREIGN_REFILL_PER_RUN]


# ---------------------------------------------------------------- 抓取層 ----------------------------------------------------------------


class FetchError(Exception):
    """kind: "network"（逾時 / 連線 / 5xx，重試後仍失敗）或 "http"（4xx 等，端點可能不存在）。"""

    def __init__(self, message, kind="network"):
        super().__init__(message)
        self.kind = kind


class Fetcher:
    def __init__(self, session=None, timeout=(10, 60), retries=3, delay=1.5, sleep=time.sleep, clock=time.monotonic):
        if session is None:
            import requests  # 延遲匯入：解析與測試不需要 requests

            session = requests.Session()
        self.session = session
        self.timeout = timeout
        self.retries = retries
        self.delay = delay
        self.sleep = sleep
        self.clock = clock
        self._last = None

    def _polite_wait(self):
        if self._last is not None:
            wait = self.delay - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()

    def get(self, url, timeout=None) -> bytes:
        last = "未知錯誤"
        for attempt in range(1, self.retries + 1):
            self._polite_wait()
            try:
                response = self.session.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/csv, */*"}, timeout=timeout or self.timeout)
            except Exception as exc:  # requests 的逾時 / 連線例外
                last = f"{type(exc).__name__}: {str(exc)[:160]}"
            else:
                status = response.status_code
                if status == 200:
                    return response.content
                last = f"HTTP {status}"
                if status != 429 and status < 500:
                    raise FetchError(f"{last}（{url}）", kind="http")
            if attempt < self.retries:
                self.sleep(2**attempt)
        raise FetchError(f"{last}（已重試 {self.retries} 次）", kind="network")


# ---------------------------------------------------------------- 各來源更新 ----------------------------------------------------------------


@dataclass
class Endpoint:
    name: str
    url: object  # callable(date) -> str
    parse: object  # callable(bytes) -> ParseResult


def _date_forms(day: date):
    return {
        "ymd": day.strftime("%Y%m%d"),
        "iso": day.isoformat(),
        "slash": day.strftime("%Y/%m/%d"),
        "roc": f"{day.year - 1911}/{day.month:02d}/{day.day:02d}",
    }


def twse_endpoints():
    return [Endpoint("TWSE MI_QFIIS", lambda day: TWSE_URL.format(**_date_forms(day)), lambda body: parse_qfii(body, "證交所外資持股"))]


def tpex_endpoints(extra_templates=()):
    templates = list(extra_templates) + list(TPEX_URLS)
    return [
        Endpoint(f"TPEx 端點{index + 1}", (lambda day, t=template: t.format(**_date_forms(day))), lambda body: parse_qfii(body, "櫃買外資持股"))
        for index, template in enumerate(templates)
    ]


@dataclass
class Outcome:
    status: str  # ok | stale | unavailable
    message: str | None = None
    added: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    missing_dates: list = field(default_factory=list)


def _tpex_dated_count(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+", value):
        value = value.replace(",", "")
    return parse_snapshot_shares(value)


def parse_tpex_dated_shares(body, expected, member_codes) -> dict:
    """Read published stock counts from the official dated QFII table, never from ratios.

    Counts and denominator are named/exact integers. We do not guess table
    positions, infer unavailable shares or accept a response for another day.
    """
    obj = _decode_json(body)
    if not isinstance(obj, dict) or parse_date(obj.get("date")) != expected or obj.get("stat") != "ok":
        return {}
    for table in obj.get("tables") or []:
        if not isinstance(table, dict) or parse_date(table.get("date")) != expected:
            continue
        fields = table.get("fields")
        rows = table.get("data")
        if not isinstance(fields, list) or not all(isinstance(name, str) for name in fields) or not isinstance(rows, list):
            continue
        named = [_norm(name) for name in fields]
        code_idx = _find_column(named, FIELD_CODE)
        issued_idx = _find_column(named, FIELD_ISSUED)
        held_idx = _find_column(named, (("外資", "持有股數"),), HELD_EXCLUDE)
        if None in (code_idx, issued_idx, held_idx):
            continue
        need = max(code_idx, issued_idx, held_idx)
        shares = {}
        seen = set()
        for row in rows:
            if not isinstance(row, list) or len(row) <= need:
                continue
            code = _clean_code(row[code_idx])
            if code not in member_codes:
                continue
            if code in seen:
                return {}
            seen.add(code)
            held = _tpex_dated_count(row[held_idx])
            issued = _tpex_dated_count(row[issued_idx])
            if held is not None and issued is not None and 0 < issued and held <= issued:
                shares[code] = held
        if len(shares) >= MIN_COVERAGE * len(member_codes) and len(seen) - len(shares) <= MAX_DROPPED_RATIO * len(seen):
            return shares
    return {}


def backfill_tpex_share_days(history, ratio_dates, fetch, member_codes, today):
    """Prioritize known sessions; extend beyond the 120-day ratio report using exact counts."""
    if not member_codes:
        return []
    known = sorted({day for day in ratio_dates if day <= today.isoformat()})
    existing = set(history.dates)
    missing = sorted(set(known) - existing, reverse=True)
    candidates = [(day, True) for day in missing[:TPEX_SHARES_BACKFILL_PER_RUN]]
    if (len(known) >= FOREIGN_HISTORY_DAYS and len(history.dates) < TPEX_SHARES_HISTORY_DAYS
            and len(candidates) < TPEX_SHARES_BACKFILL_PER_RUN):
        # Start before the oldest dated observations; never infer that a weekday
        # was a session. Exact official same-day publication is required to add it.
        anchor = min(history.dates[0], known[0]) if history.dates else known[0]
        cursor = date.fromisoformat(anchor) - timedelta(days=1)
        earliest = today - timedelta(days=TPEX_SHARES_MAX_CALENDAR_DAYS)
        while cursor >= earliest and len(candidates) < TPEX_SHARES_BACKFILL_PER_RUN:
            if cursor.weekday() < 5 and cursor.isoformat() not in existing:
                candidates.append((cursor.isoformat(), False))
            cursor -= timedelta(days=1)
    added = []
    bad = 0
    for day, known_session in candidates:
        try:
            body = _decode_json(fetch(TPEX_URLS[1].format(**_date_forms(date.fromisoformat(day)))))
            rows = parse_tpex_dated_shares(body, day, member_codes)
        except (FetchError, ValueError):
            body, rows = None, {}
        if rows:
            history.add(day, rows)
            added.append(day)
            bad = 0
        elif not known_session and isinstance(body, dict) and (
            NODATA_PATTERN.search(str(body.get("stat", "")))
            or (body.get("stat") == "ok" and parse_date(body.get("date")) == day
                and any(isinstance(table, dict) and parse_date(table.get("date")) == day and table.get("data") == []
                        for table in body.get("tables") or []))
        ):
            # A dated empty official table (e.g. 2026-04-03) is not a bad
            # session, and doesn't put a zero or a calendar day in the history.
            continue
        else:
            bad += 1
            if bad >= CONSECUTIVE_FAILURE_LIMIT:
                break
    history.trim(TPEX_SHARES_HISTORY_DAYS)
    return sorted(added)

def update_foreign_shares(history: History, fetch, today: date, member_codes) -> Outcome:
    """Accept a single dated, licensed snapshot. Never reconstruct from percentages or trades."""
    def reject(reason):
        return Outcome("stale" if history.dates else "unavailable", reason)

    if not member_codes:
        return reject("名單內沒有上櫃股票")
    try:
        data = _decode_json(fetch(TPEX_FOREIGN_SHARES_URL))
    except (FetchError, ValueError):
        return reject("櫃買中心 OpenAPI 暫時無法讀取")
    if not isinstance(data, list) or not data or not all(isinstance(row, dict) for row in data):
        return reject("櫃買中心 OpenAPI 未回傳有效的日快照")
    dates = {parse_date(row.get("Date")) for row in data}
    if len(dates) != 1 or None in dates:
        return reject("快照日期缺失或不一致")
    day = next(iter(dates))
    if day > today.isoformat() or (history.dates and day < history.dates[-1]):
        return reject("來源日期超前或早於已保存紀錄")

    seen = set()
    rows = {}
    for row in data:
        code = _clean_code(row.get("SecuritiesCompanyCode"))
        if code not in member_codes:
            continue
        if code in seen:
            return reject("快照內有重複股票代號")
        seen.add(code)
        count = parse_snapshot_shares(row.get("CurrentlySharesOC/FIHeld"))
        issued = parse_snapshot_shares(row.get("NumberOfSharesIssued"))
        if count is not None and issued is not None and 0 < issued and count <= issued:
            rows[code] = count
    if len(rows) < MIN_COVERAGE * len(member_codes) or (len(seen) - len(rows)) > MAX_DROPPED_RATIO * len(seen):
        return reject("快照股數欄位或覆蓋率不符")
    if not rows:
        return reject("快照沒有名單內的有效股數")
    # Corrections replace valid values on their source day, not the acquisition day.
    # A truncated repeat cannot erase previously published values.
    added = [day] if day not in history.dates else []
    history.add(day, rows)
    history.trim(TPEX_SHARES_HISTORY_DAYS)
    return Outcome("ok", "僅累積 OpenAPI 實際發布的日快照", added=added)


def update_foreign(history: History, endpoints, fetch, targets, member_codes, log=print) -> Outcome:
    """逐日抓外資持股並併入 history。無資料日（假日 / 未出表）不算失敗；連續失敗 2 天就停止，避免猛打對方。"""
    outcome = Outcome("ok")
    preferred = 0
    consecutive = 0
    for day in targets:
        result, last_error = None, "未知錯誤"
        order = [preferred] + [i for i in range(len(endpoints)) if i != preferred]
        for index in order:
            endpoint = endpoints[index]
            try:
                body = fetch(endpoint.url(day))
            except FetchError as exc:
                last_error = f"{endpoint.name}: {exc}"
                if exc.kind == "network":
                    break  # 連線層級的問題，換端點沒有幫助
                continue
            parsed = endpoint.parse(body)
            outcome.notes.extend(f"{endpoint.name}: {note}" for note in parsed.notes)
            if parsed.status in ("ok", "nodata"):
                result, preferred = parsed, index
                break
            last_error = f"{endpoint.name}: {parsed.message}"
        if result is not None and result.status == "ok":
            rows = {code: value for code, value in result.rows.items() if code in member_codes}
            if len(rows) < MIN_COVERAGE * len(member_codes):
                last_error = f"{endpoints[preferred].name}: 只解析到 {len(rows)}/{len(member_codes)} 檔名單內股票，低於 {int(MIN_COVERAGE * 100)}%（可能欄位或格式不符）"
                result = None
        if result is None:
            consecutive += 1
            outcome.errors.append(f"{day.isoformat()} {last_error}")
            log(f"  ✗ {day.isoformat()} {last_error}")
            if consecutive >= CONSECUTIVE_FAILURE_LIMIT:
                outcome.errors.append(f"連續 {CONSECUTIVE_FAILURE_LIMIT} 天失敗，停止這個來源的其餘日期")
                break
            continue
        consecutive = 0
        if result.status == "nodata":
            outcome.missing_dates.append(day.isoformat())
            log(f"  - {day.isoformat()} 無資料（假日或尚未出表）")
            continue
        actual = result.date or day.isoformat()
        if actual != day.isoformat():
            outcome.notes.append(f"請求 {day.isoformat()} 但回應日期是 {actual}，以回應日期為準")
        history.add(actual, rows)
        outcome.added.append(actual)
        log(f"  ✓ {actual} {len(rows)}/{len(member_codes)} 檔")
    history.trim(FOREIGN_HISTORY_DAYS)
    if outcome.errors and not outcome.added:
        outcome.status = "stale" if history.dates else "unavailable"
        outcome.message = "本次更新失敗，沿用舊資料" if history.dates else "資料來源暫時無法取得"
    elif not outcome.added and not history.dates:
        outcome.status = "unavailable"
        outcome.message = "查詢區間內沒有交易日資料"
    elif outcome.errors:
        outcome.message = "部分日期抓取失敗"
    return outcome


def refill_foreign(history: History, endpoints, fetch, member_codes) -> list[str]:
    """名單後來才加入的股票沒有先前的持股：重讀那些交易日，只填空白，不改已有的值，也不新增日期。"""
    known = set(history.dates)
    read = History()
    update_foreign(read, endpoints, fetch, refill_targets(history), member_codes)
    filled = set()
    for code, per_day in read.values.items():
        for day, value in per_day.items():
            own = history.values.setdefault(code, {})
            if day in known and day not in own:
                own[day] = value
                filled.add(day)
    return sorted(filled)


def update_holders(history: History, fetch, wanted_codes, url=TDCC_URL, log=print, distributions=None) -> Outcome:
    outcome = Outcome("ok")

    def fail(message):
        outcome.status = "stale" if history.dates else "unavailable"
        outcome.message = "本次更新失敗，沿用舊資料" if history.dates else "資料來源暫時無法取得"
        outcome.errors.append(message)
        log(f"  ✗ {message}")
        return outcome

    try:
        body = fetch(url)
    except FetchError as exc:
        return fail(f"集保: {exc}")
    parsed = parse_tdcc_holders(body, wanted=wanted_codes)
    if distributions is not None:
        large = parse_tdcc_distribution(body, wanted=wanted_codes)
        if large.status == 'ok':
            for code, row in large.rows.items():
                existing = {r['date']: r for r in distributions.get(code, [])}
                existing[row['date']] = row
                distributions[code] = [existing[d] for d in sorted(existing)][-HOLDER_HISTORY_WEEKS:]
        else:
            outcome.notes.append('大戶分級資料未取得完整有效分級，保留已累積歷史；總股東人數獨立更新')
    outcome.notes.extend(parsed.notes)
    if parsed.status != "ok":
        return fail(parsed.message)
    if len(parsed.rows) < MIN_COVERAGE * len(wanted_codes):
        return fail(f"集保: 只解析到 {len(parsed.rows)}/{len(wanted_codes)} 檔名單內股票，低於 {int(MIN_COVERAGE * 100)}%（可能欄位或格式不符）")
    if history.dates and parsed.date < history.dates[-1]:
        outcome.notes.append(f"檔案資料日期 {parsed.date} 早於已累積的 {history.dates[-1]}，不採用")
        return outcome
    new_week = parsed.date not in history.dates
    history.add(parsed.date, {code: int(value) for code, value in parsed.rows.items()})
    history.trim(HOLDER_HISTORY_WEEKS)
    if new_week:
        outcome.added.append(parsed.date)
    log(f"  ✓ 資料日期 {parsed.date} {len(parsed.rows)}/{len(wanted_codes)} 檔{'（新的一週）' if new_week else '（已有，覆寫）'}")
    return outcome


# ---------------------------------------------------------------- 主流程 ----------------------------------------------------------------


def _load_previous(path):
    """舊檔不存在或壞掉都回傳 None（壞掉時回傳 (None, 原因)）。"""
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, encoding="utf-8") as file:
            previous = json.load(file)
    except (OSError, ValueError) as exc:
        return None, f"舊檔無法讀取（{exc}），視為不存在"
    if not isinstance(previous, dict) or previous.get("version") != CHIPS_JSON_VERSION:
        return None, "舊檔版本不符，視為不存在"
    return previous, None


class Reporter:
    """收集警告；GitHub Actions 的 ::warning:: 與 step summary。"""

    def __init__(self, env=None):
        self.env = os.environ if env is None else env
        self.warnings: list[str] = []
        self.rows: list[tuple] = []

    def warn(self, message):
        self.warnings.append(message)
        print("::warning::" + message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))

    def row(self, source, status, as_of, detail):
        self.rows.append((source, status, as_of or "—", detail))

    def write_summary(self, extra=()):
        path = self.env.get("GITHUB_STEP_SUMMARY")
        if not path:
            return
        lines = ["## 台股籌碼（外資持股比率 / 總股東人數）", "", "| 來源 | 狀態 | 資料日 | 說明 |", "|---|---|---|---|"]
        for source, status, as_of, detail in self.rows:
            lines.append(f"| {source} | {status} | {as_of} | {str(detail).replace('|', '/')} |")
        if self.warnings:
            lines += ["", "### 警告"] + [f"- {message.splitlines()[0][:400]}" for message in self.warnings]
        lines += list(extra)
        try:
            with open(path, "a", encoding="utf-8") as file:
                file.write("\n".join(lines) + "\n")
        except OSError as exc:
            print(f"無法寫入 step summary：{exc}")


# 輸出驗證未通過且保留舊檔；workflow 以此區分「該變紅」與「單一來源意外只警告」。
REJECTED_EXIT = 2


def scheduled_taipei_day(slot):
    try:
        scheduled = datetime.fromisoformat(slot or "")
        if scheduled.utcoffset() is not None:
            return scheduled.astimezone(TAIPEI).date()
    except ValueError:
        pass
    return None


def record_delivery_eligibility(payload, reporter):
    """A scheduled receipt must cover the original Taipei trading date on both exchanges."""
    slot = reporter.env.get("CHIPS_DELIVERY_SLOT")
    output = reporter.env.get("GITHUB_OUTPUT")
    if not slot or not output:
        return
    scheduled_day = scheduled_taipei_day(slot)
    if scheduled_day is None:
        reporter.row("排程收據", "partial", None, "排程時段不明，不產生完成收據")
        return
    day = scheduled_day.isoformat()
    # An exact dated axis entry proves collection, even when this run also
    # looked at newer dates. Neither a newer asOf nor two empty reports proves a closure.
    axes = payload["axes"]["foreign"]
    missing = [SOURCE_LABELS[key] for key in ("twse", "tpex") if day not in axes[key]]
    if missing:
        reporter.row("排程收據", "partial", day, "缺少" + "、".join(missing) + "；保留備援執行")
        return
    with open(output, "a", encoding="utf-8") as handle:
        handle.write("delivery_ready=true\n")


def record_twse_retry_day(payload, outcome, now, reporter):
    """A 200 no-data result for this slot, never a request/parse failure."""
    slot_day = scheduled_taipei_day(reporter.env.get("CHIPS_DELIVERY_SLOT"))
    output = reporter.env.get("GITHUB_OUTPUT")
    local = now.astimezone(TAIPEI)
    if (output and slot_day == local.date() and local.time() < TWSE_RETRY_DEADLINE
            and not outcome.errors and slot_day.isoformat() in outcome.missing_dates
            and slot_day.isoformat() not in payload["axes"]["foreign"]["twse"]):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"twse_retry_day={slot_day.isoformat()}\n")


def twse_calendar_session(path, day):
    """Use the existing verified calendar; do not wait on holidays or an unknown day."""
    label = day.isoformat()
    try:
        with open(path, encoding="utf-8") as handle:
            calendar = json.load(handle)
        market = calendar["markets"]["TW"]
        return (calendar["version"] == 1 and calendar["validFrom"] <= label <= calendar["validTo"]
                and market["calendar"] == "XTAI" and market["timezone"] == "Asia/Taipei"
                and type(market["sessions"].get(label, {}).get("close")) is int)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def retry_twse_only(args, day, *, fetch, clock, sleep=time.sleep, env=None):
    """Late supplement after publishing the initial snapshot. No TPEx or TDCC reads."""
    reporter = Reporter(env)
    now = clock().astimezone(TAIPEI)
    deadline = datetime.combine(day, TWSE_RETRY_DEADLINE, tzinfo=TAIPEI)
    if (scheduled_taipei_day(reporter.env.get("CHIPS_DELIVERY_SLOT")) != day
            or now.date() != day or now >= deadline or args.dry_run):
        print("證交所晚間補查：已超過原交易日的補查時段，或不是正常排程")
        return 0
    if not twse_calendar_session(os.path.join(os.path.dirname(args.out), "market-calendar.json"), day):
        print("證交所晚間補查：休市或無法確認交易日，略過")
        return 0
    payload, problem = _load_previous(args.out)
    if payload is None:
        print(f"證交所晚間補查：沒有有效的第一輪檔案（{problem or '尚未建檔'}），略過")
        return 0
    universe = load_universe(args.data_dir, args.financials_dir)
    members = {symbol.removesuffix(".TW") for symbol in universe if symbol.endswith(".TW")}
    if not members or validate_payload(payload, len(universe)):
        print("證交所晚間補查：第一輪資料或上市名單不完整，略過")
        return 0
    label = day.isoformat()
    axis = payload["axes"]["foreign"]["twse"]
    if axis and axis[-1] >= label:
        print("證交所晚間補查：同日或較新資料已經存在，略過")
        return 0

    endpoint = twse_endpoints()[0]
    due = max(datetime.combine(day, TWSE_RETRY_START, tzinfo=TAIPEI), now + TWSE_RETRY_GAP)
    for attempt in range(1, TWSE_RETRY_ATTEMPTS + 1):
        if due >= deadline:
            break
        delay = (due - clock().astimezone(TAIPEI)).total_seconds()
        if delay > 0:
            print(f"證交所晚間補查：等待至 {due:%H:%M}（台北）")
            sleep(delay)
        if clock().astimezone(TAIPEI) >= deadline:
            break  # hosted runner slept or was suspended past the cutoff
        print(f"證交所晚間補查：{label}，第 {attempt}/{TWSE_RETRY_ATTEMPTS} 次")
        try:
            parsed = endpoint.parse(fetch(endpoint.url(day)))
        except FetchError as exc:
            reporter.warn(f"證交所晚間補查連線失敗，保留第一輪資料：{exc}")
            return 0  # do not continue after a network denial, rate limit or error
        if parsed.status == "nodata":
            due = clock().astimezone(TAIPEI) + TWSE_RETRY_GAP
            continue
        rows = {code: value for code, value in parsed.rows.items() if code in members}
        if parsed.status != "ok" or parsed.date != label or len(rows) < MIN_COVERAGE * len(members):
            reporter.warn("證交所晚間補查：日期、內容或涵蓋不足，保留第一輪資料")
            return 0

        stocks = payload["stocks"]
        history = history_from_payload(axis, stocks, "foreign", lambda symbol: symbol.endswith(".TW"))
        history.add(label, rows)
        history.trim(FOREIGN_HISTORY_DAYS)
        payload["axes"]["foreign"]["twse"] = history.dates
        for code in members:
            symbol = f"{code}.TW"
            entry = foreign_entry(history.dates, history.series(code))
            if entry is not None:
                stocks.setdefault(symbol, {})["foreign"] = entry
            elif symbol in stocks:
                stocks[symbol].pop("foreign", None)
                if not stocks[symbol]:
                    del stocks[symbol]
        payload["stocks"] = dict(sorted(stocks.items()))
        payload["sources"]["twse"] = {"label": SOURCE_LABELS["twse"], "asOf": label, "status": "ok", "message": None}
        payload["generatedAt"] = clock().astimezone(timezone.utc).replace(microsecond=0).isoformat()
        problems = validate_payload(payload, len(universe))
        if problems:
            reporter.warn("證交所補查輸出驗證未通過，保留第一輪資料：" + "；".join(problems))
            return 0
        write_text_atomic(args.out, serialize_payload(payload))
        print(f"✓ 證交所晚間補查取得 {label}，{len(rows)}/{len(members)} 檔")
        output = reporter.env.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as handle:
                handle.write("twse_retry_updated=true\n")
        record_delivery_eligibility(payload, reporter)
        reporter.row(SOURCE_LABELS["twse"], "ok", label, "晚間補查已取得")
        reporter.write_summary()
        return 0
    print("證交所晚間補查：限制時間內仍未出表，保留第一輪資料")
    return 0


def run(args, fetch=None, now=None, env=None) -> int:
    reporter = Reporter(env)
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(TAIPEI).date()
    universe = load_universe(args.data_dir, args.financials_dir)
    if not universe:
        reporter.warn(f"{args.data_dir} 與 {args.financials_dir} 找不到任何 4 碼台股，不更新")
        reporter.write_summary()
        return 0
    members = {
        "twse": {SYMBOL_PATTERN.match(s).group(1) for s in universe if s.endswith(".TW")},
        "tpex": {SYMBOL_PATTERN.match(s).group(1) for s in universe if s.endswith(".TWO")},
    }
    print(f"名單：{len(universe)} 檔（上市 {len(members['twse'])}、上櫃 {len(members['tpex'])}）")

    previous, problem = _load_previous(args.out)
    if problem:
        reporter.warn(problem)
    old_stocks = (previous or {}).get("stocks") or {}
    old_axes = (previous or {}).get("axes") or {}
    old_foreign_axes = old_axes.get("foreign") if isinstance(old_axes.get("foreign"), dict) else {}
    foreign = {
        "twse": history_from_payload(old_foreign_axes.get("twse"), old_stocks, "foreign", lambda s: s.endswith(".TW")),
        "tpex": history_from_payload(old_foreign_axes.get("tpex"), old_stocks, "foreign", lambda s: s.endswith(".TWO")),
    }
    holders = history_from_payload(old_axes.get("holders"), old_stocks, "holders", lambda s: True)
    share_axis = old_axes.get("foreignShares")
    foreign_shares = history_from_payload(
        share_axis if isinstance(share_axis, list) and all(_iso_ok(day) for day in share_axis) else None,
        old_stocks, "foreignShares", lambda s: s.endswith(".TWO"), safe_shares,
    )
    foreign_shares.trim(TPEX_SHARES_HISTORY_DAYS)
    distributions = {s.split('.')[0]: e['largeHolders'] for s, e in old_stocks.items() if isinstance(e.get('largeHolders'), list)}

    if fetch is None:
        fetcher = Fetcher(timeout=(10, args.timeout), retries=args.retries, delay=args.delay)
        fetch = fetcher.get
        snapshot_fetch = Fetcher(timeout=(5, 8), retries=1, delay=args.delay).get
        tdcc_fetch = lambda url: fetcher.get(url, timeout=(10, max(args.timeout, 180)))  # noqa: E731 - 檔案很大
    else:
        tdcc_fetch = snapshot_fetch = fetch

    extra_templates = [t for t in (args.tpex_url or []) + ([os.environ["TPEX_QFII_URL"]] if os.environ.get("TPEX_QFII_URL") else []) if t.strip()]
    outcomes = {}
    unexpected_errors = []
    plans = [("twse", twse_endpoints()), ("tpex", tpex_endpoints(extra_templates))]
    for key, endpoints in plans:
        print(f"[{SOURCE_LABELS[key]}] 外資持股")
        targets = weekday_targets(today, args.lookback_days, foreign[key].dates)
        try:
            if not members[key]:
                outcomes[key] = Outcome("ok", "名單內沒有這個市場的股票")
            else:
                outcomes[key] = update_foreign(foreign[key], endpoints, fetch, targets, members[key])
                if not outcomes[key].errors:
                    refilled = refill_foreign(foreign[key], endpoints, fetch, members[key])
                    if refilled:
                        outcomes[key].notes.append(f"補上後來加入名單的股票在 {refilled[0]}～{refilled[-1]} 的 {len(refilled)} 個交易日")
        except Exception as exc:  # noqa: BLE001 - 單一來源的任何錯誤都不能拖垮其他來源
            unexpected_errors.append(exc)
            outcomes[key] = Outcome("stale" if foreign[key].dates else "unavailable", "本次更新發生例外", errors=[f"{type(exc).__name__}: {exc}"])
    print(f"[{SOURCE_LABELS['tdcc']}] 總股東人數")
    try:
        outcomes["tdcc"] = update_holders(holders, tdcc_fetch, members["twse"] | members["tpex"], distributions=distributions)
    except Exception as exc:  # noqa: BLE001
        unexpected_errors.append(exc)
        outcomes["tdcc"] = Outcome("stale" if holders.dates else "unavailable", "本次更新發生例外", errors=[f"{type(exc).__name__}: {exc}"])

    try:
        outcomes["tpexShares"] = update_foreign_shares(foreign_shares, snapshot_fetch, today, members["tpex"])
        # latest-day snapshot retains precedence including exchange corrections; the dated
        # endpoint fills only absent dates. No rerun/extra schedule, and both share one unit.
        backfilled = backfill_tpex_share_days(foreign_shares, foreign["tpex"].dates, snapshot_fetch, members["tpex"], today)
        if backfilled:
            outcome = outcomes["tpexShares"]
            if outcome.status == "unavailable":
                outcome.status = "stale"
            outcome.added = sorted(set(outcome.added) | set(backfilled))
            outcome.notes.append(f"櫃買歷史日表補齊 {len(backfilled)} 個資料日的實際持有股數")
            outcome.message = "櫃買中心的實際日持有股數；未出表的日期不推算"
    except Exception as exc:  # noqa: BLE001 - keep the original report's failure/retention behavior
        unexpected_errors.append(exc)
        outcomes["tpexShares"] = Outcome("stale" if foreign_shares.dates else "unavailable", "本次更新發生例外")
    histories = {"twse": foreign["twse"], "tpex": foreign["tpex"], "tdcc": holders, "tpexShares": foreign_shares}
    sources = {}
    for key in ("twse", "tpex", "tdcc", "tpexShares"):
        outcome, history = outcomes[key], histories[key]
        sources[key] = {
            "label": SOURCE_LABELS[key],
            "asOf": history.dates[-1] if history.dates else None,
            "status": outcome.status,
            "message": outcome.message,
        }
        for note in dict.fromkeys(outcome.notes):  # 逐日重複的訊息只留一次
            if any(word in note for word in ("警告", "找不到", "不採用", "不吻合")):
                reporter.warn(f"{SOURCE_LABELS[key]}：{note}")
            else:
                print(f"  ℹ {SOURCE_LABELS[key]}：{note}")
        for error in outcome.errors:
            reporter.warn(f"{SOURCE_LABELS[key]}：{error}")
        detail = outcome.message or ""
        if outcome.added:
            detail = (detail + "；" if detail else "") + f"新增 {len(outcome.added)} 個資料日（{outcome.added[0]}～{outcome.added[-1]}）"
        elif outcome.status == "ok":
            detail = detail or "沒有新的資料日"
        reporter.row(SOURCE_LABELS[key], outcome.status, sources[key]["asOf"], detail)

    payload = build_payload(universe, foreign, holders, sources, now.replace(microsecond=0).isoformat(), foreign_shares)
    for symbol, entry in payload['stocks'].items():
        if symbol.split('.')[0] in distributions:
            entry['largeHolders'] = distributions[symbol.split('.')[0]]
    distribution_asof = max((r[-1]['date'] for r in distributions.values() if r), default=None)
    distribution_ok = distribution_asof == sources['tdcc']['asOf'] and outcomes['tdcc'].status == 'ok'
    payload['distributionMethod'] = {'version': 1, 'sourceUrl': TDCC_URL, 'asOf': distribution_asof, 'status': 'ok' if distribution_ok else 'stale' if distributions else 'unavailable',
        'fetchedAt': now.replace(microsecond=0).isoformat() if distribution_ok else (previous or {}).get('distributionMethod', {}).get('fetchedAt'), 'publishedAt': None,
        'thresholds': '12–15: >400,000 shares; 15: >1,000,000 shares; denominator: level 17 inventory; exclude level 16',
        'history': 'Latest public download only; prior observations retained, never synthesized.'}
    problems = validate_payload(payload, len(universe))
    rejected = False
    if problems:
        reporter.warn("輸出驗證未通過，不覆蓋舊檔：" + "；".join(problems))
        reporter.row("輸出", "skipped", None, "驗證未通過，保留舊檔")
        # 已有可用舊檔時，被拒絕的輸出會讓網站停在舊資料，必須讓 workflow 變紅並通知。
        # 從未成功建檔（沒有舊檔）時維持 0：冷啟動本來就沒有東西可發布。
        rejected = previous is not None
    else:
        comparable = lambda p: {k: v for k, v in p.items() if k != "generatedAt"}  # noqa: E731
        if previous is not None and comparable(previous) == comparable(json.loads(serialize_payload(payload))):
            print("內容沒有變動，不改寫檔案")
            reporter.row("輸出", "unchanged", None, "內容沒有變動")
        elif args.dry_run:
            print(f"--dry-run：不寫檔（{len(payload['stocks'])} 檔有資料）")
            reporter.row("輸出", "dry-run", None, f"{len(payload['stocks'])} 檔有資料")
        else:
            text = serialize_payload(payload)
            write_text_atomic(args.out, text)
            print(f"✅ 輸出 {args.out}：{len(payload['stocks'])} 檔有資料，{len(text) / 1024:.0f} KiB")
            reporter.row("輸出", "written", None, f"{len(payload['stocks'])} 檔有資料，{len(text) / 1024:.0f} KiB")
    if not problems and not args.dry_run and not unexpected_errors:
        record_delivery_eligibility(payload, reporter)
        record_twse_retry_day(payload, outcomes["twse"], now, reporter)
    reporter.write_summary()
    if rejected:
        return REJECTED_EXIT
    return 1 if unexpected_errors else 0


def main(argv=None, fetch=None, now=None, env=None) -> int:
    parser = argparse.ArgumentParser(description="產生 docs/report/tw-chips.json（外資持股比率、總股東人數）")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    parser.add_argument("--financials-dir", default=DEFAULT_FINANCIALS_DIR)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS_DEFAULT, help="往回補抓外資持股的日曆天數（預設 10；首次建檔可用 200）")
    parser.add_argument("--delay", type=float, default=1.5, help="請求間隔秒數")
    parser.add_argument("--timeout", type=float, default=30, help="單次讀取逾時秒數")
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--tpex-url", action="append", help="額外的 TPEx 外資持股網址範本，可重複；可用 {roc}{ymd}{slash}{iso}")
    parser.add_argument("--dry-run", action="store_true", help="抓取並驗證，但不寫檔")
    parser.add_argument("--retry-twse-day", type=date.fromisoformat, help="正常排程首輪發布後，只補查當日證交所外資")
    args = parser.parse_args(argv)
    if args.retry_twse_day is not None:
        late_fetch = fetch if fetch is not None else Fetcher(timeout=(10, args.timeout), retries=1, delay=args.delay).get
        return retry_twse_only(args, args.retry_twse_day, fetch=late_fetch,
                               clock=lambda: now or datetime.now(timezone.utc), env=env)
    return run(args, fetch=fetch, now=now, env=env)


if __name__ == "__main__":
    sys.exit(main())
