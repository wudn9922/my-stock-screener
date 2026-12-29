"""Offline fixtures; no price download or production writes."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from scripts import build_signal_outcomes as so
from scripts.output_guard import OutputRejected


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def snapshot(stamp, close=100):
    return {"version": 1, "market": "US", "dataDate": stamp,
            "universe": {"fields": ["symbol", "close", "asOf", "ma20", "ma20Slope5"],
                         "markets": {"US": {"asOf": stamp, "scope": "full",
                                            "rows": [["AAPL", close, stamp, 0, 1],
                                                     ["MSFT", 50, stamp, 0, -1]]}}},
            "report": {"groups": [
                {"key": "us_all", "market": "US", "kind": "scan", "count": 1,
                 "items": [{"symbol": "MSFT", "close": 50, "asOf": stamp}]},
                {"key": "custom_1", "market": "US", "kind": "custom", "count": 1,
                 "items": [{"symbol": "PRIVATE", "close": 100, "asOf": stamp}]}
            ]}}


class SignalOutcomesTests(unittest.TestCase):
    def test_capture_is_append_only_and_excludes_personal_groups(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "docs/report/screener-history"
            ledger = root / "docs/report/signal-ledger"
            stamp = "2026-07-02"
            dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": [stamp]}})
            dump(history / f"US-{stamp}.json", snapshot(stamp))
            self.assertEqual(so.capture(root, now=datetime(2026, 7, 8, tzinfo=timezone.utc)), 2)
            before = {p.name: p.read_bytes() for p in ledger.iterdir()}
            self.assertEqual(so.load(ledger / f"US-{stamp}-ambush-v1.json")["rows"], [["AAPL", 100]])
            self.assertEqual(so.load(ledger / f"US-{stamp}-daily-scan-v1.json")["rows"], [["MSFT", 50]])
            dump(history / f"US-{stamp}.json", snapshot(stamp, 200))
            self.assertEqual(so.capture(root, now=datetime(2026, 7, 8, tzinfo=timezone.utc)), 0)
            self.assertEqual(before, {p.name: p.read_bytes() for p in ledger.iterdir()})
            later = "2026-07-06"
            dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": [stamp, later]}})
            dump(history / f"US-{later}.json", snapshot(later))
            self.assertEqual(so.capture(root, now=datetime(2026, 7, 8, tzinfo=timezone.utc)), 2)
            self.assertEqual(len(list(ledger.iterdir())), 4)

    def test_us_revised_daily_scan_starts_new_cohort_without_rewriting_old_day(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = root / "docs/report/screener-history"
            ledger = root / "docs/report/signal-ledger"
            first, later = "2026-07-02", "2026-07-06"
            now = datetime(2026, 7, 8, tzinfo=timezone.utc)
            index = history / "index.json"
            dump(index, {"version": 1, "markets": {"TW": [], "US": [first]}})
            dump(history / f"US-{first}.json", snapshot(first))
            so.capture(root, now=now)
            earliest = ledger / f"US-{first}-daily-scan-v1.json"
            before = earliest.read_bytes()
            for stamp in (first, later):
                payload = snapshot(stamp)
                payload["report"]["groups"][0].update(scanRule="daily-scan-v2", scanRuleAsOf=stamp)
                dump(history / f"US-{stamp}.json", payload)
            dump(index, {"version": 1, "markets": {"TW": [], "US": [first, later]}})
            so.capture(root, now=now)
            self.assertEqual(earliest.read_bytes(), before)
            self.assertFalse((ledger / f"US-{first}-daily-scan-v2.json").exists())
            self.assertFalse((ledger / f"US-{later}-daily-scan-v1.json").exists())
            self.assertEqual(so.load(ledger / f"US-{later}-daily-scan-v2.json")["rows"], [["MSFT", 50]])

    def test_us_ambush_v2_inclusive_dollar_turnover_v1_unchanged(self):
        stamp = "2026-12-01"
        doc = snapshot(stamp)
        source = doc["universe"]
        source["fields"] += ["turnover20", "volumeAvg20"]
        source["markets"]["US"]["rows"] = [
            ["EXACT", 100, stamp, -2, .01, 1_000_000, 100],
            ["ABOVE", 100, stamp, 1, 1, 1_000_001, 100],
            ["BELOW", 100, stamp, 0, 1, 999_999, 99_000_000],
            ["UNKNOWN", 100, stamp, 0, 1, None, 99_000_000],
            ["FLAT", 100, stamp, 0, 0, 9_000_000, 100],
        ]
        v1 = so.snapshot_cohorts(doc, "US", stamp)
        v2 = so.snapshot_cohorts(doc, "US", stamp, ambush_type="ambush-v2")
        self.assertEqual([s for s, _ in v1["ambush-v1"]], ["ABOVE", "BELOW", "EXACT", "UNKNOWN"])
        self.assertEqual([s for s, _ in v2["ambush-v2"]], ["ABOVE", "EXACT"])
        self.assertEqual(v1["daily-scan-v1"], v2["daily-scan-v1"])
        with self.assertRaisesRegex(OutputRejected, "missing preset columns"):
            so.snapshot_cohorts(snapshot(stamp), "US", stamp, ambush_type="ambush-v2")

    def test_rollout_survives_lag_and_elapsed_days_and_keeps_v1_immutable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            history, ledger = report / "screener-history", report / "signal-ledger"
            def us(d):
                value = snapshot(d)
                value["universe"]["fields"].append("turnover20")
                for row in value["universe"]["markets"]["US"]["rows"]:
                    row.append(1_000_000)
                dump(history / f"US-{d}.json", value)
            def run(dates, now):
                dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": dates}})
                return so.capture(root, now=datetime.fromisoformat(now))
            first = "2026-12-02T01:00:00+00:00"  # Still Dec 1 in New York.
            old, launch, later = "2026-11-30", "2026-12-01", "2026-12-02"
            us(old)
            self.assertEqual(run([old], first), 2)
            marker = report / "signal-ledger-meta/ambush-v2.json"
            self.assertEqual(so.load(marker), {"TW": later, "US": launch})
            before = {p.name: p.read_bytes() for p in ledger.iterdir()}
            self.assertIn(f"US-{old}-ambush-v1.json", before)
            us(launch); us(later)
            # Late input received after both dates; use persisted launch, not today's date.
            now = "2026-12-05T00:00:00+00:00"
            self.assertEqual(run([old, launch, later], now), 4)
            for d in [launch, later]:
                self.assertEqual(so.load(ledger / f"US-{d}-ambush-v2.json")["rows"], [["AAPL", 100]])
                self.assertFalse((ledger / f"US-{d}-ambush-v1.json").exists())
            self.assertFalse((ledger / f"US-{old}-ambush-v2.json").exists())
            self.assertEqual(before, {name: (ledger / name).read_bytes() for name in before})
            self.assertEqual(run([old, launch, later], now), 0)
            cohorts, files = so.read_ledger(ledger, {})
            self.assertEqual(len(cohorts["US", "ambush-v1"]), 1)
            self.assertEqual(len(cohorts["US", "ambush-v2"]), 2)
            self.assertEqual(len(files), 6)
            dump(marker, {"US": later, "TW": later})
            with self.assertRaisesRegex(OutputRejected, "outside its rollout boundary"):
                so.read_ledger(ledger, {})
            dump(marker, {"US": launch})  # Never guess a missing market's cutover date.
            with self.assertRaisesRegex(OutputRejected, "invalid v2 rollout marker"):
                run([old, launch, later], now)
            marker.unlink()
            with self.assertRaisesRegex(OutputRejected, "outside its rollout boundary"):
                so.read_ledger(ledger, {})
            with self.assertRaisesRegex(OutputRejected, "missing rollout marker"):
                run([old, launch, later], now)

    def test_first_rollout_does_not_duplicate_already_captured_exchange_day(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            history, ledger = report / "screener-history", report / "signal-ledger"
            marker = report / "signal-ledger-meta/ambush-v2.json"
            previous, release = "2026-12-01", "2026-12-02"
            legacy = ledger / f"US-{previous}-ambush-v1.json"
            dump(legacy, {"version": 1, "market": "US", "signalType": "ambush-v1",
                          "triggerDate": previous, "rows": [["AAPL", 84]]})
            before = legacy.read_bytes()

            def write_index(*dates):
                dump(history / "index.json", {"version": 1, "markets": {"TW": [], "US": list(dates)}})
                for d in dates:
                    value = snapshot(d)
                    value["universe"]["fields"].append("turnover20")
                    for row in value["universe"]["markets"]["US"]["rows"]:
                        row.append(1_000_000)
                    dump(history / f"US-{d}.json", value)

            write_index(previous)
            first = datetime.fromisoformat("2026-12-02T00:35:00+00:00")  # Dec 1 New York, Dec 2 Taipei.
            self.assertEqual(so.capture(root, now=first), 1)  # Only the not-yet-captured daily scan.
            self.assertEqual(so.load(marker), {"TW": release, "US": release})
            self.assertFalse((ledger / f"US-{previous}-ambush-v2.json").exists())

            write_index(previous, release)
            self.assertEqual(so.capture(root, now=datetime(2026, 12, 3, tzinfo=timezone.utc)), 2)
            self.assertEqual(legacy.read_bytes(), before)
            self.assertFalse((ledger / f"US-{release}-ambush-v1.json").exists())
            self.assertTrue((ledger / f"US-{release}-ambush-v2.json").exists())
            self.assertEqual(len(so.read_ledger(ledger, {})[1]), 4)
            dump(marker, {"US": previous, "TW": release})
            # A corrupt rollout must never append a parallel record of an immutable v1 date.
            with self.assertRaisesRegex(OutputRejected, "v1 shard overlaps the v2 rollout boundary"):
                so.capture(root, now=first)
            with self.assertRaisesRegex(OutputRejected, "v1 shard overlaps the v2 rollout boundary"):
                so.read_ledger(ledger, {})
            self.assertFalse((ledger / f"US-{previous}-ambush-v2.json").exists())

    def test_exact_exchange_sessions_split_adjustment_and_maturity(self):
        dates = sorted(so.exchange_sessions("us", "2026-07-02", "2026-09-01"))
        self.assertEqual(dates[:2], ["2026-07-02", "2026-07-06"])  # Independence Day observed
        stamp = dates[0]
        # Original observed entry 100 before a 2:1 split; archive now uses 50 at entry.
        stock = {d: (55., 57., 48., 55.) for d in dates}
        stock[stamp] = (50., 50., 50., 50.)
        index = {d: (100., 102., 99., 101.) for d in dates}
        index[stamp] = (100., 100., 100., 100.)
        bars = {"AAPL": stock, "^GSPC": index}.__getitem__
        pending = so.evaluate(stamp, "AAPL", dates, stamp, bars, "^GSPC")
        self.assertEqual(pending, {})
        first = so.evaluate(stamp, "AAPL", dates, dates[3], bars, "^GSPC")
        self.assertAlmostEqual(first[1][0], 10.)
        self.assertNotIn(5, first)
        self.assertNotIn(20, first)
        full = so.evaluate(stamp, "AAPL", dates, dates[20], bars, "^GSPC")
        self.assertAlmostEqual(full[20][0], 10.)
        self.assertAlmostEqual(full["mfe"], 14.)
        self.assertAlmostEqual(full["mae"], -4.)
        self.assertAlmostEqual(full[20][1], 1.)
        report = so.summarize([full] * 20 + [pending, first])
        self.assertEqual(report["samples"], 22)
        self.assertEqual(report["horizons"]["20"]["mature"], 20)
        self.assertEqual(report["horizons"]["20"]["pending"], 2)
        self.assertEqual(report["horizons"]["20"]["winRate"], 100.)
        self.assertIsNone(so.summarize([full])["horizons"]["20"]["winRate"])
        del stock[dates[2]]
        self.assertIsNone(so.evaluate(stamp, "AAPL", dates, dates[20], bars, "^GSPC"))
        del index[dates[2]]
        with self.assertRaises(OutputRejected):
            so.evaluate(stamp, "AAPL", dates, dates[20], bars, "^GSPC")

    def test_window_coverage_counts_empty_shards_not_signals_or_unrecorded_sessions(self):
        batches = [("2026-06-02", []), ("2026-10-29", []), ("2026-11-27", [("AAPL", 1), ("MSFT", 1)]),
                   ("2026-12-01", [])]
        for cutoff, expected in [("2026-12-02", (None, None, 0)), ("2026-11-27", ("2026-11-27", "2026-12-01", 2)),
                                 ("2026-09-27", ("2026-10-29", "2026-12-01", 3)),
                                 ("2026-06-02", ("2026-06-02", "2026-12-01", 4))]:
            with self.subTest(cutoff=cutoff):
                self.assertEqual(so.window_coverage(batches, cutoff),
                                 dict(zip(("firstDate", "lastDate", "sessions"), expected, strict=True)))

    def test_build_preserves_previous_on_missing_ledger_or_bar(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            ledger = report / "signal-ledger"
            archive = root / "archive"
            stamp = "2026-07-02"
            name = f"US-{stamp}-ambush-v1.json"
            dump(ledger / name, {"version": 1, "market": "US", "signalType": "ambush-v1",
                                 "triggerDate": stamp, "rows": [["AAPL", 100]]})
            dump(archive / so.LOG, {"version": 1, "quarantined": [], "events": []})
            dates = sorted(so.exchange_sessions("us", stamp, "2026-08-05"))
            for symbol in ("AAPL", "^GSPC"):
                path = archive / "us" / symbol / "2026.csv"
                path.parent.mkdir(parents=True)
                volume = 0 if symbol == "^GSPC" else 100  # index volume is not required
                path.write_text("Date,Open,High,Low,Close,Volume\n" +
                                "".join(f"{d},50.0000,55.0000,49.0000,50.0000,{volume}\n" for d in dates))
            result = so.build(root, archive)
            windows = result["markets"]["US"]["signals"]["ambush-v1"]["windows"]
            self.assertEqual(windows["3"]["samples"], 1)
            self.assertEqual(windows["3"]["coverage"], {"firstDate": stamp, "lastDate": stamp, "sessions": 1})
            self.assertEqual(windows["1"]["coverage"], {"firstDate": None, "lastDate": None, "sessions": 0})
            output = report / "signal-outcomes.json"
            # Individual unavailable signals are left out and counted, not fatal.
            for symbol in ("MSFT",) + tuple(f"S{i:02d}" for i in range(19)):
                path = archive / "us" / symbol / "2026.csv"
                path.parent.mkdir(parents=True)
                path.write_text("Date,Open,High,Low,Close,Volume\n" +
                                "".join(f"{d},50.0000,55.0000,49.0000,50.0000,100\n" for d in dates))
            rows = [[s, 100] for s in ["AAPL", "MSFT"] + [f"S{i:02d}" for i in range(19)]]
            dump(ledger / name, {"version": 1, "market": "US", "signalType": "ambush-v1",
                                 "triggerDate": stamp, "rows": rows})
            dump(ledger / f"US-{stamp}-daily-scan-v1.json", {"version": 1, "market": "US", "signalType": "daily-scan-v1",
                                                            "triggerDate": stamp, "rows": rows})
            msft = archive / "us/MSFT/2026.csv"
            complete_msft = msft.read_text()
            lines = complete_msft.splitlines()
            # A mixed missing + zero-volume signal counts as an archive gap. The
            # separate zero-volume-only signal pushes total unavailable over 5%.
            msft.write_text("\n".join(lines[:2] + [lines[3].rsplit(",", 1)[0] + ",0"] + lines[4:]) + "\n")
            zero = archive / "us/S00/2026.csv"
            lines = zero.read_text().splitlines()
            zero.write_text("\n".join(lines[:1] + [lines[1].rsplit(",", 1)[0] + ",0"] + lines[2:]) + "\n")
            with redirect_stdout(io.StringIO()) as stdout:
                result = so.build(root, archive)
            window = result["markets"]["US"]["signals"]["daily-scan-v1"]["windows"]["3"]
            self.assertEqual((window["samples"], window["unavailable"]), (19, 2))
            self.assertEqual(window["horizons"]["20"]["mature"], 19)
            self.assertIn("US daily-scan-v1 2/21 signals unavailable: 1 missing or quarantined "
                          "(includes unknown volume), 1 zero-volume only", stdout.getvalue())
            old = output.read_bytes()
            # Quarantine wins even for a zero-volume bar (S00), so the same
            # total splits differently and now the archive-gap gate rejects it.
            dump(archive / so.LOG, {"version": 1, "quarantined": [
                {"symbol": "S00", "date": stamp, "reason": "fixture"}], "events": []})
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                    OutputRejected, r"US daily-scan-v1 .*2/21 archive gaps over 5%"):
                so.build(root, archive)
            self.assertEqual(old, output.read_bytes())
            # A broad gap (AAPL appears in both cohorts) keeps the previous report.
            dump(archive / so.LOG, {"version": 1, "quarantined": [
                {"symbol": "AAPL", "date": stamp, "reason": "fixture"}], "events": []})
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(OutputRejected, "archive gaps over 5%"):
                so.build(root, archive)
            self.assertEqual(old, output.read_bytes())
            # The steady level of thinly traded listings (here 2/21, between 5% and 15%)
            # is reported with a warning and left out of outcomes; the report updates.
            dump(archive / so.LOG, {"version": 1, "quarantined": [], "events": []})
            msft.write_text(complete_msft)
            path = archive / "us/AAPL/2026.csv"
            path.write_text(zero.read_text())
            with redirect_stdout(io.StringIO()) as stdout:
                result = so.build(root, archive)
            self.assertIn("::warning::signal outcomes: US daily-scan-v1 2/21 signals unavailable: "
                          "0 missing or quarantined (includes unknown volume), 2 zero-volume only", stdout.getvalue())
            window = result["markets"]["US"]["signals"]["daily-scan-v1"]["windows"]["3"]
            self.assertEqual((window["samples"], window["unavailable"]), (19, 2))
            old = output.read_bytes()
            # A systemic zero-volume anomaly (over 15%) still keeps the previous report.
            for symbol in ("S01", "S02", "S03"):
                (archive / "us" / symbol / "2026.csv").write_text(zero.read_text())
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(OutputRejected, "zero-volume-only signals over 15%"):
                so.build(root, archive)
            self.assertEqual(old, output.read_bytes())
            (ledger / name).unlink()
            with self.assertRaises(OutputRejected):
                so.build(root, archive)
            self.assertEqual(old, output.read_bytes())

    def test_retired_availability_is_diagnostic_and_active_ambush_is_not_diluted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "docs/report"
            ledger = report / "signal-ledger"
            archive = root / "archive"
            legacy, active, followup = "2026-07-02", "2026-07-06", "2026-07-07"
            dump(report / "signal-ledger-meta/ambush-v2.json", {"US": active, "TW": active})
            dump(archive / so.LOG, {"version": 1, "quarantined": [], "events": []})

            def cohort(stamp, kind, symbols):
                dump(ledger / f"US-{stamp}-{kind}.json", {
                    "version": 1, "market": "US", "signalType": kind,
                    "triggerDate": stamp, "rows": [[s, 100] for s in symbols],
                })

            def bars(symbol, first_volume, active_volume=100, last_volume=100):
                path = archive / "us" / symbol / "2026.csv"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("Date,Open,High,Low,Close,Volume\n" +
                                f"{legacy},50.0000,55.0000,49.0000,50.0000,{first_volume}\n" +
                                f"{active},50.0000,55.0000,49.0000,50.0000,{active_volume}\n" +
                                f"{followup},50.0000,55.0000,49.0000,50.0000,{last_volume}\n")

            normal = [f"S{i:02d}" for i in range(20)]
            for symbol in normal:
                bars(symbol, 100)
            bars("^GSPC", 0, "", 0)
            bars("ZERO", 0)
            bars("MIXED", 0, "")
            cohort(legacy, "ambush-v1", ["ZERO", "MIXED"])
            cohort(active, "daily-scan-v1", normal)
            cohort(active, "ambush-v2", ["S00"])
            with redirect_stdout(io.StringIO()) as stdout:
                result = so.build(root, archive)
            self.assertIn("US ambush-v1 2/2 signals unavailable: 1 missing or quarantined "
                          "(includes unknown volume), 1 zero-volume only", stdout.getvalue())
            self.assertIn("retired cohort; diagnostic only: 1/1 archive gaps over 5%, "
                          "zero-volume-only signals over 15%", stdout.getvalue())
            signals = result["markets"]["US"]["signals"]
            self.assertEqual(signals["ambush-v1"]["windows"]["6"]["unavailable"], 2)
            self.assertEqual(signals["ambush-v2"]["windows"]["6"]["horizons"]["1"]["mature"], 1)
            self.assertEqual(signals["daily-scan-v1"]["windows"]["6"]["horizons"]["1"]["mature"], 20)
            output = report / "signal-outcomes.json"
            before = output.read_bytes()

            # Do not let the clean daily scan or earlier Ambush dilute today's active volume gap.
            # Give the active v2 one of its own stocks so Daily Scan remains wholly healthy.
            cohort(active, "ambush-v2", ["V2"])
            bars("V2", 100, 0, 100)
            # Below MIN_SAMPLE one stale listing is reported, never fatal to every market.
            with redirect_stdout(io.StringIO()) as stdout:
                so.build(root, archive)
            self.assertIn("US ambush-v2 1/1 signals unavailable", stdout.getvalue())
            self.assertIn("below the 20-signal gate sample; reported only: "
                          "zero-volume-only signals over 15%", stdout.getvalue())
            before = output.read_bytes()

            # A full-size active cohort is still gated on its own.
            fresh = [f"V{i:02d}" for i in range(20)]
            for symbol in fresh:
                bars(symbol, 100)
            for symbol in fresh[:4]:
                bars(symbol, 100, 0, 100)
            cohort(active, "ambush-v2", fresh)
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                    OutputRejected, r"US ambush-v2 4/20 .*zero-volume-only signals over 15%"):
                so.build(root, archive)
            self.assertEqual(before, output.read_bytes())
            for symbol in fresh[:4]:
                bars(symbol, 100, 100, 100)
            for symbol in fresh[:2]:
                bars(symbol, 100, 100, "")
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                    OutputRejected, r"US ambush-v2 2/20 .*2/20 archive gaps over 5%"):
                so.build(root, archive)
            self.assertEqual(before, output.read_bytes())

    def test_pending_counts_distinct_symbols_and_excludes_from_coverage_denominator(self):
        day = "2026-12-04"
        pending = [(day, so.PendingVerification(f"S{i % 40:02}", frozenset({"archiveAdjustmentBlocked"})))
                   for i in range(100)]
        unknown = [(day, None)]
        valid = [(day, {})]
        # 113 unavailable among 2236, but only 13/2136 (0.61%) are unknown.
        cohort = pending + unknown * 13 + valid * 2123
        so.check_availability("US", "daily-scan-v1", cohort)
        self.assertEqual(so.pending_summary(cohort), {
            "count": 100, "symbols": [f"S{i:02}" for i in range(30)], "reasons": {"archiveAdjustmentBlocked": 40}})
        for kind in ("ambush-v1", "daily-scan-v1"):
            with self.assertRaisesRegex(OutputRejected, "11/100 pending verification over 10%"):
                so.check_availability("US", kind, pending[:11] + valid * 89)
        with self.assertRaisesRegex(OutputRejected, "6/100 archive gaps over 5%"):
            so.check_availability("US", "daily-scan-v1", unknown * 6 + valid * 94)
        # The known 10% must not dilute an unknown gap: 5/90 is greater than 5%.
        with self.assertRaisesRegex(OutputRejected, "5/90 archive gaps over 5%"):
            so.check_availability("US", "daily-scan-v1", pending[:10] + unknown * 5 + valid * 85)
        so.check_availability("US", "daily-scan-v1", pending[:10] + unknown * 4 + valid * 86)

    def test_retired_ambush_blocked_signals_are_not_unavailable_or_in_win_rate(self):
        # Reconstruct the 2026-12-11 US counts with synthetic +/-1 returns.
        day = "2026-12-01"
        cohort = ([(day, so.PendingVerification(f"S{i % 87}", frozenset({"archiveAdjustmentBlocked"})))
                   for i in range(194)] + [(day, None)] * 380 + [(day, so.ZERO_VOLUME)] * 481
                  + [(day, {1: (1., 0.)})] * 2671 + [(day, {1: (-1., 0.)})] * 3353)
        log = io.StringIO()
        with redirect_stdout(log):
            so.check_availability("US", "ambush-v1", cohort)
        self.assertIn("861/6885 signals unavailable", log.getvalue())
        stats = so.window_summary(cohort, day)
        self.assertEqual(stats["pendingVerification"]["count"], 194)
        self.assertEqual(stats["pendingVerification"]["reasons"], {"archiveAdjustmentBlocked": 87})
        self.assertEqual((stats["unavailable"], stats["samples"]), (861, 6024))
        self.assertAlmostEqual(stats["horizons"]["1"]["winRate"], 44.33930942895)

    def test_pending_exclusions_share_each_windows_inclusive_signal_date_cutoff(self):
        dates = ["2026-06-04", "2026-09-03", "2026-09-04", "2026-11-03", "2026-11-04"]
        results = []
        for i, stamp in enumerate(dates):
            results.extend([(stamp, so.PendingVerification(f"S{i}", frozenset({"archiveAdjustmentBlocked"}))),
                            (stamp, {1: (i, 1.)}), (stamp, None)])
        for months, expected in [(1, 1), (3, 3), (6, 5)]:
            with self.subTest(months=months):
                cutoff = so.months_before(so.day("2026-12-04"), months).isoformat()
                summary = so.window_summary(results, cutoff)
                self.assertEqual(summary["pendingVerification"], {
                    "count": expected, "symbols": [f"S{i}" for i in range(5 - expected, 5)],
                    "reasons": {"archiveAdjustmentBlocked": expected}})
                self.assertEqual(summary["unavailable"], expected)
                self.assertEqual(summary["samples"], expected)
                self.assertEqual(summary["horizons"]["1"]["mean"], (9 - expected) / 2)

    def test_overdue_failed_tails_are_excluded_not_silently_approved(self):
        from scripts import market_holds
        now = datetime.fromisoformat("2026-12-13T10:42:40+00:00")
        entry = {"archiveAdjustmentBlocked": True, "archiveAdjustmentBlockReason": "us-source-revision",
                 "archiveAdjustmentBlockedAt": "2026-12-07T22:30:00Z", "fails": 3}
        holds = {"AAPL": entry, "NVDA": {**entry, "archiveAdjustmentBlockReason": "insufficient-budget"},
                 "MSFT": {**entry, "archiveAdjustmentBlockedAt": "2026-12-08T22:30:00Z"},
                 "FB": {**entry, "archiveAdjustmentBlockedAt": None}, "NFLX": {**entry, "fails": 1},
                 "AMD": {**entry, "usMinorRevisionGate": True}, "DELL": {**entry, "usRevisionProofId": "proof"},
                 "TSLA": {**entry, "archiveAdjustmentBlockReason": "history-unavailable"},
                 "MU": {**entry, "archiveAdjustmentBlocked": False},
                 "2330.TW": {**entry, "archiveAdjustmentBlockReason": "inconsistent-history"}}
        self.assertEqual(so.unverifiable_tails(holds, "US", now, ()), {"AAPL"})
        self.assertFalse(so.unverifiable_tails(holds, "US", now, {"2026-12-09"}))
        self.assertEqual(so.unverifiable_tails(holds, "TW", now, ()), {"2330.TW"})
        report = market_holds.archive_blocks(holds, now.isoformat())
        self.assertEqual(report["reasonCounts"]["us-source-revision"], 6)
        self.assertEqual(market_holds.archive_observation(report, now)["count"], 9)

        blocked = frozenset({"archiveAdjustmentBlocked"})
        a = so.PendingVerification("AAPL", blocked)
        b = so.PendingVerification("NVDA", blocked)
        mixed = so.PendingVerification("AAPL", blocked | {"nonpositive-or-nonfinite-price"})
        day = "2026-12-03"
        rows = [(day, x) for x in [a, a, b, mixed, None, so.ZERO_VOLUME, {1: (2., 1.)}]]
        rows.append(("2026-12-02", a))
        before = so.window_summary(rows, day)
        result = so.window_summary(rows, day, unverifiable={"AAPL"})
        self.assertEqual(result["unverifiable"], {"count": 2, "symbols": ["AAPL"],
                                                "reasons": {"archiveAdjustmentBlocked": 1}})
        self.assertEqual(result["pendingVerification"]["count"], 2)
        self.assertEqual(result["unavailable"], 2)
        self.assertEqual(result["samples"], 1)
        self.assertEqual(result["horizons"], before["horizons"])
        with self.assertRaises(OutputRejected):
            so.check_availability("US", "ambush-v1", rows)
        self.assertEqual(so.window_summary([(day, {1: (2., 1.)})], day,
                                           unverifiable={"AAPL"})["unverifiable"]["count"], 0)

    def test_dated_rejections_and_live_adjustment_block_rejoin_after_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report, archive = root / "docs/report", root / "archive"
            kind = "daily-scan-v1"
            dates = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
            stamp = dates[0]
            symbols = ["KMB", "AES"] + [f"S{i:02}" for i in range(20)]
            dump(report / f"signal-ledger/US-{stamp}-{kind}.json", {
                "version": 1, "market": "US", "signalType": kind, "triggerDate": stamp, "rows": [[s, 100] for s in symbols]})
            cache = root / ".cache/universe-full/state.json"
            journal = {"version": 1, "quarantined": [], "events": [{
                "symbol": "AES", "date": dates[-1], "status": "rejected",
                "reason": "nonpositive-or-nonfinite-price; alpaca:no-bar"}]}
            dump(archive / so.LOG, journal)
            dump(cache, {"version": 1, "symbols": {"KMB": {"archiveAdjustmentBlocked": True}}})

            def bars(symbol, days, volume=100):
                path = archive / "us" / symbol / "2026.csv"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("Date,Open,High,Low,Close,Volume\n" + "".join(
                    f"{d},50.0000,55.0000,49.0000,50.0000,{volume}\n" for d in days))

            def build():
                return so.build(root, archive)["markets"]["US"]["signals"][kind]

            for symbol in [*symbols, "^GSPC"]:
                bars(symbol, dates[:-1] if symbol in {"KMB", "AES"} else dates)
            observed = build()
            self.assertEqual(observed["pendingVerification"], {
                "count": 2, "symbols": ["AES", "KMB"], "reasons": {
                    "archiveAdjustmentBlocked": 1, "nonpositive-or-nonfinite-price": 1, "alpaca:no-bar": 1}})
            self.assertEqual(observed["windows"]["6"]["pendingVerification"], observed["pendingVerification"])
            window = observed["windows"]["1"]
            self.assertEqual(window["pendingVerification"]["count"], 2)
            self.assertEqual((window["samples"], window["unavailable"], window["horizons"]["1"]["mature"]), (20, 0, 20))

            # A matching archive index may explicitly record a block too; age alone cannot.
            dump(cache, {"version": 1, "symbols": {}})
            archive_index = archive / "index/us/KMB.json"
            dump(archive_index, {"version": 1, "symbol": "KMB", "lastDate": dates[-2], "archiveAdjustmentBlocked": True})
            self.assertEqual(build()["pendingVerification"]["count"], 2)
            dump(archive_index, {"version": 1, "symbol": "KMB", "lastDate": dates[-2]})
            self.assertEqual(build()["pendingVerification"]["count"], 1)
            dump(cache, {"version": 1, "symbols": {"KMB": {"archiveAdjustmentBlocked": True}}})

            # An unexplained internal hole isn't excused by a current symbol-level block.
            bars("KMB", [dates[0], dates[2]])
            self.assertEqual(build()["windows"]["1"]["unavailable"], 1)
            bars("KMB", dates)
            # A later corrected journal supersedes an old tagged rejection; no forever exemptions.
            journal["events"].append({"symbol": "AES", "date": dates[-1], "status": "corrected", "reason": "source-refresh"})
            dump(archive / so.LOG, journal)
            self.assertEqual(build()["windows"]["3"]["unavailable"], 1)
            # Even if an old rejection is still recorded, a usable bar wins (no manual reset).
            journal["events"].pop()
            dump(archive / so.LOG, journal)
            dump(cache, {"version": 1, "symbols": {"KMB": {}}})
            bars("AES", dates)
            recovered = build()
            self.assertEqual(recovered["pendingVerification"], {"count": 0, "symbols": [], "reasons": {}})
            self.assertEqual(recovered["windows"]["1"]["pendingVerification"]["count"], 0)
            self.assertEqual(recovered["windows"]["1"]["horizons"]["1"]["mature"], 22)

    def test_taiwan_volume_is_average_not_daily_volume(self):
        stamp = "2026-07-02"
        doc = snapshot(stamp)
        doc["market"] = "TW"
        doc["universe"] = {"fields": ["symbol", "close", "asOf", "ma20", "ma20Slope5", "volumeAvg20"],
                          "markets": {"TW": {"asOf": stamp, "scope": "full", "rows": [
                              ["2330.TW", 100, stamp, -2, 1, 1_000_000],
                              ["2317.TW", 100, stamp, 1, 1, 999_999]
                          ]}}}
        self.assertEqual(so.snapshot_cohorts(doc, "TW", stamp), {"ambush-v1": [("2330.TW", 100)]})
        v2 = so.snapshot_cohorts(doc, "TW", stamp, ambush_type="ambush-v2")
        self.assertEqual(v2["ambush-v2"], [("2330.TW", 100)])
