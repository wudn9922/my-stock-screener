"""The deterministic PR fixture covers both production builders and their hard gates."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_full_market_fixture as fixture


class FullMarketFixtureTest(unittest.TestCase):
    def test_roster_names_clocks_and_known_gaps_are_reproducible(self):
        sizes = {"TWSE": 80, "TPEx": 50, "US": 60}
        with tempfile.TemporaryDirectory() as scratch:
            left, right = (Path(scratch) / variant for variant in ("left", "right"))
            fixture.create_cache(left, sizes)
            fixture.create_cache(right, sizes)
            for filename in ("lists.json", "state.json", "bars/CI0000.TW.csv", "bars/CI0000.csv"):
                self.assertEqual((left / filename).read_bytes(), (right / filename).read_bytes(), filename)
            self.assertFalse((left / "bars/CI0049.TW.csv").exists())
            self.assertFalse((left / "bars/CI0049.TWO.csv").exists())
            self.assertTrue((left / "bars/CI0050.csv").is_file())
            self.assertEqual((left / "bars/CI0000.TW.csv").read_text().splitlines()[-1].split(",")[0], fixture.LAST_DAY)

    def test_small_fixture_exercises_both_report_entrypoints(self):
        sizes = {"TWSE": 6, "TPEx": 6, "US": 10}
        with (
            tempfile.TemporaryDirectory() as scratch,
            patch.object(fixture, "LIST_SIZES", sizes),
            patch.object(fixture.breakout, "MIN_LIST", sizes),
            patch.object(fixture.breakout.bo, "MIN_EVALUATED", 1),
        ):
            # The real 90% checks remain in effect even in this scaled-down
            # unit case; only the roster-size floor changes.
            output = Path(scratch) / "fixture"
            fixture.run(output)
            self.assertTrue((output / "reports/breakouts.json").is_file())
            self.assertTrue((output / "reports/breadth.json").is_file())

    def test_production_builders_reject_a_fixture_below_90_percent(self):
        sizes = {"TWSE": 5, "TPEx": 5, "US": 10}
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            cache = root / "cache"
            fixture.create_cache(cache, sizes)
            # Retain all roster entries and completion flags. Remove two bars
            # files so US is 8/10, while Taiwan remains good.
            for name in ("CI0000.csv", "CI0001.csv"):
                (cache / "bars" / name).unlink()
            with patch.object(fixture.breakout, "MIN_LIST", sizes), patch.object(fixture.breakout.bo, "MIN_EVALUATED", 1):
                for name, builder in (("breadth", fixture.breadth), ("breakouts", fixture.breakout)):
                    with self.subTest(name=name), patch.object(builder, "datetime", fixture.FixtureClock):
                        result = root / name / f"{name}.json"
                        args = ["--cache-dir", str(cache), "--out", str(result)]
                        if name == "breakouts":
                            args += ["--breadth-dir", str(root)]
                        self.assertEqual(builder.main(args), 1)
                        self.assertFalse(result.exists())

    def test_breakouts_previous_published_baseline_retains_only_the_unqualified_market(self):
        sizes = {"TWSE": 6, "TPEx": 6, "US": 10}
        with (
            tempfile.TemporaryDirectory() as scratch,
            patch.object(fixture.breakout, "MIN_LIST", sizes),
            patch.object(fixture.breakout.bo, "MIN_EVALUATED", 1),
            patch.object(fixture.breakout, "datetime", fixture.FixtureClock),
        ):
            root = Path(scratch)
            # Mirror the published --previous docs/report/breakouts.json path
            # solely under scratch; make the baseline with the real builder.
            previous = root / "docs/report/breakouts.json"
            old_day = "2026-09-29"
            old_now = fixture.NOW.replace(day=29)
            old_cache = root / "previous-cache"
            with patch.object(fixture, "LAST_DAY", old_day), patch.object(fixture, "NOW", old_now):
                fixture.create_cache(old_cache, sizes)
                self.assertEqual(fixture.breakout.main([
                    "--cache-dir", str(old_cache), "--out", str(previous),
                    "--breadth-dir", str(previous.parent),
                ]), 0)
                fixture.verify_report(previous, "breakouts", sizes)
            before = previous.read_bytes()
            old_us = json.loads(before)["markets"]["us"]

            cache = root / "current-cache"
            fixture.create_cache(cache, sizes)
            for missing in ("CI0000.csv", "CI0001.csv"):
                (cache / "bars" / missing).unlink()
            output = root / "reports/breakouts.json"
            self.assertEqual(fixture.breakout.main([
                "--cache-dir", str(cache), "--out", str(output),
                "--breadth-dir", str(previous.parent), "--previous", str(previous),
            ]), 0)
            self.assertEqual(previous.read_bytes(), before)
            fresh = json.loads(output.read_bytes())
            self.assertEqual(fresh["asOf"], fixture.LAST_DAY)
            self.assertEqual(fresh["markets"]["tw"]["asOf"], fixture.LAST_DAY)
            self.assertEqual(fresh["markets"]["tw"]["evaluated"], 12)
            self.assertNotEqual(fresh["markets"]["tw"].get("update", {}).get("status"), "retained")
            retained = fresh["markets"]["us"]
            receipt = retained.pop("update")
            self.assertEqual(retained, old_us)
            self.assertEqual(retained["asOf"], old_day)
            self.assertEqual(receipt["status"], "retained")
            self.assertEqual(receipt["generatedAt"], old_now.isoformat())
            self.assertEqual(receipt["checkedAt"], fixture.NOW.isoformat())
            self.assertIn("有效日線 8/10", receipt["reason"])
            self.assertFalse((output.parent / "breakouts-archive").exists())
