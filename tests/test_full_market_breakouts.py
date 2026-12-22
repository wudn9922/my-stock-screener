"""全市場名單／完整快取整合：合成資料、無網路，不把資料缺漏或沒有訊號算成失敗。"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import build_full_market_breakouts as full  # noqa: E402
from test_breakouts import AS_OF, flat_then, make_bars  # noqa: E402


class FullMarketBreakoutsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = self.tmp.name
        self.today = datetime.now(timezone.utc).date().isoformat()
        self.listing = {
            "TWSE": {"2330.TW": {}}, "TPEx": {"7777.TWO": {}},
            "US": {"LARGE": {}, "SMALL": {}, "MICRO": {}},
        }
        self.state = {"version": 1, "symbols": {}}
        self.minimum = patch.object(full, "MIN_LIST", {"TWSE": 1, "TPEx": 1, "US": 1})
        self.minimum.start()
        self.addCleanup(self.minimum.stop)
        for symbol in ("2330.TW", "7777.TWO", "LARGE", "SMALL", "MICRO", "NOT_LISTED"):
            bars = make_bars(flat_then([101, 102, 103, 104]) if symbol in ("SMALL", "7777.TWO") else [100] * 60,
                             last="2026-10-08", volumes=[100_000] * 60)
            bars["Open"] = bars["Close"]
            full.uc.write_bars(full.uc.bars_path(self.cache, symbol), bars)
            self.state["symbols"][symbol] = {"full": self.today, "last": "2026-10-08"}
        self.save()

    def save(self, date=None):
        full.uc.write_json(os.path.join(self.cache, "lists.json"), {
            exchange: {"items": items, "fetchedAt": date or self.today, "source": "synthetic exchange list"}
            for exchange, items in self.listing.items()
        })
        full.uc.save_state(self.cache, self.state)

    def build(self):
        return full.build_payload(full.load_inputs(self.cache, self.today), self.today)

    def test_raw_listing_still_includes_small_caps_and_otc(self):
        inputs = full.load_inputs(self.cache, self.today)
        self.assertEqual(set(inputs["us"]["frames"]), {"LARGE", "SMALL", "MICRO"})
        self.assertIn("7777.TWO", inputs["tw"]["frames"])
        self.assertNotIn("NOT_LISTED", inputs["us"]["frames"])
        us = self.build()["markets"]["us"]
        self.assertEqual((us["scope"], us["universeCount"], us["evaluated"]), ("full", 3, 3))
        self.assertEqual(us["coverage"], {"loaded": 3, "missing": 0})

    def test_success_is_conditional_on_signals_not_all_listed_stocks(self):
        # Only SMALL signals. LARGE/MICRO have no signal, and must not dilute 1/1 to 1/3.
        for key in ("tw", "us"):
            market = self.build()["markets"][key]
            for method in ("box20", "ema20"):
                stats = market["windows"]["1m"]["strategies"][method]
                self.assertEqual((stats["n"], stats["maturedN"], stats["wins"], stats["winRate"]), (1, 1, 1, 100))
            self.assertEqual(set(market["windows"]), {"1m"})
            self.assertEqual(set(market["windows"]["1m"]["strategies"]), {"swingHigh", "box20", "ema20"})

    def test_full_market_output_and_metadata_omit_weekly_information(self):
        payload = self.build()
        self.assertEqual([window["key"] for window in payload["params"]["windows"]], ["1m"])
        for market in payload["markets"].values():
            self.assertEqual(list(market["windows"]), ["1m"])
            self.assertEqual(market["windows"]["1m"]["days"], 21)

    def test_us_regime_reads_current_attempt_history_and_never_borrows_another_session(self):
        root = Path(self.cache)
        published, staged, out = root / "breadth-us-history.csv", root / "staged.csv", root / "breakouts.json"

        def build(*extra):
            with patch.object(full.bo, "MIN_EVALUATED", 1), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(full.main(["--cache-dir", self.cache, "--out", str(out),
                                            "--breadth-dir", self.cache, *extra]), 0)
            us = json.loads(out.read_text())["markets"]["us"]
            self.assertEqual(us["asOf"], "2026-10-08")  # US fixture's trading session, not generatedAt
            return us["currentRegime"]

        # Neither an earlier nor a later reading may fill the missing trading session.
        neighbours = "date,pct60\n2026-10-07,75\n2026-10-09,32.3\n"
        published.write_text(neighbours)
        staged.write_text(neighbours + "2026-10-08,31.4\n")
        self.assertIsNone(build())
        self.assertEqual(build("--us-breadth-history", str(staged)), "weak")
        self.assertEqual(published.read_text(), neighbours)
        # Without a successful stage, a published reading for the same session remains usable.
        published.write_text(neighbours + "2026-10-08,65\n")
        self.assertEqual(build(), "strong")
        self.assertEqual(build("--us-breadth-history", str(staged)), "weak")

    def test_late_canonical_row_only_repairs_latest_missing_label_without_recomputing_or_archiving(self):
        root = Path(self.cache)
        out, history = root / "breakouts.json", root / "breadth-us-history.csv"
        args = ["--fill-missing-us-regime", "--out", str(out), "--breadth-dir", self.cache]
        report = self.build()
        report["markets"]["us"]["currentRegime"] = None
        saved = json.dumps(report).encode()
        out.write_bytes(saved)
        archive = root / "breakouts-archive" / f"{report['asOf']}.json"
        archive.parent.mkdir()
        archive.write_bytes(saved)
        # Both dates are present, neither is this report's US data day.
        history.write_text("date,pct60\n2026-10-07,75\n2026-10-09,32.3\n")
        with patch.object(full, "load_inputs", side_effect=AssertionError("should not load daily bars")), \
                patch.object(full.bo, "MIN_EVALUATED", 1):
            self.assertEqual(full.main(args), 0)
            self.assertEqual(out.read_bytes(), saved)
            history.write_text("date,pct60\n2026-10-08,31.4\n")
            self.assertEqual(full.main(args), 0)
            report["markets"]["us"]["currentRegime"] = "weak"
            self.assertEqual(json.loads(out.read_text()), report)  # includes generatedAt, TW, cohorts and dates
            repaired = out.read_bytes()
            history.write_text("date,pct60\n2026-10-08,80\n")
            self.assertEqual(full.main(args), 0)
            self.assertEqual(out.read_bytes(), repaired)  # existing label isn't a repair target
            us = report["markets"]["us"]
            us.update(currentRegime=None, update={"status": "retained"})
            retained = json.dumps(report).encode()
            out.write_bytes(retained)
            self.assertEqual(full.main(args), 0)
            self.assertEqual(out.read_bytes(), retained)
        self.assertEqual(archive.read_bytes(), saved)
        self.assertFalse((root / "breakouts-history.json").exists())

    def test_missing_or_incomplete_history_does_not_shrink_the_listing(self):
        os.remove(full.uc.bars_path(self.cache, "MICRO"))
        self.state["symbols"]["LARGE"].pop("full")
        self.save()
        us = self.build()["markets"]["us"]
        self.assertEqual(us["universeCount"], 3)
        self.assertEqual(us["coverage"], {"loaded": 1, "missing": 2})
        with patch.object(full.bo, "MIN_EVALUATED", 1):
            self.assertTrue(any("未達 90%" in problem for problem in full.insufficient_markets(self.build())))

    def test_stale_history_is_disclosed_and_excluded_from_signal_outcomes(self):
        frame = full.uc.read_bars(full.uc.bars_path(self.cache, "MICRO"))
        full.uc.write_bars(full.uc.bars_path(self.cache, "MICRO"), frame.iloc[:-1])
        us = self.build()["markets"]["us"]
        self.assertEqual((us["evaluated"], us["stale"], us["coverage"]["missing"]), (2, 1, 0))

    def test_missing_exchange_or_expired_list_is_not_replaced_by_csv_names(self):
        self.listing["TPEx"] = {}
        self.save()
        with self.assertRaisesRegex(ValueError, "TPEx"):
            full.load_inputs(self.cache, self.today)
        self.listing["TPEx"] = {"7777.TWO": {}}
        self.save("2000-01-01")
        with self.assertRaisesRegex(ValueError, "過期"):
            full.load_inputs(self.cache, self.today)

    def test_due_weekly_step_cannot_veto_a_valid_sibling_or_archive_a_mixed_report(self):
        previous, out = (Path(self.cache) / name for name in ("baseline.json", "breakouts.json"))
        args = ["--cache-dir", self.cache, "--out", str(out), "--previous", str(previous)]
        with patch.object(full.bo, "MIN_EVALUATED", 1), patch.object(full, "archive_snapshot") as archive:
            prior = self.build()
            prior["generatedAt"] = AS_OF + "T10:00:00Z"
            previous.write_text(json.dumps(prior))
            self.listing["US"]["MISSING"] = {}
            self.save()
            self.assertEqual(full.main(args), 0)
            report = json.loads(out.read_text())
            us = report["markets"]["us"]
            self.assertEqual(us.pop("update")["status"], "retained")
            self.assertEqual(us, prior["markets"]["us"])
            self.assertNotIn("update", report["markets"]["tw"])
            archive.assert_not_called()
            saved = out.read_bytes()
            prior["markets"]["us"]["monthly"]["points"][-1]["status"] = "insufficient"
            previous.write_text(json.dumps(prior))
            self.assertEqual(full.main(args), 1)
            self.assertEqual(out.read_bytes(), saved)

    def test_main_preserves_old_report_on_incomplete_coverage_and_publishes_full_output_on_success(self):
        out = os.path.join(self.cache, "report.json")
        with open(out, "w", encoding="utf-8") as file:
            file.write('{"previous":true}')
        self.listing["US"]["MISSING"] = {}
        self.save()
        with patch.object(full.bo, "MIN_EVALUATED", 1), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(full.main(["--cache-dir", self.cache, "--out", out]), 1)
        with open(out, encoding="utf-8") as file:
            self.assertEqual(json.load(file), {"previous": True})
        self.listing["US"].pop("MISSING")
        self.save()
        with patch.object(full.bo, "MIN_EVALUATED", 1), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(full.main(["--cache-dir", self.cache, "--out", out]), 0)
        with open(out, encoding="utf-8") as file:
            report = json.load(file)
            self.assertTrue(all(market["scope"] == "full" for market in report["markets"].values()))
        self.assertEqual(report["asOf"], max(m["asOf"] for m in report["markets"].values()))
        archive = Path(out).parent / "breakouts-archive" / f"{report['asOf']}.json"
        self.assertEqual(archive.read_bytes(), Path(out).read_bytes())
        history = json.loads((Path(out).parent / "breakouts-history.json").read_text())
        self.assertEqual(history["intervalDays"], 20)
        self.assertEqual(history["snapshots"][0]["asOf"], report["asOf"])
        self.assertEqual(history["snapshots"][0]["markets"], {key: market["asOf"] for key, market in report["markets"].items()})


class MonthlyBreakoutsTest(unittest.TestCase):
    def spec(self, count=260):
        bars = make_bars([100 + (index // 8 % 2) * 3 for index in range(count)])
        return {"frames": {"A": bars, "B": bars.copy()}, "listed": 2, "universe": "synthetic full market"}

    def test_six_calendar_months_recalculate_same_monthly_window_and_align_holidays_backwards(self):
        spec = self.spec()
        latest = full.bo.build_market(spec["frames"], spec["universe"], "us")
        result = full.monthly_history(spec, "us", latest)
        self.assertEqual(result["referenceDate"], AS_OF)
        self.assertEqual(result["intervalMonths"], 1)
        self.assertEqual(len(result["points"]), 7)
        self.assertEqual([point["targetDate"] for point in result["points"]],
                         [f"2026-{month:02d}-09" for month in range(4, 11)])
        self.assertTrue(all(point["status"] == "ok" for point in result["points"]))
        june = result["points"][2]  # June 9 is a session; August9 is Sunday -> August7.
        august = result["points"][4]
        self.assertEqual(august["asOf"], "2026-08-07")
        self.assertTrue(all(point["asOf"] <= point["targetDate"] for point in result["points"]))
        self.assertEqual(set(june["strategies"]), set(full.ACTIVE_STRATEGIES))
        self.assertEqual(result["points"][-1]["strategies"],
                         {key: latest["windows"]["1m"]["strategies"][key] for key in full.ACTIVE_STRATEGIES})

    def test_long_exchange_holiday_uses_the_genuine_previous_session(self):
        bars = make_bars([100] * 100, last="2026-03-20")
        # Synthetic TW Lunar New Year closure: the monthly target Feb20 is
        # eleven calendar days after the previous available session Feb9.
        bars = bars[(bars.index < "2026-02-10") | (bars.index > "2026-02-20")]
        spec = {"frames": {"A": bars, "B": bars.copy()}, "listed": 2, "universe": "synthetic TW"}
        latest = full.bo.build_market(spec["frames"], spec["universe"], "tw")
        point = full.monthly_history(spec, "tw", latest)["points"][-2]
        self.assertEqual((point["targetDate"], point["asOf"], point["status"]),
                         ("2026-02-20", "2026-02-09", "ok"))

    def test_historical_result_matches_truncated_engine_and_future_bars_cannot_mature_it(self):
        spec = self.spec()
        latest = full.bo.build_market(spec["frames"], spec["universe"], "us")
        point = full.monthly_history(spec, "us", latest)["points"][3]
        clipped = {symbol: bars.loc[:point["asOf"]] for symbol, bars in spec["frames"].items()}
        expected = full.bo.build_market(clipped, spec["universe"], "us", as_of=point["asOf"])
        self.assertEqual(point["strategies"], {key: expected["windows"]["1m"]["strategies"][key] for key in full.ACTIVE_STRATEGIES})
        # Change every future OHLC, including a huge jump. Earlier rates and
        # pending counts must stay exactly as they could be known at the anchor.
        for bars in spec["frames"].values():
            bars.loc[bars.index > point["asOf"], ["Open", "High", "Low", "Close"]] *= 10
        again = full.monthly_history(spec, "us", latest)["points"][3]
        self.assertEqual(again, point)

    def test_missing_historical_market_coverage_has_no_percentage_and_is_not_a_failure(self):
        spec = self.spec(60)
        latest = full.bo.build_market(spec["frames"], spec["universe"], "us")
        points = full.monthly_history(spec, "us", latest)["points"]
        self.assertEqual(points[0]["status"], "unavailable")
        self.assertEqual(points[0]["strategies"], {})
        spec["listed"] = 10
        points = full.monthly_history(spec, "us", latest)["points"]
        self.assertEqual(points[-1]["status"], "insufficient")
        self.assertEqual(points[-1]["strategies"], {})


class BreakoutsArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.report = Path(self.tmp.name) / "breakouts.json"

    def publish(self, as_of, generated_at="2030-01-01T00:00:00Z"):
        full.write_json_atomic(str(self.report), {"asOf": as_of, "generatedAt": generated_at, "markets": {}})
        return full.archive_snapshot(self.report, as_of)

    def test_first_snapshot_is_byte_identical_in_either_mode(self):
        for mode in ("", "1"):
            with self.subTest(mode=mode), patch.dict(os.environ, {"GENERATED_BRANCH_MODE": mode}):
                self.report = Path(self.tmp.name) / f"mode-{mode or 'off'}" / "breakouts.json"
                snapshot = self.publish("2026-09-30")
                self.assertEqual(snapshot.name, "2026-09-30.json")
                self.assertEqual(snapshot.read_bytes(), self.report.read_bytes())
                self.assertEqual(sorted(p.name for p in snapshot.parent.iterdir()), [snapshot.name])

    def test_minimum_age_waits_for_next_available_report(self):
        dates = ["2026-10-21", "2026-11-09", "2026-11-10", "2026-11-27", "2026-12-03"]
        kept = [day for day in dates if self.publish(day)]
        self.assertEqual(kept, ["2026-10-21", "2026-11-10", "2026-12-03"])

    def test_19_calendar_days_does_not_archive(self):
        first = self.publish("2026-09-30")
        self.assertIsNone(self.publish("2026-10-19"))
        self.assertEqual(list(first.parent.glob("*.json")), [first])

    def test_20_calendar_days_archives_using_asof_instead_of_generated_at(self):
        first = self.publish("2026-09-30", "2030-01-01T00:00:00Z")
        original = first.read_bytes()
        snapshot = self.publish("2026-10-20", "2030-01-02T00:00:00Z")
        self.assertEqual(snapshot.name, "2026-10-20.json")
        self.assertEqual(snapshot.read_bytes(), self.report.read_bytes())
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(len(list(first.parent.glob("*.json"))), 2)

    def test_same_day_rerun_is_an_archive_noop_even_when_report_changes(self):
        first = self.publish("2026-09-30")
        original, mtime = first.read_bytes(), first.stat().st_mtime_ns
        self.assertIsNone(self.publish("2026-09-30", "2030-01-02T00:00:00Z"))
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(first.stat().st_mtime_ns, mtime)
        self.assertNotEqual(first.read_bytes(), self.report.read_bytes())

    def test_newest_snapshot_is_used_and_older_reports_do_not_backfill_archives(self):
        self.publish("2026-09-01")
        self.publish("2026-09-21")
        self.assertIsNone(self.publish("2026-10-10"))  # newest is 19 days old
        self.assertIsNone(self.publish("2026-08-01"))
        self.assertEqual(len(list((self.report.parent / "breakouts-archive").glob("*.json"))), 2)

    def test_combined_asof_is_the_newest_market_data_date(self):
        markets = {"tw": {"asOf": "2026-10-22"}, "us": {"asOf": "2026-10-21"}}
        inputs = {key: {"frames": [], "listed": 0, "listingAsOf": "2026-10-22", "listingSource": "fixture"}
                  for key in markets}
        with patch.object(full.bo, "build_breakouts_payload", return_value={"markets": markets}):
            for market in markets.values():
                market["windows"] = {}
            self.assertEqual(full.build_payload(inputs, "2030-01-01T00:00:00Z")["asOf"], "2026-10-22")

    def test_catalog_lists_real_archive_dates_newest_first_without_rewriting_archives(self):
        saved = {}
        for day in ("2026-09-30", "2026-10-20"):
            full.write_json_atomic(str(self.report), {"asOf": day, "generatedAt": f"{day}T10:00:00Z", "markets": {
                "tw": {"scope": "full", "asOf": day}, "us": {"scope": "full", "asOf": "2026-09-29"},
            }})
            snapshot = full.archive_snapshot(self.report, day)
            saved[snapshot] = (snapshot.read_bytes(), snapshot.stat().st_mtime_ns)
        full.write_json_atomic(str(self.report), {"asOf": "2026-10-21", "markets": {}})
        archive_dir = self.report.parent / "breakouts-archive"
        (archive_dir / "not-a-date.json").write_text("{}")
        (archive_dir / "2026-08-01.json").write_text("broken json")
        (archive_dir / "2026-08-02.json").write_text('{"asOf":"2026-08-03","markets":{"tw":{"scope":"full","asOf":"2026-08-03"}}}')
        (archive_dir / "2026-08-04.json").write_text('{"asOf":"2026-08-04","markets":{"tw":{"scope":"legacy","asOf":"2026-08-04"}}}')
        index = json.loads(full.write_archive_index(self.report).read_text())
        self.assertEqual(index["version"], 1)
        self.assertEqual([entry["asOf"] for entry in index["snapshots"]], ["2026-10-20", "2026-09-30"])
        self.assertEqual(index["snapshots"][0]["markets"], {"tw": "2026-10-20", "us": "2026-09-29"})
        for path, (body, mtime) in saved.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (body, mtime))

    def test_catalog_is_empty_without_saved_reports(self):
        index = json.loads(full.write_archive_index(self.report).read_text())
        self.assertEqual(index, {"version": 1, "intervalDays": 20, "snapshots": []})

    def test_failed_latest_build_still_indexes_prior_snapshots_without_changing_them(self):
        full.write_json_atomic(str(self.report), {"asOf": "2026-09-30", "markets": {
            "tw": {"scope": "full", "asOf": "2026-09-30"},
        }})
        snapshot = full.archive_snapshot(self.report, "2026-09-30")
        original = snapshot.read_bytes()
        with patch.object(full, "load_inputs", side_effect=ValueError("coverage unavailable")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(full.main(["--out", str(self.report)]), 1)
        self.assertEqual(snapshot.read_bytes(), original)
        self.assertEqual(self.report.read_bytes(), original)
        index = json.loads((self.report.parent / "breakouts-history.json").read_text())
        self.assertEqual(index["snapshots"][0]["asOf"], "2026-09-30")


if __name__ == "__main__":
    unittest.main()
