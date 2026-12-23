"""Run: python -m unittest discover -s tests -p 'test_retail_leverage.py' -v"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import _test_paths  # noqa: F401
import margin_temperature
import retail_leverage as rl


def payloads(day, net=None, units=1_000, close="10.00"):
    stamp = day.strftime("%Y%m%d")
    net = {code: "-1,000" for code in rl.FUNDS} if net is None else net
    return {
        "fund/T86": {"stat": "OK", "date": stamp, "fields": ["證券代號", "三大法人買賣超股數"], "data": [[k, v] for k, v in net.items()] or [["2330", "1"]]},
        "fund/MI_QFIIS": {"stat": "OK", "date": stamp, "fields": ["證券代號", "發行股數"], "data": [[k, f"{units:,}"] for k in rl.FUNDS]},
        "afterTrading/MI_INDEX": {"stat": "OK", "date": stamp, "tables": [{}, {"fields": ["證券代號", "收盤價"], "data": [[k, close] for k in rl.FUNDS]}]},
    }


class Client:
    def __init__(self, data):
        self.data = data

    def fetch(self, route, params):
        day = params["date"]
        return self.data[day][route] if day in self.data else {"stat": "很抱歉，沒有符合條件的資料!", "total": 0}


PREVIOUS = {f"aum_{code}": "7000" for code in rl.FUNDS}
DAY = date(2026, 12, 22)


def series(n, spike=None, crash=None):
    days = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]
    rows = [{"date": d, "flow": str(1000 if spike and spike <= i < spike + 20 else i % 7),
             **{f"aum_{code}": "10000" for code in rl.FUNDS}} for i, d in enumerate(days)]
    index = [{"date": d, "close": "100", "low": "90" if i == crash else "99"} for i, d in enumerate(days)]
    return rows, index


class RetailLeverageTests(unittest.TestCase):
    def test_retail_is_the_other_side_of_institutions(self):
        row = rl.day_row(DAY, Client({"20261222": payloads(DAY)}), PREVIOUS)
        self.assertEqual(row["flow"], "40000")  # 四檔各賣 1,000 股 × 10 元
        self.assertEqual(row["aum_00631L"], "10000")

    def test_fund_missing_from_t86_means_zero(self):
        self.assertEqual(float(rl.day_row(DAY, Client({"20261222": payloads(DAY, net={})}), PREVIOUS)["flow"]), 0)

    def test_halted_fund_keeps_previous_size(self):
        # 分割換發期間股數已變 22 倍、沒有成交價，規模不可跟著跳。
        row = rl.day_row(DAY, Client({"20261222": payloads(DAY, units=22_000, close="--")}), PREVIOUS)
        self.assertEqual((row["aum_00631L"], float(row["flow"])), ("7000", 0))

    def test_wrong_date_and_missing_column_are_rejected(self):
        with self.assertRaises(ValueError):
            rl.day_row(DAY, Client({"20261222": payloads(date(2026, 12, 21))}), PREVIOUS)
        bad = payloads(DAY)
        bad["fund/MI_QFIIS"]["fields"][1] = "其他"
        with self.assertRaises(ValueError):
            rl.day_row(DAY, Client({"20261222": bad}), PREVIOUS)

    def test_hot_episode_and_outcome(self):
        rows, index = series(400, spike=300, crash=330)
        report = rl.build_report(rows, index)
        self.assertEqual((report["stats"]["episodes"], report["stats"]["hits"]), (1, 1))
        self.assertFalse(report["latest"]["hot"])
        # 分位只看過去：砍掉後面的資料不會改變提醒起始日。
        self.assertEqual(rl.build_report(rows[:310], index[:310])["stats"]["list"][0]["date"], report["stats"]["list"][0]["date"])

    def test_unfinished_window_is_pending(self):
        report = rl.build_report(*series(310, spike=300))
        self.assertEqual(report["stats"]["episodes"], 0)
        self.assertFalse(report["stats"]["list"][0]["complete"])
        self.assertGreater(report["latest"]["hotDays"], 0)

    def test_calendar_must_match_index(self):
        rows, index = series(300)
        with self.assertRaises(ValueError):
            rl.build_report(rows[:100] + rows[101:], index)

    def test_update_fills_gap_and_tolerates_only_today(self):
        rows, index = series(300)
        new = [date.fromisoformat(rows[-1]["date"]) + timedelta(days=i) for i in (1, 2)]
        index += [{"date": d.isoformat(), "close": "100", "low": "99"} for d in new]
        for today, ok in ((new[1], True), (new[1] + timedelta(days=1), False)):
            with self.subTest(today=today), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "taiex.csv").write_text("date,close,low\n" + "".join(f"{r['date']},{r['close']},{r['low']}\n" for r in index))
                (root / "daily.csv").write_text(",".join(rl.COLUMNS) + "\n" + "".join(",".join(r[c] for c in rl.COLUMNS) + "\n" for r in rows))
                client = Client({new[0].strftime("%Y%m%d"): payloads(new[0])})
                with patch.object(margin_temperature, "DATA", root), patch.object(rl, "DATA", root / "daily.csv"), patch.object(rl, "OUTPUT", root / "out.json"):
                    if ok:
                        messages = rl.update(client, today)
                        self.assertIn("下次執行再補", messages[-1])
                    else:
                        with self.assertRaises(rl.NotPublishedError):
                            rl.update(client, today)
                    # 已公布的那一天無論如何都要保留。
                    self.assertEqual(rl.csv_rows(root / "daily.csv")[-1]["date"], new[0].isoformat())


class PublishedDataTests(unittest.TestCase):
    def test_history_matches_the_backtest(self):
        """上線前回測：截至 2026-12-22，13 次完成的過熱有 7 次 40 日內跌逾 7%。"""
        end = "2026-12-22"
        rows = [r for r in rl.csv_rows(rl.DATA) if r["date"] <= end]
        index = [r for r in rl.csv_rows(margin_temperature.DATA / "taiex.csv") if r["date"] <= end]
        report = rl.build_report(rows, index)
        self.assertEqual((report["stats"]["episodes"], report["stats"]["hits"]), (13, 7))
        self.assertAlmostEqual(report["latest"]["pct"], 43.34, places=2)


if __name__ == "__main__":
    unittest.main()
