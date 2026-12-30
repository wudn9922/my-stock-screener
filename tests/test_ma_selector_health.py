from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import build_data_status as status
from scripts import ma_selector_health as ma


NOW = datetime(2026, 12, 17, 13, tzinfo=timezone.utc)


class MaHealth(unittest.TestCase):
    def test_latest_index_cannot_hide_old_or_missing_individual_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "docs/report/ma-selector"
            target.mkdir(parents=True)
            rows = [{"ticker": k} for k in ("NEW", "OLD", "GAP", "INVALID", "NEW", "../outside")]
            index = {"version": 3, "referenceAsof": "2026-12-01", "generatedAt": "2026-12-02T12:00:00Z",
                     "symbols": rows, "requested": 7185, "processed": 3884, "updated": 3562}
            (target / "index.json").write_text(json.dumps(index))
            for symbol, version, last, ref in (("NEW", 3, "2026-12-02", "2026-11-30"),
                                                ("OLD", 2, "2026-08-30", "2026-07-31"),
                                                ("INVALID", 3, "2026-12-18", "2026-12-18")):
                (target / (symbol + ".json")).write_text(json.dumps({
                    "version": version, "ticker": symbol, "kind": "SMA", "asof": last, "referenceAsof": ref,
                }))
            history = []
            row = next(x for x in status.build(root, NOW, history=history)["sources"] if x["id"] == "ma-selector")
            observed = next(x for x in history if x["id"] == "ma-selector")
            self.assertEqual(observed["status"], "retained")
            self.assertEqual(observed["reasonCode"], "upstream-retained")
            self.assertEqual(row["status"], "retained")
            self.assertNotIn("已達正常更新範圍", row["reason"])
            coverage = row["maCoverage"]
            self.assertEqual((coverage["v2"], coverage["v3"], coverage["indexed"], coverage["indexInvalid"]), (1, 1, 4, 2))
            self.assertEqual((coverage["staleIndividual"], coverage["missing"], coverage["invalid"]), (1, 1, 1))
            self.assertEqual(coverage["oldestReference"], "2026-07-31")
            self.assertEqual(coverage["newestBar"], "2026-12-02")
            self.assertEqual(coverage["oldestBar"], "2026-08-30")
            self.assertIn("要求 7,185 檔、實際處理 3,884 檔、更新 3,562 檔", row["reason"])
            for version, valid in ((4, 2), (5, 2), (6, 1)):  # an unknown future format still counts as invalid
                newer = json.loads((target / "NEW.json").read_text()) | {"version": version}
                (target / "NEW.json").write_text(json.dumps(newer))
                audit = ma.inspect(index, target, NOW.date())
                self.assertEqual(audit["v2"] + audit["v3"], valid)
            (target / "NEW.json").unlink()
            (target / "OLD.json").unlink()
            row = next(x for x in status.build(root, NOW)["sources"] if x["id"] == "ma-selector")
            self.assertEqual(row["status"], "missing")
            self.assertNotIn("已達正常更新範圍", row["reason"])
            self.assertIsNone(ma.inspect({"symbols": {}}, target, NOW.date()))


if __name__ == "__main__":
    unittest.main()
