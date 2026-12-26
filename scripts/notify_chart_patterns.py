#!/usr/bin/env python3
"""收盤後一天一則「快突破」通知：讀 chart-patterns.json，經既有的手機通知服務送給帳號擁有者。

手機推播與站內通知都會收到；LINE 依帳號既有的突破提醒開關，每天最多一則。
同一天重跑不會重送（通知服務以 eventId 去重）。
"""
from datetime import date, datetime, time, timedelta, timezone
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from breakout_alert.web_push import Delivery, WebPushClient, event_identity
from scripts.jsonio import read_json

REPORT = "docs/report/chart-patterns.json"
UNIVERSE = "docs/report/universe.json"
TAIPEI = ZoneInfo("Asia/Taipei")
LABELS = {"box": "箱型", "vcp": "VCP", "vbox": "V轉小箱", "w": "W底", "flat": "一字型"}
MARKETS = {"TW": "台股", "US": "美股"}
SHOWN = 7  # 每個市場最多列幾檔；內文上限 400 字
URL = "https://wudn9922.github.io/my-stock-screener/atlas/?page=screener&market={0}&group=universe-{0}&f=kp:all:near"


def session_day(now):
    """台北早上 9 點換日：延遲到半夜才跑完的收盤報告仍算前一天。"""
    return (now.astimezone(TAIPEI) - timedelta(hours=9)).date()


def fresh_markets(report, day, tw_open):
    """當天收盤的台股，加上當天清晨收盤的美股。台股有開盤但資料還沒到就先不發。"""
    dates = {market: date.fromisoformat(block["asOf"]) for market, block in report["markets"].items()}
    tw = dates.get("TW") == day
    if tw_open and not tw:
        return []
    us = dates.get("US") is not None and dates["US"] >= day - timedelta(days=1)
    return ["TW"] * tw + ["US"] * us


def names_of(universe):
    names = {}
    fields = (universe or {}).get("fields") or []
    if {"symbol", "name"} <= set(fields):
        s, n = fields.index("symbol"), fields.index("name")
        for block in universe["markets"].values():
            names.update((row[s], row[n]) for row in block.get("rows") or [])
    return names


def compose(report, markets, names):
    parts, total = [], 0
    for market in markets:
        near = sorted((row for row in report["markets"][market]["rows"] if row.get("near")),
                      key=lambda row: (row["distPct"], row["symbol"]))
        if not near:
            continue
        total += len(near)
        lines = [f"{MARKETS[market]} {len(near)} 檔（末欄為突破價）"]
        for row in near[:SHOWN]:
            name = f" {names[row['symbol']][:6]}" if market == "TW" and row["symbol"] in names else ""
            lines.append(f"{row['symbol'].split('.TW')[0]}{name} {LABELS[row['pattern']]} {row['level']:.6g}")
        if len(near) > SHOWN:
            lines.append(f"另有 {len(near) - SHOWN} 檔")
        parts.append((market, "\n".join(lines)))
    if not parts:
        return None
    return {"title": f"收盤後快突破 {total} 檔", "body": "\n".join(text for _, text in parts),
            "url": URL.format(parts[0][0].lower()), "tag": "chart-patterns"}


def taiwan_open(day):
    import exchange_calendars
    return bool(exchange_calendars.get_calendar("XTAI").is_session(day.isoformat()))


def main(now=None, client=None, tw_open=None):
    now = now or datetime.now(timezone.utc)
    report = read_json(REPORT, None)
    owner = (os.environ.get("SUPABASE_USER_ID") or os.environ.get("LINE_USER_ID") or "").strip()
    client = client or WebPushClient.from_env()
    if not report or not owner or client is None:
        print("⚠️ 型態通知略過：缺少報告或通知設定")
        return 1
    day = session_day(now)
    markets = fresh_markets(report, day, taiwan_open(day) if tw_open is None else tw_open)
    message = compose(report, markets, names_of(read_json(UNIVERSE, None)))
    if message is None:
        print("今天沒有要發的快突破通知")
        return 0
    start = datetime.combine(day, time(), TAIPEI).astimezone(timezone.utc)
    result = client.notify(owner, {**message, "stableDelivery": True,
                                   "eventId": event_identity(owner, "CHART-PATTERNS", "patterns", markets[0], "breakout_up", day.isoformat()),
                                   "sessionStartAt": start.strftime("%Y-%m-%dT%H:%M:00.000Z")})
    return 1 if result is Delivery.FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
