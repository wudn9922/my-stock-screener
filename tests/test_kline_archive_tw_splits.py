"""Replays public archive snippets with independent TWSE event proof; never network."""
import csv
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kline_integrity
import report_metrics
from scripts import kline_archive as ka
from scripts import scan_tw_archive_splits as scanner
from scripts import tw_archive_split_basis as basis
from scripts.build_signal_outcomes import archive_reader, PendingVerification, ZERO_VOLUME

FIX = Path(__file__).parent / "fixtures/kline-daily-tw-split-witness.json"
CASES = {
    "6949.TW": ("2026-09-01", 1 / 20, "2026-09-07"),
    "0052.TW": ("2025-11-17", 1 / 7, None),
    "00662.TW": ("2026-11-11", 1 / 5, "2026-11-17"),
    "00674R.TW": ("2026-04-20", 5, "2026-04-22"),
    "00676R.TW": ("2025-02-19", 6, "2025-02-19"),
    "00706L.TW": ("2025-10-13", 4, None),
    "00715L.TW": ("2025-12-01", 2, None),
}


class TaiwanSplitTests(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads(FIX.read_text())["bars"]

    def test_detects_all_seven_real_jumps_confirms_only_aligned_ones(self):
        notices = scanner.read_notices(scanner.NOTICES)
        for symbol, (observed_day, factor, official_day) in CASES.items():
            with self.subTest(symbol=symbol):
                rows = self.rows[symbol]
                [(idx, observed_factor)] = list(basis.scan(rows))
                self.assertEqual((rows[idx][0], observed_factor), (observed_day, factor))
                confirmed, reason = scanner.decision(rows, idx, factor, notices[symbol])
                if official_day:
                    self.assertEqual(confirmed[1]["effectiveDate"], official_day)
                    self.assertEqual(confirmed[1]["priceFactor"], factor)
                else:
                    self.assertIsNone(confirmed)
                    self.assertEqual(reason, "no-aligned-official-event")

    def test_rebound_and_strict_tolerance(self):
        self.assertEqual(basis.factor_for(100, 50), .5)
        self.assertEqual(basis.factor_for(100, 9_000), None)
        self.assertIsNone(basis.factor_for(100, 2.04 * 100))
        rows = [*self.rows["6949.TW"]]
        copy = list(rows[-16])
        copy[1:5] = [1490] * 4
        rows[-16] = copy
        self.assertFalse(any(rows[idx][0] == "2026-09-01" for idx, _ in basis.scan(rows)))

    def test_conflicting_or_missing_event_never_confirms(self):
        rows = self.rows["00676R.TW"]
        [(idx, factor)] = list(basis.scan(rows))
        [source] = scanner.read_notices(scanner.NOTICES)["00676R.TW"]
        confirmed, reason = scanner.decision(rows, idx, factor, [source, {**source, "shareRatio": .2}])
        self.assertEqual((confirmed, reason), (None, "conflicting-official-ratio"))
        self.assertIsNone(scanner.decision(rows, idx, factor, [])[0])

    def test_a_changed_proof_supersedes_instead_of_disabling_the_split(self):
        proof = {"effectiveDate": "2026-09-07", "preDate": "2026-08-26", "throughDate": "2026-08-31",
                 "priceFactor": .05, "preClose": 1490.0, "postClose": 67.1}
        revised = {**proof, "preClose": 1495.0, "postClose": 67.3}
        event = lambda value: {"symbol": "6949.TW", "date": value["effectiveDate"], "new": value,
                               "status": basis.EVENT_STATUS, "reason": basis.EVENT_REASON}
        self.assertEqual(basis.factors_of({"events": [event(proof), event(revised)]}), {"6949.TW": [revised]})
        # Re-logging an older proof later still lets the newest event decide.
        self.assertEqual(basis.factors_of({"events": [event(proof), event(revised), event(proof)]}),
                         {"6949.TW": [proof]})

    def test_cached_finmind_only_accepts_authoritative_exact_issuer_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "record.json"
            event = {"applied": True, "dataset": "TaiwanStockParValueChange", "date": "2026-09-07", "ratio": 20}
            p.write_text(json.dumps({"symbol": "6949.TW", "twSplits": {"events": [event, {**event, "dataset": "inferred"}]}}))
            self.assertEqual(len(scanner.finmind_notices(p, "6949.TW")), 1)
            self.assertFalse(scanner.finmind_notices(p, "6948.TW"))

    def test_production_scan_factor_journal_and_analysis_consumers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, report = root / "archive", root / "report"
            report.mkdir()
            (archive / "docs/report").mkdir(parents=True)
            (archive / "docs/report/kline-corrections.json").write_text('{"version":1,"events":[],"quarantined":[]}')
            for symbol, rows in self.rows.items():
                folder = archive / "tw" / symbol
                folder.mkdir(parents=True)
                with (folder / f"{rows[0][0][:4]}.csv").open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(scanner.FIELDS)
                    writer.writerows(rows)
            archive_bars = {p: p.read_bytes() for p in archive.glob("tw/*/*.csv")}
            logs = []
            with kline_integrity.batched_journal():
                counts = scanner.scan_archive(archive, report, range(2025, 2027), write=True, log=logs.append)
            self.assertEqual(counts, {"splitCandidates": 7, "confirmedSplitCandidates": 4, "unverifiedSplitCandidates": 3})
            self.assertIn("0052.TW 2025-11-17 no-aligned-official-event", "\n".join(logs))
            path = report / "kline-corrections.json"
            self.assertEqual({p: p.read_bytes() for p in archive_bars}, archive_bars)
            exported = json.loads((report / "tw-split-factors.json").read_text())
            self.assertEqual(exported["symbols"], kline_integrity.tw_price_factors(path))
            before = path.read_bytes()
            with kline_integrity.batched_journal():
                scanner.scan_archive(archive, report, range(2025, 2027), write=True, log=lambda _: None)
            self.assertEqual(path.read_bytes(), before)
            with patch.object(kline_integrity, "LOG_PATH", path):
                filename = root / "6949.TW.csv"
                filename.write_bytes(archive_bars[archive / "tw/6949.TW/2026.csv"])
                view = report_metrics.read_price_csv(filename)
                self.assertAlmostEqual(view.loc["2026-08-26", "Close"], 74.5)
                self.assertAlmostEqual(view.loc["2026-09-07", "Close"], 67.1)
                self.assertAlmostEqual(view.loc["2026-08-26", "Volume"], 550076 * 20)
                self.assertIs(kline_integrity.tw_adjusted_analysis(view, "6949.TW"), view)
            equity = archive_reader(archive, date(2026, 8, 1), date(2026, 9, 30), factors_journal=path)
            self.assertAlmostEqual(equity("6949.TW")["2026-08-26"][-1], 74.5)
            self.assertIs(equity("6949.TW")["2026-09-01"], ZERO_VOLUME)
            proof = exported["symbols"]["6949.TW"]
            raw = self.rows["6949.TW"][:12]  # Do not use a missing post anchor.
            self.assertIs(basis.apply_rows(raw, proof), raw)


class AnalysisWitnessTests(unittest.TestCase):
    symbol = "6949.TW"
    split = {"preDate": "2025-12-30", "throughDate": "2026-01-02", "effectiveDate": "2026-01-12",
             "priceFactor": .5, "preClose": 100, "postClose": 50}

    def setUp(self):
        import hashlib
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / ka.LOG
        self.log.parent.mkdir(parents=True)
        self.log.write_text(json.dumps({"version": 1, "events": [], "quarantined": []}))
        self.folder = self.root / "tw" / self.symbol
        self.folder.mkdir(parents=True)
        self.csvs = {}
        for year, rows in {2025: [("2025-12-30", 100, 1000)],
                           2026: [("2026-01-02", 100, 0), ("2026-01-12", 50, 100)]}.items():
            content = ka.csv_text([ka.normalize([stamp, *([price] * 4), volume]) for stamp, price, volume in rows])
            path = self.folder / f"{year}.csv"
            path.write_bytes(content.encode())
            self.csvs[str(year)] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        index = self.root / "index/tw" / (self.symbol + ".json")
        index.parent.mkdir(parents=True)
        index.write_text(json.dumps({"version": 1, "symbol": self.symbol, "market": "tw",
                                     "path": "tw/" + self.symbol, "years": self.csvs}))
        self.proof_path = self.root / "proof.json"
        self.write_proofs(self.split)

    def write_proofs(self, *proofs):
        self.proof_path.write_text(json.dumps({"version": 1, "quarantined": [], "events": [
            {"status": basis.EVENT_STATUS, "reason": basis.EVENT_REASON, "symbol": self.symbol,
             "date": proof["effectiveDate"], "new": proof} for proof in proofs]}))

    def result(self, start, end, **kwargs):
        return archive_reader(self.root, date.fromisoformat(start), date.fromisoformat(end),
                              factors_journal=self.proof_path, **kwargs)(self.symbol)

    def test_signal_reader_cross_year_witnesses_never_become_cache_rows(self):
        dec = ("2025-12-01", "2025-12-31")
        self.assertEqual(self.result(*dec), {"2025-12-30": (50.,) * 4})
        self.assertEqual(self.result(*dec, policy={"tw": {"2026-01-12": True}}), {"2025-12-30": (100.,) * 4})
        with patch("scripts.build_signal_outcomes.indexed_witness_rows", wraps=ka.indexed_witness_rows) as read:
            self.assertEqual(self.result("2026-01-01", "2026-01-10"),
                             {"2026-01-02": ZERO_VOLUME, "2026-01-12": (50.,) * 4})
            read.assert_called_once_with(self.root, self.symbol, {"2025"})
        with patch("scripts.build_signal_outcomes.indexed_witness_rows", side_effect=AssertionError):
            self.assertEqual(self.result("2026-01-12", "2026-01-31"),
                             {"2026-01-02": ZERO_VOLUME, "2026-01-12": (50.,) * 4})
            self.assertEqual(self.result("2026-01-01", "2026-01-31", policy={"tw": {"2026-01-02": True}}),
                             {"2026-01-12": (50.,) * 4})
            bars = archive_reader(self.root, date(2026, 1, 1), date(2026, 1, 31), factors_journal=self.proof_path)
            self.assertEqual(bars("AAPL"), {})

    def test_signal_witness_rows_cannot_change_window_or_coverage_classification(self):
        prior = self.folder / "2025.csv"
        prior.write_text(ka.csv_text([ka.normalize([stamp, *([price] * 4), volume])
                                      for stamp, price, volume in (("2025-12-23", 96, 100),
                                                                  ("2025-12-29", 98, ""),
                                                                  ("2025-12-30", 100, 1000))]))
        reader = archive_reader(self.root, date(2025, 12, 29), date(2025, 12, 31),
                                factors_journal=self.proof_path, adjustment_blocks={self.symbol})
        self.assertEqual(reader(self.symbol), {"2025-12-23": (48.,) * 4, "2025-12-30": (50.,) * 4})
        self.assertEqual(reader.classify(self.symbol, ["2025-12-31"]),
                         PendingVerification(self.symbol, frozenset({"archiveAdjustmentBlocked"})))
        self.assertIsNone(reader.classify(self.symbol, ["2025-12-29"]))
        self.assertIsNone(reader.classify(self.symbol, ["2025-12-29", "2025-12-31"]))

    def test_cross_year_split_preserves_all_requested_year_cache_dates(self):
        # The reader deliberately caches whole years, including bars before the analysis start.
        prior = self.folder / "2025.csv"
        prior.write_text(ka.csv_text([ka.normalize([stamp, *([price] * 4), 1000])
                                     for stamp, price in (("2025-12-23", 96), ("2025-12-30", 100))]))
        reader = archive_reader(self.root, date(2025, 12, 29), date(2025, 12, 31),
                                factors_journal=self.proof_path)
        with patch("scripts.build_signal_outcomes.indexed_witness_rows", wraps=ka.indexed_witness_rows) as read:
            with_witness = reader(self.symbol)
            read.assert_called_once_with(self.root, self.symbol, {"2026"})
        self.write_proofs()
        with patch("scripts.build_signal_outcomes.indexed_witness_rows", side_effect=AssertionError):
            without_witness = self.result("2025-12-29", "2025-12-31")
        self.assertEqual(set(with_witness), set(without_witness))
        self.assertEqual(with_witness, {"2025-12-23": (48.,) * 4, "2025-12-30": (50.,) * 4})
        self.assertEqual(without_witness, {"2025-12-23": (96.,) * 4, "2025-12-30": (100.,) * 4})

    def test_signal_reader_corrupt_or_missing_extra_year_does_not_drop_requested_rows(self):
        path = self.folder / "2026.csv"
        # A still-parseable positive post witness with the right close is not enough when its hash differs.
        path.write_bytes(path.read_bytes().replace(b"100\n", b"200\n"))
        self.assertEqual(self.result("2025-01-01", "2025-12-31"), {"2025-12-30": (100.,) * 4})
        # Even a hashed file is not a usable witness if canonical parsing fails.
        import hashlib
        path.write_bytes(b"Date,Open,High,Low,Close,Volume\n\n")
        index = self.root / "index/tw" / (self.symbol + ".json")
        doc = json.loads(index.read_text())
        doc["years"]["2026"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        index.write_text(json.dumps(doc))
        self.assertEqual(self.result("2025-01-01", "2025-12-31"), {"2025-12-30": (100.,) * 4})
        path.unlink()
        self.assertEqual(self.result("2025-01-01", "2025-12-31"), {"2025-12-30": (100.,) * 4})

    def test_old_price_flat_only_and_multi_factor_chain_do_not_change_files(self):
        import pandas as pd
        second = {"preDate": "2026-03-02", "throughDate": "2026-03-03", "effectiveDate": "2026-03-05",
                  "priceFactor": 2, "preClose": 50, "postClose": 100}
        self.write_proofs(self.split, second)
        rows = [("2025-12-30", 100, 1000), ("2026-01-02", 100, 0),
                ("2026-01-05", 100, 0), ("2026-01-06", 50, 0), ("2026-01-07", 100, ""),
                ("2026-01-08", 100, 10), ("2026-01-09", 80, 0), ("2026-01-12", 50, 500),
                ("2026-03-02", 50, 1000), ("2026-03-03", 50, 0), ("2026-03-04", 50, 0),
                ("2026-03-05", 100, 1000)]
        csvfile = self.root / "analysis.csv"
        csvfile.write_text(ka.csv_text([ka.normalize([stamp, *([quote] * 4), volume]) for stamp, quote, volume in rows]))
        old_bytes = {p: p.read_bytes() for p in (csvfile, self.proof_path, *self.folder.glob("*.csv"))}
        frame = pd.read_csv(csvfile, index_col="Date")
        view = kline_integrity.tw_adjusted_analysis(frame, self.symbol, self.proof_path)
        self.assertEqual(view.Close.tolist(), [100, 100, 100, 100, 200, 200, 160, 100, 100, 100, 100, 100])
        self.assertTrue(pd.isna(view.loc["2026-01-07", "Volume"]))
        self.assertEqual(frame.loc["2026-03-04", "Close"], 50)
        self.assertIs(kline_integrity.tw_adjusted_analysis(view, self.symbol, self.proof_path), view)
        frame.loc["2025-12-30", "Volume"] = 0
        self.assertEqual(kline_integrity.tw_adjusted_analysis(frame, self.symbol, self.proof_path)
                         .loc["2026-01-05", "Close"], 200)  # only the independent later factor
        self.assertEqual({p: p.read_bytes() for p in old_bytes}, old_bytes)
