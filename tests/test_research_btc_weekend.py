from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_research_crypto import Transport, kline
from research_btc_weekend import collect
from research_crypto import SYMBOL, build_btc_usdt
from research_io import SourceError
from research_publish import overlay, validate


def clock(day):
    return datetime(2026, 10, day + 19, 5, 23, tzinfo=timezone.utc)


class WeekendBtcPublicationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.records = root / "records"
        self.dest = root / "research"
        self.artifacts = root / "artifacts"
        self.index = self.dest / "world-assets.json"
        self.candle = self.dest / "candles/btcusdt.json"
        self.record = self.records / (SYMBOL + ".csv")
        self.fx_candle = self.dest / "candles/usdjpy.json"
        self.fx_record = self.records / "FX-USDJPY.csv"
        self.old = build_btc_usdt(self.index, self.records, Transport([kline("2026-10-23")]), now=clock(5))
        self.fx_candle.write_bytes(b"keep exact FX candle bytes")
        self.fx_record.write_bytes(b"keep exact FX record bytes")
        self.manifest = {
            "version": 1, "generatedAt": "2026-10-24T05:23:00Z",
            "series": {"btcusdt": self.old, "usdjpy": {"symbol": "FX-USDJPY", "candlePath": "candles/usdjpy.json"}},
        }
        self.index.write_text(json.dumps(self.manifest))
        self.before = {p: p.read_bytes() for p in (self.index, self.candle, self.record, self.fx_candle, self.fx_record)}

    def test_clean_workflow_process_reaches_manifest_guard_without_an_artifact(self):
        # Importing in this test process would mask a missing repo root via _test_paths.
        # No manifest in the isolated checkout: fail closed before any network request.
        repo = Path(__file__).resolve().parents[1]
        checkout = self.artifacts.parent / "checkout"
        for pattern in ("*.py", "scripts/*.py", "config/kline-archive-instruments.json"):
            for source in repo.glob(pattern):
                target = checkout / source.relative_to(repo)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        result = subprocess.run(
            [sys.executable, "scripts/research_refresh_module.py", "btc", "--market", "all",
             "--days", "95", "--dest", str(self.artifacts)],
            cwd=checkout, env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ValueError: Missing current world manifest", result.stderr)
        self.assertFalse(self.artifacts.exists())
        with self.assertRaises(FileNotFoundError):
            overlay(self.artifacts, self.dest, self.records)
        for path, original in self.before.items():
            self.assertEqual(path.read_bytes(), original)

    def test_native_weekend_publishes_two_completed_days_without_touching_fx_or_old_prices(self):
        for day, previous in ((6, 5), (7, 6)):
            transport = Transport([kline(f"2026-10-{n + 19}", "9") for n in (previous - 1, previous, day)])
            collect(self.artifacts / str(day), self.dest, self.records, transport, clock(day))
            self.assertEqual(len(transport.calls), 2)
            self.assertTrue(all(url.startswith("https://data-api.binance.vision/api/v3/") for url in transport.calls))
            overlay(self.artifacts / str(day), self.dest, self.records)
            value = json.loads(self.index.read_text())
            self.assertEqual(value["series"]["btcusdt"]["asOf"], f"2026-10-{previous + 19}")
            self.assertEqual(value["series"]["btcusdt"]["candleSha256"], hashlib.sha256(self.candle.read_bytes()).hexdigest())
            self.assertEqual(value["series"]["btcusdt"]["csvSha256"], hashlib.sha256(self.record.read_bytes()).hexdigest())
            self.assertEqual(value["series"]["usdjpy"], self.manifest["series"]["usdjpy"])
            self.assertEqual(value["generatedAt"], self.manifest["generatedAt"])
            self.assertEqual(self.fx_candle.read_bytes(), self.before[self.fx_candle])
            self.assertEqual(self.fx_record.read_bytes(), self.before[self.fx_record])
            self.assertTrue(self.record.read_bytes().startswith(self.before[self.record]))
            self.assertNotIn(f"2026-10-{day + 19}", self.record.read_text())
        self.assertEqual(json.loads(self.candle.read_text())["bars"][0][5], 1.25)

    def test_missing_closed_session_gap_and_source_denial_leave_all_prior_data_untouched(self):
        for rows, day, error in [
            ([kline("2026-10-23"), kline("2026-10-25")], 6, None),
            ([kline("2026-10-23"), kline("2026-10-25")], 7, None),
            ([], 6, SourceError("Access denied", status=451)),
        ]:
            request = Transport(rows)
            request.error = error
            with self.assertRaises(SourceError):
                collect(self.artifacts, self.dest, self.records, request, clock(day))
            self.assertFalse(self.artifacts.exists())
            for path, original in self.before.items():
                self.assertEqual(path.read_bytes(), original)

    def test_publish_again_after_records_succeeded_but_generated_did_not(self):
        request = Transport([kline("2026-10-23"), kline("2026-10-24")])
        collect(self.artifacts / "first", self.dest, self.records, request, clock(6))
        new_record = (self.artifacts / "first" / "btc" / "_records" / self.record.name).read_bytes()
        self.record.write_bytes(new_record)
        collect(self.artifacts / "repair", self.dest, self.records, request, clock(6))
        overlay(self.artifacts / "repair", self.dest, self.records)
        self.assertEqual(self.record.read_bytes(), new_record)
        self.assertEqual(json.loads(self.index.read_text())["series"]["btcusdt"]["asOf"], "2026-10-24")

    def test_stale_artifact_cannot_overwrite_concurrent_btc_revision_or_remove_rows(self):
        request = Transport([kline("2026-10-23"), kline("2026-10-24")])
        collect(self.artifacts, self.dest, self.records, request, clock(6))
        new_record = self.record.read_text().replace("1.25", "1.50")
        self.record.write_text(new_record)
        with self.assertRaisesRegex(ValueError, "rewrite retained BTC"):
            overlay(self.artifacts, self.dest, self.records)
        self.assertEqual(self.record.read_text(), new_record)
        self.assertEqual(self.index.read_bytes(), self.before[self.index])

    def test_rejects_mutation_payload_with_unrelated_file_or_wrong_snapshot_digest(self):
        request = Transport([kline("2026-10-23"), kline("2026-10-24")])
        collect(self.artifacts, self.dest, self.records, request, clock(6))
        target = self.artifacts / "btc"
        unwanted = target / "candles/usdjpy.json"
        unwanted.write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "artifact file set"):
            validate(target, "btc")
        unwanted.unlink()
        (target / "candles/btcusdt.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            validate(target, "btc")


class WeekendBtcGitPublicationTests(unittest.TestCase):
    def test_btc_weekend_publisher_changes_only_pair_payload_in_generated_and_csv_on_main(self):
        from test_generated_branch import GeneratedStorageTests

        # Reuse the disposable Git origin; production BTC dependencies belong
        # in the research suite, not the stdlib-only storage verification.
        storage = GeneratedStorageTests()
        self.addCleanup(storage.doCleanups)
        storage.setUp()

        date_clock = datetime(2026, 10, 25, 5, 23, tzinfo=timezone.utc)
        records = Path("data/world")
        dest = Path("docs/report/research")
        manifest = dest / "world-assets.json"
        candle_path = dest / "candles/btcusdt.json"
        record = records / (SYMBOL + ".csv")
        pair = build_btc_usdt(manifest, records, Transport([kline("2026-10-23")]), now=date_clock)
        storage.write(str(manifest), json.dumps({"version": 1, "series": {"btcusdt": pair}}).encode())
        storage.store.publish("research")  # Install a baseline into the disposable remote.
        main, generated = storage.remote("main"), storage.remote("generated")
        storage.git("reset", "--hard", main)
        storage.store.restore(generated)

        artifact = Path(storage.temp.name) / "btc-artifacts"
        collect(artifact, dest, records, Transport([kline("2026-10-23"), kline("2026-10-24")]), date_clock)
        overlay(artifact, dest, records)
        storage.store.publish("research")
        main_latest, generated_latest = storage.remote("main"), storage.remote("generated")

        self.assertEqual(storage.git("diff", "--name-only", main, main_latest), str(record))
        self.assertEqual(set(storage.git("diff", "--name-only", generated, generated_latest).splitlines()),
                         {str(manifest), str(candle_path)})
        self.assertEqual(json.loads(storage.body(generated_latest, str(manifest)))["series"]["btcusdt"]["asOf"],
                         "2026-10-24")
