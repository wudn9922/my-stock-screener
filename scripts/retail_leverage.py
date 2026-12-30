"""散戶正二買超（突破達成率警示卡片的背景資訊）。Stdlib only.

散戶 = 三大法人以外的所有人：市場買賣淨額合計為零，所以散戶淨買 = −三大法人買賣超。
過熱 = 近 20 日散戶淨買金額 ÷ 20 日前規模，達到自己近 504 個交易日的第 95 百分位。
指數取自 research_data/margin_temperature/taiex.csv，所以要在 margin_temperature.py 之後執行。

Usage:
  python scripts/retail_leverage.py build
  python scripts/retail_leverage.py update
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from io import StringIO
import csv
import math

import margin_temperature
from margin_temperature import ROOT, TPE, TwseClient, atomic_write, csv_rows, numeric

DATA = ROOT / "research_data" / "retail_leverage" / "daily.csv"
OUTPUT = ROOT / "docs" / "report" / "retail-leverage.json"
# 追蹤台股大盤的兩倍做多 ETF。只存合計買超與各檔規模，不存證交所原始明細。
FUNDS = ("00631L", "00663L", "00675L", "00685L")
COLUMNS = ("date", "flow", *(f"aum_{code}" for code in FUNDS))
SUM_DAYS, WINDOW, MIN_VALID, HOT = 20, 504, 252, 95
HORIZON, DROP, EPISODE_GAP = 40, 0.07, 20
MAX_CATCH_UP_DAYS = 40


class NotPublishedError(RuntimeError):
    """TWSE has not published the day yet."""


def table(payload: dict, *names: str) -> list[dict]:
    """Rows of the first table that has every named column, keyed by column name."""
    if payload.get("stat") != "OK":
        raise NotPublishedError(str(payload.get("stat"))[:80])
    for item in [payload, *(payload.get("tables") or [])]:
        fields = item.get("fields") or []
        if all(name in fields for name in names) and item.get("data"):
            return [dict(zip(fields, row, strict=False)) for row in item["data"]]
    raise ValueError(f"TWSE 回傳缺少欄位 {names}")


def by_code(rows: list[dict], column: str) -> dict[str, str]:
    return {str(row["證券代號"]).strip(): str(row[column]) for row in rows}


def day_row(day: date, client: TwseClient, previous: dict[str, str]) -> dict[str, str]:
    stamp = day.strftime("%Y%m%d")
    payloads = (
        client.fetch("fund/T86", {"date": stamp, "selectType": "ALLBUT0999", "response": "json"}),
        client.fetch("fund/MI_QFIIS", {"date": stamp, "selectType": "0099P", "response": "json"}),
        client.fetch("afterTrading/MI_INDEX", {"date": stamp, "type": "0099P", "response": "json"}),
    )
    if any(p.get("date") not in (None, stamp) for p in payloads):
        raise ValueError(f"{day}: TWSE 回傳日期不符")
    net = by_code(table(payloads[0], "證券代號", "三大法人買賣超股數"), "三大法人買賣超股數")
    units = by_code(table(payloads[1], "證券代號", "發行股數"), "發行股數")
    close = by_code(table(payloads[2], "證券代號", "收盤價"), "收盤價")
    flow, row = 0.0, {"date": day.isoformat()}
    for code in FUNDS:
        if code not in units:
            raise ValueError(f"{day}: 缺少 {code} 發行股數")
        try:
            price = numeric(close.get(code, "--"))
        except ValueError:
            price = 0.0
        if price > 0:
            # T86 只列當日有法人買賣的證券，沒列就是零。
            flow -= numeric(net.get(code, "0")) * price
            aum = numeric(units[code]) * price
        else:
            # 停止買賣（例如分割換發）時股數可能先變而價格未變，沿用前一日規模。
            aum = float(previous[f"aum_{code}"])
        if not math.isfinite(aum) or aum <= 0:
            raise ValueError(f"{day}: {code} 規模不合理")
        row[f"aum_{code}"] = str(round(aum))
    row["flow"] = str(round(flow))
    return row


def percentiles(values: list[float | None]) -> list[float | None]:
    """Share of the previous WINDOW-1 sessions strictly below today, using past data only."""
    out: list[float | None] = []
    for i, value in enumerate(values):
        past = [v for v in values[max(0, i - WINDOW + 1):i] if v is not None]
        ok = value is not None and len(past) + 1 >= MIN_VALID
        out.append(100 * sum(v < value for v in past) / len(past) if ok else None)
    return out


def build_report(rows: list[dict[str, str]], index_rows: list[dict[str, str]]) -> dict:
    if not rows:
        raise ValueError("沒有散戶正二資料")
    dates = [row["date"] for row in rows]
    if dates != sorted(set(dates)):
        raise ValueError("散戶正二資料日期重複或未排序")
    index = {row["date"]: row for row in index_rows}
    calendar = sorted(d for d in index if dates[0] <= d <= dates[-1])
    if calendar != dates:
        raise ValueError(f"與加權指數交易日不一致：{sorted(set(calendar) ^ set(dates))[:5]}")
    flow = [float(row["flow"]) for row in rows]
    aum = [sum(float(row[f"aum_{code}"] or 0) for code in FUNDS) for row in rows]
    sums = [sum(flow[i - SUM_DAYS + 1:i + 1]) if i >= SUM_DAYS else None for i in range(len(rows))]
    ratio = [None if s is None else s / aum[i - SUM_DAYS] for i, s in enumerate(sums)]
    pct = percentiles(ratio)
    hot = [p is not None and p >= HOT for p in pct]

    # 之後 HORIZON 個交易日的最低價，指數可用到最新一日。
    sessions = sorted(d for d in index if d >= dates[0])
    lows, closes = ([float(index[d][k]) for d in sessions] for k in ("low", "close"))

    def drawdown(i: int) -> tuple[float | None, bool]:
        ahead = lows[i + 1:i + 1 + HORIZON]
        return (min(ahead) / closes[i] - 1 if ahead else None), len(ahead) == HORIZON

    base = [drawdown(i)[0] <= -DROP for i, p in enumerate(pct) if p is not None and drawdown(i)[1]]
    episodes, last = [], None
    for i, flag in enumerate(hot):
        if not flag:
            continue
        if last is None or i - last > EPISODE_GAP:
            worst, complete = drawdown(i)
            episodes.append({"date": dates[i], "drawdown": None if worst is None else round(worst, 4), "complete": complete,
                             "hit": worst is not None and worst <= -DROP})
        last = i
    done = [e for e in episodes if e["complete"]]
    streak = next((n for n, flag in enumerate(reversed(hot)) if not flag), len(hot))
    first = next((d for d, p in zip(dates, pct, strict=True) if p is not None), None)
    return {
        "version": 1,
        "asOf": dates[-1],
        "params": {"funds": list(FUNDS), "sumDays": SUM_DAYS, "percentileWindow": WINDOW, "hotPercentile": HOT,
                   "horizonDays": HORIZON, "drawdown": DROP},
        "latest": {"date": dates[-1], "netBuy": None if sums[-1] is None else round(sums[-1]),
                   "ratio": None if ratio[-1] is None else round(ratio[-1], 4),
                   "pct": None if pct[-1] is None else round(pct[-1], 2), "hot": hot[-1], "hotDays": streak},
        "stats": {"since": first, "episodes": len(done), "hits": sum(e["hit"] for e in done),
                  "baseHitRate": round(sum(base) / len(base), 4) if base else None, "list": episodes},
    }


def write(rows: list[dict[str, str]]) -> dict:
    report = build_report(rows, csv_rows(margin_temperature.DATA / "taiex.csv"))
    out = StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write(DATA, out.getvalue())
    atomic_write(OUTPUT, json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n")
    return report


def update(client: TwseClient | None = None, today: date | None = None) -> list[str]:
    """Fill every TAIEX session after the last stored day; only today may still be unpublished."""
    client = client or TwseClient()
    today = today or datetime.now(TPE).date()
    rows = csv_rows(DATA)
    last = rows[-1]["date"]
    missing = [r["date"] for r in csv_rows(margin_temperature.DATA / "taiex.csv") if last < r["date"] <= today.isoformat()]
    if len(missing) > MAX_CATCH_UP_DAYS:
        raise RuntimeError(f"缺漏 {len(missing)} 個交易日，超過 {MAX_CATCH_UP_DAYS}")
    messages = []
    for text in missing:
        day = date.fromisoformat(text)
        try:
            rows.append(day_row(day, client, rows[-1]))
        except NotPublishedError as exc:
            if day != today:
                raise
            messages.append(f"{day}: 今日資料尚未公布，下次執行再補（{exc}）")
            break
        report = write(rows)
        messages.append(f"{day}: 已更新，散戶正二買超分位 {report['latest']['pct']}")
    return messages or [f"{last}: 已是最新"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "update"))
    if parser.parse_args().command == "build":
        print(f"已生成 {OUTPUT.relative_to(ROOT)}，資料日 {write(csv_rows(DATA))['asOf']}")
    else:
        print("\n".join(update()))


if __name__ == "__main__":
    main()
