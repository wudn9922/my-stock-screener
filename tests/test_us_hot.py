"""美股熱門 builder and its us-hot-v1 ledger cohort; offline fixtures only."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from scripts import build_signal_outcomes as so
from scripts import build_us_hot as hot
from scripts.output_guard import OutputRejected

DAY = "2026-12-21"
NOW = datetime(2026, 12, 22, 4, tzinfo=timezone.utc)
FIELDS = ["symbol", "name", "close", "changePct", "volume", "turnover20", "r5", "r21", "rs21",
          "ma20", "atrPct", "fromHi52", "asOf", "industry", "dataAnomaly"]


def config(**overrides):
    result = json.loads(json.dumps(hot.CONFIG))
    result["input"]["minRows"] = 1
    for path, value in overrides.items():
        section, key = path.split("__")
        result[section][key] = value
    return result


def row(symbol, **values):
    base = {"symbol": symbol, "name": f"{symbol} Inc. Common Stock", "close": 100, "changePct": 1,
            "volume": 1_000_000, "turnover20": 200_000_000, "r5": 2, "r21": 10, "rs21": 5, "ma20": 3,
            "atrPct": 3, "fromHi52": -20, "asOf": DAY, "industry": f"Industry {symbol}", "dataAnomaly": None}
    base.update(values)
    return [base[field] for field in FIELDS]


def universe(rows, as_of=DAY, scope="full"):
    return {"version": 1, "generatedAt": "2026-12-22T04:00:00+00:00", "fields": FIELDS,
            "markets": {"US": {"asOf": as_of, "scope": scope, "rows": rows}}}


def bars(high, close=100, end=DAY):
    index = pd.bdate_range(end=end, periods=20)
    return pd.DataFrame({"Open": close, "High": high, "Low": close, "Close": close, "Volume": 1}, index=index)


def build(rows, *, themes=None, trending=None, load=lambda _: None, settings=None, **kwargs):
    return hot.build(universe(rows, **kwargs), themes, trending, load, NOW, settings or config())


class UsHotBuilderTests(unittest.TestCase):
    def test_eligibility_boundaries(self):
        result = build([
            row("EDGE", close=5, turnover20=100_000_000), row("CHEAP", close=4.99),
            row("THIN", turnover20=99_999_999), row("WEAK", rs21=0), row("DOWN", changePct=-1, r5=0),
            row("BOUNCE", changePct=-1, r5=1), row("ODD", dataAnomaly="r63"),
            row("STALE", asOf="2026-12-18"), row("SHELL", industry="Blank Checks"),
        ])
        self.assertEqual({r["symbol"] for r in result["rows"]}, {"EDGE", "BOUNCE"})
        self.assertEqual((result["asOf"], result["generatedAt"]), (DAY, "2026-12-22T04:00:00+00:00"))

    def test_group_cap_share_classes_and_count(self):
        rows = [row(f"S{i}", industry="Same", volume=2_000_000 + i) for i in range(6)]
        rows += [row("GOOG", name="Alphabet Inc. Class C Capital Stock"),
                 row("GOOGL", name="Alphabet Inc. Class A Common Stock")]
        rows += [row(f"Z{i:02}", volume=100_000) for i in range(30)]
        result = build(rows)
        symbols = [r["symbol"] for r in result["rows"]]
        self.assertEqual(len(symbols), 20)
        self.assertEqual([r["rank"] for r in result["rows"]], list(range(1, 21)))
        self.assertEqual(sum(s.startswith("S") for s in symbols), 4)
        self.assertEqual(sum(s.startswith("GOOG") for s in symbols), 1)

    def test_overextended_names_are_capped_in_rank_order(self):
        # The names that already ran have the most turnover, so they lead the ranking.
        rows = [row(f"RUN{i}", r21=50, volume=9_000_000 - i) for i in range(8)]
        rows += [row(f"Z{i:02}", volume=100_000) for i in range(30)]
        result = build(rows)
        ran = [r["symbol"] for r in result["rows"] if r["state"] == "已漲太多"]
        self.assertEqual(ran, [f"RUN{i}" for i in range(5)])
        self.assertEqual(len(result["rows"]), 20)

    def test_strongest_current_theme_replaces_industry_and_future_theme_is_ignored(self):
        themes = {"asOf": "2026-12-18", "themes": [
            {"key": "a", "name": "弱題材", "momentum": 1, "rank": 2, "constituents": [{"symbol": "AAA"}]},
            {"key": "b", "name": "強題材", "momentum": 9, "rank": 1, "constituents": [{"symbol": "AAA"}]}]}
        result = build([row("AAA")], themes=themes)
        self.assertEqual(result["rows"][0]["theme"], "強題材")
        self.assertIn("強題材題材排名第 1", result["rows"][0]["reasons"])
        for as_of in ("2026-12-22", "2026-12-01"):
            stale = build([row("AAA")], themes={**themes, "asOf": as_of})
            self.assertIsNone(stale["rows"][0]["theme"])
            self.assertIsNone(stale["themesAsOf"])

    def test_states_and_trending(self):
        rows = [row("HIGH", fromHi52=-2), row("RECENT"), row("FLAT"), row("RUN", r21=40),
                # 15% above SMA20 with a 3% ATR is more than four ATRs.
                row("STRETCH", ma20=15, fromHi52=0), row("SPLIT")]
        frames = {"RECENT": bars(102), "FLAT": bars(103), "SPLIT": bars(100, close=200)}
        trending = {"fetchedAt": "2026-12-21T09:00:00+00:00", "symbols": ["FLAT", "NOPE"]}
        result = build(rows, load=frames.get, trending=trending)
        by = {r["symbol"]: r for r in result["rows"]}
        self.assertEqual({s: r["state"] for s, r in by.items()},
                         {"HIGH": "剛突破", "RECENT": "剛突破", "FLAT": "趨勢中", "RUN": "已漲太多",
                          "STRETCH": "已漲太多", "SPLIT": "趨勢中"})
        self.assertEqual([s for s, r in by.items() if r["trending"]], ["FLAT"])
        # HIGH, RUN and STRETCH have no bars; SPLIT's cache disagrees with the universe close.
        self.assertEqual(result["recentHighUnknown"], 4)

    def test_bad_or_stale_input_keeps_previous_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / hot.OUTPUT
            target.parent.mkdir(parents=True)
            target.write_text('{"asOf":"2026-12-21","keep":true}')
            source = root / "docs/report/universe.json"
            for document in (None, universe([row("A")], scope="liquid"), universe([row("A")])):
                if document is not None:
                    source.write_text(json.dumps(document))
                with self.subTest(document=bool(document)), redirect_stdout(io.StringIO()):
                    # The last document is valid but far below the real full-market row floor.
                    self.assertEqual(hot.main(["--root", folder, "--now", NOW.isoformat()]), 1)
                self.assertIn("keep", target.read_text())
            with self.assertRaisesRegex(OutputRejected, "days old"):
                hot.build(universe([row("A", asOf="2026-12-01")], as_of="2026-12-01"), None, None,
                          lambda _: None, NOW, config())


class UsHotLedgerTests(unittest.TestCase):
    def test_capture_once_and_bad_file_does_not_block_other_cohorts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            (report / "screener-history").mkdir(parents=True)
            (report / "screener-history/index.json").write_text(
                json.dumps({"version": 1, "markets": {"TW": [], "US": []}}))
            ledger = report / "signal-ledger"
            self.assertEqual(so.capture(root, now=NOW), 0)
            source = report / "us-hot.json"
            source.write_text("{broken")
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(so.capture(root, now=NOW), 0)
            self.assertIn("::warning::", output.getvalue())
            document = {"version": 1, "rules": "us-hot-1", "market": "US", "asOf": DAY,
                        "rows": [{"symbol": "NVDA", "close": 140}, {"symbol": "AAPL", "close": 342}]}
            source.write_text(json.dumps(document))
            self.assertEqual(so.capture(root, now=NOW), 1)
            shard = ledger / f"US-{DAY}-us-hot-v1.json"
            self.assertEqual(so.load(shard)["rows"], [["AAPL", 342], ["NVDA", 140]])
            before = shard.read_bytes()
            document["rows"] = [{"symbol": "MSFT", "close": 1}]
            source.write_text(json.dumps(document))
            self.assertEqual(so.capture(root, now=NOW), 0)
            self.assertEqual(shard.read_bytes(), before)
            cohorts, _ = so.read_ledger(ledger, {})
            self.assertEqual(list(cohorts), [("US", "us-hot-v1")])
            shard.rename(ledger / f"TW-{DAY}-us-hot-v1.json")
            with self.assertRaises(OutputRejected):
                so.read_ledger(ledger, {})

    def test_hot_cohort_is_scored_and_its_own_gate_cannot_withhold_other_types(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report, archive = root / "docs/report", root / "archive"
            ledger = report / "signal-ledger"
            stamp = "2026-07-02"
            ledger.mkdir(parents=True)

            def cohort(kind, symbols):
                (ledger / f"US-{stamp}-{kind}.json").write_text(json.dumps({
                    "version": 1, "market": "US", "signalType": kind, "triggerDate": stamp,
                    "rows": [[s, 100] for s in symbols]}))

            cohort("ambush-v1", ["AAPL"])
            cohort("us-hot-v1", ["AAPL"])
            (archive / so.LOG).parent.mkdir(parents=True)
            (archive / so.LOG).write_text(json.dumps({"version": 1, "quarantined": [], "events": []}))
            dates = sorted(so.exchange_sessions("us", stamp, "2026-08-05"))
            for symbol in ("AAPL", "^GSPC"):
                path = archive / "us" / symbol / "2026.csv"
                path.parent.mkdir(parents=True)
                path.write_text("Date,Open,High,Low,Close,Volume\n"
                                + "".join(f"{d},50.0000,55.0000,49.0000,50.0000,100\n" for d in dates))
            signals = so.build(root, archive)["markets"]["US"]["signals"]
            self.assertEqual(signals["us-hot-v1"]["windows"]["3"]["horizons"]["20"]["mature"], 1)
            # Twenty unknown names trip the archive-gap gate for the hot list only.
            cohort("us-hot-v1", [f"GONE{i}" for i in range(20)])
            with redirect_stdout(io.StringIO()) as output:
                signals = so.build(root, archive)["markets"]["US"]["signals"]
            self.assertEqual(list(signals), ["ambush-v1"])
            self.assertIn("us-hot-v1 outcomes withheld", output.getvalue())


if __name__ == "__main__":
    unittest.main()
