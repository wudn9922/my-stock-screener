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
from scripts import scan_tw_archive_splits as scanner
from scripts import tw_archive_split_basis as basis
from scripts.build_signal_outcomes import archive_reader, ZERO_VOLUME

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
